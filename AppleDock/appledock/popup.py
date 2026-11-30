"""Reusable Liquid Glass popup surfaces and the AppleDock menu widget."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

import time

from PyQt6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QWidget

import config
from glass import paint_glass, rgba, ui_font, with_alpha

ROW_HEIGHT = 25
SEPARATOR_HEIGHT = 9
PANEL_PADDING = 5
PANEL_GAP = 6
ACCENT = QColor(10, 132, 255)


@dataclass
class MenuItem:
    label: str = ""
    shortcut: str = ""
    enabled: bool = True
    checkable: bool = False
    checked: bool = False
    separator: bool = False
    danger: bool = False
    icon: QPixmap | None = None
    children: list["MenuItem"] = field(default_factory=list)
    callback: Callable[[], None] | None = None
    data: object = None

    @property
    def is_separator(self) -> bool:
        return self.separator or (not self.label and not self.children)

    @property
    def has_children(self) -> bool:
        return bool(self.children)


class GlassPopup(QWidget):
    """Frameless, translucent, blurred surface used by every AppleDock panel."""

    closed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.cfg = config.load()
        self._blur_applied = False
        self._shown_at = 0.0
        self._focus_guard = QTimer(self)
        self._focus_guard.setSingleShot(True)
        self._focus_guard.setInterval(160)
        self._focus_guard.timeout.connect(self._maybe_close)

    def radius(self) -> float:
        return 14.0

    def density(self) -> float:
        return float(self.cfg.get("glass", 0.32))

    def is_dark(self) -> bool:
        return bool(self.cfg.get("dark", False))

    def content_margins(self) -> int:
        return 8

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(10, 10, -10, -10)
        paint_glass(painter, rect, self.radius(), self.density(), self.is_dark(), shadow=True)

    def surface_rects(self) -> list[QRectF]:
        """Region(s) of this window that carry glass and should be blurred."""
        return [QRectF(self.rect()).adjusted(10, 10, -10, -10)]

    def apply_blur(self) -> None:
        if not config.blur_enabled():
            return
        from x11 import x11

        wid = int(self.winId())
        x11().set_window_class(wid)
        rects = [
            (int(rect.x()), int(rect.y()), int(rect.width()), int(rect.height()))
            for rect in self.surface_rects()
            if rect.width() > 2 and rect.height() > 2
        ]
        x11().set_blur_rects(wid, rects)
        self._blur_applied = True

    def show_at(self, position: QPoint) -> None:
        self.cfg = config.load()
        self._clamp_and_place(position)
        self._shown_at = time.monotonic()
        super().show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.PopupFocusReason)
        self.apply_blur()

    def _clamp_and_place(self, position: QPoint) -> None:
        screen = QGuiApplication.screenAt(position) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        size = self.size()
        x = position.x()
        y = position.y()
        if x + size.width() > area.right() - 4:
            x = area.right() - size.width() - 4
        if y + size.height() > area.bottom() - 4:
            y = position.y() - size.height() - 6
        x = max(area.left() + 4, x)
        y = max(area.top() + 4, y)
        self.move(x, y)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.isVisible():
            self.apply_blur()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._focus_guard.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._focus_guard.start()
        super().leaveEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self._focus_guard.start()

    def focusInEvent(self, event) -> None:  # noqa: N802
        self._focus_guard.stop()
        super().focusInEvent(event)

    def _maybe_close(self) -> None:
        if time.monotonic() - self._shown_at < 0.3:
            self._focus_guard.start()
            return
        if self.underMouse() or self._child_open():
            return
        self.close()

    def _child_open(self) -> bool:
        return False

    def closeEvent(self, event) -> None:  # noqa: N802
        self.closed.emit()
        super().closeEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)


class PopupMenu(GlassPopup):
    """macOS styled menu with an integrated second-level panel."""

    triggered = pyqtSignal(object)

    def __init__(self, items: list[MenuItem] | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.items: list[MenuItem] = items or []
        self._hover_root = -1
        self._hover_sub = -1
        self._sub_index = -1
        self._scroll = 0
        self._row_height = ROW_HEIGHT
        self._font = ui_font(13)
        self._small = ui_font(12)
        self._metrics = QFontMetricsF(self._font)
        self._sub_rect = QRectF()
        self._panel_rect = QRectF()
        self._sub_panel_rect = QRectF()
        self._sub_on_left = False
        self._row_tops: list[float] = []
        self._sub_tops: list[float] = []
        self._anchor_x = 0
        self._root_x = 0
        self._window_shift = 0
        self._build_geometry()

    def radius(self) -> float:
        return 12.0

    def surface_rects(self) -> list[QRectF]:
        rects = [self._panel_rect]
        if self._sub_panel_rect.isValid() and not self._sub_panel_rect.isEmpty():
            rects.append(self._sub_panel_rect)
        return rects

    def set_items(self, items: list[MenuItem]) -> None:
        self.items = items
        self._sub_index = -1
        self._scroll = 0
        self._build_geometry()
        if self.isVisible():
            self._clamp_and_place(self.pos())

    def show_at(self, position: QPoint, above: bool = False) -> None:
        self.cfg = config.load()
        self._anchor_x = position.x()
        self._root_x = position.x() + 10
        self._sub_index = -1
        self._build_geometry()
        y = position.y() - self.height() + 8 if above else position.y()
        self._clamp_and_place(QPoint(position.x() + self._window_shift, y))
        self._root_x = self.x() + int(self._panel_rect.left())
        self._shown_at = time.monotonic()
        super().show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.PopupFocusReason)
        self.apply_blur()

    def _sync_position(self) -> None:
        if not self.isVisible() or not hasattr(self, "_root_x"):
            return
        target_x = int(self._root_x - self._panel_rect.left())
        if target_x != self.x() and self._root_x > 0:
            self.move(target_x, self.y())

    def _root_width(self) -> float:
        width = 120.0
        for item in self.items:
            if item.is_separator:
                continue
            text = self._metrics.horizontalAdvance(item.label)
            shortcut = self._metrics.horizontalAdvance(item.shortcut) if item.shortcut else 0
            icon = 22 if item.icon is not None else 0
            arrow = 14 if item.has_children else 0
            width = max(width, text + shortcut + icon + arrow + 62)
        return min(width, 420.0)

    def _sub_width(self) -> float:
        width = 120.0
        sub_items = self.items[self._sub_index].children if 0 <= self._sub_index < len(self.items) else []
        for item in sub_items:
            if item.is_separator:
                continue
            text = self._metrics.horizontalAdvance(item.label)
            shortcut = self._metrics.horizontalAdvance(item.shortcut) if item.shortcut else 0
            arrow = 14 if item.has_children else 0
            width = max(width, text + shortcut + arrow + 54)
        return min(width, 420.0)

    def _panel_height(self, items: list[MenuItem]) -> float:
        height = PANEL_PADDING * 2
        for item in items:
            height += SEPARATOR_HEIGHT if item.is_separator else self._row_height
        return height

    def _build_geometry(self) -> None:
        root_width = self._root_width()
        root_height = self._panel_height(self.items)
        panel = QRectF(10, 10, root_width, root_height)
        width = root_width + 20
        height = root_height + 20
        self._window_shift = 0
        if 0 <= self._sub_index < len(self.items):
            sub_items = self.items[self._sub_index].children
            sub_w = self._sub_width()
            sub_h = self._panel_height(sub_items)
            top = self._row_tops[self._sub_index] if self._sub_index < len(self._row_tops) else panel.top()
            top = max(panel.top(), top)
            screen = QGuiApplication.screenAt(QPoint(int(self._root_x), 20)) or QGuiApplication.primaryScreen()
            area = screen.availableGeometry()
            on_left = self._root_x + root_width + PANEL_GAP + sub_w > area.right() - 8
            if on_left:
                offset = sub_w + PANEL_GAP
                panel = QRectF(10 + offset, 10, root_width, root_height)
                self._sub_panel_rect = QRectF(10, top, sub_w, sub_h)
                width = offset + root_width + 20
                self._window_shift = -offset
            else:
                self._sub_panel_rect = QRectF(10 + root_width + PANEL_GAP, top, sub_w, sub_h)
                width = 20 + root_width + PANEL_GAP + sub_w
            width = min(width, area.width() - 12)
            height = max(height, int(self._sub_panel_rect.bottom() + 10))
            self._sub_on_left = on_left
        else:
            self._sub_panel_rect = QRectF()
            self._sub_on_left = False
        self._panel_rect = panel
        self.setFixedSize(int(width), int(height))
        self._rebuild_row_tops()
        self._sync_position()
        if self.isVisible():
            self.apply_blur()

    def _rebuild_row_tops(self) -> None:
        self._row_tops = []
        y = self._panel_rect.top() + PANEL_PADDING
        for item in self.items:
            self._row_tops.append(y)
            y += SEPARATOR_HEIGHT if item.is_separator else self._row_height
        self._sub_tops = []
        if 0 <= self._sub_index < len(self.items):
            y = self._sub_panel_rect.top() + PANEL_PADDING
            for item in self.items[self._sub_index].children:
                self._sub_tops.append(y)
                y += SEPARATOR_HEIGHT if item.is_separator else self._row_height

    def _row_rect(self, y: float, panel: QRectF) -> QRectF:
        return QRectF(panel.left() + PANEL_PADDING, y, panel.width() - PANEL_PADDING * 2, self._row_height)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        dark = self.is_dark()
        paint_glass(painter, self._panel_rect, self.radius(), self.density(), dark, shadow=True)
        if self._sub_panel_rect.isValid() and not self._sub_panel_rect.isEmpty():
            paint_glass(painter, self._sub_panel_rect, self.radius(), self.density(), dark, shadow=True)
        painter.setClipRect(self._panel_rect.adjusted(1, 1, -1, -1))
        self._paint_items(painter, self.items, self._panel_rect, self._row_tops, self._hover_root, self._scroll)
        painter.setClipping(False)
        if self._sub_panel_rect.isValid() and not self._sub_panel_rect.isEmpty():
            sub_items = self.items[self._sub_index].children
            painter.setClipRect(self._sub_panel_rect.adjusted(1, 1, -1, -1))
            self._paint_items(painter, sub_items, self._sub_panel_rect, self._sub_tops, self._hover_sub, 0)

    def _paint_items(
        self,
        painter: QPainter,
        items: list[MenuItem],
        panel: QRectF,
        tops: list[float],
        hovered: int,
        scroll: int,
    ) -> None:
        dark = self.is_dark()
        text_color = rgba(238, 240, 246) if dark else rgba(28, 30, 36)
        disabled = rgba(140, 144, 154) if dark else rgba(150, 152, 160)
        secondary = rgba(150, 154, 166) if dark else rgba(120, 124, 134)
        for index, item in enumerate(items):
            if index >= len(tops):
                break
            top = tops[index] - scroll
            if item.is_separator:
                line_y = top + SEPARATOR_HEIGHT / 2
                painter.setPen(QPen(rgba(255, 255, 255, 34) if dark else rgba(0, 0, 0, 26), 1.0))
                painter.drawLine(QPointF(panel.left() + 10, line_y), QPointF(panel.right() - 10, line_y))
                continue
            if top + self._row_height < panel.top() or top > panel.bottom():
                continue
            row = self._row_rect(top, panel)
            if index == hovered and item.enabled:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(ACCENT)
                painter.drawRoundedRect(row, 6.0, 6.0)
                primary = rgba(255, 255, 255)
                secondary_color = rgba(255, 255, 255, 200)
            else:
                primary = text_color if item.enabled else disabled
                secondary_color = secondary
            x = row.left() + 8
            if item.icon is not None:
                target = QRectF(x, row.center().y() - 8, 16, 16)
                painter.drawPixmap(target.toRect(), item.icon)
                x += 22
            if item.checkable:
                if item.checked:
                    painter.setPen(QPen(primary, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    painter.drawLine(QPointF(x + 1, row.center().y()), QPointF(x + 4, row.center().y() + 3.5))
                    painter.drawLine(QPointF(x + 4, row.center().y() + 3.5), QPointF(x + 10, row.center().y() - 4))
                x += 16
            painter.setFont(self._font)
            painter.setPen(QPen(primary))
            text_rect = QRectF(x, row.top(), row.width() - (x - row.left()) - 30, row.height())
            painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), item.label)
            if item.shortcut:
                painter.setFont(self._small)
                painter.setPen(QPen(secondary_color))
                painter.drawText(
                    QRectF(row.left(), row.top(), row.width() - 12, row.height()),
                    int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight),
                    item.shortcut,
                )
                painter.setFont(self._font)
            if item.has_children:
                painter.setPen(QPen(secondary_color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                cx = row.right() - 10
                cy = row.center().y()
                painter.drawLine(QPointF(cx - 2, cy - 4), QPointF(cx + 2, cy))
                painter.drawLine(QPointF(cx + 2, cy), QPointF(cx - 2, cy + 4))

    def _hit(self, position: QPoint) -> tuple[str, int]:
        point = QPointF(position)
        if self._sub_panel_rect.isValid() and self._sub_panel_rect.contains(point):
            sub_items = self.items[self._sub_index].children
            for index, top in enumerate(self._sub_tops):
                if index < len(sub_items) and not sub_items[index].is_separator:
                    if self._row_rect(top, self._sub_panel_rect).contains(point):
                        return ("sub", index)
            return ("sub", -1)
        if self._panel_rect.contains(point):
            for index, top in enumerate(self._row_tops):
                if index < len(self.items) and not self.items[index].is_separator:
                    if self._row_rect(top - self._scroll, self._panel_rect).contains(point):
                        return ("root", index)
        return ("", -1)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        panel, index = self._hit(event.position().toPoint())
        if panel == "root":
            self._hover_root = index
            self._hover_sub = -1
            item = self.items[index] if 0 <= index < len(self.items) else None
            if item is not None and item.has_children:
                if self._sub_index != index:
                    self._sub_index = index
                    self._build_geometry()
            elif self._sub_index >= 0:
                self._sub_index = -1
                self._build_geometry()
        elif panel == "sub":
            self._hover_sub = index
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover_root = -1
        self._hover_sub = -1
        if self._sub_index >= 0:
            self._sub_index = -1
            self._build_geometry()
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        panel, index = self._hit(event.position().toPoint())
        if panel == "root" and 0 <= index < len(self.items):
            item = self.items[index]
            if not item.enabled:
                return
            if item.has_children:
                self._sub_index = index
                self._hover_root = index
                self._build_geometry()
                self.update()
                return
            self._activate(item, "")
        elif panel == "sub" and 0 <= index < len(self.items[self._sub_index].children):
            item = self.items[self._sub_index].children[index]
            if not item.enabled:
                return
            if item.has_children:
                return
            self._activate(item, "")

    def _activate(self, item: MenuItem, prefix: str) -> None:
        self.close()
        if item.callback is not None:
            QTimer.singleShot(0, item.callback)
        self.triggered.emit(item)

    def wheelEvent(self, event) -> None:  # noqa: N802
        if not self.items:
            return
        total = self._panel_height(self.items)
        if total + 20 <= self.height():
            return
        self._scroll -= int(event.angleDelta().y() / 4)
        max_scroll = max(0, total - self._panel_rect.height() + PANEL_PADDING * 2)
        self._scroll = max(0, min(self._scroll, max_scroll))
        self.update()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key == Qt.Key.Key_Escape:
            if self._sub_index >= 0:
                self._sub_index = -1
                self._build_geometry()
                self.update()
            else:
                self.close()
            return
        if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            step = 1 if key == Qt.Key.Key_Down else -1
            count = len(self.items)
            if not count:
                return
            start = self._hover_root
            for _ in range(count):
                start = (start + step) % count
                if not self.items[start].is_separator and self.items[start].enabled:
                    self._hover_root = start
                    break
            self._sub_index = -1
            self._build_geometry()
            self.update()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and 0 <= self._hover_root < len(self.items):
            item = self.items[self._hover_root]
            if item.has_children:
                self._sub_index = self._hover_root
                self._build_geometry()
                self.update()
            elif item.enabled:
                self._activate(item, "")
            return
        super().keyPressEvent(event)


def menu_from_actions(actions: list[tuple[str, Callable[[], None] | None]]) -> list[MenuItem]:
    items: list[MenuItem] = []
    for label, callback in actions:
        if label == "-":
            items.append(MenuItem(separator=True))
        else:
            items.append(MenuItem(label=label, callback=callback))
    return items
