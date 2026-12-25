"""新 GUI 的通用视觉组件。

公开类名和工厂函数与旧页面保持一致，但实现只保留新的间距、层次和红色交互
语言。页面业务不需要知道容器如何绘制。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from .. import theme


class Card(QFrame):
    def __init__(self, title: str = "", subtitle: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self.setProperty("accent", "false")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 20)
        outer.setSpacing(14)
        if title:
            header = QVBoxLayout()
            header.setSpacing(4)
            label = QLabel(title)
            label.setObjectName("CardTitle")
            header.addWidget(label)
            if subtitle:
                note = QLabel(subtitle)
                note.setObjectName("CardSubtitle")
                note.setWordWrap(True)
                header.addWidget(note)
            outer.addLayout(header)
        self.body = QVBoxLayout()
        self.body.setSpacing(12)
        outer.addLayout(self.body)

    def add(self, widget: QWidget | QHBoxLayout, stretch: int = 0):
        if isinstance(widget, QHBoxLayout):
            self.body.addLayout(widget, stretch)
        else:
            self.body.addWidget(widget, stretch)
        return widget

    def set_accent(self, on: bool = True) -> None:
        self.setProperty("accent", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)


class HLine(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HLine")
        self.setFixedHeight(1)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)


class Chip(QLabel):
    def __init__(self, text: str = "", state: str = "off", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("Chip")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_state(state)

    def set_state(self, state: str) -> None:
        self.setProperty("state", state)
        self.style().unpolish(self)
        self.style().polish(self)


def accent_button(text: str, glow: bool = True) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName("Accent")
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setMinimumHeight(38)
    # 新设计不使用大面积霓虹辉光；保留参数是为了兼容旧页面调用。
    if glow:
        theme.glow(button, theme.CYAN, blur=12, alpha=45)
    return button


def ghost_button(text: str, compact: bool = False) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName("Ghost")
    button.setProperty("compact", "true" if compact else "false")
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    if compact:
        button.setMinimumHeight(26)
    return button


def danger_button(text: str) -> QPushButton:
    button = QPushButton(text)
    button.setObjectName("Danger")
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setMinimumHeight(34)
    return button


def page_header(title: str, subtitle: str = "") -> QWidget:
    wrapper = QWidget()
    layout = QVBoxLayout(wrapper)
    layout.setContentsMargins(0, 0, 0, 6)
    layout.setSpacing(5)
    label = QLabel(title)
    label.setObjectName("PageTitle")
    layout.addWidget(label)
    if subtitle:
        sub = QLabel(subtitle)
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)
    return wrapper
