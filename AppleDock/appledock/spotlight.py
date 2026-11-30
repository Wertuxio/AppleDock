"""Spotlight — Liquid Glass application and file search."""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QLineEdit, QWidget

import apps
import config
from glass import glyph_pixmap, rgba, ui_font
from popup import GlassPopup

ROW_HEIGHT = 44
PADDING = 10


@dataclass
class Result:
    title: str
    subtitle: str
    icon: QPixmap | None
    action: Callable[[], None]
    kind: str = "app"


class SearchField(QLineEdit):
    navigate = pyqtSignal(int)
    accepted = pyqtSignal()
    dismissed = pyqtSignal()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self.navigate.emit(1 if key == Qt.Key.Key_Down else -1)
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.accepted.emit()
            return
        if key == Qt.Key.Key_Escape:
            self.dismissed.emit()
            return
        super().keyPressEvent(event)


class ResultsView(QWidget):
    activated = pyqtSignal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.results: list[Result] = []
        self.selected = 0
        self.scroll = 0
        self.setMouseTracking(True)
        self.setMinimumHeight(200)

    def set_results(self, results: list[Result]) -> None:
        self.results = results
        self.selected = 0
        self.scroll = 0
        self.update()

    def move(self, delta: int) -> None:
        if not self.results:
            return
        self.selected = (self.selected + delta) % len(self.results)
        self._ensure_visible()
        self.update()

    def _ensure_visible(self) -> None:
        top = self.selected * ROW_HEIGHT
        view_height = self.height()
        if top < self.scroll:
            self.scroll = top
        elif top + ROW_HEIGHT > self.scroll + view_height:
            self.scroll = top + ROW_HEIGHT - view_height
        self.scroll = max(0, min(self.scroll, max(0, len(self.results) * ROW_HEIGHT - view_height)))

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        dark = bool(config.load().get("dark"))
        title_color = rgba(240, 243, 250) if dark else rgba(24, 26, 32)
        subtitle_color = rgba(165, 172, 186) if dark else rgba(110, 115, 126)
        if not self.results:
            painter.setFont(ui_font(13))
            painter.setPen(QPen(subtitle_color))
            painter.drawText(self.rect(), int(Qt.AlignmentFlag.AlignCenter), "Ничего не найдено")
            return
        for index, result in enumerate(self.results):
            top = index * ROW_HEIGHT - self.scroll
            if top + ROW_HEIGHT < 0 or top > self.height():
                continue
            row = QRectF(PADDING, top + 2, self.width() - PADDING * 2, ROW_HEIGHT - 4)
            if index == self.selected:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(10, 132, 255))
                painter.drawRoundedRect(row, 9.0, 9.0)
                primary = rgba(255, 255, 255)
                secondary = rgba(255, 255, 255, 205)
            else:
                primary = title_color
                secondary = subtitle_color
            icon_size = 28
            if result.icon is not None and not result.icon.isNull():
                painter.drawPixmap(
                    QRectF(row.left() + 9, row.center().y() - icon_size / 2, icon_size, icon_size),
                    result.icon,
                    QRectF(0, 0, result.icon.width(), result.icon.height()),
                )
            text_left = row.left() + 47
            painter.setFont(ui_font(12, QFont.Weight.Medium))
            painter.setPen(QPen(primary))
            title_rect = QRectF(text_left, row.top() + 5, row.width() - 60, 18)
            metrics = painter.fontMetrics()
            painter.drawText(
                title_rect,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                metrics.elidedText(result.title, Qt.TextElideMode.ElideRight, int(title_rect.width())),
            )
            painter.setFont(ui_font(10))
            painter.setPen(QPen(secondary))
            subtitle_rect = QRectF(text_left, row.top() + 21, row.width() - 60, 15)
            metrics = painter.fontMetrics()
            painter.drawText(
                subtitle_rect,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                metrics.elidedText(result.subtitle, Qt.TextElideMode.ElideMiddle, int(subtitle_rect.width())),
            )
            if index == self.selected:
                painter.setFont(ui_font(10))
                painter.setPen(QPen(rgba(255, 255, 255, 190)))
                arrow = QRectF(row.right() - 46, row.center().y() - 8, 38, 16)
                painter.drawLine(
                    QPointF(arrow.right() - 12, arrow.center().y() - 5),
                    QPointF(arrow.right() - 4, arrow.center().y()),
                )
                painter.drawLine(
                    QPointF(arrow.right() - 12, arrow.center().y() + 5),
                    QPointF(arrow.right() - 4, arrow.center().y()),
                )
                painter.drawLine(
                    QPointF(arrow.right() - 14, arrow.center().y()),
                    QPointF(arrow.right() - 2, arrow.center().y()),
                )

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        index = int((event.position().y() + self.scroll) // ROW_HEIGHT)
        if 0 <= index < len(self.results) and index != self.selected:
            self.selected = index
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        index = int((event.position().y() + self.scroll) // ROW_HEIGHT)
        if 0 <= index < len(self.results):
            self.activated.emit(index)

    def wheelEvent(self, event) -> None:  # noqa: N802
        self.scroll = max(0, self.scroll - int(event.angleDelta().y() / 3))
        self.scroll = min(self.scroll, max(0, len(self.results) * ROW_HEIGHT - self.height()))
        self.update()


class SpotlightWindow(GlassPopup):
    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowTitle("Spotlight")
        self.setFixedSize(620, 424)
        self._results: list[Result] = []
        self._app_results: list[Result] = []
        self._file_timer = QTimer(self)
        self._file_timer.setSingleShot(True)
        self._file_timer.setInterval(260)
        self._file_timer.timeout.connect(self._search_files)
        self._all_apps = apps.load_cached_apps()

        self.search = SearchField(self)
        self.search.setPlaceholderText("Поиск приложений и файлов")
        self.search.setFrame(False)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._on_text)
        self.search.navigate.connect(self._navigate)
        self.search.accepted.connect(self._activate_selected)
        self.search.dismissed.connect(self.close)

        self.results_view = ResultsView(self)
        self.results_view.activated.connect(self._activate_index)

        self._apply_style()
        self._populate("")

    def _apply_style(self) -> None:
        dark = bool(self.cfg.get("dark"))
        text = "#f0f3fa" if dark else "#181a20"
        muted = "#9aa2b4" if dark else "#6a6f7a"
        self.search.setStyleSheet(
            f"""
            QLineEdit {{
                background: transparent;
                border: none;
                color: {text};
                font-size: 21px;
                padding: 4px 2px;
                selection-background-color: #0a84ff;
            }}
            QLineEdit::placeholder {{ color: {muted}; }}
            """
        )
        self.search.setFont(ui_font(21))

    def focus(self) -> None:
        self.search.setText("")
        self._populate("")
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def show_at(self, position: QPoint) -> None:
        self.cfg = config.load()
        self._all_apps = apps.load_cached_apps()
        self._apply_style()
        super().show_at(position)
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.activateWindow()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.search.setGeometry(38, 16, self.width() - 60, 34)
        self.results_view.setGeometry(10, 62, self.width() - 20, self.height() - 76)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pixmap = glyph_pixmap("search", 19, "#f0f3fa" if self.cfg.get("dark") else "#3a3f4a", self.devicePixelRatioF())
        painter.drawPixmap(16, 25, pixmap)
        dark = bool(self.cfg.get("dark"))
        painter.setPen(QPen(rgba(255, 255, 255, 34) if dark else rgba(0, 0, 0, 24), 1.0))
        painter.drawLine(QPointF(18, 58), QPointF(self.width() - 18, 58))

    def _on_text(self, text: str) -> None:
        self._populate(text)
        if len(text.strip()) >= 3:
            self._file_timer.start()
        else:
            self._file_timer.stop()

    def _app_result(self, app_obj: apps.DesktopApp) -> Result:
        pixmap = app_obj.pixmap(28, self.devicePixelRatioF())
        return Result(
            title=app_obj.name,
            subtitle=app_obj.comment or app_obj.id,
            icon=pixmap,
            action=lambda item=app_obj: item.launch(),
            kind="app",
        )

    def _populate(self, query: str) -> None:
        query = query.strip().lower()
        results: list[Result] = []
        if not query:
            pinned = config.load().get("pinned") or []
            by_id = {app.id: app for app in self._all_apps}
            seen = set()
            for app_id in pinned:
                app_obj = by_id.get(app_id)
                if app_obj is not None and app_obj.id not in seen:
                    results.append(self._app_result(app_obj))
                    seen.add(app_obj.id)
            for app_obj in sorted(self._all_apps, key=lambda item: item.name.lower()):
                if len(results) >= 7:
                    break
                if app_obj.id in seen or app_obj.no_display:
                    continue
                results.append(self._app_result(app_obj))
                seen.add(app_obj.id)
        else:
            scored: list[tuple[int, apps.DesktopApp]] = []
            for app_obj in self._all_apps:
                if app_obj.no_display:
                    continue
                haystack = f"{app_obj.name} {app_obj.id} {app_obj.comment} {app_obj.keywords}".lower()
                if query not in haystack:
                    continue
                score = 0
                if app_obj.name.lower().startswith(query):
                    score = 100
                elif app_obj.name.lower().split()[0].startswith(query):
                    score = 80
                elif query in app_obj.name.lower():
                    score = 60
                else:
                    score = 30
                scored.append((score, app_obj))
            scored.sort(key=lambda pair: (-pair[0], pair[1].name.lower()))
            for _score, app_obj in scored[: config.load().get("spotlight_max_results", 9)]:
                results.append(self._app_result(app_obj))
        self._results = results
        self._app_results = list(results)
        self.results_view.set_results(results)

    def _search_files(self) -> None:
        query = self.search.text().strip()
        if len(query) < 3:
            return
        base = list(getattr(self, "_app_results", []))
        if len(base) >= int(self.cfg.get("spotlight_max_results", 9)):
            return
        limit = max(2, int(self.cfg.get("spotlight_max_results", 9)) - len(base))
        known = {result.subtitle for result in base}
        for name, path in apps.search_files(query, limit=limit):
            if path in known:
                continue
            pixmap = apps.file_icon(path, 28, self.devicePixelRatioF())
            base.append(
                Result(
                    title=name,
                    subtitle=path,
                    icon=pixmap,
                    action=lambda target=path: apps.open_uri(target),
                    kind="file",
                )
            )
        self._results = base
        self.results_view.set_results(base)

    def _navigate(self, delta: int) -> None:
        self.results_view.move(delta)

    def _activate_selected(self) -> None:
        self._activate_index(self.results_view.selected)

    def _activate_index(self, index: int) -> None:
        if not (0 <= index < len(self._results)):
            return
        result = self._results[index]
        self.close()
        QTimer.singleShot(0, result.action)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)


def main() -> int:
    from PyQt6.QtWidgets import QApplication

    app = QApplication(sys.argv)
    app.setApplicationName("AppleDock Spotlight")
    window = SpotlightWindow()
    window.show_at(QPoint(400, 80))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
