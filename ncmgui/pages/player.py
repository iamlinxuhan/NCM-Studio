"""播放页：黑胶封面 + 歌词 + 进度 + 播放队列。

它不是导航项 —— 点歌或点底部播放条的封面才会切过来，左上角「返回」或 Esc
回到刚才那一页。自动下一首不会把用户从别的页面拽回来（见 ``MainWindow``）。

歌词有两种来源：本地文件旁边的 ``.lrc`` / 内嵌标签，或者 ``ncmctl`` 的 Lyric
接口。加载在后台线程里做，切歌后旧结果按代际号丢弃。
"""

from __future__ import annotations

import time
from typing import Sequence

from PySide6.QtCore import (
    QAbstractListModel,
    QEasingCurve,
    QEvent,
    QModelIndex,
    QPointF,
    QPropertyAnimation,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QMenu,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .. import images, lyrics, ncmctl, theme
from ..dialogs.playback import PlaybackToolsDialog
from ..lyrics_service import song_key
from ..playback import (
    STATE_ERROR,
    STATE_IDLE,
    STATE_LOADING,
    STATE_PAUSED,
    STATE_PLAYING,
)
from ..resolver import Song
from ..widgets.card import Card, ghost_button
from ..widgets.redesigned_playbackbar import ImmersivePlaybackBar
from ..widgets.lyricline import LyricLineWidget
from ..widgets.vinyl import VinylWidget
from .base import BasePage

#: 用户自己滚动歌词后，暂停自动跟随多久（秒）
FOLLOW_PAUSE = 3.0

#: 分栏比例的存储版本。低于这个版本的 ``player.split`` 可能是布局约束
#: 自动压缩出来的，不是用户拖的，启动时丢弃一次（见 ``_restore_split``）
SPLIT_REV = 2


def _level_text(value: str) -> str:
    """档位值 → 界面文案；已经是人话（本地文件描述）就原样返回。"""
    return ncmctl.level_label(value)


def quality_text(actual: str, song: Song | None, requested: str) -> str:
    """右上角音质标签的文字（不含「音质：」前缀）。

    ``requested`` 只是请求的流媒体档位：本地文件根本没有这一说，流媒体接口
    也可能因为会员/版权降级返回。能拿到实际音质时一律以实际为准：本地文件
    是「无损 44.1kHz/16bit」这样的格式描述，流媒体是接口返回的档位
    （``actual``）。两者都没有时，流媒体才退回请求值；本地文件则显示「未知」，
    不能拿一个跟文件无关的档位来凑。
    """
    quality = actual or (song.quality if song is not None else "")
    if quality:
        return _level_text(quality)
    if song is None:
        return "—"
    if getattr(song, "path", ""):
        return "未知"
    return _level_text(requested)


class QueueModel(QAbstractListModel):
    """播放队列。用 model/view，上千首也不会为每首建控件。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._songs: list[Song] = []
        self._current_id: int | None = None

    def set_songs(self, songs: Sequence[Song], current_id: int | None = None) -> None:
        self.beginResetModel()
        self._songs = list(songs)
        self._current_id = current_id
        self.endResetModel()

    def set_current(self, song_id: int | None) -> None:
        if song_id == self._current_id:
            return
        old = self._current_id
        self._current_id = song_id
        for changed in (old, song_id):
            row = self.row_of(changed)
            if row is not None:
                self.dataChanged.emit(self.index(row, 0), self.index(row, 0))

    def row_of(self, song_id: int | None) -> int | None:
        if song_id is None:
            return None
        for row, song in enumerate(self._songs):
            if song.id == song_id:
                return row
        return None

    def song_at(self, row: int) -> Song | None:
        return self._songs[row] if 0 <= row < len(self._songs) else None

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._songs)

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        song = self.song_at(index.row())
        if song is None:
            return None
        current = song.id == self._current_id

        if role == Qt.ItemDataRole.DisplayRole:
            duration = f"  ·  {song.duration_text}" if song.duration else ""
            marker = "  ▶  " if current else f"  {index.row() + 1:02d}  "
            return f"{marker}{song.display}{duration}"
        if role == Qt.ItemDataRole.ForegroundRole and current:
            return QColor(theme.CYAN)
        if role == Qt.ItemDataRole.FontRole and current:
            font = QFont()
            font.setBold(True)
            return font
        if role == Qt.ItemDataRole.ToolTipRole:
            return song.display
        return None

    def flags(self, index: QModelIndex):
        base = super().flags(index)
        if index.isValid():
            return base | Qt.ItemFlag.ItemIsDragEnabled
        return base | Qt.ItemFlag.ItemIsDropEnabled


class QueueListView(QListView):
    """支持拖拽排序与右键菜单的队列视图。

    自己处理 ``dropEvent``：Qt 的内部拖放默认要求模型实现 mime 编解码，
    而这里只需要「把第 N 首挪到第 M 位」，直接按落点算目标索引更简单。
    """

    reorderRequested = Signal(int, int)
    contextRequested = Signal(int, object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context)

    def _on_context(self, pos) -> None:
        index = self.indexAt(pos)
        self.contextRequested.emit(index.row(), self.viewport().mapToGlobal(pos))

    def dropEvent(self, event) -> None:  # noqa: N802
        source = self.currentIndex().row()
        point = event.position().toPoint()
        index = self.indexAt(point)
        if index.isValid():
            target = index.row()
            rect = self.visualRect(index)
            if point.y() > rect.center().y():
                target += 1
        else:
            target = self.model().rowCount()
        if source < 0:
            event.ignore()
            return
        # 拖到原位之后时，移除源项会让后面的索引整体前移一位
        if target > source:
            target -= 1
        target = max(0, min(target, self.model().rowCount() - 1))
        event.acceptProposedAction()
        if target != source:
            self.reorderRequested.emit(source, target)


class _CollapseButton(QPushButton):
    """圆形收起按钮；箭头用 QPainter 画在正中，避免字体基线偏移。"""

    def __init__(self, parent=None) -> None:
        super().__init__("", parent)
        self.setObjectName("PlayerBack")
        self.setFixedSize(38, 38)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("收起播放页")

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen = QPen(QColor("#ffffff"), 2.0, Qt.PenStyle.SolidLine,
                       Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            cx = self.width() / 2.0
            cy = self.height() / 2.0
            painter.drawLine(QPointF(cx - 6.0, cy - 2.5), QPointF(cx, cy + 3.5))
            painter.drawLine(QPointF(cx, cy + 3.5), QPointF(cx + 6.0, cy - 2.5))
        finally:
            painter.end()


class PlayerPage(BasePage):
    """内容区的播放页（不是导航页）。"""

    PAGE_TITLE = ""
    PAGE_SUBTITLE = ""
    SCROLLABLE = False
    TRAILING_STRETCH = False

    #: 黑胶 : 歌词的默认宽度比例（来自最初的 360 : 620 布局）。
    #: 用户拖动过就记在 ``player.split`` 里，下次启动按用户的比例来。
    DEFAULT_SPLIT = (0.367, 0.633)

    backRequested = Signal()

    def build(self) -> None:
        self.playback = self.window.playback
        self.covers = self.window.covers
        self.lyrics_service = self.window.lyrics

        self._current_song: Song | None = None
        self._lyric_lines: list[lyrics.TimedLine] = []
        self._lyric_rows: list[tuple[LyricLineWidget, QLabel | None]] = []
        self._current_line = -1
        self._follow_until = 0.0
        self._scroll_anim: QPropertyAnimation | None = None
        self._queue_visible = False
        self._demo_mode = False
        self._split_applied = False
        self._split_dirty = False
        # 逐字幕布：播放位置事件只用来对锚点，真正的推进靠这个 30ms 定时器。
        # 只在“正在播放 + 当前行有逐字数据”时跑，暂停/切歌/无逐字立刻停。
        self._position_anchor: tuple[float, float] | None = None
        self._word_timer = QTimer(self)
        self._word_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._word_timer.setInterval(30)
        self._word_timer.timeout.connect(self._tick_words)
        # 拖动时每像素都写盘没必要，松手 400ms 后再记一次
        self._split_timer = QTimer(self)
        self._split_timer.setSingleShot(True)
        self._split_timer.setInterval(400)
        self._split_timer.timeout.connect(self._persist_split)
        self._placeholder = images.placeholder(330)
        self._bg_top, self._bg_bottom = images.tint_colors(None, dark=True)
        self._cover_id: int | None = None

        self._build_ui()
        self._connect()
        self._on_track_changed(self.playback.current)
        self._on_state_changed(self.playback.state)
        self._on_queue_changed()

    # ---------------------------------------------------------------- 构建

    def _build_ui(self) -> None:
        """构建参考网易云的全窗口沉浸播放布局。"""
        self.setObjectName("PlayerPage")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.content.setContentsMargins(0, 0, 0, 0)
        self.content.setSpacing(0)

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(30, 20, 30, 0)
        toolbar.setSpacing(10)
        self.back_btn = _CollapseButton()
        self.back_btn.clicked.connect(self.backRequested.emit)
        toolbar.addWidget(self.back_btn)
        toolbar.addStretch(1)
        self.state_label = QLabel("正在播放")
        self.state_label.setObjectName("PlayerState")
        self.level_label = QLabel("")
        self.level_label.setObjectName("PlayerQuality")
        toolbar.addWidget(self.state_label)
        toolbar.addWidget(self.level_label)
        self.content.addLayout(toolbar)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setObjectName("ImmersivePlayer")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(0)

        stage = QWidget()
        stage.setObjectName("VinylStage")
        stage_layout = QVBoxLayout(stage)
        stage_layout.setContentsMargins(24, 4, 0, 10)
        stage_layout.setSpacing(0)
        self.vinyl = VinylWidget()
        self.vinyl.setObjectName("Vinyl")
        self.vinyl.setMinimumSize(360, 360)
        self.vinyl.set_art(self._placeholder)
        stage_layout.addWidget(self.vinyl, 1)
        self.splitter.addWidget(stage)

        details = QWidget()
        details.setObjectName("PlayerDetails")
        details_layout = QVBoxLayout(details)
        details_layout.setContentsMargins(26, 12, 36, 14)
        details_layout.setSpacing(8)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.title_label = QLabel("未在播放")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setObjectName("PlayerTitle")
        self.title_label.setWordWrap(True)
        title_row.addWidget(self.title_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.vip_label = QLabel("VIP")
        self.vip_label.setObjectName("VipBadge")
        self.vip_label.setVisible(False)
        title_row.addWidget(self.vip_label, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addStretch(1)
        details_layout.addLayout(title_row)

        self.artist_label = QLabel("")
        self.artist_label.setTextFormat(Qt.TextFormat.PlainText)
        self.artist_label.setObjectName("PlayerArtist")
        self.artist_label.setWordWrap(True)
        details_layout.addWidget(self.artist_label)
        self.stage_meta = QLabel("选择一首歌开始播放")
        self.stage_meta.setObjectName("PlayerMeta")
        self.stage_meta.setWordWrap(True)
        details_layout.addWidget(self.stage_meta)

        tabs_row = QHBoxLayout()
        tabs_row.setContentsMargins(0, 8, 0, 2)
        tabs_row.setSpacing(8)
        self.lyric_btn = QPushButton("歌词")
        self.lyric_btn.setObjectName("PlayerPill")
        self.lyric_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lyric_btn.clicked.connect(self.open_lyric_menu)
        self.tools_btn = QPushButton("音频工具")
        self.tools_btn.setObjectName("PlayerPill")
        self.tools_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tools_btn.clicked.connect(self.open_tools)
        self.queue_btn = QPushButton("播放队列")
        self.queue_btn.setObjectName("PlayerPill")
        self.queue_btn.setCheckable(True)
        self.queue_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.queue_btn.clicked.connect(self.toggle_queue)
        tabs_row.addWidget(self.lyric_btn)
        tabs_row.addWidget(self.tools_btn)
        tabs_row.addWidget(self.queue_btn)
        tabs_row.addStretch(1)
        details_layout.addLayout(tabs_row)

        self.lyric_scroll = QScrollArea()
        self.lyric_scroll.setObjectName("LyricsArea")
        self.lyric_scroll.setWidgetResizable(True)
        self.lyric_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.lyric_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lyric_scroll.viewport().installEventFilter(self)
        self.lyric_scroll.verticalScrollBar().actionTriggered.connect(
            lambda _action: self._pause_follow()
        )
        self.lyric_body = QWidget()
        self.lyric_body.setObjectName("LyricsBody")
        self.lyric_layout = QVBoxLayout(self.lyric_body)
        self.lyric_layout.setContentsMargins(0, 26, 0, 26)
        self.lyric_layout.setSpacing(14)
        self.lyric_layout.addStretch(1)
        self.lyric_scroll.setWidget(self.lyric_body)
        details_layout.addWidget(self.lyric_scroll, 1)
        self.splitter.addWidget(details)

        self.queue_card = QFrame()
        self.queue_card.setObjectName("QueueDrawer")
        self.queue_card.setMinimumWidth(270)
        queue_layout = QVBoxLayout(self.queue_card)
        queue_layout.setContentsMargins(16, 16, 16, 16)
        queue_layout.setSpacing(8)
        queue_head = QHBoxLayout()
        queue_title = QLabel("接下来播放")
        queue_title.setObjectName("QueueDrawerTitle")
        self.queue_count = QLabel("")
        self.queue_count.setObjectName("PlayerMeta")
        queue_head.addWidget(queue_title)
        queue_head.addStretch(1)
        queue_head.addWidget(self.queue_count)
        queue_layout.addLayout(queue_head)
        self.queue_model = QueueModel(self)
        self.queue_view = QueueListView()
        self.queue_view.setObjectName("QueueList")
        self.queue_view.setModel(self.queue_model)
        self.queue_view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.queue_view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.queue_view.setUniformItemSizes(True)
        self.queue_view.clicked.connect(self._on_queue_clicked)
        self.queue_view.reorderRequested.connect(self._on_queue_reordered)
        self.queue_view.contextRequested.connect(self._show_queue_menu)
        queue_layout.addWidget(self.queue_view, 1)
        self.queue_card.setVisible(False)
        self.splitter.addWidget(self.queue_card)
        self._apply_stretch(0.42)
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setSizes([460, 680, 280])
        self.splitter.splitterMoved.connect(self._on_split_moved)
        self.content.addWidget(self.splitter, 1)

        self.immersive_bar = ImmersivePlaybackBar(self.window, self)
        self.content.addWidget(self.immersive_bar)
        self._refresh_meta()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            gradient = QLinearGradient(0, 0, self.width(), self.height())
            gradient.setColorAt(0.0, QColor(self._bg_top))
            gradient.setColorAt(0.56, QColor(self._bg_bottom))
            gradient.setColorAt(1.0, QColor(self._bg_bottom).darker(115))
            painter.fillRect(self.rect(), gradient)
        finally:
            painter.end()

    def _set_background(self, pixmap: QPixmap | None) -> None:
        self._bg_top, self._bg_bottom = images.tint_colors(pixmap, dark=True)
        self.update()

    def _connect(self) -> None:
        self.playback.trackChanged.connect(self._on_track_changed)
        self.playback.stateChanged.connect(self._on_state_changed)
        self.playback.positionChanged.connect(self._on_position_changed)
        self.playback.queueChanged.connect(self._on_queue_changed)
        # 直链取回来才知道实际档位（接口可能降级），要跟着刷新右上角
        self.playback.qualityChanged.connect(self._refresh_meta)
        self.playback.modeChanged.connect(lambda _mode: self._refresh_meta())
        self.covers.coverReady.connect(self._on_cover)
        self.lyrics_service.lyricsChanged.connect(self._on_lyrics_changed)
        self.lyrics_service.offsetChanged.connect(self._on_lyric_offset_changed)

    def theme_changed(self) -> None:
        """占位封面是构造时画好的 pixmap，换主题后得重画。"""
        self._placeholder = images.placeholder(330)
        cached = self.covers.get(self._cover_id) if self._cover_id is not None else None
        if cached is None:
            self.vinyl.set_art(self._placeholder)
            self._set_background(self._placeholder)

    # ---------------------------------------------------------------- 播放态

    def _on_track_changed(self, song) -> None:
        self._current_song = song
        self.queue_model.set_current(getattr(song, "id", None))

        if song is None:
            self._cover_id = None
            self.title_label.setText("未在播放")
            self.artist_label.setText("")
            self.vip_label.setVisible(False)
            self.stage_meta.setText("选择一首歌开始播放")
            self.vinyl.set_art(self._placeholder)
            self._set_background(self._placeholder)
            self._clear_lyrics("点一首歌，这里会显示歌词。")
            if not self._demo_mode:
                self.lyrics_service.request(None)
            self._refresh_meta()
            return

        self._cover_id = int(song.id)
        self.title_label.setText(song.name or "未知曲目")
        self.artist_label.setText(", ".join(song.artists) or "未知歌手")
        fee = getattr(song, "fee_label", "") or ""
        self.vip_label.setText(fee or "VIP")
        self.vip_label.setVisible(bool(fee))
        album = getattr(song, "album", "") or "未知专辑"
        artists = ", ".join(song.artists) or "未知歌手"
        self.stage_meta.setText(f"专辑：{album}    歌手：{artists}")
        self._refresh_meta()

        cached = self.covers.get(self._cover_id)
        self.vinyl.set_art(cached if cached is not None else self._placeholder)
        self._set_background(cached if cached is not None else self._placeholder)
        if cached is None:
            self.covers.request(song)

        if not self._demo_mode:
            self._load_lyrics(song)

    def _on_state_changed(self, state: str) -> None:
        playing = state == STATE_PLAYING
        if not playing:
            # 暂停/缓冲期间定时器停掉；锚点也清空，恢复播放时按 mpv 的实际位置重开，
            # 免得把暂停的时长算进幕布推进里
            self._position_anchor = None
        self.vinyl.set_playing(playing)
        self.state_label.setText(
            {
                STATE_IDLE: "未在播放",
                STATE_LOADING: "正在缓冲…",
                STATE_PLAYING: "正在播放",
                STATE_PAUSED: "已暂停",
                STATE_ERROR: "播放失败",
            }.get(state, state)
        )
        self._update_word_timer()

    def _refresh_meta(self) -> None:
        song = self.playback.current or self._current_song
        text = quality_text(self.playback.quality, song, self.playback.level)
        self.level_label.setText(f"音质：{text}")

    def _on_cover(self, song_id: int, pixmap: QPixmap) -> None:
        if self._cover_id is None or int(song_id) != self._cover_id:
            return
        self.vinyl.set_art(pixmap)
        self._set_background(pixmap)

    # ------------------------------------------------------------ 播放位置

    def _on_position_changed(self, position: float, _duration: float) -> None:
        # 进度条与时间只在底部常驻播放条上有一份；这一页用位置来对齐歌词
        try:
            value = float(position)
        except (TypeError, ValueError):
            return
        # mpv 的位置事件是离散的；记下锚点，定时器在两次事件之间插值，
        # 幕布才不会一顿一顿地跳。锚点用歌词时间轴（已扣掉用户偏移）。
        display = self.lyrics_service.display_position(value)
        self._position_anchor = (display, time.monotonic())
        self._update_current_line(display)
        self._update_word_timer()

    def _tick_words(self) -> None:
        """30ms 推进一次幕布位置，只重绘当前行。"""
        if self._position_anchor is None:
            self._word_timer.stop()
            return
        anchor, stamp = self._position_anchor
        self._update_current_line(anchor + (time.monotonic() - stamp))

    def _update_word_timer(self) -> None:
        """按“是否在播放 + 当前行有没有逐字数据”启停定时器。"""
        if self._demo_mode or self.playback.state != STATE_PLAYING:
            self._word_timer.stop()
            return
        index = self._current_line
        # 普通 LRC 没有真实逐字时间，但界面会按整行时长均摊，同样需要这个定时器
        has_words = (
            0 <= index < len(self._lyric_lines)
            and bool(lyrics.words_for(self._lyric_lines[index]))
        )
        if not has_words:
            self._word_timer.stop()
            return
        now = time.monotonic()
        if self._position_anchor is None or now - self._position_anchor[1] > 0.5:
            position = getattr(self.playback, "position", 0.0) or 0.0
            self._position_anchor = (
                self.lyrics_service.display_position(position), now
            )
        if not self._word_timer.isActive():
            self._word_timer.start()

    # ---------------------------------------------------------------- 歌词

    def _load_lyrics(self, song: Song) -> None:
        """歌词请求交给窗口级服务，桌面歌词窗复用同一份结果。"""
        self.lyrics_service.request(song)

    def _on_lyrics_changed(self, song, parsed, placeholder: str) -> None:
        # 服务只跟随当前曲目；迟到的结果按歌曲标识丢弃
        if song_key(song) != song_key(self._current_song):
            return
        if parsed is None or not parsed.lines:
            self._clear_lyrics(placeholder or "暂无歌词")
            return
        self._build_lyrics(parsed.lines)

    def refresh_lyrics_theme(self) -> None:
        """主题 token 改变后立即重绘已排版的歌词行，避免旧颜色缓存。"""
        if hasattr(self, "lyric_body"):
            self.lyric_body.update()
        for original, translation in getattr(self, "_lyric_rows", ()):
            original.update()
            if translation is not None:
                translation.update()

    def _clear_lyrics(self, placeholder: str = "") -> None:
        self._word_timer.stop()
        self._position_anchor = None
        self._current_line = -1
        self._lyric_lines = []
        # 切歌/重建歌词要重新跟随。上一首里用户手动滚动留下的暂停如果还生效，
        # 新歌的前几句就不会自动滚到视野里
        self._follow_until = 0.0
        self._reset_lyric_scroll()
        while self.lyric_layout.count():
            item = self.lyric_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # 只 deleteLater 的话，控件会带着旧几何位置留到下一轮事件循环，
                # 切歌/改布局时会和新建的歌词重叠一帧。先摘下来再销毁。
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._lyric_rows = []
        if placeholder:
            label = QLabel(placeholder)
            label.setObjectName("LyricLine")
            label.setProperty("current", "false")
            label.setProperty("translation", "false")
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.lyric_layout.addWidget(label)
        self.lyric_layout.addStretch(1)

    def _build_lyrics(self, lines: Sequence[lyrics.TimedLine]) -> None:
        self._clear_lyrics()
        self._lyric_lines = list(lines)
        self._current_line = -1

        for line in self._lyric_lines:
            original = LyricLineWidget(line)
            # 插在最后的弹簧之前
            self.lyric_layout.insertWidget(self.lyric_layout.count() - 1, original)

            translation_label = None
            if line.translation:
                translation_label = QLabel(line.translation)
                translation_label.setObjectName("LyricLine")
                translation_label.setProperty("current", "false")
                translation_label.setProperty("translation", "true")
                translation_label.setWordWrap(True)
                translation_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                self.lyric_layout.insertWidget(
                    self.lyric_layout.count() - 1, translation_label
                )
            self._lyric_rows.append((original, translation_label))

        self._update_current_line(
            self.lyrics_service.display_position(self.playback.position)
        )

    def _on_lyric_offset_changed(self, _milliseconds: int) -> None:
        """偏移改了以后立刻按新时间轴重排当前行，不用等下一次播放事件。"""
        self._position_anchor = None
        position = self.lyrics_service.display_position(self.playback.position)
        self._update_current_line(position)
        self._update_word_timer()

    def _update_current_line(self, position: float | None) -> None:
        if not self._lyric_lines:
            return
        index = lyrics.line_index_at(self._lyric_lines, position)

        if index != self._current_line:
            if 0 <= self._current_line < len(self._lyric_rows):
                self._set_line_state(self._lyric_rows[self._current_line], False)
            self._current_line = index
            if 0 <= index < len(self._lyric_rows):
                row = self._lyric_rows[index]
                self._set_line_state(row, True)
                if time.monotonic() >= self._follow_until:
                    self._scroll_to(row[0])
            elif time.monotonic() >= self._follow_until:
                # 回到第一句之前（切歌、拖回开头）：必须回到顶部。之前这里什么都不做，
                # 滚动条就停在上一首滚到的位置，新歌的前奏阶段一直卡在歌词中间
                self._reset_lyric_scroll()
            self._update_word_timer()

        # 行号没变也要把位置交给当前行：幕布在同一个字的内部持续推进
        if 0 <= index < len(self._lyric_rows):
            self._lyric_rows[index][0].set_position(position)

    def _set_line_state(
        self, row: tuple[LyricLineWidget, QLabel | None], current: bool
    ) -> None:
        original, translation = row
        original.set_current(current)
        if translation is not None:
            translation.setProperty("current", "true" if current else "false")
            translation.style().unpolish(translation)
            translation.style().polish(translation)

    def _scroll_to(self, label: QWidget) -> None:
        # 刚重建完歌词时布局还没激活，所有 label 的 y() 都是 0，算出来的目标会
        # 落在顶部。先强制排一次版，再按真实位置算
        self.lyric_layout.activate()
        bar = self.lyric_scroll.verticalScrollBar()
        target = (
            label.y()
            + label.height() // 2
            - int(self.lyric_scroll.viewport().height() * 0.42)
        )
        target = max(bar.minimum(), min(bar.maximum(), target))
        if abs(target - bar.value()) < 2:
            return

        # 连续换行时上一段 200ms 动画可能还没跑完，不叫停会互相抢滚动条
        if self._scroll_anim is not None:
            self._scroll_anim.stop()
        animation = QPropertyAnimation(bar, b"value", self)
        animation.setDuration(200)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.setStartValue(bar.value())
        animation.setEndValue(target)
        animation.start()
        self._scroll_anim = animation

    def _reset_lyric_scroll(self) -> None:
        """把歌词滚回顶部，并停掉上一首还在跑的滚动动画。

        切歌时 ``_clear_lyrics()`` 会删掉所有歌词控件，但滚动条的值和未完成的
        动画还留着：动画继续把值推向中间，新歌词一套进去就停在中间，而不是
        从第一句开始。
        """
        if self._scroll_anim is not None:
            self._scroll_anim.stop()
            self._scroll_anim = None
        bar = self.lyric_scroll.verticalScrollBar()
        bar.setValue(bar.minimum())

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.lyric_scroll.viewport() and event.type() == QEvent.Type.Wheel:
            self._pause_follow()
        return super().eventFilter(obj, event)

    def _pause_follow(self) -> None:
        self._follow_until = time.monotonic() + FOLLOW_PAUSE

    # ---------------------------------------------------------------- 队列

    def _on_queue_changed(self) -> None:
        if self._demo_mode:
            return
        current = self.playback.current
        self.queue_model.set_songs(
            self.playback.queue, getattr(current, "id", None)
        )
        self._update_queue_count()

    def _update_queue_count(self) -> None:
        total = len(self.playback.queue) if not self._demo_mode else self.queue_model.rowCount()
        self.queue_count.setText(f"共 {total} 首" if total else "队列为空")

    def _on_queue_clicked(self, index: QModelIndex) -> None:
        if index.isValid():
            self.playback.play_at(index.row())

    def _on_queue_reordered(self, source: int, target: int) -> None:
        self.playback.move(source, target)

    def _show_queue_menu(self, row: int, global_pos) -> None:
        song = self.queue_model.song_at(row)
        if song is None:
            return
        menu = QMenu(self)
        play_action = menu.addAction("立即播放")
        menu.addSeparator()
        up_action = menu.addAction("上移")
        down_action = menu.addAction("下移")
        remove_action = menu.addAction("从队列中移除")
        up_action.setEnabled(row > 0)
        down_action.setEnabled(row < self.queue_model.rowCount() - 1)
        menu.addSeparator()
        shuffle_action = menu.addAction("随机打乱剩余队列")
        clear_action = menu.addAction("清空队列")
        chosen = menu.exec(global_pos)
        if chosen is play_action:
            self.playback.play_at(row)
        elif chosen is up_action:
            self.playback.move(row, row - 1)
        elif chosen is down_action:
            self.playback.move(row, row + 1)
        elif chosen is remove_action:
            self.playback.remove_at(row)
        elif chosen is shuffle_action:
            self.playback.shuffle_remaining()
        elif chosen is clear_action:
            self.playback.clear_queue()

    def open_tools(self) -> None:
        """打开音频工具窗；已经开着就提到前面。"""
        dialog = getattr(self, "_tools_dialog", None)
        if dialog is None:
            self._tools_dialog = PlaybackToolsDialog(self.window, self)
            dialog = self._tools_dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    # ---------------------------------------------------------------- 歌词菜单

    def open_lyric_menu(self) -> None:
        menu = QMenu(self)
        copy_action = menu.addAction("复制歌词")
        menu.addSeparator()
        offset = self.lyrics_service.offset_ms
        earlier = menu.addAction("歌词提前 0.5 秒")
        later = menu.addAction("歌词延后 0.5 秒")
        reset = menu.addAction("偏移归零")
        reset.setEnabled(offset != 0)
        if self.lyrics_service.offset_is_per_song:
            hint = menu.addAction("本地歌曲：偏移按文件记住")
            hint.setEnabled(False)
        menu.addSeparator()
        desktop = menu.addAction("桌面歌词…")
        desktop.setCheckable(True)
        window = getattr(self.window, "desktop_lyrics", None)
        desktop.setChecked(bool(window is not None and window.isVisible()))

        chosen = menu.exec(self.lyric_btn.mapToGlobal(self.lyric_btn.rect().bottomLeft()))
        if chosen is copy_action:
            self._copy_lyrics()
        elif chosen is earlier:
            self.lyrics_service.nudge_offset(-500)
            self._toast_offset()
        elif chosen is later:
            self.lyrics_service.nudge_offset(500)
            self._toast_offset()
        elif chosen is reset:
            self.lyrics_service.set_offset(0)
            self._toast_offset(reset=True)
        elif chosen is desktop:
            hook = getattr(self.window, "toggle_desktop_lyrics", None)
            if callable(hook):
                hook()
            else:
                self.toast("当前环境不支持桌面歌词")

    def _toast_offset(self, *, reset: bool = False) -> None:
        if reset:
            text = "歌词偏移已归零"
        else:
            text = f"歌词偏移 {self.lyrics_service.offset_ms / 1000:+.1f} 秒"
        if self.lyrics_service.offset_is_per_song:
            saved = self.lyrics_service.offset_saved
            if reset:
                text += "，本曲单独记录已清除" if saved else "，但没能清除本曲记录"
            else:
                text += "，已记住这首歌" if saved else "，但没能写入曲库"
        self.toast(text)

    def _copy_lyrics(self) -> None:
        lines = self.lyrics_service.lines
        if not lines:
            self.toast("当前没有可复制的歌词")
            return
        parts = []
        for line in lines:
            parts.append(line.text)
            if line.translation:
                parts.append(line.translation)
        QApplication.clipboard().setText("\n".join(parts))
        self.toast(f"已复制 {len(lines)} 行歌词")

    @property
    def queue_visible(self) -> bool:
        return self._queue_visible

    def toggle_queue(self) -> None:
        self.set_queue_visible(not self._queue_visible)

    def set_queue_visible(self, visible: bool) -> None:
        visible = bool(visible)
        self._queue_visible = visible
        self.queue_card.setVisible(visible)
        self.queue_btn.setChecked(visible)
        if visible:
            self._update_queue_count()
            sizes = self.splitter.sizes()
            if len(sizes) == 3 and sizes[2] < 80:
                total = max(1, sum(sizes))
                queue = max(self.queue_card.minimumWidth(), int(total * 0.22))
                available = max(2, total - queue)
                first_ratio, _ = self._current_ratios()
                first = max(1, round(available * first_ratio))
                self.splitter.setSizes([first, max(1, available - first), queue])
                self._apply_stretch(first_ratio)

    # ------------------------------------------------------------ 分栏比例

    def _split_ratios(self) -> list[float]:
        """当前黑胶 : 歌词的宽度比例，队列面板不算在内。"""
        sizes = self.splitter.sizes()
        if len(sizes) < 2:
            return []
        first, second = max(0, sizes[0]), max(0, sizes[1])
        total = first + second
        if total <= 0:
            return []
        return [round(first / total, 4), round(second / total, 4)]

    def _saved_split(self) -> tuple[float, float]:
        saved = self.cfg.get("player.split", [])
        try:
            if isinstance(saved, (list, tuple)) and len(saved) == 2:
                first, second = float(saved[0]), float(saved[1])
                if first > 0 and second > 0:
                    total = first + second
                    return first / total, second / total
        except (TypeError, ValueError):
            pass
        return self.DEFAULT_SPLIT

    def _current_ratios(self) -> tuple[float, float]:
        ratios = self._split_ratios()
        return (ratios[0], ratios[1]) if ratios else self._saved_split()

    def _apply_stretch(self, first_ratio: float) -> None:
        """把比例变成 QSplitter 的伸缩因子，窗口缩放时两栏才会一起缩放。"""
        first = max(1, round(first_ratio * 1000))
        self.splitter.setStretchFactor(0, first)
        self.splitter.setStretchFactor(1, max(1, 1000 - first))

    def _on_split_moved(self, _pos: int = 0, index: int = -1) -> None:
        """只有用户真的动了分隔条才记住比例。

        QSplitter 在布局约束下自动压缩某一栏时也会发 splitterMoved，和用户
        拖动走的是同一个信号。长歌手名把歌词列撑宽、黑胶被挤到最小宽度的
        那次布局，就这样被当成用户选择写进了配置。
        """
        handle = self.splitter.handle(index) if index >= 0 else None
        dragging = bool(QApplication.mouseButtons() & Qt.MouseButton.LeftButton)
        if not dragging and not (handle is not None and handle.hasFocus()):
            return
        self._split_dirty = True
        self._split_timer.start()

    def _persist_split(self) -> None:
        # 只在用户真的拖过之后写；否则关闭窗口会把默认比例盖掉用户的记录
        if not self._split_dirty:
            return
        ratios = self._split_ratios()
        if not ratios:
            return
        self._split_dirty = False
        self._apply_stretch(ratios[0])
        self.cfg.set("player.split", ratios)
        self.cfg.set("player.split_rev", SPLIT_REV)
        self.cfg.save()

    def _restore_split(self) -> None:
        """按上次保存的比例摆放黑胶与歌词；没有记录就保持默认。"""
        if self._split_applied:
            return
        try:
            revision = int(self.cfg.get("player.split_rev", 0) or 0)
        except (TypeError, ValueError):
            revision = 0
        if revision < SPLIT_REV:
            # 2.3.3 及更早：长歌手名把歌词列的最小宽度撑大，QSplitter 自动
            # 压小黑色唱片，又把压缩后的比例当成用户拖动存了下来。这个值
            # 不是用户选的，升级后丢弃一次；之后只有在真正拖动时才写。
            self.cfg.set("player.split", [])
            self.cfg.set("player.split_rev", SPLIT_REV)
            self.cfg.save()
        if not self.cfg.get("player.split"):
            self._split_applied = True
            return
        sizes = self.splitter.sizes()
        total = sum(sizes)
        if len(sizes) < 2 or total <= 0:
            # 页面还没完成布局，留到下次显示再试
            return
        queue = sizes[2] if len(sizes) > 2 else 0
        available = total - queue
        if available <= 0:
            return
        first_ratio, _ = self._saved_split()
        first = max(1, round(available * first_ratio))
        self.splitter.setSizes([first, max(1, available - first), queue])
        self._apply_stretch(first_ratio)
        self._split_applied = True

    # ---------------------------------------------------------------- 演示

    def set_demo(
        self,
        song: Song,
        cover: QPixmap | None,
        lines: Sequence[lyrics.TimedLine],
        *,
        queue: Sequence[Song] = (),
        position: float = 0.0,
    ) -> None:
        """截图用：不联网、不起 mpv，直接把播放页摆成一个正在播放的样子。"""
        self._demo_mode = True
        self._on_track_changed(song)
        if cover is not None:
            self.vinyl.set_art(cover)
            self._set_background(cover)
        self._build_lyrics(lines)
        self._on_state_changed(STATE_PLAYING)
        # 截图不等 450ms 的唱臂动画，否则会拍到停在半路的样子
        self.vinyl.finish_arm_animation()
        self._on_position_changed(position, 0.0)
        if queue:
            self.queue_model.set_songs(queue, song.id)
            self.queue_count.setText(f"共 {len(queue)} 首")
        duration = float(song.duration) / 1000.0 if getattr(song, "duration", 0) else 0.0
        self.immersive_bar.set_demo(
            song, position=position, duration=duration,
            volume=self.playback.volume, mode=self.playback.mode,
        )
        if cover is not None:
            self.immersive_bar.now_playing.set_cover(cover)

    def on_show(self) -> None:
        self.set_queue_visible(self._queue_visible)
        if not self._split_applied:
            # 等 splitter 完成第一次布局，setSizes 才有实际宽度可分
            QTimer.singleShot(0, self._restore_split)

    def save_config(self) -> None:
        # 退出时补记一次，免得最后一次拖动还在防抖里没落盘
        self._split_timer.stop()
        self._persist_split()
