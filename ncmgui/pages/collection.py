"""歌单 / 专辑 / 歌手详情页。

三种详情共用一个页面：头部信息、操作按钮、歌曲表格；歌手额外有「专辑」Tab。
歌单曲目按 500 首分页，避免几千首的收藏歌单一次把界面卡住。
"""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QLinearGradient, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import config, theme
from ..config import playlist_download_dir
from ..api import ApiError, AuthRequired
from ..images import placeholder, rounded, tint_colors
from ..lyrics import index_audio
from ..resolver import PLAYLIST_URL, Song
from ..widgets.card import accent_button, danger_button, ghost_button
from ..widgets.covercard import CoverGrid
from ..widgets.netease_list import (
    DownloadStatusDelegate, NetEaseSongModel, NetEaseSongView,
    parse_download_progress,
)
from ..widgets.pager import Pager
from ..workers import BackgroundTask
from .base import BasePage

PLAYLIST_PAGE_SIZE = 500


class CollectionPage(BasePage):
    """歌单/专辑/歌手详情。由 :class:`DetailHost` 创建和销毁。"""

    backRequested = Signal()
    TAB_SONGS = 0
    TAB_ALBUMS = 1

    SCROLLABLE = False
    TRAILING_STRETCH = False

    def __init__(self, window, kind: str = "", item_id: int = 0) -> None:
        self.kind = kind
        self.item_id = int(item_id or 0)
        self._task: BackgroundTask | None = None
        self._generation = 0
        self._entity = None
        self._songs: list[Song] = []
        self._albums = []
        self._total = 0
        self._page = 1
        self._page_size = PLAYLIST_PAGE_SIZE
        self._has_more = False
        self._cover_key = ""
        self._filter_query = ""
        self.art = None
        self._bg_top, self._bg_bottom = tint_colors(None, dark=False)
        super().__init__(window)

    def build(self) -> None:
        self.setObjectName("CollectionPage")
        self.content.setContentsMargins(34, 18, 34, 24)
        self.content.setSpacing(10)
        self.actions = self.window.actions
        self._build_header()
        self._build_tabs()
        self.window.playback.trackChanged.connect(self._on_track_changed)
        self.window.playback.stateChanged.connect(
            lambda state: self.model.set_paused(str(state) == "paused")
        )
        self.window.image_store.imageReady.connect(self._on_image)
        self.window.covers.coverReady.connect(self._on_cover_ready)
        self.actions.likedChanged.connect(self._refresh_marker)
        self.actions.likedChanged.connect(self.model.refresh_liked)
        self._connect_download_signals()
        self._refresh_downloaded()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        try:
            gradient = QLinearGradient(0, 0, 0, min(self.height(), 390))
            gradient.setColorAt(0.0, QColor(self._bg_top))
            gradient.setColorAt(1.0, QColor(self._bg_bottom))
            painter.fillRect(self.rect(), gradient)
        finally:
            painter.end()

    def _set_background(self, pixmap) -> None:
        self._bg_top, self._bg_bottom = tint_colors(pixmap, dark=theme.is_dark())
        self.update()

    def _build_header(self) -> None:
        header = QWidget()
        header.setObjectName("CollectionHeader")
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 0, 0, 4)
        row.setSpacing(24)

        self.cover = QLabel()
        self.cover.setObjectName("CollectionCover")
        self.cover.setFixedSize(208, 208)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setPixmap(placeholder(208))
        row.addWidget(self.cover)

        right = QVBoxLayout()
        right.setContentsMargins(0, 8, 0, 0)
        right.setSpacing(8)
        self.kind_badge = QLabel("歌单")
        self.kind_badge.setObjectName("CollectionBadge")
        self.kind_badge.hide()
        self.title = QLabel("加载中…")
        self.title.setObjectName("CollectionTitle")
        self.title.setWordWrap(True)
        right.addWidget(self.title)
        creator_row = QHBoxLayout()
        creator_row.setSpacing(8)
        self.creator_avatar = QLabel()
        self.creator_avatar.setObjectName("CollectionCreatorAvatar")
        self.creator_avatar.setFixedSize(28, 28)
        self.creator_avatar.setPixmap(rounded(placeholder(56), 28, 14))
        creator_row.addWidget(self.creator_avatar)
        self.meta = QLabel("")
        self.meta.setObjectName("CollectionMeta")
        self.meta.setWordWrap(True)
        creator_row.addWidget(self.meta, 1)
        right.addLayout(creator_row)
        self.desc = QLabel("")
        self.desc.setObjectName("CollectionDescription")
        self.desc.setWordWrap(True)
        self.desc.setMaximumHeight(52)
        right.addWidget(self.desc)
        right.addStretch(1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.play_button = accent_button("▶  播放全部", glow=False)
        self.play_button.clicked.connect(self._play_all)
        self.header_download_button = ghost_button("下载", compact=True)
        self.header_download_button.setToolTip("直接下载到本地，无需跳转到下载页")
        self.header_download_button.clicked.connect(self._download_all)
        self.more_button = ghost_button("…", compact=True)
        self.more_button.setFixedSize(40, 34)
        self.more_button.setStyleSheet("QPushButton { font-size: 18px; padding: 0 0 5px 0; }")
        self.more_button.setToolTip("更多操作")
        self.more_button.clicked.connect(self._open_more_menu)
        buttons.addWidget(self.play_button)
        buttons.addWidget(self.header_download_button)
        buttons.addWidget(self.more_button)
        buttons.addStretch(1)
        right.addLayout(buttons)
        row.addLayout(right, 1)
        self.content.addWidget(header)

        # 保留原有按钮对象给业务方法使用，但不直接占用头部空间。
        self._legacy_buttons = QWidget(self)
        self._legacy_buttons.hide()
        self.next_button = ghost_button("下一首播放", compact=True)
        self.next_button.clicked.connect(self._play_next_all)
        self.queue_button = ghost_button("加入队列", compact=True)
        self.queue_button.clicked.connect(self._queue_all)
        self.download_button = ghost_button("下载", compact=True)
        self.download_button.clicked.connect(self._download_all)
        self.subscribe_button = ghost_button("收藏", compact=True)
        self.subscribe_button.clicked.connect(self._toggle_subscribe)
        self.edit_button = ghost_button("编辑", compact=True)
        self.edit_button.clicked.connect(self._edit_menu)
        self.delete_button = danger_button("删除歌单")
        self.delete_button.clicked.connect(self._delete_playlist)
        for button in (self.next_button, self.queue_button, self.download_button,
                       self.subscribe_button, self.edit_button, self.delete_button):
            button.setParent(self._legacy_buttons)
            button.hide()

        self.status = QLabel("")
        self.status.setObjectName("Hint")
        self.status.setWordWrap(True)
        self.content.addWidget(self.status)

    def _build_tabs(self) -> None:
        self.tab_bar = QWidget()
        self.tab_bar.setObjectName("CollectionTabBar")
        tab_layout = QHBoxLayout(self.tab_bar)
        tab_layout.setContentsMargins(0, 14, 0, 0)
        tab_layout.setSpacing(24)
        self.songs_tab_btn = QPushButton("歌曲")
        self.comments_tab_btn = QPushButton("评论")
        self.collectors_tab_btn = QPushButton("收藏者")
        self.albums_tab_btn = QPushButton("专辑")
        self.songs_tab_btn.setObjectName("TabButton")
        self.comments_tab_btn.setObjectName("TabButton")
        self.collectors_tab_btn.setObjectName("TabButton")
        self.albums_tab_btn.setObjectName("TabButton")
        for button in (self.songs_tab_btn, self.comments_tab_btn,
                       self.collectors_tab_btn, self.albums_tab_btn):
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            tab_layout.addWidget(button)
        self.songs_tab_btn.setChecked(True)
        self.albums_tab_btn.hide()
        tab_layout.addStretch(1)
        self.tab_search = QLineEdit()
        self.tab_search.setPlaceholderText("搜索歌曲")
        self.tab_search.setClearButtonEnabled(True)
        self.tab_search.setFixedWidth(170)
        self.tab_search.textChanged.connect(self._apply_filter)
        tab_layout.addWidget(self.tab_search, 0, Qt.AlignmentFlag.AlignVCenter)
        self.content.addWidget(self.tab_bar)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().hide()

        songs_page = QWidget()
        songs_layout = QVBoxLayout(songs_page)
        songs_layout.setContentsMargins(0, 2, 0, 0)
        songs_layout.setSpacing(6)
        self.model = NetEaseSongModel(self)
        self.model.set_liked_provider(lambda song: self.actions.is_liked(song))
        self.table = NetEaseSongView()
        self.table.setModel(self.model)
        self.table.songActivated.connect(self._play_song)
        self.table.contextMenuRequested.connect(self._show_menu)
        self.table.likeRequested.connect(self.actions.toggle_like)
        self.table.set_cover_requester(self._request_cover)
        self.table.setItemDelegateForColumn(NetEaseSongModel.COL_EXTRA, DownloadStatusDelegate(self.table))
        songs_layout.addWidget(self.table, 1)
        self.pager = Pager()
        self.pager.pageChanged.connect(self._load_song_page)
        songs_layout.addWidget(self.pager)
        self.tabs.addTab(songs_page, "歌曲")

        comments_page = QWidget()
        comments_layout = QVBoxLayout(comments_page)
        comments_layout.setContentsMargins(0, 24, 0, 0)
        comments_hint = QLabel("歌单评论请在网页端查看或从播放条打开歌曲评论。")
        comments_hint.setObjectName("Hint")
        comments_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        comments_layout.addWidget(comments_hint)
        comments_layout.addStretch(1)
        self.tabs.addTab(comments_page, "评论")

        collectors_page = QWidget()
        collectors_layout = QVBoxLayout(collectors_page)
        collectors_layout.setContentsMargins(0, 24, 0, 0)
        collectors_hint = QLabel("收藏者列表暂未接入。")
        collectors_hint.setObjectName("Hint")
        collectors_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        collectors_layout.addWidget(collectors_hint)
        collectors_layout.addStretch(1)
        self.tabs.addTab(collectors_page, "收藏者")

        self.albums_page = QWidget()
        albums_layout = QVBoxLayout(self.albums_page)
        albums_layout.setContentsMargins(0, 8, 0, 0)
        self.album_grid = CoverGrid(self.window.image_store)
        self.album_grid.itemClicked.connect(
            lambda payload: self.window.open_detail("album", int(payload))
        )
        albums_scroll = QScrollArea()
        albums_scroll.setWidgetResizable(True)
        albums_scroll.setFrameShape(QFrame.Shape.NoFrame)
        albums_scroll.setWidget(self.album_grid)
        albums_layout.addWidget(albums_scroll)
        self.content.addWidget(self.tabs, 1)

        self.songs_tab_btn.clicked.connect(lambda: self._select_tab(0))
        self.comments_tab_btn.clicked.connect(lambda: self._select_tab(1))
        self.collectors_tab_btn.clicked.connect(lambda: self._select_tab(2))
        self.albums_tab_btn.clicked.connect(lambda: self._select_tab(self.tabs.indexOf(self.albums_page)))
        self.tabs.currentChanged.connect(self._sync_tab_buttons)

    def _select_tab(self, index: int) -> None:
        if 0 <= index < self.tabs.count():
            self.tabs.setCurrentIndex(index)
            self._sync_tab_buttons(index)

    def _sync_tab_buttons(self, index: int = -1) -> None:
        if index < 0:
            index = self.tabs.currentIndex()
        self.songs_tab_btn.setChecked(index == 0)
        self.comments_tab_btn.setChecked(index == 1)
        self.collectors_tab_btn.setChecked(index == 2)
        self.albums_tab_btn.setChecked(index == self.tabs.indexOf(self.albums_page))

    def _apply_filter(self, text: str) -> None:
        self._filter_query = (text or "").strip()
        songs = list(self._songs)
        if self._filter_query:
            words = [w for w in self._filter_query.split() if w]
            songs = [s for s in songs if all(w.lower() in s.search_text.lower() for w in words)]
        self.model.set_songs(songs)
        self._refresh_marker()

    def _request_cover(self, song: Song) -> None:
        if int(getattr(song, "id", 0)) <= 0:
            return
        cached = self.window.covers.get(song.id)
        if cached is not None:
            self.model.set_cover(song.id, cached)
        else:
            self.window.covers.request(song)

    def _connect_download_signals(self) -> None:
        if getattr(self, "_download_signals_connected", False):
            return
        page = self.window.pages.get("download")
        if page is None:
            return
        line_signal = getattr(page, "downloadLine", None)
        if line_signal is not None:
            line_signal.connect(self._on_download_line)
        finished_signal = getattr(page, "downloadFinished", None)
        if finished_signal is not None:
            finished_signal.connect(self._on_download_finished)
        self._download_signals_connected = True

    def _on_download_line(self, text: str) -> None:
        parsed = parse_download_progress(text)
        if parsed is None:
            return
        title, percent = parsed
        song_id = self.model.song_id_for_title(title)
        if song_id is not None:
            self.model.set_progress(song_id, percent)

    def _on_download_finished(self, _code: int) -> None:
        self.model.clear_progress()
        self._refresh_downloaded()

    def _refresh_downloaded(self) -> None:
        output = str(self.cfg.get("download.output", "") or "").strip()
        directory = str(Path(output).expanduser()) if output else ""
        try:
            index = index_audio(directory) if directory else {}
        except Exception:
            index = {}
        downloaded = {
            song.id for song in self._songs
            if song.base in index
        }
        self.model.set_downloaded(downloaded, directory)

    def _on_cover_ready(self, song_id: int, pixmap) -> None:
        self.model.set_cover(int(song_id), pixmap)

    def _open_more_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction("下一首播放", self._play_next_all)
        menu.addAction("加入队列", self._queue_all)
        menu.addAction("下载", self._download_all)
        entity = self._entity
        if self.kind == "playlist" and entity is not None:
            if not entity.own and entity.creator_id != self.window.client.uid:
                menu.addAction("取消收藏" if entity.subscribed else "收藏", self._toggle_subscribe)
            own = entity.creator_id == self.window.client.uid and not entity.own
            if own:
                menu.addAction("编辑", self._edit_menu)
                menu.addAction("删除歌单", self._delete_playlist)
        elif self.kind == "album" and entity is not None:
            menu.addAction("取消收藏" if entity.subscribed else "收藏", self._toggle_subscribe)
        elif self.kind == "artist" and entity is not None:
            menu.addAction("取消关注" if entity.followed else "关注", self._toggle_subscribe)
        menu.exec(self.more_button.mapToGlobal(self.more_button.rect().bottomLeft()))

    # ---------------------------------------------------------------- 加载

    def load(self, kind: str, item_id: int) -> None:
        self.kind = kind
        self.item_id = int(item_id or 0)
        self._page = 1
        self._songs = []
        self._albums = []
        self._total = 0
        self._has_more = False
        self._entity = None
        self._filter_query = ""
        self.art = None
        self.tab_search.blockSignals(True)
        self.tab_search.clear()
        self.tab_search.blockSignals(False)
        self._select_tab(0)
        self.model.set_songs([])
        self.album_grid.clear()
        self.pager.setVisible(False)
        self._set_actions_enabled(False)
        self._set_albums_tab(False)
        self.title.setText("加载中…")
        self.meta.setText("")
        self.desc.setText("")
        self.status.setText("正在加载…")
        self.cover.setPixmap(placeholder(208))
        self._set_background(None)

        if self._task is not None and self._task.is_running:
            self._task.cancel()
        self._generation += 1
        generation = self._generation
        client = self.window.client
        page_size = self._page_size
        logged_in = self.window.is_logged_in()

        def work():
            if logged_in:
                try:
                    client.account()
                except ApiError:
                    pass
            if kind == "playlist":
                playlist, songs, total = client.playlist(item_id, track_limit=page_size)
                return {"entity": playlist, "songs": songs, "total": total,
                        "albums": [], "has_more": total > len(songs)}
            if kind == "album":
                album, songs = client.album(item_id)
                return {"entity": album, "songs": songs, "total": len(songs),
                        "albums": [], "has_more": False}
            artist = client.artist(item_id)
            songs, more = client.artist_songs(item_id, page=1, limit=50)
            albums, _album_more = client.artist_albums(item_id, page=1, limit=100)
            return {"entity": artist, "songs": songs, "total": len(songs),
                    "albums": albums, "has_more": more}

        task = BackgroundTask(work, parent=self)
        self._task = task
        task.done.connect(lambda data: self._on_loaded(data, generation))
        task.failed.connect(lambda message: self._on_failed(message, generation))
        task.start()

    def _on_loaded(self, data, generation: int) -> None:
        if generation != self._generation:
            return
        self._entity = data.get("entity")
        self._songs = list(data.get("songs") or [])
        self._albums = list(data.get("albums") or [])
        self._total = int(data.get("total") or len(self._songs))
        self._has_more = bool(data.get("has_more"))
        self.songs_tab_btn.setText(f"歌曲 {self._total or len(self._songs)}")
        self.status.setText("")
        self._apply_entity()
        self._apply_filter(self._filter_query)
        self._refresh_downloaded()
        self._set_actions_enabled(bool(self._songs))
        self._sync_pager()
        self._refresh_marker()

        if self.kind == "artist":
            self._set_albums_tab(True)
            self.album_grid.set_items([
                {
                    "key": f"album:{album.id}",
                    "title": album.name,
                    "subtitle": album.artist_text,
                    "payload": album.id,
                    "url": album.pic_url,
                }
                for album in self._albums
            ])
        else:
            self._set_albums_tab(False)

    def _on_failed(self, message: str, generation: int) -> None:
        if generation != self._generation:
            return
        self.status.setText(f"加载失败：{message}")
        self.title.setText("加载失败")
        self._set_actions_enabled(False)

    def _apply_entity(self) -> None:
        entity = self._entity
        if entity is None:
            return
        self.title.setText(entity.name)
        url = ""
        if self.kind == "playlist":
            url = entity.cover_url
            meta = entity.subtitle
            if entity.creator:
                meta += f" · 创建者 {entity.creator}"
            self.desc.setText(entity.description or "")
            self.subscribe_button.setVisible(
                not entity.own and entity.creator_id != self.window.client.uid
            )
            self.subscribe_button.setText("取消收藏" if entity.subscribed else "收藏")
            own = entity.creator_id == self.window.client.uid and not entity.own
            self.edit_button.setVisible(own)
            self.delete_button.setVisible(own)
        elif self.kind == "album":
            url = entity.pic_url
            meta = entity.artist_text
            if entity.company:
                meta += f" · {entity.company}"
            self.desc.setText(entity.description or "")
            self.subscribe_button.setVisible(True)
            self.subscribe_button.setText("取消收藏" if entity.subscribed else "收藏")
            self.edit_button.setVisible(False)
            self.delete_button.setVisible(False)
        else:
            url = entity.pic_url
            meta = entity.subtitle
            self.desc.setText(entity.brief or "")
            self.subscribe_button.setVisible(True)
            self.subscribe_button.setText("取消关注" if entity.followed else "关注")
            self.edit_button.setVisible(False)
            self.delete_button.setVisible(False)
        self.meta.setText(meta)
        self._cover_key = f"{self.kind}:{entity.id}"
        self.cover.setPixmap(placeholder(208))
        self._set_background(None)
        self.albums_tab_btn.setVisible(self.kind == "artist")
        self.songs_tab_btn.setText(f"歌曲 {self._total or len(self._songs)}")
        if url:
            cached = self.window.image_store.get(self._cover_key)
            if cached is not None:
                self._set_cover(cached)
                self._set_background(cached)
            else:
                self.window.image_store.request(self._cover_key, url)

    def _set_cover(self, pixmap) -> None:
        self.cover.setPixmap(rounded(pixmap, 208, 10))
        self.art = pixmap
        self._set_background(pixmap)

    def _on_image(self, key: str, pixmap) -> None:
        if key == self._cover_key:
            self._set_cover(pixmap)

    def _set_albums_tab(self, visible: bool) -> None:
        index = self.tabs.indexOf(self.albums_page)
        if visible and index < 0:
            self.tabs.addTab(self.albums_page, "专辑")
            self.albums_tab_btn.show()
        elif not visible and index >= 0:
            self.tabs.removeTab(index)
            self.albums_tab_btn.hide()
            self._sync_tab_buttons()

    def _set_actions_enabled(self, on: bool) -> None:
        for button in (self.play_button, self.header_download_button,
                       self.next_button, self.queue_button, self.download_button):
            button.setEnabled(on)
        self.subscribe_button.setEnabled(on and self.window.is_logged_in())
        self.edit_button.setEnabled(on)
        self.delete_button.setEnabled(on)

    def _sync_pager(self) -> None:
        if self.kind == "playlist" and self._total > self._page_size:
            pages = max(1, math.ceil(self._total / self._page_size))
            self.pager.set_page(self._page, self._page < pages, self._total)
            self.pager.setVisible(True)
        elif self.kind == "artist" and (self._page > 1 or self._has_more):
            self.pager.set_page(self._page, self._has_more, 0)
            self.pager.setVisible(True)
        else:
            self.pager.setVisible(False)

    # ---------------------------------------------------------------- 分页

    def _load_song_page(self, page: int) -> None:
        if self.kind not in ("playlist", "artist") or not self.item_id:
            return
        self._page = max(1, int(page))
        self.status.setText(f"正在加载第 {self._page} 页…")
        client = self.window.client
        offset = (self._page - 1) * self._page_size
        item_id = self.item_id
        page_size = self._page_size
        kind = self.kind
        self._generation += 1
        generation = self._generation

        if kind == "playlist":
            def work():
                return client.playlist_tracks(item_id, page_size, offset), False
        else:
            def work():
                return client.artist_songs(item_id, page=self._page, limit=50)

        task = BackgroundTask(work, parent=self)
        self._task = task

        def done(result) -> None:
            if generation != self._generation:
                return
            songs, more = result if isinstance(result, tuple) else (result, False)
            self._songs = list(songs)
            self._has_more = bool(more)
            self._apply_filter(self._filter_query)
            self._refresh_downloaded()
            self.status.setText("")
            self._sync_pager()
            self._refresh_marker()

        task.done.connect(done)
        task.failed.connect(lambda message: self._page_failed(message, generation))
        task.start()

    def _page_failed(self, message: str, generation: int) -> None:
        if generation == self._generation:
            self.status.setText(f"加载失败：{message}")

    # ---------------------------------------------------------------- 播放

    def _play_song(self, song: Song) -> None:
        self.actions.play(song, self._songs)

    def _play_all(self) -> None:
        if self.kind == "playlist" and self._total > len(self._songs):
            self._load_all_then(lambda songs: self.actions.play_all(songs))
        elif self._songs:
            self.actions.play_all(self._songs)

    def _play_next_all(self) -> None:
        if not self._songs:
            return
        self.window.playback.insert_next(list(self._songs))
        self.window.toast(f"已加入下一首播放：{len(self._songs)} 首")

    def _queue_all(self) -> None:
        if self._songs:
            self.actions.add_queue_many(self._songs)

    def _is_liked_playlist(self) -> bool:
        """判断当前歌单是不是「我喜欢的音乐」。"""
        if self.kind != "playlist":
            return False
        entity = self._entity
        if entity is None:
            return False
        if getattr(entity, "special_type", 0) == 5:
            return True
        uid = int(getattr(self.window.client, "uid", 0) or 0)
        if uid and int(getattr(entity, "id", 0) or 0) == uid:
            return True
        name = (getattr(entity, "name", "") or "").strip()
        if name == "我喜欢的音乐":
            return True
        creator_id = int(getattr(entity, "creator_id", 0) or 0)
        return bool(uid and creator_id == uid and name.endswith("喜欢的音乐"))

    def _download_all(self) -> None:
        """直接开始下载整个歌单/专辑/歌手，不切换到「下载」页。"""
        page = self.window.pages.get("download")
        if page is None:
            return
        direct = getattr(page, "direct_download", None)
        if not callable(direct):
            if self.kind == "playlist":
                self.actions.download_url(PLAYLIST_URL.format(self.item_id))
            elif self.kind == "album":
                self.actions.download_url(
                    f"https://music.163.com/album?id={self.item_id}"
                )
            elif self.kind == "artist":
                self.actions.download_url(
                    f"https://music.163.com/artist?id={self.item_id}"
                )
            return
        entity = self._entity
        name = (getattr(entity, "name", "") or "").strip()
        base = str(self.cfg.get("download.output", "") or "").strip() or None
        if self.kind == "playlist":
            url = PLAYLIST_URL.format(self.item_id)
            label = name or "歌单"
            target = playlist_download_dir(
                label, liked=self._is_liked_playlist(), base=base)
            if direct([url], output=target, label=label):
                self.status.setText(f"开始下载到 {target}")
                self.toast(f"已开始下载「{label}」")
        elif self.kind == "album":
            label = name or "专辑"
            target = Path(base).expanduser() if base else config.default_music_dir()
            if direct([f"https://music.163.com/album?id={self.item_id}"],
                      output=target, label=label):
                self.status.setText(f"开始下载到 {target}")
                self.toast(f"已开始下载「{label}」")
        elif self.kind == "artist":
            label = name or "歌手"
            target = Path(base).expanduser() if base else config.default_music_dir()
            if direct([f"https://music.163.com/artist?id={self.item_id}"],
                      output=target, label=label):
                self.status.setText(f"开始下载到 {target}")
                self.toast(f"已开始下载「{label}」")

    def _load_all_then(self, callback) -> None:
        client = self.window.client
        item_id = self.item_id
        self.status.setText("正在读取完整歌单…")

        def work():
            return client.playlist_tracks_all(item_id)

        task = BackgroundTask(work, parent=self)

        def done(songs) -> None:
            self.status.setText("")
            songs = list(songs or [])
            if songs:
                callback(songs)
            else:
                self.status.setText("这个歌单还没有歌曲。")

        task.done.connect(done)
        task.failed.connect(lambda message: self.status.setText(f"读取失败：{message}"))
        task.start()

    # ---------------------------------------------------------------- 写操作

    def _toggle_subscribe(self) -> None:
        if not self.window.require_login_silent("收藏"):
            return
        client = self.window.client
        entity = self._entity
        if entity is None:
            return

        def work():
            if self.kind == "playlist":
                target = not entity.subscribed
                client.subscribe_playlist(entity.id, target)
                return target
            if self.kind == "album":
                target = not entity.subscribed
                client.subscribe_album(entity.id, target)
                return target
            target = not entity.followed
            client.subscribe_artist(entity.id, target)
            return target

        self.subscribe_button.setEnabled(False)

        def done(target) -> None:
            self.subscribe_button.setEnabled(True)
            if self.kind == "playlist":
                self._entity = replace(entity, subscribed=bool(target))
            elif self.kind == "album":
                self._entity = replace(entity, subscribed=bool(target))
            else:
                self._entity = replace(entity, followed=bool(target))
            self._apply_entity()
            self.window.toast("操作成功")

        def failed(message: str) -> None:
            self.subscribe_button.setEnabled(True)
            self.window.toast(f"操作失败：{message}")

        task = BackgroundTask(work, parent=self)
        task.done.connect(done)
        task.failed.connect(failed)
        task.start()

    def _edit_menu(self) -> None:
        entity = self._entity
        if self.kind != "playlist" or entity is None:
            return
        menu = QMenu(self)
        menu.addAction("重命名", self._rename_playlist)
        menu.addAction("修改简介", self._edit_description)
        menu.exec(self.edit_button.mapToGlobal(self.edit_button.rect().bottomLeft()))

    def _rename_playlist(self) -> None:
        entity = self._entity
        if entity is None:
            return
        name, ok = QInputDialog.getText(self, "重命名歌单", "歌单名称：", text=entity.name)
        name = (name or "").strip()
        if not ok or not name or name == entity.name:
            return
        self._write(lambda client: client.playlist_rename(entity.id, name),
                    "已重命名")

    def _edit_description(self) -> None:
        entity = self._entity
        if entity is None:
            return
        text, ok = QInputDialog.getMultiLineText(
            self, "修改简介", "歌单简介：", entity.description or ""
        )
        if not ok or text == (entity.description or ""):
            return
        self._write(lambda client: client.playlist_desc(entity.id, text),
                    "简介已更新")

    def _write(self, action, success: str) -> None:
        self.status.setText("正在提交…")

        def work():
            action(self.window.client)
            return True

        task = BackgroundTask(work, parent=self)
        task.done.connect(lambda _result: (
            self.status.setText(""), self.window.toast(success), self.load(
                self.kind, self.item_id)
        ))
        task.failed.connect(lambda message: self.status.setText(f"操作失败：{message}"))
        task.start()

    def _delete_playlist(self) -> None:
        entity = self._entity
        if self.kind != "playlist" or entity is None:
            return
        answer = QMessageBox.question(
            self, "删除歌单",
            f"确定删除歌单「{entity.name}」吗？<br>这个操作不可撤销。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.status.setText("正在删除…")

        def work():
            self.window.client.playlist_delete(entity.id)
            return True

        task = BackgroundTask(work, parent=self)
        task.done.connect(lambda _result: self._deleted())
        task.failed.connect(lambda message: self.status.setText(f"删除失败：{message}"))
        task.start()

    def _deleted(self) -> None:
        self.window.toast("歌单已删除")
        self.backRequested.emit()

    # ---------------------------------------------------------------- 菜单

    def _show_menu(self, song: Song, position) -> None:
        extra = []
        entity = self._entity
        if (self.kind == "playlist" and entity is not None
                and entity.creator_id == self.window.client.uid and not entity.own):
            # 网易云网页端没有公开的曲目重排接口（playlist/order/update 只调整
            # 歌单列表顺序），SPlayer 也不提供这项；这里只保留移除。
            extra.append(("从歌单移除", self._remove_song))
        self.actions.show_menu(self.table, song, self._songs, position, extra=extra)

    def _remove_song(self, song: Song) -> None:
        entity = self._entity
        if entity is None:
            return
        answer = QMessageBox.question(
            self, "从歌单移除",
            f"把《{song.name}》从「{entity.name}」移除？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        client = self.window.client
        playlist_id = entity.id

        def work():
            client.playlist_remove_tracks(playlist_id, [song.id])
            return True

        task = BackgroundTask(work, parent=self)

        def done(_result) -> None:
            self._songs = [item for item in self._songs if item.id != song.id]
            self._total = max(0, self._total - 1)
            self._apply_filter(self._filter_query)
            self._refresh_downloaded()
            self._sync_pager()
            self.window.toast("已从歌单移除")

        task.done.connect(done)
        task.failed.connect(lambda message: self.window.toast(f"移除失败：{message}"))
        task.start()

    # ---------------------------------------------------------------- 状态

    def _on_track_changed(self, song) -> None:
        self.model.set_playing(getattr(song, "id", None) if song else None)

    def _refresh_marker(self) -> None:
        current = self.window.playback.current
        self.model.set_playing(current.id if current else None)

    def on_show(self) -> None:
        self.actions.ensure_liked()
        self._connect_download_signals()
        self._refresh_downloaded()
        self._refresh_marker()

    def shutdown(self) -> None:
        self._generation += 1
        if self._task is not None and self._task.is_running:
            self._task.cancel()
