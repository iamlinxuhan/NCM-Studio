"""NCM Studio 界面视觉系统：网易云式浅色工作台与深色沉浸页。

所有颜色 token 同时挂到模块级名字上，供 QSS 与自绘控件共用；切换主题时
只需要重新生成样式表并让自绘控件刷新。
"""
from __future__ import annotations

from functools import lru_cache
from string import Template

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QWidget

LIGHT = {
    "BG": "#f6f6f7", "BG_DEEP": "#ffffff", "PANEL": "#ffffff", "PANEL_ALT": "#f7f7f8",
    "PANEL_HI": "#efeff1", "BORDER": "#e8e8ea", "BORDER_HI": "#d6d6da",
    "CYAN": "#ec4141", "CYAN_SOFT": "#f26a6a", "PURPLE": "#ec4141",
    "GREEN": "#2ba471", "AMBER": "#d78a16", "RED": "#e34d4d",
    "MV_GREEN": "#3aa678", "MV_GREEN_BRIGHT": "#5cc494",
    "TEXT": "#242427", "TEXT_DIM": "#74747c", "TEXT_MUTE": "#a7a7ae",
    "LYRIC_UNSUNG": "#8b8b92", "LYRIC_SUNG": "#d73535",
    "LYRIC_CURTAIN_BAND": 0.8,
    "CONSOLE_BG": "#17171a", "CONSOLE_TEXT": "#d7d7dc", "CONSOLE_DIM": "#888890",
    "CONSOLE_CYAN": "#f18a8a", "CONSOLE_GREEN": "#62d69a", "CONSOLE_AMBER": "#e9bd68",
    "CONSOLE_RED": "#ff7777", "CONSOLE_PURPLE": "#d79a9a",
    "SUN_COLOR": "#c58900", "MOON_COLOR": "#66666d",
    "CYAN_WASH": "rgba(236,65,65,18)", "CYAN_WASH_STRONG": "rgba(236,65,65,34)",
    "GREEN_WASH": "rgba(43,164,113,20)", "GREEN_EDGE": "rgba(43,164,113,110)",
    "AMBER_WASH": "rgba(215,138,22,20)", "AMBER_EDGE": "rgba(215,138,22,115)",
    "RED_WASH": "rgba(227,77,77,22)", "RED_WASH_STRONG": "rgba(227,77,77,42)",
    "RED_EDGE": "rgba(227,77,77,150)", "TEXT_MUTE_WASH": "rgba(167,167,174,18)",
    "CYAN_HOVER": "#f25555", "PURPLE_HOVER": "#f25555",
    "CYAN_DEEP": "#c93030", "PURPLE_DEEP": "#c93030", "ACCENT_ON": "#ffffff",
}

DARK = {
    "BG": "#19191b", "BG_DEEP": "#141416", "PANEL": "#222225", "PANEL_ALT": "#2b2b2f",
    "PANEL_HI": "#343438", "BORDER": "#343438", "BORDER_HI": "#4c4c53",
    "CYAN": "#ec4141", "CYAN_SOFT": "#f18a8a", "PURPLE": "#ec4141",
    "GREEN": "#57c78c", "AMBER": "#e2a43b", "RED": "#f05a5a",
    "MV_GREEN": "#55b889", "MV_GREEN_BRIGHT": "#7ed3a5",
    "TEXT": "#f4f4f6", "TEXT_DIM": "#b7b7bd", "TEXT_MUTE": "#7b7b83",
    "LYRIC_UNSUNG": "#b7b7bd", "LYRIC_SUNG": "#f05a5a",
    "LYRIC_CURTAIN_BAND": 0.8,
    "CONSOLE_BG": "#0f0f11", "CONSOLE_TEXT": "#d3d3d8", "CONSOLE_DIM": "#88888f",
    "CONSOLE_CYAN": "#f18a8a", "CONSOLE_GREEN": "#62d69a", "CONSOLE_AMBER": "#e9bd68",
    "CONSOLE_RED": "#ff7777", "CONSOLE_PURPLE": "#d79a9a",
    "SUN_COLOR": "#f2c14e", "MOON_COLOR": "#f5f5f7",
    "CYAN_WASH": "rgba(236,65,65,28)", "CYAN_WASH_STRONG": "rgba(236,65,65,48)",
    "GREEN_WASH": "rgba(87,199,140,24)", "GREEN_EDGE": "rgba(87,199,140,130)",
    "AMBER_WASH": "rgba(226,164,59,24)", "AMBER_EDGE": "rgba(226,164,59,130)",
    "RED_WASH": "rgba(240,90,90,36)", "RED_WASH_STRONG": "rgba(240,90,90,70)",
    "RED_EDGE": "rgba(240,90,90,180)", "TEXT_MUTE_WASH": "rgba(123,123,131,22)",
    "CYAN_HOVER": "#f15a5a", "PURPLE_HOVER": "#f15a5a",
    "CYAN_DEEP": "#c82f2f", "PURPLE_DEEP": "#c82f2f", "ACCENT_ON": "#ffffff",
}

PALETTES = {"light": LIGHT, "dark": DARK}
_current = "light"
TOKENS = tuple(LIGHT)


def _sync_tokens(name: str) -> None:
    globals().update(PALETTES[name])


def normalize_theme(name: object) -> str:
    value = str(name or "").strip().lower()
    return value if value in PALETTES else "light"


def current_theme() -> str:
    return _current


def is_dark() -> bool:
    return _current == "dark"


def set_theme(name: str) -> str:
    global _current
    _current = normalize_theme(name)
    _sync_tokens(_current)
    return _current


_sync_tokens(_current)

_UI_CANDIDATES = ("Noto Sans CJK SC", "Source Han Sans SC", "Microsoft YaHei", "PingFang SC", "Inter", "Segoe UI", "DejaVu Sans", "Sans Serif")
_MONO_CANDIDATES = ("JetBrains Mono", "Cascadia Mono", "Fira Code", "Hack", "Source Code Pro", "Menlo", "DejaVu Sans Mono", "Consolas", "Monospace")


@lru_cache(maxsize=2)
def resolve_family(candidates: tuple[str, ...], fallback: str) -> str:
    try:
        from PySide6.QtGui import QFontDatabase
        installed = set(QFontDatabase.families())
    except Exception:
        return fallback
    return next((item for item in candidates if item in installed), fallback)


def ui_family() -> str:
    return resolve_family(_UI_CANDIDATES, "sans-serif")


def mono_family() -> str:
    return resolve_family(_MONO_CANDIDATES, "monospace")


@lru_cache(maxsize=4)
def font_css(family: str) -> str:
    return f'"{family}"' if " " in family else family


@lru_cache(maxsize=64)
def safe_glyph(char: str, fallback: str = "") -> str:
    from PySide6.QtGui import QFont, QFontMetrics
    return char if QFontMetrics(QFont(ui_family())).inFont(char[0]) else fallback


_QSS = Template(r'''
* { outline: none; }
QWidget { background: transparent; color: $TEXT; font-size: 13px; }
QMainWindow, QDialog { background: $BG; }
QToolTip { background: $PANEL; color: $TEXT; border: 1px solid $BORDER_HI; padding: 6px 9px; }

/* 侧边栏 */
QWidget#Sidebar { background: $BG_DEEP; border-right: 1px solid $BORDER; }
QWidget#SidebarBrand { background: transparent; }
QLabel#SidebarLogo { background: transparent; border: none; border-radius: 7px; }
QFrame#SidebarPlaylist { background: transparent; border-radius: 6px; }
QFrame#SidebarPlaylist:hover { background: $PANEL_HI; }
QLabel#SidebarPlaylistName { color: $TEXT_DIM; font-size: 12px; }
QLabel#BrandTitle { color: $TEXT; font-size: 20px; font-weight: 700; letter-spacing: 0; }
QLabel#BrandSub { color: $TEXT_MUTE; font-size: 10px; letter-spacing: 1px; }
QPushButton#Nav { text-align: left; padding: 6px 14px; margin: 1px 8px; border: none; border-radius: 8px; background: transparent; color: $TEXT_DIM; font-size: 13px; }
QPushButton#Nav:hover { background: $PANEL_HI; color: $TEXT; }
QPushButton#Nav:checked { background: $CYAN; color: #ffffff; font-weight: 600; }
QPushButton#Nav:disabled { color: $TEXT_MUTE; }
QPushButton#NavCompact { text-align: left; padding: 5px 13px; margin: 1px 8px; border: none; border-radius: 7px; background: transparent; color: $TEXT_DIM; font-size: 12px; }
QPushButton#NavCompact:hover { background: $PANEL_HI; color: $TEXT; }
QPushButton#NavCompact:checked { background: $CYAN; color: #ffffff; font-weight: 600; }
QLabel#NavSectionTitle { color: $TEXT_MUTE; font-size: 10px; padding: 7px 17px 1px 17px; }
QPushButton#SidebarSectionHeader { text-align: left; background: transparent; border: none; color: $TEXT_MUTE; font-size: 10px; padding: 7px 17px 1px 17px; }
QPushButton#SidebarSectionHeader:hover { color: $TEXT_DIM; }
QScrollArea#NavScroll, QWidget#NavList { background: transparent; border: none; }
QWidget#NavSeparatorHolder { background: transparent; }
QFrame#NavSeparator { background: $BORDER; border: none; }
QPushButton#SidebarPlaylist { text-align: left; background: transparent; border: none; border-radius: 7px; padding: 6px 12px; color: $TEXT_DIM; font-size: 12px; }
QPushButton#SidebarPlaylist:hover { background: $PANEL_HI; color: $TEXT; }
QLabel#SidebarFoot { color: $TEXT_MUTE; font-size: 10px; padding: 8px 18px 10px 18px; }
QPushButton#ThemeToggle { text-align: left; background: transparent; border: none; border-radius: 7px; padding: 8px 14px; margin: 2px 10px; color: $TEXT_DIM; font-size: 12px; }
QPushButton#ThemeToggle:hover { background: $PANEL_HI; color: $TEXT; }

/* 顶部栏 */
QWidget#TopBar { background: $BG_DEEP; border-bottom: 1px solid $BORDER; }
QPushButton#TopIconButton { background: transparent; border: 1px solid transparent; border-radius: 16px; color: $TEXT_DIM; font-size: 16px; padding: 0; }
QPushButton#TopIconButton:hover { background: $PANEL_HI; border-color: $BORDER; color: $TEXT; }
QFrame#TopSearch { background: $PANEL_ALT; border: 1px solid $BORDER; border-radius: 17px; }
QFrame#TopSearch:focus-within, QFrame#TopSearch:hover { border-color: $BORDER_HI; background: $PANEL; }
QFrame#TopSearch QLineEdit { background: transparent; border: none; padding: 0 4px; min-height: 24px; color: $TEXT; }
QFrame#TopSearch QLineEdit:focus { border: none; }
QLabel#TopSearchGlyph { color: $TEXT_MUTE; font-size: 15px; }
QFrame#ProfileCard { background: transparent; border: none; border-radius: 8px; }
QFrame#ProfileCard:hover { background: $PANEL_HI; }
QFrame#ProfileCard[compact="false"] { background: $PANEL; border: 1px solid $BORDER; border-radius: 10px; }
QLabel#ProfileName { color: $TEXT; font-weight: 600; font-size: 12px; }
QLabel#ProfileMeta { color: $TEXT_MUTE; font-size: 10px; }
QLabel#ProfileExtra { color: $TEXT_DIM; font-size: 12px; }

/* 通用 */
QLabel#PageTitle { color: $TEXT; font-size: 24px; font-weight: 700; }
QLabel#PageSubtitle { color: $TEXT_DIM; font-size: 13px; }
QLabel#Greeting { color: $TEXT; font-size: 15px; font-weight: 600; }
QLabel#Hint { color: $TEXT_MUTE; font-size: 11px; }
QLabel#FieldLabel { color: $TEXT_DIM; font-size: 12px; }
QFrame#HLine { background: $BORDER; max-height: 1px; border: none; }
QLabel#SectionTitle { color: $TEXT; font-size: 17px; font-weight: 700; padding: 8px 0 2px 0; }
QFrame#Card { background: $PANEL; border: 1px solid $BORDER; border-radius: 10px; }
QFrame#Card[accent="true"] { border-color: $BORDER; }
QLabel#CardTitle { color: $TEXT; font-size: 14px; font-weight: 600; }
QLabel#CardSubtitle { color: $TEXT_DIM; font-size: 12px; }

/* 首页 */
QFrame#DiscoverHero { background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #d84a4a, stop:0.55 #ec4141, stop:1 #b8333b); border: none; border-radius: 10px; }
QLabel#HeroKicker { color: rgba(255,255,255,180); font-size: 11px; font-weight: 600; }
QLabel#HeroTitle { color: #ffffff; font-size: 20px; font-weight: 700; }
QLabel#HeroSubtitle { color: rgba(255,255,255,190); font-size: 12px; }
QLabel#HeroCover { border-radius: 8px; }
QFrame#RecentPanel { background: $PANEL; border: 1px solid $BORDER; border-radius: 10px; }
QLabel#RecentTitle { color: $TEXT; font-size: 19px; font-weight: 700; }
QFrame#NightScene { background: #101c24; border: none; border-radius: 10px; }
QLabel#NightSceneTitle { color: #ffffff; font-size: 17px; font-weight: 700; }
QLabel#NightSceneNote { color: rgba(255,255,255,170); font-size: 11px; }
QFrame#RecentCard { background: transparent; border: none; border-radius: 8px; }
QFrame#RecentCard:hover { background: $PANEL_HI; }
QFrame#RecommendationCard { background: transparent; border: none; border-radius: 9px; }
QLabel#RecommendationCover { border-radius: 8px; }
QLabel#RecommendationTitle { color: #ffffff; font-size: 12px; font-weight: 600; padding: 6px 9px; background: rgba(0,0,0,120); border-bottom-left-radius: 8px; border-bottom-right-radius: 8px; }
QFrame#CoverCard { background: transparent; border: 1px solid transparent; border-radius: 8px; }
QFrame#CoverCard:hover { background: $PANEL; border-color: $BORDER; }
QLabel#CoverTitle { color: $TEXT; font-size: 13px; font-weight: 500; }
QLabel#CoverSubtitle { color: $TEXT_MUTE; font-size: 11px; }
QLabel#CoverBadge { color: #ffffff; background: rgba(0,0,0,115); border-radius: 8px; padding: 2px 6px; font-size: 10px; }
QLabel#CoverCardTitle { color: $TEXT; font-size: 13px; }
QLabel#CoverPlayCount { color: #ffffff; font-size: 10px; }

/* 按钮与输入 */
QPushButton#Accent { background: $CYAN; color: $ACCENT_ON; font-weight: 600; border: none; border-radius: 17px; padding: 8px 24px; }
QPushButton#Accent:hover { background: $CYAN_HOVER; }
QPushButton#Accent:pressed { background: $CYAN_DEEP; }
QPushButton#Accent:disabled { background: $PANEL_HI; color: $TEXT_MUTE; }
QPushButton#Ghost { background: $PANEL; color: $TEXT; border: 1px solid $BORDER; border-radius: 16px; padding: 7px 16px; }
QPushButton#Ghost:hover { background: $PANEL_HI; border-color: $BORDER_HI; color: $CYAN; }
QPushButton#Ghost:pressed { background: $PANEL_ALT; }
QPushButton#Ghost:disabled { color: $TEXT_MUTE; border-color: $BORDER; background: $PANEL; }
QPushButton#Ghost[compact="true"] { padding: 5px 12px; font-size: 12px; }
QPushButton#Ghost[transport="flat"] { padding: 0; border: none; background: transparent; border-radius: 18px; }
QPushButton#Ghost[transport="flat"]:hover { background: $PANEL_HI; }
QPushButton#PlayButton { background: $CYAN; border: none; border-radius: 20px; padding: 0; }
QPushButton#PlayButton:hover { background: $CYAN_HOVER; }
QPushButton#PlayButton:pressed { background: $CYAN_DEEP; }
QPushButton#PlayButton:disabled { background: $PANEL_HI; }
QPushButton#Danger { background: transparent; color: $RED; border: 1px solid $RED; border-radius: 16px; padding: 7px 16px; }
QPushButton#Danger:hover { background: $RED_WASH; }
QPushButton#TabButton { background: transparent; color: $TEXT_DIM; border: none; border-bottom: 2px solid transparent; padding: 9px 4px; margin-right: 22px; font-size: 14px; }
QPushButton#TabButton:hover { color: $TEXT; }
QPushButton#TabButton:checked { color: $TEXT; font-weight: 700; border-bottom-color: $CYAN; }
QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox { background: $PANEL_ALT; color: $TEXT; border: 1px solid $BORDER; border-radius: 6px; padding: 7px 10px; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: $BORDER_HI; }
QLineEdit:disabled, QPlainTextEdit:disabled { color: $TEXT_MUTE; background: $PANEL; }
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView { background: $PANEL; color: $TEXT; border: 1px solid $BORDER_HI; selection-background-color: $CYAN_WASH_STRONG; selection-color: $CYAN; }
QCheckBox { color: $TEXT; spacing: 9px; }
QCheckBox::indicator { width: 36px; height: 19px; border-radius: 10px; background: $PANEL_ALT; border: 1px solid $BORDER_HI; }
QCheckBox::indicator:checked { background: $CYAN; border-color: $CYAN; }
QRadioButton { color: $TEXT; spacing: 8px; }
QRadioButton::indicator { width: 15px; height: 15px; border-radius: 8px; background: $PANEL_ALT; border: 1px solid $BORDER_HI; }
QRadioButton::indicator:checked { background: $CYAN; border: 4px solid $PANEL; }

/* 滚动条 */
QScrollBar:vertical { background: transparent; width: 8px; margin: 2px; }
QScrollBar::handle:vertical { background: $BORDER_HI; border-radius: 4px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: $TEXT_MUTE; }
QScrollBar:horizontal { background: transparent; height: 8px; margin: 2px; }
QScrollBar::handle:horizontal { background: $BORDER_HI; border-radius: 4px; min-width: 28px; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; border: none; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QScrollArea { border: none; background: transparent; }

/* 标签页 / 列表 / 表格 */
QTabWidget::pane { border: none; background: transparent; }
QTabBar::tab { background: transparent; color: $TEXT_DIM; border: none; border-bottom: 2px solid transparent; padding: 8px 4px; margin-right: 22px; }
QTabBar::tab:hover { color: $TEXT; }
QTabBar::tab:selected { color: $TEXT; border-bottom-color: $CYAN; font-weight: 700; }
QListWidget, QListView, QTreeWidget { background: transparent; color: $TEXT; border: none; padding: 0; }
QListWidget::item, QListView::item { padding: 7px 8px; border-radius: 6px; }
QListWidget::item:selected, QListView::item:selected { background: $CYAN_WASH_STRONG; color: $TEXT; }
QListWidget::item:hover, QListView::item:hover { background: $PANEL_HI; }
QTableView, QTableWidget { background: transparent; alternate-background-color: transparent; color: $TEXT; border: none; gridline-color: transparent; selection-background-color: transparent; selection-color: $TEXT; outline: none; }
QTableView::item { padding: 4px 8px; border: none; }
QHeaderView::section { background: transparent; color: $TEXT_MUTE; border: none; border-bottom: 1px solid $BORDER; padding: 7px 8px; font-size: 11px; font-weight: 500; }
QTableCornerButton::section { background: transparent; border: none; }

/* 收藏 / 账号 / 设置等旧组件兼容 */
QFrame#SearchPill { background: $PANEL_ALT; border: 1px solid $BORDER; border-radius: 18px; }
QFrame#SearchPill:hover { border-color: $BORDER_HI; }
QFrame#SearchPill QLineEdit { background: transparent; border: none; padding: 0; }
QLabel#SearchGlyph { color: $TEXT_MUTE; font-size: 16px; }
QFrame#QuickTile { background: $PANEL; border: 1px solid $BORDER; border-radius: 9px; }
QFrame#QuickTile:hover { background: $PANEL_HI; border-color: $BORDER_HI; }
QLabel#QuickIcon { background: $CYAN_WASH; color: $CYAN; border-radius: 8px; font-size: 16px; font-weight: 700; }
QLabel#QuickTitle { color: $TEXT; font-weight: 600; }
QLabel#QuickSub { color: $TEXT_MUTE; font-size: 11px; }
QLabel#VipBadge { color: #ffffff; background: $CYAN; border-radius: 7px; padding: 0 6px; font-size: 10px; font-weight: 600; }
QLabel#LevelBadge { color: $TEXT_DIM; background: $PANEL_HI; border-radius: 7px; padding: 0 6px; font-size: 10px; }
QLabel#StatValue { color: $TEXT; font-size: 23px; font-weight: 700; }
QLabel#StatCaption { color: $TEXT_DIM; font-size: 12px; }
QLabel#UserMeta { color: $TEXT_DIM; font-size: 14px; }
QLabel#UserSignature { color: $TEXT_MUTE; font-size: 13px; }
QLabel#UserName { color: $TEXT; font-size: 26px; font-weight: 700; }
QLabel#UserCount { color: $TEXT_DIM; font-size: 17px; }
QLabel#QrPlaceholder { color: $TEXT_DIM; font-size: 12px; border: 1px dashed $BORDER_HI; border-radius: 8px; }
QFrame#DetailBar { background: transparent; border: none; }

/* 歌单详情 */
QWidget#CollectionPage { background: transparent; }
QFrame#CollectionHeader { background: transparent; }
QLabel#CollectionTitle { color: $TEXT; font-size: 27px; font-weight: 700; }
QLabel#CollectionMeta { color: $TEXT_DIM; font-size: 12px; }
QLabel#CollectionDescription { color: $TEXT_DIM; font-size: 12px; }
QLabel#CollectionBadge { color: $CYAN; font-size: 12px; font-weight: 600; }
QLabel#CollectionCreatorAvatar { border-radius: 14px; }
QWidget#CollectionTabBar { background: transparent; }

/* 播放条（普通页面） */
QWidget#PlaybackBar { background: $BG_DEEP; border-top: 1px solid $BORDER; }
QLabel#NowPlayingTitle { color: $TEXT; font-size: 13px; font-weight: 600; }
QLabel#NowPlayingArtist, QLabel#PlaybackTime { color: $TEXT_DIM; font-size: 11px; }
QWidget#NowPlaying { background: transparent; border-radius: 8px; }
QWidget#NowPlaying:hover { background: $PANEL_HI; }
QWidget#VolumePopup { background: $PANEL; border: 1px solid $BORDER_HI; border-radius: 8px; }
QLabel#VolumeValue { color: $TEXT_DIM; font-size: 11px; }
QSlider::groove:horizontal { height: 4px; background: $BORDER; border-radius: 2px; }
QSlider::sub-page:horizontal { background: $CYAN; border-radius: 2px; }
QSlider::add-page:horizontal { background: $BORDER; border-radius: 2px; }
QSlider::handle:horizontal { background: $CYAN; width: 12px; height: 12px; margin: -5px 0; border-radius: 6px; }
QSlider::handle:horizontal:hover { background: $CYAN_HOVER; }
QSlider::handle:horizontal:disabled { background: $BORDER_HI; }

/* 沉浸播放 */
QWidget#ImmersiveOverlay { background: #1b1215; }
QWidget#PlayerPage { background: transparent; }
QPushButton#PlayerBack { background: rgba(255,255,255,24); border: 1px solid rgba(255,255,255,28); border-radius: 18px; color: #ffffff; font-size: 20px; padding: 0; }
QPushButton#PlayerBack:hover { background: rgba(255,255,255,46); }
QPushButton#PlayerPill { background: transparent; color: rgba(255,255,255,175); border: none; border-radius: 0; padding: 6px 6px; margin-right: 8px; font-size: 12px; }
QPushButton#PlayerPill:hover { background: transparent; color: #ffffff; }
QPushButton#PlayerPill:checked { background: transparent; color: #ffffff; font-weight: 600; border-bottom: 1px solid rgba(255,255,255,180); }
QLabel#PlayerTitle { color: #ffffff; font-size: 25px; font-weight: 700; }
QLabel#PlayerArtist { color: rgba(255,255,255,180); font-size: 13px; }
QLabel#PlayerMeta { color: rgba(255,255,255,125); font-size: 12px; }
QLabel#PlayerState, QLabel#PlayerQuality { color: rgba(255,255,255,120); font-size: 11px; }
QLabel#LyricPanelTitle { color: #ffffff; font-size: 15px; font-weight: 700; }
QScrollArea#LyricsArea, QWidget#LyricsBody { background: transparent; border: none; }
QLabel#ImmersiveLyricLine { color: rgba(255,255,255,105); font-size: 15px; padding: 3px 6px; }
QLabel#LyricLine { color: rgba(255,255,255,115); font-size: 15px; padding: 3px 6px; }
QLabel#LyricLine[current="true"] { color: rgba(255,255,255,235); font-size: 19px; font-weight: 700; }
QLabel#LyricLine[translation="true"] { color: rgba(255,255,255,95); font-size: 12px; }
QLabel#ImmersiveLyricLine[current="true"] { color: rgba(255,255,255,230); font-size: 19px; font-weight: 700; }
QLabel#ImmersiveLyricLine[translation="true"] { color: rgba(255,255,255,85); font-size: 12px; }
QFrame#QueueDrawer { background: rgba(0,0,0,80); border: 1px solid rgba(255,255,255,22); border-radius: 10px; }
QLabel#QueueDrawerTitle { color: #ffffff; font-size: 15px; font-weight: 700; }
QListView#QueueList { background: transparent; color: rgba(255,255,255,190); border: none; }
QWidget#ImmersivePlaybackBar { background: transparent; border-top: 1px solid rgba(255,255,255,20); }
QWidget#ImmersivePlaybackBar QLabel#NowPlayingTitle { color: #ffffff; }
QWidget#ImmersivePlaybackBar QLabel#NowPlayingArtist, QWidget#ImmersivePlaybackBar QLabel#PlaybackTime { color: rgba(255,255,255,145); }
QWidget#ImmersivePlaybackBar QPushButton#Ghost[transport="flat"]:hover { background: rgba(255,255,255,28); }
QWidget#ImmersivePlaybackBar QSlider::groove:horizontal { background: rgba(255,255,255,45); }
QWidget#ImmersivePlaybackBar QSlider::add-page:horizontal { background: rgba(255,255,255,45); }
QWidget#ImmersivePlaybackBar QSlider::sub-page:horizontal { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #ffb38a, stop:0.55 #ff7a6a, stop:1 #ffffff); border-radius: 2px; }
QWidget#ImmersivePlaybackBar QSlider::handle:horizontal { background: #ffffff; border: 2px solid #ec4141; width: 12px; height: 12px; margin: -5px 0; border-radius: 7px; }

/* 控制台 / 旧对话框 */
QPlainTextEdit#Console { background: $CONSOLE_BG; color: $CONSOLE_TEXT; border: none; padding: 8px 10px; font-family: $MONO; font-size: 12px; }
QWidget#ConsoleHead, QWidget#ConsoleDock { background: $PANEL; border-top: 1px solid $BORDER; border-bottom: 1px solid $BORDER; }
QLabel#ConsoleTitle { color: $TEXT_DIM; font-size: 11px; letter-spacing: 1px; }
QLineEdit#StdinBar { background: $CONSOLE_BG; border: 1px solid $BORDER_HI; border-radius: 4px; font-family: $MONO; }
QLabel#Chip { border-radius: 9px; padding: 3px 10px; font-size: 11px; font-weight: 600; }
QLabel#Chip[state="on"] { background: $GREEN_WASH; color: $GREEN; border: 1px solid $GREEN_EDGE; }
QLabel#Chip[state="off"] { background: $TEXT_MUTE_WASH; color: $TEXT_DIM; border: 1px solid $BORDER_HI; }
QLabel#Chip[state="warn"] { background: $AMBER_WASH; color: $AMBER; border: 1px solid $AMBER_EDGE; }
QMenu { background: $PANEL; color: $TEXT; border: 1px solid $BORDER_HI; padding: 5px; }
QMenu::item { padding: 7px 22px 7px 14px; border-radius: 4px; }
QMenu::item:selected { background: $PANEL_HI; color: $CYAN; }
QMenu::separator { height: 1px; background: $BORDER; margin: 5px 8px; }
QSplitter::handle { background: transparent; }
QSplitter::handle:hover { background: $BORDER_HI; }
QProgressBar { background: $PANEL_ALT; border: 1px solid $BORDER; border-radius: 4px; height: 8px; color: transparent; }
QProgressBar::chunk { background: $CYAN; border-radius: 4px; }
QStatusBar { background: $BG_DEEP; color: $TEXT_DIM; border-top: 1px solid $BORDER; }
QStatusBar::item { border: none; }
''')


def stylesheet() -> str:
    values = {name: globals()[name] for name in TOKENS}
    values["MONO"] = font_css(mono_family())
    return _QSS.substitute(values)


def apply_theme(app, name: str | None = None) -> str:
    from PySide6.QtGui import QFont, QPalette
    if name is not None:
        set_theme(name)
    app.setStyleSheet(stylesheet())
    app.setFont(QFont(ui_family(), 10))
    palette = app.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor(globals()["BG"]))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(globals()["TEXT"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(globals()["PANEL"]))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(globals()["PANEL_ALT"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(globals()["TEXT"]))
    palette.setColor(QPalette.ColorRole.Button, QColor(globals()["PANEL"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(globals()["TEXT"]))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(globals()["PANEL"]))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(globals()["TEXT"]))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(globals()["TEXT_MUTE"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(globals()["CYAN"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.Link, QColor(globals()["CYAN"]))
    app.setPalette(palette)
    for widget in app.allWidgets():
        try:
            widget.update()
        except RuntimeError:
            pass
    return current_theme()


def glow(widget: QWidget, color: str | None = None, blur: int = 14, alpha: int = 45):
    effect = QGraphicsDropShadowEffect(widget)
    tint = QColor(color or globals()["CYAN"])
    tint.setAlpha(alpha)
    effect.setColor(tint)
    effect.setBlurRadius(blur)
    effect.setOffset(0, 2)
    widget.setGraphicsEffect(effect)
    return effect
