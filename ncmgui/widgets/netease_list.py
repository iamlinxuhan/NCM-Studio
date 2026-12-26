"""歌单详情页的网易云式歌曲列表。

列结构：序号 / 封面+标题+歌手 / 专辑 / 喜欢 / 本地 / 时长。视图自己绘制
封面和双行标题，点击喜欢列会发出 likeRequested；页面只需要接现有业务动作。
"""
from __future__ import annotations

import re
from typing import Callable, Sequence

from PySide6.QtCore import (
    QAbstractTableModel, QModelIndex, QPointF, QRect, QRectF, QSize,
    QSortFilterProxyModel, Qt, Signal,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QStyle, QStyledItemDelegate, QTableView,
)

from .. import theme
from ..resolver import Song
from .playbackbar import HEART_COLOR, _heart_pixmap

_HEADERS = ("#", "标题", "专辑", "喜欢", "本地", "时长")

# ncmctl 下载进度行：标题[进度条] 已下载/总量 百分比%
_DOWNLOAD_PROGRESS_RE = re.compile(
    r"^(?:\[[^\]]+\])?(?P<title>.+)\[(?P<bar>[^\]]*)\]\s*\S.*?(?P<pct>\d+(?:\.\d+)?)%\s*$"
)


def parse_download_progress(text: str) -> tuple[str, float] | None:
    """解析 ncmctl 的下载进度行，返回 (歌曲主标题, 0-100 百分比)。"""
    line = str(text or "").strip()
    match = _DOWNLOAD_PROGRESS_RE.match(line)
    if match is None:
        return None
    try:
        percent = max(0.0, min(100.0, float(match.group("pct"))))
    except (TypeError, ValueError):
        return None
    title = match.group("title").rstrip()
    return title, percent


def _squash(text: str) -> str:
    return "".join(str(text or "").split())


class NetEaseSongModel(QAbstractTableModel):
    COL_INDEX, COL_TITLE, COL_ALBUM, COL_LIKE, COL_EXTRA, COL_DURATION = range(6)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._songs: list[Song] = []
        self._playing_id: int | None = None
        self._paused = False
        self._covers: dict[int, QPixmap] = {}
        self._liked: Callable[[Song], bool] | None = None
        self._downloaded: set[int] = set()
        self._downloaded_dir = ""
        self._progress: dict[int, float] = {}

    def set_songs(self, songs: Sequence[Song]) -> None:
        self.beginResetModel()
        self._songs = list(songs)
        self.endResetModel()

    def songs(self) -> list[Song]:
        return list(self._songs)

    def song_at(self, row: int) -> Song | None:
        return self._songs[row] if 0 <= row < len(self._songs) else None

    def row_of(self, song_id: int | None) -> int | None:
        if song_id is None:
            return None
        for row, song in enumerate(self._songs):
            if song.id == song_id:
                return row
        return None

    def set_playing(self, song_id: int | None) -> None:
        if song_id == self._playing_id:
            return
        old = self._playing_id
        self._playing_id = song_id
        for changed in (old, song_id):
            row = self.row_of(changed)
            if row is not None:
                self.dataChanged.emit(self.index(row, 0), self.index(row, self.columnCount() - 1))

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        row = self.row_of(self._playing_id)
        if row is not None:
            self.dataChanged.emit(self.index(row, 0), self.index(row, 0))

    @property
    def playing_id(self) -> int | None:
        return self._playing_id

    def set_downloaded(self, ids, directory: str = "") -> None:
        self._downloaded = {int(item) for item in ids}
        self._downloaded_dir = str(directory or "")
        for song_id in self._downloaded:
            if self._progress.get(song_id, 0.0) >= 99.5:
                self._progress.pop(song_id, None)
        if self._songs:
            self.dataChanged.emit(
                self.index(0, self.COL_EXTRA),
                self.index(len(self._songs) - 1, self.COL_EXTRA),
            )

    def is_downloaded(self, song: Song) -> bool:
        return int(song.id) in self._downloaded

    def progress(self, song: Song) -> float | None:
        return self._progress.get(int(song.id))

    def set_progress(self, song_id: int, percent: float) -> None:
        song_id = int(song_id)
        percent = max(0.0, min(100.0, float(percent)))
        if self._progress.get(song_id) == percent:
            return
        self._progress[song_id] = percent
        row = self.row_of(song_id)
        if row is not None:
            self.dataChanged.emit(self.index(row, self.COL_EXTRA), self.index(row, self.COL_EXTRA))

    def clear_progress(self) -> None:
        if not self._progress:
            return
        self._progress.clear()
        if self._songs:
            self.dataChanged.emit(
                self.index(0, self.COL_EXTRA),
                self.index(len(self._songs) - 1, self.COL_EXTRA),
            )

    def song_id_for_title(self, title: str) -> int | None:
        key = _squash(title)
        if not key:
            return None
        truncated = key.endswith("...")
        stem = key[:-3] if truncated else key
        for song in self._songs:
            base = _squash(song.base)
            if base == stem or (truncated and stem and base.startswith(stem)):
                return int(song.id)
        return None

    def set_liked_provider(self, provider: Callable[[Song], bool] | None) -> None:
        self._liked = provider

    def refresh_liked(self) -> None:
        if self._songs:
            self.dataChanged.emit(self.index(0, self.COL_LIKE), self.index(len(self._songs) - 1, self.COL_LIKE))

    def is_liked(self, song: Song) -> bool:
        try:
            return bool(self._liked(song)) if self._liked is not None else False
        except Exception:
            return False

    def set_cover(self, song_id: int, pixmap: QPixmap) -> None:
        if pixmap.isNull():
            return
        self._covers[int(song_id)] = pixmap
        row = self.row_of(int(song_id))
        if row is not None:
            self.dataChanged.emit(self.index(row, self.COL_TITLE), self.index(row, self.COL_TITLE))

    def cover(self, song_id: int) -> QPixmap | None:
        return self._covers.get(int(song_id))

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._songs)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(_HEADERS)

    def headerData(self, section: int, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return _HEADERS[section] if 0 <= section < len(_HEADERS) else None
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        song = self.song_at(index.row())
        if song is None:
            return None
        col = index.column()
        playing = song.id == self._playing_id
        if role == Qt.ItemDataRole.DisplayRole:
            if col == self.COL_INDEX:
                return "❚❚" if playing and not self._paused else ("▶" if playing else f"{index.row() + 1:02d}")
            if col == self.COL_TITLE:
                return song.name
            if col == self.COL_ALBUM:
                return song.album or "—"
            if col == self.COL_LIKE:
                # 由 HeartDelegate 自绘心形，避免选中行被 selection-color 染黑
                return ""
            if col == self.COL_EXTRA:
                # 由 DownloadStatusDelegate 绘制进度环 / ✓
                return ""
            if col == self.COL_DURATION:
                return song.duration_text
        if role == Qt.ItemDataRole.BackgroundRole and playing:
            return QColor(236, 65, 65, 16)
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == self.COL_INDEX:
                return QColor(theme.CYAN if playing else theme.TEXT_MUTE)
            if col == self.COL_ALBUM:
                return QColor(theme.TEXT_DIM)
            if col == self.COL_DURATION:
                return QColor(theme.TEXT_DIM)
            if col == self.COL_LIKE:
                return QColor(HEART_COLOR if self.is_liked(song) else theme.TEXT_MUTE)
            if col == self.COL_EXTRA and self.is_downloaded(song):
                return QColor(theme.GREEN)
            if playing:
                return QColor(theme.CYAN)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col in (self.COL_INDEX, self.COL_LIKE, self.COL_EXTRA, self.COL_DURATION):
                return int(Qt.AlignmentFlag.AlignCenter)
        if role == Qt.ItemDataRole.ToolTipRole:
            if self.is_downloaded(song) and self._downloaded_dir:
                return f"{song.display}\n已下载到 {self._downloaded_dir}"
            percent = self._progress.get(int(song.id))
            if percent is not None:
                return f"{song.display}\n正在下载 {percent:.0f}%"
            return song.display
        return None


class _TitleDelegate(QStyledItemDelegate):
    """绘制封面、标题、会员标记和歌手副标题。"""

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        model = index.model()
        if not isinstance(model, NetEaseSongModel):
            super().paint(painter, option, index)
            return
        song = model.song_at(index.row())
        if song is None:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = option.rect
        playing = song.id == model.playing_id
        if playing:
            painter.fillRect(rect, QColor(236, 65, 65, 16))
        elif option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(rect, QColor(236, 65, 65, 10))

        size = 42
        x = rect.left() + 8
        y = rect.top() + (rect.height() - size) // 2
        cover = model.cover(song.id)
        clip = QPainterPath()
        clip.addRoundedRect(x, y, size, size, 6, 6)
        painter.setClipPath(clip)
        if cover is not None and not cover.isNull():
            scaled = cover.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                  Qt.TransformationMode.SmoothTransformation)
            painter.drawPixmap(x - (scaled.width() - size) // 2, y - (scaled.height() - size) // 2, scaled)
        else:
            painter.fillRect(x, y, size, size, QColor(theme.PANEL_HI))
            painter.setPen(QColor(theme.TEXT_MUTE))
            painter.drawText(QRect(x, y, size, size), Qt.AlignmentFlag.AlignCenter, "♪")
        painter.setClipping(False)

        text_x = x + size + 13
        right = rect.right() - 12
        max_width = max(40, right - text_x)
        title_font = QFont(option.font)
        title_font.setPixelSize(13)
        title_font.setBold(playing)
        painter.setFont(title_font)
        painter.setPen(QColor(theme.CYAN if playing else theme.TEXT))
        title_y = rect.top() + 11
        title_text = song.name or "未知曲目"
        metrics = painter.fontMetrics()
        tag = song.fee_tag
        tag_width = 0
        if tag:
            tag_font = QFont(option.font)
            tag_font.setPixelSize(9)
            tag_font.setBold(True)
            painter.setFont(tag_font)
            tag_width = painter.fontMetrics().horizontalAdvance(tag) + 9
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(236, 65, 65))
            painter.drawRoundedRect(text_x, title_y, tag_width, 14, 3, 3)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QRect(text_x, title_y, tag_width, 14), Qt.AlignmentFlag.AlignCenter, tag)
            painter.setFont(title_font)
            painter.setPen(QColor(theme.CYAN if playing else theme.TEXT))
        elided = metrics.elidedText(title_text, Qt.TextElideMode.ElideRight, max(40, max_width - tag_width - 8))
        painter.drawText(QRect(text_x + tag_width + (6 if tag else 0), title_y, max_width - tag_width, 18),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)

        artist_font = QFont(option.font)
        artist_font.setPixelSize(11)
        painter.setFont(artist_font)
        painter.setPen(QColor(theme.TEXT_DIM))
        artist = ", ".join(song.artists) or "未知歌手"
        painter.drawText(QRect(text_x, rect.top() + 31, max_width, 16),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         painter.fontMetrics().elidedText(artist, Qt.TextElideMode.ElideRight, max_width))
        painter.restore()


class HeartDelegate(QStyledItemDelegate):
    """喜欢列：自绘红色实心 / 灰色描边心形，选中行也保持正确颜色。"""

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        super().paint(painter, option, index)
        model = index.model()
        source_model = model
        source_index = index
        if isinstance(model, QSortFilterProxyModel):
            source_index = model.mapToSource(index)
            source_model = model.sourceModel()
        song_at = getattr(source_model, "song_at", None)
        if not callable(song_at):
            return
        song = song_at(source_index.row())
        if song is None:
            return
        try:
            liked = bool(source_model.is_liked(song))
        except Exception:
            liked = False
        rect = option.rect
        cx, cy = rect.center().x() + 0.5, rect.center().y() + 0.5
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(cx - 7.0, cy - 7.0)
        painter.scale(0.7, 0.7)
        path = QPainterPath(QPointF(10.0, 16.4))
        path.cubicTo(QPointF(8.6, 15.1), QPointF(3.4, 11.7), QPointF(3.4, 7.7))
        path.cubicTo(QPointF(3.4, 5.0), QPointF(5.4, 3.3), QPointF(7.5, 3.3))
        path.cubicTo(QPointF(8.8, 3.3), QPointF(9.7, 4.1), QPointF(10.0, 4.8))
        path.cubicTo(QPointF(10.3, 4.1), QPointF(11.2, 3.3), QPointF(12.5, 3.3))
        path.cubicTo(QPointF(14.6, 3.3), QPointF(16.6, 5.0), QPointF(16.6, 7.7))
        path.cubicTo(QPointF(16.6, 11.7), QPointF(11.4, 15.1), QPointF(10.0, 16.4))
        if liked:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(HEART_COLOR))
            painter.drawPath(path)
        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(theme.TEXT_MUTE), 2.4,
                                Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(path)
        painter.restore()


class DownloadStatusDelegate(QStyledItemDelegate):
    """「本地」列：下载中画圆形进度环，完成后画绿色 ✓。"""

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        super().paint(painter, option, index)
        model = index.model()
        source_model = model
        source_index = index
        if isinstance(model, QSortFilterProxyModel):
            source_index = model.mapToSource(index)
            source_model = model.sourceModel()
        song_at = getattr(source_model, "song_at", None)
        if not callable(song_at):
            return
        song = song_at(source_index.row())
        if song is None:
            return
        downloaded = bool(getattr(source_model, "is_downloaded", lambda _s: False)(song))
        progress_fn = getattr(source_model, "progress", None)
        percent = progress_fn(song) if callable(progress_fn) else None
        if not downloaded and percent is None:
            return
        rect = option.rect
        cx, cy = rect.center().x() + 0.5, rect.center().y() + 0.5
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if downloaded or (percent is not None and percent >= 99.5):
            pen = QPen(QColor(theme.GREEN), 2.6, Qt.PenStyle.SolidLine,
                       Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawLine(QPointF(cx - 4.6, cy + 0.2), QPointF(cx - 1.2, cy + 3.6))
            painter.drawLine(QPointF(cx - 1.2, cy + 3.6), QPointF(cx + 5.2, cy - 3.8))
        else:
            radius = 7.5
            ring_rect = QRectF(cx - radius, cy - radius, radius * 2, radius * 2)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(theme.BORDER_HI), 2.2))
            painter.drawEllipse(ring_rect)
            frac = max(0.0, min(1.0, float(percent) / 100.0))
            if frac > 0.0:
                painter.setPen(QPen(QColor(theme.CYAN), 2.4, Qt.PenStyle.SolidLine,
                                    Qt.PenCapStyle.RoundCap))
                painter.drawArc(ring_rect, 90 * 16, -int(360 * 16 * frac))
        painter.restore()


class NetEaseSongView(QTableView):
    songActivated = Signal(object)
    contextMenuRequested = Signal(object, object)
    likeRequested = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("NetEaseSongView")
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setShowGrid(False)
        self.setAlternatingRowColors(False)
        self.setWordWrap(False)
        self.setMouseTracking(True)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(60)
        self.horizontalHeader().setFixedHeight(38)
        self.horizontalHeader().setHighlightSections(False)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.doubleClicked.connect(self._activate)
        self.customContextMenuRequested.connect(self._menu)
        self._cover_requester: Callable[[Song], None] | None = None
        self.verticalScrollBar().valueChanged.connect(self._request_visible_covers)
        self.setItemDelegateForColumn(NetEaseSongModel.COL_TITLE, _TitleDelegate(self))
        self.setItemDelegateForColumn(NetEaseSongModel.COL_LIKE, HeartDelegate(self))
        self.setItemDelegateForColumn(NetEaseSongModel.COL_EXTRA, DownloadStatusDelegate(self))

    def setModel(self, model) -> None:  # noqa: N802
        super().setModel(model)
        header = self.horizontalHeader()
        header.setSectionResizeMode(NetEaseSongModel.COL_INDEX, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(NetEaseSongModel.COL_TITLE, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(NetEaseSongModel.COL_ALBUM, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(NetEaseSongModel.COL_LIKE, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(NetEaseSongModel.COL_EXTRA, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(NetEaseSongModel.COL_DURATION, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(NetEaseSongModel.COL_INDEX, 52)
        self.setColumnWidth(NetEaseSongModel.COL_ALBUM, 220)
        self.setColumnWidth(NetEaseSongModel.COL_LIKE, 58)
        self.setColumnWidth(NetEaseSongModel.COL_EXTRA, 56)
        self.setColumnWidth(NetEaseSongModel.COL_DURATION, 70)
        if model is not None:
            model.modelReset.connect(self._request_visible_covers)
        self._request_visible_covers()

    def set_cover_requester(self, requester: Callable[[Song], None] | None) -> None:
        self._cover_requester = requester
        self._request_visible_covers()

    def _request_visible_covers(self, *_args) -> None:
        model = self.model()
        if self._cover_requester is None or not isinstance(model, NetEaseSongModel):
            return
        if model.rowCount() == 0:
            return
        top = self.rowAt(0)
        bottom = self.rowAt(self.viewport().height())
        if top < 0:
            top = 0
        if bottom < 0:
            bottom = min(model.rowCount() - 1, top + 12)
        for row in range(max(0, top - 2), min(model.rowCount(), bottom + 6)):
            song = model.song_at(row)
            if song is not None:
                self._cover_requester(song)

    def _song_for_index(self, index: QModelIndex) -> Song | None:
        if not index.isValid():
            return None
        model = self.model()
        return model.song_at(index.row()) if isinstance(model, NetEaseSongModel) else None

    def _activate(self, index: QModelIndex) -> None:
        song = self._song_for_index(index)
        if song is not None:
            self.songActivated.emit(song)

    def _menu(self, pos) -> None:
        index = self.indexAt(pos)
        song = self._song_for_index(index)
        if song is not None:
            self.contextMenuRequested.emit(song, self.viewport().mapToGlobal(pos))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        index = self.indexAt(event.position().toPoint())
        if index.isValid() and index.column() == NetEaseSongModel.COL_LIKE and event.button() == Qt.MouseButton.LeftButton:
            song = self._song_for_index(index)
            if song is not None:
                self.likeRequested.emit(song)
                event.accept()
                return
        super().mousePressEvent(event)
