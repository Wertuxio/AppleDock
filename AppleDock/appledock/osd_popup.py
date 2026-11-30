"""macOS 27 style OSD bubble that slides down from the menu bar."""

from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PyQt6.QtWidgets import QWidget

import config
from glass import glyph_pixmap, paint_glass, rgba, ui_font, with_alpha

WIDTH = 196
HEIGHT = 58
MARGIN = 10


class OSD(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.ToolTip
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(WIDTH, HEIGHT)
        self._kind = "volume"
        self._value = 0.5
        self._text = ""
        self._anchor = 100
        self._top = 28
        self._cfg = config.load()
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._animate_out)
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(180)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._on_anim)
        self._progress = 0.0
        self._closing = False

    def _on_anim(self, value) -> None:
        self._progress = float(value)
        self._reposition()
        self.update()

    def _reposition(self) -> None:
        screen = QGuiApplication.screenAt(QPointF(self._anchor, self._top).toPoint()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        x = int(self._anchor - WIDTH / 2)
        x = max(area.left() + 8, min(x, area.right() - WIDTH - 8))
        base = self._top + 6
        offset = int((1.0 - self._progress) * -18)
        self.move(x, base + offset)

    def show_value(self, kind: str, value: float, anchor_x: int, top: int, text: str = "") -> None:
        self._cfg = config.load()
        self._kind = kind
        self._value = max(0.0, min(1.0, float(value)))
        self._text = text
        self._anchor = int(anchor_x)
        self._top = int(top)
        self._closing = False
        self._animation.stop()
        self._animation.setStartValue(self._progress)
        self._animation.setEndValue(1.0)
        self._reposition()
        self.show()
        self.raise_()
        self._apply_blur()
        self._animation.start()
        self._hide_timer.start(int(self._cfg.get("osd_timeout", 1500)) + 260)

    def _animate_out(self) -> None:
        if not self.isVisible():
            return
        self._closing = True
        self._animation.stop()
        self._animation.setStartValue(self._progress)
        self._animation.setEndValue(0.0)
        self._animation.start()
        QTimer.singleShot(200, self._finish_hide)

    def _finish_hide(self) -> None:
        if self._closing and self._progress <= 0.02:
            self.hide()

    def _apply_blur(self) -> None:
        if not config.blur_enabled():
            return
        try:
            from x11 import x11

            x11().set_blur_rects(
                int(self.winId()),
                [(6, 5, max(1, self.width() - 12), max(1, self.height() - 12))],
            )
        except Exception:
            pass

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        opacity = max(0.0, min(1.0, self._progress))
        painter.setOpacity(opacity if not self._closing else max(0.0, opacity))
        rect = QRectF(6, 5, self.width() - 12, self.height() - 12)
        dark = bool(self._cfg.get("dark", False))
        density = min(0.72, float(self._cfg.get("glass", 0.32)) + 0.16)
        paint_glass(painter, rect, 14.0, density, dark, shadow=True)

        icon_name = self._icon_name()
        icon_color = "#f2f4f8" if dark else "#1c1e24"
        pixmap = glyph_pixmap(icon_name, 24, icon_color, self.devicePixelRatioF())
        painter.drawPixmap(int(rect.left() + 15), int(rect.center().y() - 12), pixmap)

        bar_left = rect.left() + 52
        bar_width = rect.right() - bar_left - 16
        if self._text:
            painter.setPen(QPen(QColor(icon_color)))
            painter.setFont(ui_font(15, QFont.Weight.DemiBold))
            painter.drawText(
                QRectF(bar_left, rect.top(), bar_width, rect.height()),
                int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                self._text,
            )
            return

        segments = max(4, int(self._cfg.get("osd_segments", 16)))
        gap = 3.0
        segment_width = (bar_width - gap * (segments - 1)) / segments
        segment_width = max(2.0, min(7.0, segment_width))
        total = segment_width * segments + gap * (segments - 1)
        start_x = bar_left + (bar_width - total) / 2
        filled = int(round(self._value * segments))
        top = rect.center().y() - 8
        painter.setPen(Qt.PenStyle.NoPen)
        for index in range(segments):
            x = start_x + index * (segment_width + gap)
            if index < filled:
                painter.setBrush(QColor(icon_color))
            else:
                painter.setBrush(with_alpha(QColor(icon_color), 60))
            painter.drawRoundedRect(QRectF(x, top, segment_width, 16), 2.0, 2.0)

    def _icon_name(self) -> str:
        if self._kind == "volume":
            if self._value <= 0.001:
                return "volume-mute"
            if self._value < 0.34:
                return "volume-1"
            if self._value < 0.67:
                return "volume-2"
            return "volume-3"
        if self._kind == "brightness":
            return "sun"
        if self._kind == "muted":
            return "volume-mute"
        return "display"
