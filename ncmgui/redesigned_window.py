"""NCM Studio 网易云式主窗口壳层。

界面结构：左侧固定导航 + 顶部搜索/账号栏 + 内容栈 + 底部播放条；播放页
作为覆盖整个中央区域的沉浸层存在，不再塞在普通内容栈里。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import VERSION, theme
from .images import placeholder, rounded
from .resources import ICON_PATH
from .pages.base import TabbedPage
from .pages.comments import CommentsPage
from .pages.detail import DetailHost
from .pages.discover import DiscoverPage
from .pages.groups import AdvancedPage, HistoryStatsPage, TransferPage
from .pages.mvplayer import MvPlayerPage
from .pages.player import PlayerPage
from .pages.account import AccountPage
from .pages.charts import ChartsPage
from .pages.favorites import FavoritesPage
from .pages.following import FollowingPage
from .pages.liked import LikedPage
from .pages.local import LocalPage
from .pages.localmv import LocalMvPage
from .pages.mv import MvPage
from .pages.podcast import PodcastPage
from .pages.roam import RoamPage
from .pages.search import SearchPage
from .pages.settings import SettingsPage
from .pages.streaming import StreamingPage
from .pages.user import UserPage
from .widgets.profilecard import ProfileCard
from .widgets.redesigned_playbackbar import RedesignedPlaybackBar
from .widgets.themetoggle import ThemeToggle
from .window import (
    EXTRA_PAGES,
    NAV_ITEMS,
    PAGE_NAV,
    MainWindow as BusinessWindow,
)
from .workers import BackgroundTask

_NAV_LABELS = {
    "discover": "推荐", "podcast": "播客", "mv": "MV", "roam": "漫游",
    "following": "关注", "liked": "我喜欢的音乐", "favorites": "我的收藏",
    "local": "本地曲库", "local_mv": "本地 MV", "history_stats": "最近播放",
    "transfer": "下载与云盘", "streaming": "流媒体", "advanced": "高级工具",
    "account": "账号", "settings": "设置",
}


class _SidebarPlaylistRow(QFrame):
    # 歌单 ID 可能超过 32 位，不能用 Signal(int)（Qt 会截成 C++ int 并溢出）。
    clicked = Signal(object)

    def __init__(self, window, playlist, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("SidebarPlaylist")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._window = window
        self._playlist = playlist
        self._key = f"playlist:{playlist.id}"
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 10, 4)
        layout.setSpacing(8)
        self.cover = QLabel()
        self.cover.setFixedSize(28, 28)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cached = window.image_store.get(self._key)
        if cached is not None:
            self.cover.setPixmap(rounded(cached, 28, 6))
        else:
            self.cover.setPixmap(placeholder(28))
            window.image_store.request(self._key, getattr(playlist, "cover_url", "") or "")
            window.image_store.imageReady.connect(self._on_image)
        self.name = QLabel(getattr(playlist, "name", "") or "歌单")
        self.name.setObjectName("SidebarPlaylistName")
        self.name.setToolTip(self.name.text())
        layout.addWidget(self.cover)
        layout.addWidget(self.name, 1)
        self.setToolTip(self.name.text())

    def _on_image(self, key: str, pixmap: QPixmap) -> None:
        if key == self._key and not pixmap.isNull():
            self.cover.setPixmap(rounded(pixmap, 28, 6))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(int(self._playlist.id))
        super().mouseReleaseEvent(event)


class RedesignedMainWindow(BusinessWindow):
    """网易云式窗口壳层；业务生命周期沿用 BusinessWindow。"""

    def _build_ui(self) -> None:
        self.quick_search = QLineEdit()
        self.quick_search.setPlaceholderText("搜索歌曲、歌单、歌手、专辑")
        self.quick_search.setClearButtonEnabled(True)
        self.quick_search.returnPressed.connect(self._search_from_topbar)
        self._extra_nav_buttons: dict[str, QPushButton] = {}
        self._sidebar_playlists_loaded = False
        self._immersive_active = False
        self._immersive_saved: tuple[str, str, str] | None = None

        central = QWidget()
        self._central = central
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_sidebar())
        root.addWidget(self._build_main_area(), 1)
        self.setCentralWidget(central)
        self._build_statusbar()

    # ------------------------------------------------------------ 侧边栏

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(206)
        self.sidebar = sidebar
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        brand = QWidget()
        brand.setObjectName("SidebarBrand")
        brand_layout = QHBoxLayout(brand)
        brand_layout.setContentsMargins(18, 17, 14, 13)
        brand_layout.setSpacing(9)
        logo = QLabel()
        logo.setObjectName("SidebarLogo")
        logo.setFixedSize(42, 42)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_path = ICON_PATH
        if not icon_path.exists():
            icon_path = Path(__file__).resolve().parent.parent / "packaging" / "ncm-studio.png"
        icon_pixmap = QPixmap(str(icon_path))
        if not icon_pixmap.isNull():
            logo.setPixmap(rounded(icon_pixmap, 42, 10))
        else:
            logo.setText("N")
        name = QLabel("NCM Studio")
        name.setObjectName("BrandTitle")
        brand_layout.addWidget(logo)
        brand_layout.addWidget(name, 1)
        layout.addWidget(brand)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        self._nav_buttons: dict[str, QPushButton] = {}
        self._nav_index: dict[str, int] = {}
        self._tab_hosts: dict[str, TabbedPage] = {}
        self.stack = QStackedWidget()
        self.pages: dict[str, QWidget] = {}

        # 按 NAV_ITEMS 顺序创建按钮与页面，保证自检与旧入口的键顺序不变。
        for key, glyph, label, page_cls in NAV_ITEMS:
            display = _NAV_LABELS.get(key, label)
            button = QPushButton(f"{theme.safe_glyph(glyph, '·')}   {display}")
            button.setObjectName("NavCompact" if key not in {"discover", "podcast", "roam", "following"} else "Nav")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked, k=key: self.show_page(k))
            self._nav_group.addButton(button)
            self._nav_buttons[key] = button
            page = page_cls(self)
            self.pages[key] = page
            self.stack.addWidget(page)
            self._nav_index[key] = self.stack.count() - 1
            self._register_tabs(key, page)
        for key, _glyph, _label, page_cls in EXTRA_PAGES:
            page = page_cls(self)
            self.pages[key] = page
            self.stack.addWidget(page)
            self._nav_index[key] = self.stack.count() - 1

        nav_widget = QWidget()
        nav_widget.setObjectName("NavList")
        self.nav_widget = nav_widget
        nav_layout = QVBoxLayout(nav_widget)
        nav_layout.setContentsMargins(0, 0, 0, 8)
        nav_layout.setSpacing(0)

        def section(title: str) -> None:
            label = QLabel(title)
            label.setObjectName("NavSectionTitle")
            nav_layout.addWidget(label)

        def add(key: str) -> None:
            nav_layout.addWidget(self._nav_buttons[key])

        section("推荐")
        for key in ("discover", "podcast", "roam", "following"):
            add(key)
        charts = QPushButton("▲   精选")
        charts.setObjectName("Nav")
        charts.setCheckable(True)
        charts.setCursor(Qt.CursorShape.PointingHandCursor)
        charts.clicked.connect(lambda: self.show_page("charts"))
        self._extra_nav_buttons["charts"] = charts
        nav_layout.addWidget(charts)

        section("我的音乐")
        for key in ("liked", "history_stats", "favorites"):
            add(key)

        section("音乐库")
        for key in ("mv", "local", "local_mv", "transfer", "streaming"):
            add(key)

        section("工具")
        for key in ("advanced", "account", "settings"):
            add(key)

        self.created_section = self._make_playlist_section("创建的歌单")
        self.created_layout = self.created_section._body_layout
        self.created_section.hide()
        nav_layout.addWidget(self.created_section)

        self.collected_section = self._make_playlist_section("收藏的歌单")
        self.collected_layout = self.collected_section._body_layout
        self.collected_section.hide()
        nav_layout.addWidget(self.collected_section)

        nav_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setObjectName("NavScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(nav_widget)
        layout.addWidget(scroll, 1)

        footer = QWidget()
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(0, 4, 0, 8)
        footer_layout.setSpacing(0)
        self.theme_toggle = ThemeToggle()
        self.theme_toggle.setObjectName("ThemeToggle")
        self.theme_toggle.setText("主题")
        self.theme_toggle.setFixedHeight(32)
        self.theme_toggle.clicked.connect(self.toggle_theme)
        footer_layout.addWidget(self.theme_toggle)
        version = QLabel(f"NCM Studio v{VERSION}")
        version.setObjectName("SidebarFoot")
        footer_layout.addWidget(version)
        layout.addWidget(footer)

        if "discover" in self._nav_buttons:
            self._nav_buttons["discover"].setChecked(True)
        return sidebar

    # ------------------------------------------------------------ 主区域

    def _build_main_area(self) -> QWidget:
        area = QWidget()
        layout = QVBoxLayout(area)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.topbar = self._build_topbar()
        layout.addWidget(self.topbar)

        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(1)
        self.splitter.addWidget(self.stack)

        console = QWidget()
        console.setObjectName("ConsoleDock")
        console_layout = QVBoxLayout(console)
        console_layout.setContentsMargins(0, 0, 0, 0)
        console_layout.setSpacing(0)
        header = QWidget()
        header.setObjectName("ConsoleHead")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 7, 16, 7)
        self.console_title = QLabel("作业控制台")
        self.console_title.setObjectName("ConsoleTitle")
        self.console_hint = QLabel("尚无作业")
        self.console_hint.setObjectName("Hint")
        self.collapse_button = QPushButton("折叠")
        self.collapse_button.setObjectName("Ghost")
        self.collapse_button.setProperty("compact", "true")
        self.collapse_button.clicked.connect(self._toggle_console)
        header_layout.addWidget(self.console_title)
        header_layout.addWidget(self.console_hint)
        header_layout.addStretch(1)
        header_layout.addWidget(self.collapse_button)
        self.console_tabs = QTabWidget()
        self.console_tabs.setDocumentMode(True)
        self.console_tabs.currentChanged.connect(self._on_tab_changed)
        console_layout.addWidget(header)
        console_layout.addWidget(self.console_tabs, 1)
        self.console_dock = console
        self.splitter.addWidget(console)
        self.splitter.setSizes([560, 220])
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 1)
        self._console_collapsed = False
        self._set_console_visible(False)
        layout.addWidget(self.splitter, 1)

        self.playback_bar = RedesignedPlaybackBar(self)
        self.playback_bar.queueRequested.connect(self.toggle_queue_panel)
        self.playback_bar.playerRequested.connect(self.open_player_page)
        layout.addWidget(self.playback_bar)

        # 非导航页面：评论区、MV、详情和沉浸播放覆盖层
        self.comments_page = CommentsPage(self)
        self.comments_page.backRequested.connect(self.return_from_comments)
        self.stack.addWidget(self.comments_page)
        self.mv_player_page = MvPlayerPage(self)
        self.mv_player_page.backRequested.connect(self.return_from_mv)
        self.stack.addWidget(self.mv_player_page)
        self.detail_host = DetailHost(self)
        self.detail_host.emptied.connect(self._return_from_detail)
        self.stack.addWidget(self.detail_host)

        self.playback.set_local_provider(self.pages["liked"].local_path)
        self.playback.errorRaised.connect(self._on_playback_error)
        self.playback.playerExited.connect(self._on_player_exited)
        self.playback.sleepTimerFinished.connect(self.toast)

        self.player_page = PlayerPage(self)
        self.player_page.backRequested.connect(self.return_from_player)
        self.player_overlay = QWidget(self._central)
        self.player_overlay.setObjectName("ImmersiveOverlay")
        overlay_layout = QVBoxLayout(self.player_overlay)
        overlay_layout.setContentsMargins(0, 0, 0, 0)
        overlay_layout.setSpacing(0)
        overlay_layout.addWidget(self.player_page)
        self.player_overlay.hide()
        self._central.installEventFilter(self)
        return area

    def _build_topbar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("TopBar")
        bar.setFixedHeight(62)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(20, 0, 18, 0)
        layout.setSpacing(12)
        back = QPushButton("‹")
        back.setObjectName("TopIconButton")
        back.setFixedSize(32, 32)
        back.setCursor(Qt.CursorShape.PointingHandCursor)
        back.setToolTip("返回")
        back.clicked.connect(self._top_back)
        self.top_back_btn = back
        layout.addWidget(back)

        search = QFrame()
        search.setObjectName("TopSearch")
        search.setFixedWidth(300)
        search_layout = QHBoxLayout(search)
        search_layout.setContentsMargins(12, 0, 10, 0)
        search_layout.setSpacing(7)
        glyph = QLabel("⌕")
        glyph.setObjectName("TopSearchGlyph")
        search_layout.addWidget(glyph)
        search_layout.addWidget(self.quick_search, 1)
        layout.addWidget(search)
        layout.addStretch(1)

        settings = QPushButton("⚙")
        settings.setObjectName("TopIconButton")
        settings.setFixedSize(32, 32)
        settings.setCursor(Qt.CursorShape.PointingHandCursor)
        settings.setToolTip("设置")
        settings.clicked.connect(lambda: self.show_page("settings"))
        layout.addWidget(settings)

        self.profile_card = ProfileCard(self, compact=True)
        self.profile_card.clicked.connect(lambda: self.show_page("me"))
        layout.addWidget(self.profile_card)
        return bar

    # ------------------------------------------------------------ 侧边栏歌单

    def _make_playlist_section(self, title: str) -> QWidget:
        """创建一个可折叠的侧边栏歌单分组（标题按钮 + 列表内容）。"""
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = QPushButton(title)
        header.setObjectName("SidebarSectionHeader")
        header.setCursor(Qt.CursorShape.PointingHandCursor)
        header.setFlat(True)
        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        layout.addWidget(header)
        layout.addWidget(body)
        section._header = header          # type: ignore[attr-defined]
        section._body = body              # type: ignore[attr-defined]
        section._body_layout = body_layout  # type: ignore[attr-defined]
        section._title = title            # type: ignore[attr-defined]
        section._count = 0                # type: ignore[attr-defined]
        section._expanded = True          # type: ignore[attr-defined]
        header.clicked.connect(lambda _checked=False, sec=section: self._toggle_playlist_section(sec))
        return section

    def _refresh_playlist_section_header(self, section) -> None:
        arrow = "▾" if section._expanded else "▸"  # type: ignore[attr-defined]
        section._header.setText(  # type: ignore[attr-defined]
            f"{section._title} {section._count}  {arrow}")  # type: ignore[attr-defined]

    def _toggle_playlist_section(self, section) -> None:
        section._expanded = not section._expanded  # type: ignore[attr-defined]
        section._body.setVisible(section._expanded)  # type: ignore[attr-defined]
        self._refresh_playlist_section_header(section)

    def _show_initial_page(self) -> None:
        super()._show_initial_page()
        if not self.defer_page_loads:
            QTimer.singleShot(2200, self._load_sidebar_playlists)

    def _load_sidebar_playlists(self) -> None:
        if self._sidebar_playlists_loaded or not self.is_logged_in():
            return
        self._sidebar_playlists_loaded = True
        task = BackgroundTask(lambda: self.client.user_playlists(), parent=self)

        def done(playlists) -> None:
            self._populate_sidebar_playlists(list(playlists or []))

        task.done.connect(done)
        task.failed.connect(lambda _message: None)
        task.start()

    def _populate_sidebar_playlists(self, playlists) -> None:
        uid = getattr(self.client, "uid", 0) or 0
        created = [p for p in playlists if getattr(p, "creator_id", 0) == uid and not getattr(p, "subscribed", False)]
        collected = [p for p in playlists if p not in created]
        for section, title, items in (
            (self.created_section, "创建的歌单", created),
            (self.collected_section, "收藏的歌单", collected),
        ):
            layout = section._body_layout
            while layout.count():
                item = layout.takeAt(0)
                if item.widget() is not None:
                    item.widget().deleteLater()
            section._title = title
            section._count = len(items)
            self._refresh_playlist_section_header(section)
            if not items:
                section.hide()
                continue
            for playlist in items:
                row = _SidebarPlaylistRow(self, playlist)
                row.clicked.connect(lambda playlist_id: self.open_detail("playlist", int(playlist_id)))
                layout.addWidget(row)
            section._body.setVisible(section._expanded)
            section.show()

    # ------------------------------------------------------------ 导航与顶部栏

    def _search_from_topbar(self) -> None:
        text = self.quick_search.text().strip()
        if text:
            self.actions.search(text)
        else:
            self.show_page("search")

    def _top_back(self) -> None:
        if self.player_overlay.isVisible():
            self.return_from_player()
            return
        current = self.stack.currentWidget()
        if current is self.detail_host:
            self.detail_host.back()
            return
        if current is self.pages.get("search") or current is self.pages.get("charts") or current is self.pages.get("me"):
            self.show_page("discover")
            return
        self.show_page("discover")

    def _sync_extra_nav(self, key: str) -> None:
        for nav_key, button in self._extra_nav_buttons.items():
            button.setChecked(nav_key == key)

    def show_page(self, key: str) -> None:
        if self.player_overlay.isVisible():
            self._close_player_overlay()
        super().show_page(key)
        self._sync_extra_nav(key)
        self._sync_top_back()

    def _sync_top_back(self) -> None:
        # 顶部返回箭头始终可见；详情、搜索等页面才突出显示。
        self.top_back_btn.setEnabled(
            self.stack.currentWidget() is self.detail_host
            or self.stack.currentWidget() in (self.pages.get("search"), self.pages.get("charts"), self.pages.get("me"))
        )

    def open_detail(self, kind: str, item_id: int) -> None:
        if self.player_overlay.isVisible():
            self._close_player_overlay()
        super().open_detail(kind, item_id)
        self._sync_extra_nav("")
        self._sync_top_back()

    def _return_from_detail(self) -> None:
        super()._return_from_detail()
        self._sync_extra_nav("")
        self._sync_top_back()

    # ------------------------------------------------------------ 沉浸播放覆盖层

    def _apply_immersive_theme(self, active: bool) -> None:
        if active == self._immersive_active:
            return
        self._immersive_active = active
        if active:
            self._immersive_saved = (theme.LYRIC_UNSUNG, theme.LYRIC_SUNG, theme.TEXT_DIM)
            theme.LYRIC_UNSUNG = "#f5f5f7"
            theme.LYRIC_SUNG = "#ec4141"
            theme.TEXT_DIM = "#c3c3c8"
        elif self._immersive_saved is not None:
            theme.LYRIC_UNSUNG, theme.LYRIC_SUNG, theme.TEXT_DIM = self._immersive_saved
            self._immersive_saved = None
        self.player_page.update()
        refresh = getattr(self.player_page, "refresh_lyrics_theme", None)
        if callable(refresh):
            refresh()

    def open_player_page(self, queue: bool | None = None) -> None:
        current = self.stack.currentWidget()
        if current is self.mv_player_page:
            self.mv_player_page.stop()
        self._player_return_widget = current
        for key, page in self.pages.items():
            if page is current:
                self._last_page_key = key
                break
        self._nav_group.setExclusive(False)
        for button in self._nav_buttons.values():
            button.setChecked(False)
        self._nav_group.setExclusive(True)
        self._sync_extra_nav("")
        if queue is not None:
            self.player_page.set_queue_visible(queue)
        self._apply_immersive_theme(True)
        self.statusBar().hide()
        self.player_overlay.setGeometry(self._central.rect())
        self.player_overlay.show()
        self.player_overlay.raise_()
        hook = getattr(self.player_page, "on_show", None)
        if callable(hook) and not self.defer_page_loads:
            try:
                hook()
            except RuntimeError:
                pass

    def _close_player_overlay(self) -> None:
        if not self.player_overlay.isVisible():
            return
        self.player_overlay.hide()
        self.statusBar().show()
        self._apply_immersive_theme(False)

    def return_from_player(self) -> None:
        self._close_player_overlay()
        widget = self._player_return_widget
        if (widget is not None and widget is not self.player_page
                and self.stack.indexOf(widget) >= 0):
            self.stack.setCurrentWidget(widget)
            if widget is self.detail_host:
                self._nav_group.setExclusive(False)
                for button in self._nav_buttons.values():
                    button.setChecked(False)
                self._nav_group.setExclusive(True)
                self._sync_extra_nav("")
                self.detail_host.on_show()
                self._sync_top_back()
                return
            for key, page in self.pages.items():
                if page is widget:
                    button = self._nav_buttons.get(PAGE_NAV.get(key, key))
                    if button is not None:
                        button.setChecked(True)
                    self._last_page_key = key
                    self._sync_extra_nav(key)
                    hook = getattr(page, "on_show", None)
                    if callable(hook) and not self.defer_page_loads:
                        try:
                            hook()
                        except RuntimeError:
                            pass
                    self._sync_top_back()
                    return
        self.show_page(self._last_page_key or "discover")

    def toggle_queue_panel(self) -> None:
        if self.player_overlay.isVisible() and self.player_page.queue_visible:
            self.player_page.set_queue_visible(False)
            return
        self.open_player_page(queue=True)

    def open_comments(self, song) -> None:
        if self.player_overlay.isVisible():
            self._close_player_overlay()
        super().open_comments(song)
        self._sync_top_back()

    def open_mv_comments(self, mv) -> None:
        if self.player_overlay.isVisible():
            self._close_player_overlay()
        super().open_mv_comments(mv)
        self._sync_top_back()

    def open_mv(self, mv, url: str) -> None:
        if self.player_overlay.isVisible():
            self._close_player_overlay()
        super().open_mv(mv, url)
        self._sync_top_back()

    def open_local_mv(self, song) -> None:
        if self.player_overlay.isVisible():
            self._close_player_overlay()
        super().open_local_mv(song)
        self._sync_top_back()

    def return_from_comments(self) -> None:
        super().return_from_comments()
        self._sync_top_back()

    def return_from_mv(self) -> None:
        super().return_from_mv()
        self._sync_top_back()

    def _refresh_theme_dependents(self) -> None:
        super()._refresh_theme_dependents()
        if self.player_overlay.isVisible():
            self._immersive_active = False
            self._apply_immersive_theme(True)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is getattr(self, "_central", None) and event.type() == QEvent.Type.Resize:
            if hasattr(self, "player_overlay"):
                self.player_overlay.setGeometry(self._central.rect())
                if self.player_overlay.isVisible():
                    self.player_overlay.raise_()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "player_overlay") and hasattr(self, "_central"):
            self.player_overlay.setGeometry(self._central.rect())
            if self.player_overlay.isVisible():
                self.player_overlay.raise_()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        modifiers = event.modifiers()
        if self.player_overlay.isVisible():
            if key == Qt.Key.Key_Escape:
                self.return_from_player()
                event.accept()
                return
            if modifiers == Qt.KeyboardModifier.NoModifier and key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                delta = -5.0 if key == Qt.Key.Key_Left else 5.0
                self.playback.seek(max(0.0, self.playback.position + delta))
                event.accept()
                return
        super().keyPressEvent(event)
