"""网易云式发现页：横幅、最近常听、夜间场景与横向推荐卡。"""
from __future__ import annotations

import time
from typing import Sequence

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from ..api import ApiError, AuthRequired
from ..images import placeholder, rounded
from ..widgets.card import accent_button, ghost_button
from ..widgets.covercard import CoverGrid
from ..widgets.songtable import SongTableModel, SongTableView
from ..workers import BackgroundTask
from .base import BasePage


def _play_count_text(value: int) -> str:
    value = int(value or 0)
    if value >= 100_000_000:
        return f"{value / 100_000_000:.1f}亿"
    if value >= 10_000:
        return f"{value // 10_000}万"
    return str(value) if value else ""


class _CoverRecommendation(QFrame):
    """精选推荐大卡：封面铺满，底部叠标题和渐变。"""

    clicked = Signal(object)
    contextRequested = Signal(object, object)

    def __init__(self, store, parent=None, size: int = 176) -> None:
        super().__init__(parent)
        self.setObjectName("RecommendationCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(size, size + 40)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._store = store
        self._key = ""
        self._payload = None
        self._url = ""
        self._title = ""
        self._pixmap: QPixmap | None = None
        self._w = size
        self._h = size + 40
        if store is not None:
            store.imageReady.connect(self._on_image)

    def set_item(self, key: str, title: str, payload, url: str = "") -> None:
        self._key = str(key)
        self._payload = payload
        self._url = str(url or "")
        self._title = str(title or "")
        self._pixmap = None
        if self._store is not None:
            cached = self._store.request(self._key, self._url)
            if cached is not None:
                self._pixmap = cached
        self.update()

    def _on_image(self, key: str, pixmap: QPixmap) -> None:
        if str(key) == self._key:
            self._pixmap = pixmap
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 9, 9)
        painter.setClipPath(path)
        if self._pixmap is not None and not self._pixmap.isNull():
            scaled = self._pixmap.scaled(
                self._w + 2, self._h + 2, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawPixmap(
                (self._w - scaled.width()) // 2,
                (self._h - scaled.height()) // 2,
                scaled,
            )
        else:
            painter.fillRect(self.rect(), QColor("#e9e9ec"))
            painter.setPen(QColor("#b8b8bf"))
            font = QFont()
            font.setPixelSize(34)
            painter.setFont(font)
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "♪")
        overlay = QLinearGradient(0, self._h - 104, 0, self._h)
        overlay.setColorAt(0.0, QColor(0, 0, 0, 0))
        overlay.setColorAt(1.0, QColor(0, 0, 0, 165))
        painter.fillRect(rect, overlay)
        font = QFont()
        font.setPixelSize(12)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#ffffff"))
        metrics = painter.fontMetrics()
        text_rect = QRectF(10, self._h - 54, self._w - 20, 44)
        text = metrics.elidedText(self._title, Qt.TextElideMode.ElideRight, int(self._w - 20))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, text)
        painter.end()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._payload)
        super().mouseReleaseEvent(event)


class _HorizontalRecommendations(QWidget):
    """横向滚动的精选卡带。"""

    itemClicked = Signal(object)

    def __init__(self, store, parent=None) -> None:
        super().__init__(parent)
        self._store = store
        self._cards: list[_CoverRecommendation] = []
        self._container = QWidget()
        self._layout = QHBoxLayout(self._container)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(14)
        self._layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("RecommendationScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(self._container)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._scroll)
        self.setFixedHeight(238)

    def set_items(self, items: Sequence[dict]) -> None:
        while len(self._cards) < len(items):
            card = _CoverRecommendation(self._store, self)
            card.clicked.connect(self.itemClicked)
            self._cards.append(card)
            self._layout.addWidget(card)
        for index, item in enumerate(items):
            card = self._cards[index]
            card.set_item(item.get("key", ""), item.get("title", ""), item.get("payload"), item.get("url", ""))
            card.setVisible(True)
        for card in self._cards[len(items):]:
            card.setVisible(False)
        self._container.adjustSize()


class _RecentCard(QFrame):
    clicked = Signal(object)

    def __init__(self, store, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("RecentCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(60, 84)
        self._store = store
        self._key = ""
        self._payload = None
        self._title = ""
        self._pixmap: QPixmap | None = None
        if store is not None:
            store.imageReady.connect(self._on_image)

    def set_item(self, key: str, title: str, payload, url: str = "") -> None:
        self._key = str(key)
        self._payload = payload
        self._title = str(title or "")
        self._pixmap = None
        if self._store is not None:
            cached = self._store.request(self._key, url)
            if cached is not None:
                self._pixmap = cached
        self.setToolTip(self._title)
        self.update()

    def _on_image(self, key: str, pixmap: QPixmap) -> None:
        if str(key) == self._key:
            self._pixmap = pixmap
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        rect = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)
        painter.setClipPath(path)
        if self._pixmap is not None and not self._pixmap.isNull():
            scaled = self._pixmap.scaled(
                self.width() + 2, self.height() + 2,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawPixmap(
                (self.width() - scaled.width()) // 2,
                (self.height() - scaled.height()) // 2,
                scaled,
            )
        else:
            painter.fillRect(self.rect(), QColor("#d6d6da"))
        grad = QLinearGradient(0, self.height() - 54, 0, self.height())
        grad.setColorAt(0, QColor(0, 0, 0, 0))
        grad.setColorAt(1, QColor(0, 0, 0, 175))
        painter.fillRect(rect, grad)
        font = QFont()
        font.setPixelSize(10)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#ffffff"))
        text = painter.fontMetrics().elidedText(self._title, Qt.TextElideMode.ElideRight, self.width() - 10)
        painter.drawText(QRectF(5, self.height() - 24, self.width() - 10, 18),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        painter.end()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._payload)
        super().mouseReleaseEvent(event)


class _NightScene(QFrame):
    clicked = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("NightScene")
        self.setMinimumSize(178, 204)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.title = QLabel("夜晚", self)
        self.title.setObjectName("NightSceneTitle")
        self.title.move(18, 16)
        self.note = QLabel("选择场景", self)
        self.note.setObjectName("NightSceneNote")
        self.note.move(18, 44)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#101c24"))
        # 淡淡的星点与月亮
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 35))
        for x, y, r in ((24, 100, 1.5), (44, 136, 1), (150, 72, 1), (180, 90, 1.4), (120, 40, 1)):
            if x < self.width():
                painter.drawEllipse(x, y, r * 2, r * 2)
        center_x = self.width() * 0.58
        center_y = self.height() * 0.66
        radius = min(self.width(), self.height()) * 0.24
        painter.setBrush(QColor("#ead7ad"))
        painter.drawEllipse(center_x - radius, center_y - radius, radius * 2, radius * 2)
        painter.setBrush(QColor("#101c24"))
        painter.drawEllipse(center_x - radius * 0.45, center_y - radius * 0.80, radius * 1.35, radius * 1.35)
        painter.end()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class DiscoverPage(BasePage):
    """发现首页，采用网易云桌面端的横向内容编排。"""

    PAGE_TITLE = ""
    PAGE_SUBTITLE = ""
    SCROLLABLE = True
    TRAILING_STRETCH = False

    def __init__(self, window) -> None:
        self._task: BackgroundTask | None = None
        self._daily: list = []
        self._loaded_public = False
        self._daily_table_visible = False
        self._hero_key = ""
        super().__init__(window)

    def build(self) -> None:
        self.content.setContentsMargins(34, 18, 34, 36)
        self.content.setSpacing(16)
        self.actions = self.window.actions
        self._build_top()
        self._build_hero()
        self._build_featured()
        self._build_public()
        self._build_daily_table()
        self.actions.likedChanged.connect(self._refresh_daily_marker)
        self.window.image_store.imageReady.connect(self._on_image)
        self.window.profileChanged.connect(self._on_profile_changed)

    def _build_top(self) -> None:
        self.greeting = QLabel(self._greeting_text())
        self.greeting.setObjectName("Greeting")
        self.greeting.hide()
        existing = getattr(self.window, "quick_search", None)
        self.quick_search = existing if isinstance(existing, QLineEdit) else QLineEdit()
        if existing is None:
            self.quick_search.setPlaceholderText("搜索歌曲、专辑、歌手或歌单")
            self.quick_search.returnPressed.connect(self._quick_search)
            self.quick_search.hide()

    def _build_hero(self) -> None:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(18)

        self.hero = QFrame()
        self.hero.setObjectName("DiscoverHero")
        self.hero.setMinimumHeight(210)
        hero_layout = QHBoxLayout(self.hero)
        hero_layout.setContentsMargins(26, 20, 22, 18)
        hero_layout.setSpacing(18)
        left = QVBoxLayout()
        left.setSpacing(7)
        self.hero_kicker = QLabel("每日推荐")
        self.hero_kicker.setObjectName("HeroKicker")
        self.hero_title = QLabel("今天，听点不一样的")
        self.hero_title.setObjectName("HeroTitle")
        self.hero_title.setWordWrap(True)
        self.hero_subtitle = QLabel("每天 6 点更新，按你的口味挑选音乐")
        self.hero_subtitle.setObjectName("HeroSubtitle")
        self.hero_subtitle.setWordWrap(True)
        left.addWidget(self.hero_kicker)
        left.addWidget(self.hero_title)
        left.addWidget(self.hero_subtitle)
        left.addStretch(1)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.play_daily_button = accent_button("▶  播放全部", glow=False)
        self.play_daily_button.setStyleSheet(
            "QPushButton { background: #ffffff; color: #ec4141; font-weight: 600; "
            "border: none; border-radius: 16px; padding: 6px 18px; }"
            "QPushButton:hover { background: #fff1f1; }"
            "QPushButton:disabled { background: rgba(255,255,255,120); color: rgba(236,65,65,130); }"
        )
        self.play_daily_button.clicked.connect(self._play_daily)
        self.queue_daily_button = ghost_button("加入队列", compact=True)
        self.queue_daily_button.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,35); color: #ffffff; "
            "border: 1px solid rgba(255,255,255,100); border-radius: 16px; padding: 5px 14px; }"
            "QPushButton:hover { background: rgba(255,255,255,65); }"
            "QPushButton:disabled { color: rgba(255,255,255,90); border-color: rgba(255,255,255,40); }"
        )
        self.queue_daily_button.clicked.connect(self._queue_daily)
        self.login_button = ghost_button("去登录", compact=True)
        self.login_button.setStyleSheet(self.queue_daily_button.styleSheet())
        self.login_button.clicked.connect(lambda: self.window.show_page("account"))
        buttons.addWidget(self.play_daily_button)
        buttons.addWidget(self.queue_daily_button)
        buttons.addWidget(self.login_button)
        buttons.addStretch(1)
        left.addLayout(buttons)
        hero_layout.addLayout(left, 1)

        self.hero_cover = QLabel()
        self.hero_cover.setObjectName("HeroCover")
        self.hero_cover.setFixedSize(124, 124)
        self.hero_cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hero_cover.setPixmap(placeholder(124))
        hero_layout.addWidget(self.hero_cover, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.hero, 6)

        self.recent = QFrame()
        self.recent.setObjectName("RecentPanel")
        recent_layout = QVBoxLayout(self.recent)
        recent_layout.setContentsMargins(14, 14, 14, 12)
        recent_layout.setSpacing(8)
        recent_title = QLabel("夜深了，猜你喜欢")
        recent_title.setObjectName("RecentTitle")
        recent_layout.addWidget(recent_title)
        self.recent_cards = QHBoxLayout()
        self.recent_cards.setSpacing(6)
        recent_layout.addLayout(self.recent_cards, 1)
        self.recent_empty = QLabel("正在准备你的推荐")
        self.recent_empty.setObjectName("Hint")
        recent_layout.addWidget(self.recent_empty)
        row.addWidget(self.recent, 4)

        self.night = _NightScene()
        self.night.clicked.connect(lambda: self.window.show_page("roam"))
        row.addWidget(self.night, 2)
        self.content.addLayout(row)

    def _build_featured(self) -> None:
        title = QLabel("精选推荐")
        title.setObjectName("SectionTitle")
        self.content.addWidget(title)
        self.featured = _HorizontalRecommendations(self.window.image_store)
        self.featured.itemClicked.connect(lambda payload: self.window.open_detail("playlist", int(payload)))
        self.content.addWidget(self.featured)

    def _build_public(self) -> None:
        self.playlist_title = self._section_title("推荐歌单")
        self.playlist_grid = CoverGrid(self.window.image_store, cover_size=158, spacing=14)
        self.playlist_grid.itemClicked.connect(lambda payload: self.window.open_detail("playlist", int(payload)))
        self.content.addWidget(self.playlist_title)
        self.content.addWidget(self.playlist_grid)

        self.album_title = self._section_title("新碟上架")
        self.album_grid = CoverGrid(self.window.image_store, cover_size=158, spacing=14)
        self.album_grid.itemClicked.connect(lambda payload: self.window.open_detail("album", int(payload)))
        self.content.addWidget(self.album_title)
        self.content.addWidget(self.album_grid)

        self.artist_title = self._section_title("热门歌手")
        self.artist_grid = CoverGrid(self.window.image_store, round_cover=True, cover_size=158, spacing=14)
        self.artist_grid.itemClicked.connect(lambda payload: self.window.open_detail("artist", int(payload)))
        self.content.addWidget(self.artist_title)
        self.content.addWidget(self.artist_grid)
        self.status = QLabel("")
        self.status.setObjectName("Hint")
        self.content.addWidget(self.status)

    def _build_daily_table(self) -> None:
        self.daily_table_holder = QWidget()
        layout = QVBoxLayout(self.daily_table_holder)
        layout.setContentsMargins(0, 8, 0, 0)
        self.daily_model = SongTableModel(self)
        self.daily_table = SongTableView()
        self.daily_table.setModel(self.daily_model)
        self.daily_table.setMinimumHeight(320)
        self.daily_table.songActivated.connect(self._play_daily_song)
        self.daily_table.contextMenuRequested.connect(self._daily_menu)
        layout.addWidget(self.daily_table)
        self.daily_table_holder.setVisible(False)
        self.content.addWidget(self.daily_table_holder)

    def _section_title(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("SectionTitle")
        return label

    def _greeting_text(self) -> str:
        hour = time.localtime().tm_hour
        part = "早上好" if 5 <= hour < 11 else "中午好" if 11 <= hour < 14 else "下午好" if 14 <= hour < 18 else "晚上好"
        profile = self.window.client.profile
        name = str(profile.get("nickname") or "").strip()
        return f"{part}，{name}" if self.window.is_logged_in() and name else part

    def _on_profile_changed(self, _profile: dict) -> None:
        self.greeting.setText(self._greeting_text())

    def _quick_search(self) -> None:
        text = self.quick_search.text().strip()
        if text:
            self.actions.search(text)
        else:
            self.window.show_page("search")
            page = self.window.pages.get("search")
            focus = getattr(page, "focus_search", None)
            if callable(focus):
                focus()

    def _open_radar(self) -> None:
        if not self.window.is_logged_in():
            self.toast("登录后才能查看私人雷达。")
            self.window.show_page("account")
            return
        self.window.open_detail("playlist", 3136952023)

    def _open_charts(self) -> None:
        self.window.show_page("charts")

    def _open_daily(self) -> None:
        if self._daily:
            self._toggle_daily_table()
        else:
            self.toast("每日推荐还没加载好，稍等一下。")

    def _reload(self) -> None:
        self.status.setText("正在加载发现内容…")
        client = self.window.client
        logged_in = self.window.is_logged_in()

        def work():
            data = {"daily": [], "daily_error": ""}
            if logged_in:
                try:
                    data["daily"] = client.daily_songs()
                except AuthRequired:
                    data["daily_error"] = "登录已失效，请重新登录。"
                except ApiError as exc:
                    data["daily_error"] = str(exc)
            data["playlists"] = client.personalized_playlists(12)
            data["albums"] = client.new_albums(12)
            data["artists"] = client.top_artists(12)
            return data

        task = BackgroundTask(work, parent=self)
        self._task = task
        task.done.connect(self._on_loaded)
        task.failed.connect(self._on_failed)
        task.start()

    def on_show(self) -> None:
        self.actions.ensure_liked()
        if self.window.defer_page_loads:
            return
        self._sync_login_state()
        if self._task is None or not self._task.is_running:
            self._reload()

    def _on_loaded(self, data) -> None:
        self.status.setText("")
        self._daily = list(data.get("daily") or [])
        self.daily_model.set_songs(self._daily)
        self._daily_table_visible = bool(self._daily)
        if self._daily:
            self.hero_title.setText(f"每日推荐 · {len(self._daily)} 首")
            self.hero_subtitle.setText("  ·  ".join(song.display for song in self._daily[:3]))
            first = next((song for song in self._daily if song.pic_url), None)
            if first:
                self._hero_key = f"song:{first.id}"
                cached = self.window.image_store.get(self._hero_key)
                if cached is not None:
                    self._set_hero_pixmap(cached)
                else:
                    self.window.image_store.request(self._hero_key, first.pic_url)
        elif self.window.is_logged_in():
            self.hero_title.setText("每日推荐暂时不可用")
            self.hero_subtitle.setText(str(data.get("daily_error") or ""))

        playlists = list(data.get("playlists") or [])
        self.featured.set_items([
            {"key": f"playlist:{item.id}", "title": item.name, "payload": item.id, "url": item.cover_url}
            for item in playlists[:7]
        ])
        self._set_recent(playlists[:4])
        self.playlist_grid.set_items([
            {
                "key": f"playlist:{item.id}", "title": item.name,
                "subtitle": item.subtitle, "payload": item.id,
                "url": item.cover_url, "badge": _play_count_text(item.play_count),
            }
            for item in playlists[7:]
        ])
        self.album_grid.set_items([
            {"key": f"album:{item.id}", "title": item.name, "subtitle": item.artist_text,
             "payload": item.id, "url": item.pic_url}
            for item in (data.get("albums") or [])
        ])
        self.artist_grid.set_items([
            {"key": f"artist:{item.id}", "title": item.name, "subtitle": item.subtitle,
             "payload": item.id, "url": item.pic_url}
            for item in (data.get("artists") or [])
        ])
        self._loaded_public = True
        self._sync_login_state()

    def _set_recent(self, playlists) -> None:
        while self.recent_cards.count():
            item = self.recent_cards.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.recent_empty.setVisible(not playlists)
        for item in playlists:
            card = _RecentCard(self.window.image_store)
            card.set_item(f"playlist:{item.id}", item.name, item.id, item.cover_url)
            card.clicked.connect(lambda playlist_id: self.window.open_detail("playlist", int(playlist_id)))
            self.recent_cards.addWidget(card)
        self.recent_cards.addStretch(1)

    def _on_failed(self, message: str) -> None:
        self.status.setText(f"加载失败：{message}")

    def _on_image(self, key: str, pixmap) -> None:
        if key == self._hero_key:
            self._set_hero_pixmap(pixmap)

    def _set_hero_pixmap(self, pixmap) -> None:
        self.hero_cover.setPixmap(rounded(pixmap, 124, 9))

    def _sync_login_state(self) -> None:
        logged_in = self.window.is_logged_in()
        self.login_button.setVisible(not logged_in)
        self.play_daily_button.setEnabled(bool(self._daily))
        self.queue_daily_button.setEnabled(bool(self._daily))
        if not logged_in:
            self.hero_title.setText("登录后查看今日推荐")
            self.hero_subtitle.setText("每日推荐需要登录；精选内容仍然可以浏览。")

    def _play_daily(self) -> None:
        if self._daily:
            self.actions.play_all(self._daily)

    def _queue_daily(self) -> None:
        if self._daily:
            self.actions.add_queue_many(self._daily)

    def _toggle_daily_table(self) -> None:
        if not self._daily:
            return
        self._daily_table_visible = not self._daily_table_visible
        self.daily_table_holder.setVisible(self._daily_table_visible)

    def _play_daily_song(self, song) -> None:
        self.actions.play(song, self._daily)

    def _daily_menu(self, song, position) -> None:
        self.actions.show_menu(self.daily_table, song, self._daily, position)

    def _refresh_daily_marker(self) -> None:
        current = self.window.playback.current
        self.daily_model.set_playing(current.id if current else None)

    def set_demo(self) -> None:
        """截图/回归用：注入本地生成的封面和脱敏内容，不触发网络请求。"""
        from types import SimpleNamespace

        palettes = (
            ("#e7a8a8", "#c84b57"), ("#98b7e0", "#4e5f9e"), ("#e5c38d", "#a66c3e"),
            ("#9ad2c4", "#3d837e"), ("#b9a8da", "#655097"), ("#e7b0c8", "#a44d76"),
            ("#b7c4d6", "#586a87"), ("#d9b58a", "#8f633e"), ("#90c5b0", "#447769"),
            ("#c9b2d8", "#74538e"), ("#e5ae9b", "#a85846"), ("#a9c1e8", "#5d6da3"),
        )

        def cover(index: int) -> QPixmap:
            c1, c2 = palettes[index % len(palettes)]
            pix = QPixmap(360, 360)
            pix.fill(QColor(c1))
            painter = QPainter(pix)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            grad = QLinearGradient(0, 0, 360, 360)
            grad.setColorAt(0, QColor(c1))
            grad.setColorAt(1, QColor(c2))
            painter.fillRect(pix.rect(), grad)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 35))
            painter.drawEllipse(180, 120, 180, 180)
            painter.setBrush(QColor(0, 0, 0, 35))
            painter.drawEllipse(-60, 220, 220, 220)
            painter.setPen(QColor(255, 255, 255, 225))
            font = QFont()
            font.setPixelSize(58)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "♪")
            painter.end()
            return pix

        playlists = []
        for i in range(12):
            playlist_id = 9100 + i
            key = f"playlist:{playlist_id}"
            self.window.image_store.put(key, cover(i))
            playlists.append(SimpleNamespace(
                id=playlist_id, name=f"每日精选 · 第 {i + 1} 期", cover_url=f"demo://{key}",
                subtitle=f"编辑推荐 · {12 + i} 首", play_count=(i + 1) * 12800,
            ))
        albums = []
        for i in range(8):
            album_id = 9200 + i
            key = f"album:{album_id}"
            self.window.image_store.put(key, cover(i + 3))
            albums.append(SimpleNamespace(
                id=album_id, name=f"新碟上架 {i + 1}", artist_text=f"音乐人 {i + 1}",
                pic_url=f"demo://{key}",
            ))
        artists = []
        for i in range(8):
            artist_id = 9300 + i
            key = f"artist:{artist_id}"
            self.window.image_store.put(key, cover(i + 5))
            artists.append(SimpleNamespace(
                id=artist_id, name=f"热门歌手 {i + 1}", subtitle="歌手",
                pic_url=f"demo://{key}",
            ))
        self._on_loaded({"daily": [], "daily_error": "", "playlists": playlists,
                         "albums": albums, "artists": artists})
        self.hero_title.setText("每日推荐 · 30 首")
        self.hero_subtitle.setText("根据你的口味，今天为你挑选 30 首好歌")
        self._hero_key = "song:demo"
        demo = cover(4)
        self.window.image_store.put("song:demo", demo)
        self._set_hero_pixmap(demo)
        self.status.setText("")

    def on_login_changed(self, logged_in: bool) -> None:
        self._daily = []
        self.daily_model.set_songs([])
        self.greeting.setText(self._greeting_text())
        self._sync_login_state()
        if not self.window.defer_page_loads:
            self._reload()
