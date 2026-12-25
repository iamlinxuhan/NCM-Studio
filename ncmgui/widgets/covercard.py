"""封面卡片与响应式网格（网易云推荐卡片风格）。"""
from __future__ import annotations

from typing import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFontMetrics, QPixmap
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ..images import placeholder, rounded

COVER_SIZE = 160


class CoverCard(QFrame):
    """封面 + 标题 + 可选播放量角标。"""

    clicked = Signal(object)
    contextRequested = Signal(object, object)

    def __init__(self, store, key: str, title: str, subtitle: str = "", payload=None,
                 *, parent=None, round_cover: bool = False, cover_size: int = COVER_SIZE) -> None:
        super().__init__(parent)
        self.setObjectName("CoverCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._context_menu)
        self._store = store
        self._key = str(key)
        self._payload = payload
        self._round = bool(round_cover)
        self._full_title = title or ""
        self._full_subtitle = subtitle or ""
        self._badge_text = ""
        self.setFixedWidth(max(112, int(cover_size) + 10))
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 8)
        layout.setSpacing(6)

        self.cover = QLabel(self)
        self.cover.setFixedSize(cover_size, cover_size)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.cover)

        self.badge = QLabel(self.cover)
        self.badge.setObjectName("CoverBadge")
        self.badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.hide()

        self.title_label = QLabel()
        self.title_label.setObjectName("CoverTitle")
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)

        self.subtitle_label = QLabel()
        self.subtitle_label.setObjectName("CoverSubtitle")
        layout.addWidget(self.subtitle_label)

        self._reset_cover()
        self._apply_text()
        self.setToolTip("\n".join(x for x in (self._full_title, self._full_subtitle) if x))
        if store is not None:
            store.imageReady.connect(self._on_image)
            cached = store.request(self._key, "")
            if cached is not None:
                self._set_pixmap(cached)

    def _reset_cover(self) -> None:
        self.cover.setPixmap(placeholder(self.cover.width()))

    def set_content(self, key: str, title: str, subtitle: str = "", payload=None,
                    url: str = "", badge: str = "") -> None:
        self._key = str(key)
        self._payload = payload
        self._full_title = title or ""
        self._full_subtitle = subtitle or ""
        self._badge_text = str(badge or "")
        self._apply_badge()
        self._apply_text()
        self._reset_cover()
        if self._store is not None:
            cached = self._store.request(self._key, url)
            if cached is not None:
                self._set_pixmap(cached)

    def _apply_badge(self) -> None:
        if self._badge_text:
            self.badge.setText(self._badge_text)
            self.badge.adjustSize()
            self.badge.move(self.cover.width() - self.badge.width() - 7, 7)
            self.badge.show()
            self.badge.raise_()
        else:
            self.badge.hide()

    def _apply_text(self) -> None:
        width = max(60, self.width() - 10)
        metrics = QFontMetrics(self.title_label.font())
        self.title_label.setText(metrics.elidedText(self._full_title, Qt.TextElideMode.ElideRight, width))
        self.title_label.setToolTip(self._full_title)
        self.subtitle_label.setText(
            self.subtitle_label.fontMetrics().elidedText(
                self._full_subtitle, Qt.TextElideMode.ElideRight, width
            )
        )
        self.subtitle_label.setVisible(bool(self._full_subtitle))
        self.subtitle_label.setToolTip(self._full_subtitle)

    def _on_image(self, key: str, pixmap: QPixmap) -> None:
        if str(key) == self._key:
            self._set_pixmap(pixmap)

    def _set_pixmap(self, pixmap: QPixmap) -> None:
        if pixmap.isNull():
            return
        self.cover.setPixmap(rounded(pixmap, self.cover.width(), self.cover.width() / 2 if self._round else 9))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self._payload)
        super().mouseReleaseEvent(event)

    def _context_menu(self, position) -> None:
        if self._payload is not None:
            self.contextRequested.emit(self._payload, self.mapToGlobal(position))


class CoverGrid(QWidget):
    itemClicked = Signal(object)
    itemContextRequested = Signal(object, object)

    def __init__(self, store, parent=None, *, round_cover: bool = False,
                 cover_size: int = COVER_SIZE, spacing: int = 14) -> None:
        super().__init__(parent)
        self._store = store
        self._round = bool(round_cover)
        self._cover_size = int(cover_size)
        self._spacing = int(spacing)
        self._columns = 0
        self._cards: list[CoverCard] = []
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(self._spacing)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

    def set_items(self, items: Sequence[dict]) -> None:
        values = list(items)
        while len(self._cards) < len(values):
            card = CoverCard(self._store, "", "", "", None, parent=self,
                             round_cover=self._round, cover_size=self._cover_size)
            card.clicked.connect(self.itemClicked)
            card.contextRequested.connect(self.itemContextRequested)
            self._cards.append(card)
        for card, item in zip(self._cards, values):
            card.set_content(
                item.get("key", ""), item.get("title", ""), item.get("subtitle", ""),
                item.get("payload"), item.get("url", ""), item.get("badge", ""),
            )
        for card in self._cards[len(values):]:
            card.setVisible(False)
        for card in self._cards[:len(values)]:
            card.setVisible(True)
        self._relayout(force=True)

    def clear(self) -> None:
        self.set_items([])

    def count(self) -> int:
        return sum(not card.isHidden() for card in self._cards)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._relayout()

    def _relayout(self, force: bool = False) -> None:
        visible = [card for card in self._cards if not card.isHidden()]
        if not visible:
            self._columns = 0
            return
        card_width = self._cover_size + 10
        available = max(self.width(), card_width)
        columns = max(1, (available + self._spacing) // (card_width + self._spacing))
        if not force and columns == self._columns:
            return
        self._columns = columns
        for card in self._cards:
            self._grid.removeWidget(card)
        for position, card in enumerate(visible):
            self._grid.addWidget(card, position // columns, position % columns)
