"""macOS Launchpad-style application grid opened with the Win key."""

from __future__ import annotations

import math
import os
import signal
import sys
from pathlib import Path

from PyQt6.QtCore import QPoint, QRectF, QSize, Qt
from PyQt6.QtGui import (
    QColor,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QWidget,
)

import apps
import config
from glass import glyph_pixmap, render_app_icon, rgba, ui_font
from popup import GlassPopup
from spotlight import SearchField

# Kept for callers that import these constants.
WIDTH = 1120
HEIGHT = 760

CELL_W = 178
CELL_H = 142
PAGE_DOTS_Y_OFFSET = 26


class LauncherWindow(GlassPopup):
    """Full-screen translucent overview with a paginated app grid."""

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowTitle("Все приложения")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)

        area = QGuiApplication.primaryScreen().geometry()
        self.setFixedSize(area.width(), area.height())
        self.setGeometry(area.left(), area.top(), area.width(), area.height())
        self._dock_pid = 0

        self._apps: list[apps.DesktopApp] = apps.load_cached_apps()
        self._visible: list[apps.DesktopApp] = []
        self._page = 0
        self._per_page = 35
        self._page_count = 1
        self._columns = 7
        self._rows = 5

        self.search = SearchField(self)
        self.search.setPlaceholderText("Поиск")
        self.search.setFrame(False)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._on_search)
        self.search.navigate.connect(self._navigate)
        self.search.accepted.connect(self._activate_current)
        self.search.dismissed.connect(self.close)

        self.grid = QListWidget(self)
        self.grid.setViewMode(QListWidget.ViewMode.IconMode)
        self.grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.grid.setMovement(QListWidget.Movement.Static)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.grid.setIconSize(QSize(96, 96))
        self.grid.setSpacing(12)
        self.grid.setMouseTracking(True)
        self.grid.itemActivated.connect(self._activate_item)
        self.grid.itemClicked.connect(self._select_item)

        self._hint = QLabel(self)
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint.setText("Нет приложений")

        self._esc = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._esc.activated.connect(self.close)
        self._left = QShortcut(QKeySequence(Qt.Key.Key_Left), self)
        self._left.activated.connect(lambda: self._turn_page(-1))
        self._right = QShortcut(QKeySequence(Qt.Key.Key_Right), self)
        self._right.activated.connect(lambda: self._turn_page(1))

        self._apply_style()
        self._relayout()
        self._on_search("")

    # --------------------------------------------------------------外观

    def _apply_style(self) -> None:
        self.search.setFont(ui_font(17))
        self.search.setStyleSheet(
            """
            QLineEdit {
                background: rgba(255,255,255,44);
                color: #ffffff;
                border: 1px solid rgba(255,255,255,72);
                border-radius: 12px;
                padding: 0 34px 0 40px;
                selection-background-color: #0a84ff;
            }
            QLineEdit::placeholder { color: rgba(255,255,255,170); }
            QLineEdit::clear-button { background: transparent; }
            """
        )
        self.grid.setStyleSheet(
            """
            QListWidget { background: transparent; border: none; }
            QListWidget::item {
                color: #ffffff;
                border-radius: 12px;
                padding: 8px 2px 6px 2px;
            }
            QListWidget::item:selected { background: rgba(255,255,255,34); }
            QListWidget::item:hover { background: rgba(255,255,255,20); }
            """
        )
        self.grid.setFont(ui_font(13))
        self._hint.setFont(ui_font(17))
        self._hint.setStyleSheet("color: rgba(255,255,255,190); background: transparent;")

    def _relayout(self) -> None:
        sw = min(560, self.width() - 120)
        self.search.setGeometry((self.width() - sw) // 2, 34, sw, 46)

        self._columns = max(3, min(9, (self.width() - 120) // CELL_W))
        self._rows = max(2, min(6, (self.height() - 190) // CELL_H))
        self._per_page = self._columns * self._rows

        gw = self._columns * CELL_W
        gh = self._rows * CELL_H
        gx = (self.width() - gw) // 2
        gy = 116
        self.grid.setGeometry(gx, gy, gw, gh)
        self.grid.setGridSize(QSize(CELL_W, CELL_H))
        self._hint.setGeometry(gx, gy, gw, gh)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._relayout()
        if self.isVisible():
            self._populate(self.search.text())

    def paintEvent(self, event) -> None:  # noqa: N802
        # macOS Launchpad: wallpaper stays visible under a dimming veil.
        QWidget.paintEvent(self, event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0.0, QColor(0, 0, 0, 80))
        gradient.setColorAt(1.0, QColor(0, 0, 0, 138))
        painter.fillRect(self.rect(), gradient)

        pixmap = glyph_pixmap("search", 20, "rgba(255,255,255,0.85)", self.devicePixelRatioF())
        painter.drawPixmap((self.width() - min(560, self.width() - 120)) // 2 + 14, 47, pixmap)

        dots = self._page_count
        if dots > 1:
            dot_y = self.grid.geometry().bottom() + PAGE_DOTS_Y_OFFSET
            center = self.width() // 2
            for i in range(dots):
                x = center + (i - (dots - 1) / 2) * 20
                painter.setPen(Qt.PenStyle.NoPen)
                if i == self._page:
                    painter.setBrush(QColor(255, 255, 255, 235))
                    painter.drawEllipse(QRectF(x - 4.5, dot_y - 4.5, 9, 9))
                else:
                    painter.setBrush(QColor(255, 255, 255, 105))
                    painter.drawEllipse(QRectF(x - 3.5, dot_y - 3.5, 7, 7))

    # --------------------------------------------------------------数据

    def _populate(self, query: str) -> None:
        del query  # filtering is done in _on_search
        self.grid.clear()
        total = len(self._visible)
        self._page_count = max(1, math.ceil(total / self._per_page)) if total else 1
        self._page = max(0, min(self._page, self._page_count - 1))
        start = self._page * self._per_page
        page_items = self._visible[start : start + self._per_page]

        dpr = self.devicePixelRatioF()
        for app_obj in page_items:
            icon = QIcon.fromTheme(app_obj.icon)
            if icon.isNull() and app_obj.icon.startswith("/") and Path(app_obj.icon).is_file():
                icon = QIcon(app_obj.icon)
            if icon.isNull():
                icon = QIcon.fromTheme("application-x-executable")
            pixmap = render_app_icon(icon, 96, dpr, gloss=False)
            item = QListWidgetItem(QIcon(pixmap), app_obj.name)
            item.setToolTip(app_obj.comment or app_obj.name)
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            self.grid.addItem(item)

        self._hint.setVisible(not page_items)
        if page_items:
            self.grid.setCurrentRow(0)
        self.update()

    def _on_search(self, text: str) -> None:
        query = text.strip().lower()
        matches: list[apps.DesktopApp] = []
        for app_obj in self._apps:
            if app_obj.no_display:
                continue
            if query:
                haystack = (
                    f"{app_obj.name} {app_obj.id} {app_obj.comment} "
                    f"{app_obj.keywords} {app_obj.categories}"
                ).lower()
                if query not in haystack:
                    continue
            matches.append(app_obj)
        matches.sort(key=lambda item: item.name.lower())
        self._visible = matches
        self._page = 0
        self._populate(text)

    # --------------------------------------------------------------操作

    def focus(self) -> None:
        self.cfg = config.load()
        self._apps = apps.load_cached_apps()
        self._apply_style()
        self.search.blockSignals(True)
        self.search.setText("")
        self.search.blockSignals(False)
        self._page = 0
        self._on_search("")
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _suspend_dock(self) -> None:
        """Freeze the Dock process while Launchpad owns the whole screen."""
        try:
            pid = int(config.pid_path("dock").read_text().strip())
        except (OSError, ValueError):
            return
        if pid <= 1 or pid == os.getpid():
            return
        try:
            os.kill(pid, signal.SIGSTOP)
            self._dock_pid = pid
        except ProcessLookupError:
            pass

    def _resume_dock(self) -> None:
        pid = self._dock_pid
        self._dock_pid = 0
        if pid <= 1:
            return
        try:
            os.kill(pid, signal.SIGCONT)
        except ProcessLookupError:
            pass

    def closeEvent(self, event) -> None:  # noqa: N802
        self._resume_dock()
        super().closeEvent(event)

    def _clamp_and_place(self, position: QPoint) -> None:
        area = QGuiApplication.primaryScreen().geometry()
        self.move(area.left(), area.top())

    def show_at(self, position: QPoint) -> None:  # noqa: N802
        del position
        area = QGuiApplication.primaryScreen().geometry()
        self.setGeometry(area.left(), area.top(), area.width(), area.height())
        self._suspend_dock()
        self.focus()
        super().show_at(QPoint(area.left(), area.top()))
        from x11 import x11

        x11().raise_window(int(self.winId()))

    def _turn_page(self, delta: int) -> None:
        if self._page_count <= 1:
            return
        self._page = (self._page + delta) % self._page_count
        self._populate(self.search.text())

    def mousePressEvent(self, event) -> None:  # noqa: N802
        # Clicking a page dot switches pages; clicking the veil closes Launchpad.
        dot_y = self.grid.geometry().bottom() + PAGE_DOTS_Y_OFFSET
        point = event.position().toPoint()
        center = self.width() // 2
        for i in range(self._page_count):
            x = center + (i - (self._page_count - 1) / 2) * 20
            if abs(point.x() - x) <= 12 and abs(point.y() - dot_y) <= 12:
                self._page = i
                self._populate(self.search.text())
                return
        self.close()

    def _navigate(self, delta: int) -> None:
        count = self.grid.count()
        if not count:
            return
        row = (self.grid.currentRow() + delta) % count
        self.grid.setCurrentRow(row)
        self.grid.scrollToItem(self.grid.item(row))

    def _activate_current(self) -> None:
        self._activate_item(self.grid.currentItem())

    def _select_item(self, item: QListWidgetItem) -> None:
        self.grid.setCurrentItem(item)

    def _activate_item(self, item: QListWidgetItem | None) -> None:
        row = self.grid.row(item) if item is not None else -1
        start = self._page * self._per_page
        index = start + row
        if not (0 <= row < self.grid.count() and index < len(self._visible)):
            return
        target = self._visible[index]
        self.close()
        target.launch()


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("AppleDock Applications")
    window = LauncherWindow()
    window.show_at(QPoint(0, 0))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
