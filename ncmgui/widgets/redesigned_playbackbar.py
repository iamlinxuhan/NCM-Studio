"""网易云式底部播放条，同时支持普通页面和沉浸播放页。

图标全部由 QPainter 现画，颜色随主题切换；沉浸条强制使用白色图标，
因此在浅色主题下也不会出现暗色图标落在深色背景上的问题。
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPalette, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .. import images, theme
from ..playback import (
    STATE_ERROR, STATE_IDLE, STATE_LOADING, STATE_PAUSED, STATE_PLAYING,
    mode_label,
)
from .card import ghost_button
from .playbackbar import (
    HEART_COLOR, NowPlaying, PlaybackBar as _PlaybackBar, SeekSlider, VolumePopup,
    _collect_pixmap, _comment_button_pixmap, _comment_button_size,
    _comment_count_text, _control_pixmap, _dislike_pixmap, _heart_pixmap,
    _speaker_pixmap, _transport_pixmap,
)


class MarqueeLabel(QWidget):
    """固定宽度的单行文字；内容超宽时自动横向滚动。"""

    def __init__(self, parent=None, *, color: QColor | None = None) -> None:
        super().__init__(parent)
        self._text = ""
        self._color = QColor(color or theme.TEXT)
        self._offset = 0.0
        self._gap = 36.0
        self._timer = QTimer(self)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._advance)
        self.setFixedHeight(18)
        self.setMinimumWidth(40)

    def setText(self, text: str) -> None:  # noqa: N802
        self._text = str(text or "")
        self._offset = 0.0
        self._sync_timer()
        self.update()

    def text(self) -> str:
        return self._text

    def set_color(self, color: QColor) -> None:
        self._color = QColor(color)
        self.update()

    def _sync_timer(self) -> None:
        font = QFont(self.font())
        font.setPixelSize(12)
        width = self.fontMetrics().horizontalAdvance(self._text) + 1
        if width > self.width() + 1 and self.isVisible():
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            self._offset = 0.0

    def _advance(self) -> None:
        font = QFont(self.font())
        font.setPixelSize(12)
        width = self.fontMetrics().horizontalAdvance(self._text)
        span = max(1.0, width + self._gap)
        self._offset = (self._offset + 1.0) % span
        self.update()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._sync_timer()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._text:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        font = QFont(self.font())
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(self._color)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(self._text)
        if width <= self.width():
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._text)
        else:
            span = width + self._gap
            x = -self._offset
            while x < self.width():
                painter.drawText(QRectF(x, 0, width + 2, self.height()),
                                 Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                                 self._text)
                x += span
        painter.end()


class ScrollingNowPlaying(QWidget):
    """固定宽度歌曲卡片：歌名/歌手单行滚动，动作按钮可放在歌名下方。"""

    clicked = Signal()

    def __init__(self, parent=None, *, vinyl_cover: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("NowPlaying")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._vinyl_cover = bool(vinyl_cover)
        self.setFixedWidth(236 if vinyl_cover else 214)
        self.setFixedHeight(58)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.cover = QLabel()
        self.cover.setFixedSize(48, 48)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.cover)
        text = QVBoxLayout()
        text.setContentsMargins(0, 2, 0, 2)
        text.setSpacing(0)
        self.title = MarqueeLabel(color=QColor(theme.TEXT))
        self.title.setObjectName("NowPlayingTitle")
        self.artist = MarqueeLabel(color=QColor(theme.TEXT_DIM))
        self.artist.setObjectName("NowPlayingArtist")
        self.artist.hide()
        text.addWidget(self.title)
        self.actions_row = QHBoxLayout()
        self.actions_row.setContentsMargins(0, 0, 0, 0)
        self.actions_row.setSpacing(0)
        self.actions_row.setAlignment(Qt.AlignmentFlag.AlignLeft)
        text.addLayout(self.actions_row)
        text.addStretch(1)
        layout.addLayout(text, 1)
        self._source: QPixmap | None = None
        self.set_cover(None)
        self.set_song(None)

    def set_inline_actions(self, buttons) -> None:
        while self.actions_row.count():
            item = self.actions_row.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
        for button in buttons:
            button.setParent(self)
            button.show()
            self.actions_row.addWidget(button)

    def set_song(self, song) -> None:
        if song is None:
            self.title.setText("未在播放")
            self.artist.setText("")
            self.setToolTip("打开播放页")
            return
        name = getattr(song, "name", "") or "未知曲目"
        artist = ", ".join(getattr(song, "artists", ()) or ()) or "未知歌手"
        self.title.setText(f"{name} - {artist}")
        self.artist.setText("")
        self.setToolTip(f"{name}\n{artist}\n点击打开播放页")

    def set_cover(self, pixmap: QPixmap | None) -> None:
        self._source = None if pixmap is None or pixmap.isNull() else pixmap
        source = self._source if self._source is not None else images.placeholder(48)
        if self._vinyl_cover:
            canvas = QPixmap(48, 48)
            canvas.fill(Qt.GlobalColor.transparent)
            painter = QPainter(canvas)
            try:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#17171a"))
                painter.drawEllipse(0.5, 0.5, 47, 47)
                painter.setBrush(QColor("#09090b"))
                painter.drawEllipse(3, 3, 42, 42)
                if self._source is not None:
                    scaled = self._source.scaled(
                        34, 34, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    clip = QPainterPath()
                    clip.addEllipse(7.0, 7.0, 34.0, 34.0)
                    painter.setClipPath(clip)
                    painter.drawPixmap(7 - (scaled.width() - 34) // 2,
                                       7 - (scaled.height() - 34) // 2, scaled)
                    painter.setClipping(False)
                else:
                    painter.setPen(QColor(255, 255, 255, 150))
                    font = QFont()
                    font.setPixelSize(16)
                    painter.setFont(font)
                    painter.drawText(canvas.rect(), Qt.AlignmentFlag.AlignCenter, "♪")
                painter.setPen(QColor("#34343a"))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(3.5, 3.5, 41, 41)
            finally:
                painter.end()
            self.cover.setPixmap(canvas)
            return
        self.cover.setPixmap(images.rounded(source, 48, 8))

    def theme_changed(self) -> None:
        self.set_cover(self._source)

    def set_colors(self, title: QColor, artist: QColor) -> None:
        self.title.set_color(title)
        self.artist.set_color(artist)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(event)


def _icon(pixmap: QPixmap, disabled: QPixmap | None = None) -> QIcon:
    icon = QIcon()
    icon.addPixmap(pixmap, QIcon.Mode.Normal)
    icon.addPixmap(disabled if disabled is not None else pixmap, QIcon.Mode.Disabled)
    return icon


class RedesignedPlaybackBar(_PlaybackBar):
    """新底部播放条；业务方法沿用 PlaybackBar。"""

    immersive = False

    def _icon_color(self) -> QColor:
        return QColor("#ffffff") if self.immersive else QColor(theme.TEXT)

    def _muted_color(self) -> QColor:
        return QColor(255, 255, 255, 105) if self.immersive else QColor(theme.TEXT_MUTE)

    def _build(self) -> None:
        self.setFixedHeight(92 if self.immersive else 86)

        self.now_playing = ScrollingNowPlaying(self, vinyl_cover=False)
        self.now_playing.clicked.connect(self.playerRequested.emit)
        self.now_playing.set_colors(self._icon_color(), self._muted_color())

        left = QHBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(1)
        self.collect_btn = self._flat_button()
        self.collect_btn.clicked.connect(self._collect)
        left.addWidget(self.collect_btn)
        self.comment_btn = self._flat_button()
        self.comment_btn.clicked.connect(self._open_comments)
        left.addWidget(self.comment_btn)
        self.dislike_btn = self._flat_button()
        self.dislike_btn.clicked.connect(self._dislike)
        left.addWidget(self.dislike_btn)

        self.progress = SeekSlider(Qt.Orientation.Horizontal)
        self.progress.setObjectName("PlaybackProgress")
        self.progress.setRange(0, 1000)
        self.progress.setEnabled(False)

        self.time_label = QLabel("--:-- / --:--")
        self.time_label.setObjectName("PlaybackTime")
        self.time_label.setFixedWidth(94)
        self.time_label.setAlignment(
            (Qt.AlignmentFlag.AlignLeft if self.immersive else Qt.AlignmentFlag.AlignRight)
            | Qt.AlignmentFlag.AlignVCenter
        )

        controls = QHBoxLayout()
        controls.setContentsMargins(0, 0, 0, 0)
        controls.setSpacing(2)
        self.like_btn = self._flat_button()
        self.like_btn.clicked.connect(self._toggle_like)
        controls.addWidget(self.like_btn)
        self.prev_btn = self._transport_button()
        self.prev_btn.clicked.connect(self.playback.previous)
        controls.addWidget(self.prev_btn)
        self.play_btn = self._play_button()
        self.play_btn.clicked.connect(self.playback.toggle)
        controls.addWidget(self.play_btn)
        self.next_btn = self._transport_button()
        self.next_btn.clicked.connect(lambda: self.playback.next(manual=True))
        controls.addWidget(self.next_btn)
        self.mode_btn = self._flat_button()
        self.mode_btn.clicked.connect(self.playback.cycle_mode)
        controls.addWidget(self.mode_btn)

        right = QHBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(1)
        self.volume_popup = VolumePopup(self)
        self.volume_popup.slider.valueChanged.connect(self.playback.set_volume)
        self.volume_btn = self._flat_button()
        self.volume_btn.clicked.connect(self._toggle_volume_popup)
        right.addWidget(self.volume_btn)
        self.queue_btn = self._flat_button()
        self.queue_btn.clicked.connect(self.queueRequested.emit)
        right.addWidget(self.queue_btn)

        if self.immersive:
            # 沉浸模式：顶部通栏渐变进度条，下方控制区；
            # 歌曲信息只在右侧顶部展示，底部不再放歌曲信息卡片。
            self.now_playing.hide()
            layout = QVBoxLayout(self)
            layout.setContentsMargins(18, 7, 18, 7)
            layout.setSpacing(4)
            layout.addWidget(self.progress)
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(0)

            left_box = QWidget()
            left_box_layout = QHBoxLayout(left_box)
            left_box_layout.setContentsMargins(0, 0, 0, 0)
            left_box_layout.setSpacing(4)
            left_box_layout.addLayout(left)
            left_box_layout.addWidget(self.time_label)
            left_box_layout.addStretch(1)

            right_box = QWidget()
            right_box_layout = QHBoxLayout(right_box)
            right_box_layout.setContentsMargins(0, 0, 0, 0)
            right_box_layout.setSpacing(0)
            right_box_layout.addStretch(1)
            right_box_layout.addLayout(right)

            row.addWidget(left_box, 1)
            row.addLayout(controls, 0)
            row.addWidget(right_box, 1)
            layout.addLayout(row)
        else:
            # 普通模式：控制键在上，进度条在控制区下方；
            # 收藏/评论/不感兴趣放在歌曲卡片歌名下方。
            self.now_playing.set_inline_actions(
                [self.collect_btn, self.comment_btn, self.dislike_btn]
            )
            layout = QHBoxLayout(self)
            layout.setContentsMargins(18, 8, 18, 8)
            layout.setSpacing(12)
            layout.addWidget(self.now_playing)
            center = QVBoxLayout()
            center.setContentsMargins(0, 0, 0, 0)
            center.setSpacing(2)
            center.addLayout(controls)
            progress_row = QHBoxLayout()
            progress_row.setContentsMargins(0, 0, 0, 0)
            progress_row.setSpacing(8)
            progress_row.addWidget(self.progress, 1)
            progress_row.addWidget(self.time_label)
            center.addLayout(progress_row)
            layout.addLayout(center, 1)
            layout.addLayout(right)

    @staticmethod
    def _flat_button():
        button = ghost_button("", compact=True)
        button.setProperty("transport", "flat")
        button.setFixedSize(34, 32)
        button.setIconSize(QSize(24, 24))
        return button

    def _transport_button(self):
        button = self._flat_button()
        return button

    def _play_button(self):
        button = self._flat_button()
        button.setObjectName("PlayButton")
        button.setFixedSize(40, 40)
        button.setIconSize(QSize(26, 26))
        return button

    def _connect(self) -> None:
        self.playback.trackChanged.connect(self._on_track_changed)
        self.playback.stateChanged.connect(self._on_state_changed)
        self.playback.positionChanged.connect(self._on_position_changed)
        self.playback.volumeChanged.connect(self._on_volume_changed)
        self.playback.modeChanged.connect(self._on_mode_changed)
        self.playback.queueChanged.connect(self._on_queue_changed)
        self.window.actions.likedChanged.connect(self._sync_like)
        self.window.loginChanged.connect(lambda _logged: self._sync_like())
        if self.covers is not None:
            self.covers.coverReady.connect(self._on_cover_ready)
        self.progress.sliderPressed.connect(self._on_scrub_start)
        self.progress.sliderReleased.connect(self._on_scrub_end)
        self.progress.sliderMoved.connect(self._on_scrub_move)
        self.progress.clickedValue.connect(self._seek_to_value)

    # ------------------------------------------------------------ 图标与状态

    def _sync_like(self) -> None:
        song = self._song
        color = self._icon_color()
        muted = self._muted_color()
        if not self._is_netease_song(song):
            liked = False
            visible = enabled = False
            tip = "喜欢"
        elif not self.window.is_logged_in():
            liked = False
            visible, enabled = True, False
            tip = "登录网易云后可喜欢"
        else:
            liked = self.window.actions.is_liked(song)
            visible, enabled = True, True
            tip = "取消喜欢" if liked else "喜欢"
        self.like_btn.setVisible(visible)
        self.like_btn.setEnabled(enabled)
        if enabled:
            pix = _heart_pixmap(liked, HEART_COLOR if liked else color)
        else:
            pix = _heart_pixmap(False, muted)
        self.like_btn.setIcon(_icon(pix))
        self.like_btn.setToolTip(tip)

        if hasattr(self, "collect_btn"):
            can_collect = self._is_netease_song(song)
            enabled = can_collect and self.window.is_logged_in()
            self.collect_btn.setVisible(can_collect)
            self.collect_btn.setEnabled(enabled)
            self.collect_btn.setIcon(_icon(_collect_pixmap(color if enabled else muted)))
            self.collect_btn.setToolTip("收藏到歌单" if self.window.is_logged_in() else "登录后可收藏到歌单")
        if hasattr(self, "comment_btn"):
            can_comment = self._is_netease_song(song)
            self.comment_btn.setVisible(can_comment)
            self.comment_btn.setEnabled(can_comment)
        self._sync_dislike()

    def _sync_dislike(self) -> None:
        if not hasattr(self, "dislike_btn"):
            return
        roam = getattr(self.window, "pages", {}).get("roam")
        is_roam = getattr(roam, "is_current_song", None)
        in_roam = bool(
            self._is_netease_song(self._song)
            and callable(is_roam)
            and is_roam(self._song)
        )
        logged_in = self.window.is_logged_in()
        enabled = in_roam and logged_in
        self.dislike_btn.setVisible(in_roam)
        self.dislike_btn.setEnabled(enabled)
        color = self._icon_color() if enabled else self._muted_color()
        self.dislike_btn.setIcon(_icon(_dislike_pixmap(color)))
        self.dislike_btn.setToolTip("不感兴趣" if logged_in else "登录网易云后可不感兴趣")

    def _apply_comment_count(self) -> None:
        text = _comment_count_text(self._comment_count) if self._comment_count else ""
        size = _comment_button_size(text)
        color = self._icon_color()
        self.comment_btn.setIconSize(size)
        self.comment_btn.setIcon(_icon(_comment_button_pixmap(text, color)))
        self.comment_btn.setFixedSize(size.width() + 4, 32)
        self.comment_btn.setToolTip(
            f"查看评论（{self._comment_count} 条）" if self._comment_count else "查看评论"
        )

    def _on_state_changed(self, state: str) -> None:
        playing = state == STATE_PLAYING
        self.play_btn.setIcon(_icon(_transport_pixmap("pause" if playing else "play", QColor("#ffffff"))))
        self.prev_btn.setIcon(_icon(_transport_pixmap("prev", self._icon_color())))
        self.next_btn.setIcon(_icon(_transport_pixmap("next", self._icon_color())))
        self.progress.setEnabled(
            self._song is not None and self.playback.duration > 0
            and state not in (STATE_IDLE, STATE_ERROR)
        )
        if state == STATE_LOADING:
            self.time_label.setText("正在缓冲…")
        elif state == STATE_ERROR:
            self.time_label.setText("播放失败")
        elif state == STATE_IDLE and self._song is None:
            self.time_label.setText("--:-- / --:--")
        self.play_btn.setEnabled(self._song is not None or bool(self.playback.queue))
        if state in (STATE_PAUSED, STATE_PLAYING) and self.playback.duration > 0:
            self._on_position_changed(self.playback.position, self.playback.duration)

    def _on_mode_changed(self, mode: str) -> None:
        self.mode_btn.setIcon(_icon(_control_pixmap(mode, self._icon_color())))
        self.mode_btn.setToolTip(f"播放顺序：{mode_label(mode)}（点击切换）")

    def _on_volume_changed(self, value: int) -> None:
        from .. import player as player_mod
        value = player_mod.clamp_volume(value, self.playback.volume)
        color = self._icon_color() if value > 0 else self._muted_color()
        self.volume_btn.setIcon(_icon(_speaker_pixmap(value, color)))
        self.volume_btn.setToolTip(f"音量 {value}%（点击调节）")
        self.volume_popup.slider.blockSignals(True)
        self.volume_popup.slider.setValue(value)
        self.volume_popup.slider.blockSignals(False)
        self.volume_popup.value_label.setText(f"{value}%")

    def _on_queue_changed(self) -> None:
        has_queue = bool(self.playback.queue)
        self.prev_btn.setEnabled(has_queue)
        self.next_btn.setEnabled(has_queue)
        self.play_btn.setEnabled(self._song is not None or has_queue)
        self.queue_btn.setIcon(_icon(_control_pixmap("queue", self._icon_color())))
        self.queue_btn.setToolTip("播放列表")
        self._sync_dislike()

    def theme_changed(self) -> None:
        if hasattr(self, "now_playing"):
            self.now_playing.theme_changed()
        if self.immersive:
            # 沉浸条在浅色主题下也必须保持白色图标。
            self._refresh_all_icons()
            return
        self._refresh_all_icons()

    def _refresh_all_icons(self) -> None:
        if hasattr(self.now_playing, "set_colors"):
            self.now_playing.set_colors(self._icon_color(), self._muted_color())
        self._on_state_changed(self.playback.state)
        self._on_mode_changed(self.playback.mode)
        self._on_volume_changed(self.playback.volume)
        self.queue_btn.setIcon(_icon(_control_pixmap("queue", self._icon_color())))
        self._apply_comment_count()
        self._sync_like()

    # ------------------------------------------------------------ 演示/初始化

    def _on_track_changed(self, song) -> None:
        super()._on_track_changed(song)
        if hasattr(self, "queue_btn"):
            self.queue_btn.setIcon(_icon(_control_pixmap("queue", self._icon_color())))

    def set_demo(self, song, *, position=0.0, duration=0.0, volume=70, mode="loop") -> None:
        super().set_demo(song, position=position, duration=duration, volume=volume, mode=mode)
        self._refresh_all_icons()


class ImmersivePlaybackBar(RedesignedPlaybackBar):
    """沉浸播放页底部控制条。"""

    immersive = True

    def __init__(self, window, parent=None) -> None:
        super().__init__(window, parent)
        self.setObjectName("ImmersivePlaybackBar")
        self.setFixedHeight(92)
        if self.immersive:
            self.volume_popup.setStyleSheet(
                "QWidget#VolumePopup { background: rgba(25,25,28,235); border: 1px solid rgba(255,255,255,35); border-radius: 8px; }"
                " QLabel#VolumeValue { color: rgba(255,255,255,170); font-size: 11px; }"
            )
