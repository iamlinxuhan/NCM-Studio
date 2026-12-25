"""新版账号卡片：信息层级更轻，头像与红色交互保持一致。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

from ..images import rounded
from .. import theme


class ProfileCard(QFrame):
    clicked = Signal()

    def __init__(self, window, parent=None, *, compact: bool = True) -> None:
        super().__init__(parent)
        self.window = window
        self.compact = bool(compact)
        self._profile: dict = {}
        self._logged_in = False
        self._avatar_key = ""
        self._avatar_size = 38 if compact else 76
        self.setObjectName("ProfileCard")
        self.setProperty("compact", "true" if compact else "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        layout = QHBoxLayout(self)
        margin = 10 if compact else 18
        layout.setContentsMargins(margin, margin, margin, margin)
        layout.setSpacing(10 if compact else 16)
        self.avatar = QLabel()
        self.avatar.setFixedSize(self._avatar_size, self._avatar_size)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.avatar)
        text = QVBoxLayout()
        text.setSpacing(2 if compact else 5)
        self.name = QLabel("未登录")
        self.name.setObjectName("ProfileName")
        self.meta = QLabel("点击登录")
        self.meta.setObjectName("ProfileMeta")
        self.meta.setWordWrap(False)
        text.addWidget(self.name)
        text.addWidget(self.meta)
        self.extra = QLabel("")
        self.extra.setObjectName("ProfileExtra")
        self.extra.setWordWrap(True)
        self.extra.setVisible(False)
        if not compact:
            text.addWidget(self.extra)
        text.addStretch(1)
        layout.addLayout(text, 1)
        self.window.image_store.imageReady.connect(self._on_image)
        self._render()

    def set_logged_in(self, value: bool) -> None:
        value = bool(value)
        if value == self._logged_in:
            return
        self._logged_in = value
        if not value:
            self._profile = {}
        self._render()

    def set_profile(self, profile: dict | None) -> None:
        self._profile = dict(profile or {})
        self._render()

    def refresh_theme(self) -> None:
        self._render()

    def _render(self) -> None:
        nickname = str(self._profile.get("nickname") or "").strip()
        try:
            uid = int(self._profile.get("userId") or 0)
        except (TypeError, ValueError):
            uid = 0
        if self._logged_in:
            name = nickname or "网易云用户"
            meta = f"UID {uid}" if uid else "正在读取账号信息…"
            if uid and int(self._profile.get("vipType") or 0):
                meta += " · VIP"
        else:
            name, meta = "未登录", "点击登录网易云账号"
        if self.compact:
            name = self.name.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, 140)
            meta = self.meta.fontMetrics().elidedText(meta, Qt.TextElideMode.ElideRight, 140)
        self.name.setText(name)
        self.meta.setText(meta)
        if not self.compact:
            signature = str(self._profile.get("signature") or "").strip()
            self.extra.setText(signature)
            self.extra.setVisible(bool(signature))
        url = str(self._profile.get("avatarUrl") or "").strip()
        if self._logged_in and url:
            key = f"avatar:{uid or url}"
            if key != self._avatar_key:
                self._avatar_key = key
                cached = self.window.image_store.get(key)
                if cached is not None:
                    self._set_avatar(cached)
                else:
                    self.avatar.setPixmap(self._placeholder(nickname))
                    self.window.image_store.request(key, url)
        else:
            self._avatar_key = ""
            self.avatar.setPixmap(self._placeholder(name))

    def _set_avatar(self, pixmap: QPixmap) -> None:
        self.avatar.setPixmap(rounded(pixmap, self._avatar_size, self._avatar_size / 2))

    def _on_image(self, key: str, pixmap: QPixmap) -> None:
        if key == self._avatar_key:
            self._set_avatar(pixmap)

    def _placeholder(self, text: str) -> QPixmap:
        size = self._avatar_size
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(QColor(theme.CYAN))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(0, 0, size, size)
            font = QFont()
            font.setPixelSize(max(12, int(size * 0.40)))
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, (text or "♪")[:1])
        finally:
            painter.end()
        return pixmap

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)
