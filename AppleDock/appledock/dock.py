"""AppleDock — the macOS 27 Liquid Glass dock."""

from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass, field

from PyQt6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
    QRegion,
)
from PyQt6.QtWidgets import QApplication, QWidget

import apps
import config
import minimize_anim
import system
from glass import paint_glass, rgba, ui_font
from popup import MenuItem, PopupMenu
from x11 import x11

SEPARATOR_GAP = 14
LAUNCHER_KEY = "__launcher__"


def launcher_entry() -> "DockEntry":
    """The macOS-style Launchpad icon always sits first in the Dock."""
    return DockEntry(key=LAUNCHER_KEY, name="Все приложения", special="launcher", pinned=True)


@dataclass
class DockEntry:
    key: str
    name: str
    app: apps.DesktopApp | None = None
    pinned: bool = False
    special: str = ""
    windows: list[int] = field(default_factory=list)
    bounce_start: float = 0.0
    pixmap_cache: dict = field(default_factory=dict, repr=False)
    last_icon_key: str = ""
    discovered: float = field(default_factory=time.monotonic)


class Dock(QWidget):
    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowTitle("AppleDock")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_AlwaysShowToolTips, True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self.cfg = config.load()
        self.x11 = x11()
        self.dpr = float(self.devicePixelRatioF() or 1.0)
        self.app_list = apps.load_cached_apps()
        self.pinned_ids: list[str] = list(self.cfg.get("pinned") or [])
        if not self.pinned_ids:
            self.pinned_ids = apps.default_pinned(self.app_list)
            config.update(pinned=self.pinned_ids)
            self.cfg = config.load()

        self.entries: list[DockEntry] = []
        self._windows_cache: list[int] = []
        self._mouse_x: float | None = None
        self._smooth_mouse: float | None = None
        self._hovered: int = -1
        self._hover_since: float = 0.0
        self._label_alpha: float = 0.0
        self._show: float = 0.0 if self.cfg.get("autohide", True) else 1.0
        self._target_show: float = 0.0
        self._keep_until: float = 0.0
        self._dock_hovering: bool = False
        self._last_edge_pos: QPoint | None = None
        self._capsule = QRectF()
        self._icon_rects: list[QRectF] = []
        self._scales: list[float] = []
        self._menu_open = False
        self._tick_count = 0
        self._last_target = 0.0 if self.cfg.get("autohide", True) else 1.0
        self._popup: PopupMenu | None = None
        self._last_geometry_key = ""
        self._dirty = True
        self._screen = QGuiApplication.primaryScreen()
        self._screen_area = self._screen.availableGeometry()
        self._panel_top = 0
        self._mask_rect: QRect | None = None
        self._static_mask = QRect()
        self._input_key: tuple | None = None
        self._trash_full_cached = False
        self._blur_key: tuple[int, int, int, int] | None = None
        self._icon_theme_name = str(self.cfg.get("icon_theme") or "hicolor")

        self._build_entries()
        self._compute_window_geometry()

        wid = int(self.winId())
        self.x11.prepare_dock_window(wid, 0)
        self._blur_key = None
        try:
            self._screen.availableGeometryChanged.connect(self._screen_changed)
            self._screen.geometryChanged.connect(self._screen_changed)
        except Exception:
            pass

        self._poll = QTimer(self)
        self._poll.setInterval(420)
        self._poll.timeout.connect(self.refresh_windows)
        self._poll.start()
        self._tick = QTimer(self)
        self._tick.setInterval(16)
        self._tick.timeout.connect(self._on_tick)
        self._tick.start()

        self._config_watcher = config.ConfigWatcher(self)
        self._config_watcher.changed.connect(self._reload_config)

        # Жёлтая кнопка Openbox сворачивает окно минуя наш вызов — ловим её.
        minimize_anim.set_target_resolver(self._target_for_wid)
        minimize_anim.start_monitor()

        self.show()
        self.raise_()
        if self.cfg.get("autohide", True):
            # В автоскрытии стартуем спрятанными, без «мигания» при входе.
            self._target_show = 0.0
            self._show = 0.0
        else:
            self._target_show = 1.0
            self._show = 1.0
        self._apply_show_state(force=True)
        self.refresh_windows()

    # ------------------------------------------------------------- entries

    def _build_entries(self) -> None:
        by_id = {app.id: app for app in self.app_list}
        entries: list[DockEntry] = []
        for app_id in self.pinned_ids:
            app = by_id.get(app_id)
            if app is None:
                continue
            entries.append(DockEntry(key=app_id, name=app.name, app=app, pinned=True))
        if not entries:
            for app in self.app_list[:6]:
                entries.append(DockEntry(key=app.id, name=app.name, app=app, pinned=True))
        entries.append(DockEntry(key="__trash__", name="Корзина", special="trash"))
        self.entries = [launcher_entry()] + entries

    def _ensure_running_entry(self, key: str, name: str, app_obj, wid: int) -> DockEntry:
        for entry in self.entries:
            if entry.key == key:
                return entry
        entry = DockEntry(key=key, name=name, app=app_obj)
        insert_at = len(self.entries)
        for index, existing in enumerate(self.entries):
            if existing.special == "trash":
                insert_at = index
                break
        self.entries.insert(insert_at, entry)
        return entry

    # ------------------------------------------------------- window polling

    def refresh_windows(self) -> None:
        self.app_list = apps.load_cached_apps()
        by_id = {app.id: app for app in self.app_list}
        for entry in self.entries:
            if entry.app is None and entry.pinned and entry.key in by_id:
                entry.app = by_id[entry.key]
        clients = []
        own_pid = os.getpid()
        for wid in self.x11.client_list():
            if not self.x11.is_normal_window(wid):
                continue
            instance, klass = self.x11.window_class(wid)
            if "appledock" in f"{instance}{klass}".lower():
                continue
            pid = self.x11.window_pid(wid)
            if pid is not None and pid == own_pid:
                continue
            clients.append(wid)
        groups: dict[str, dict] = {}
        for wid in clients:
            instance, klass = self.x11.window_class(wid)
            app_obj = apps.match_window(self.app_list, instance, klass, self.x11.window_name(wid))
            if app_obj is not None:
                key = app_obj.id
                name = app_obj.name
            else:
                base = (klass or instance or "window").lower()
                key = f"win:{base}"
                name = klass or instance or "Приложение"
            group = groups.setdefault(key, {"name": name, "app": app_obj, "windows": []})
            group["windows"].append(wid)
        # drop stale running entries
        stale = []
        for entry in self.entries:
            if entry.pinned or entry.special:
                continue
            if entry.key not in groups and not entry.key.startswith("win:"):
                stale.append(entry)
            elif entry.key.startswith("win:") and entry.key not in groups:
                stale.append(entry)
        for entry in stale:
            self.entries.remove(entry)
        for entry in self.entries:
            if entry.pinned or entry.special:
                entry.windows = list(groups.get(entry.key, {}).get("windows", []))
                if entry.app is None:
                    entry.app = by_id.get(entry.key)
            else:
                entry.windows = list(groups.get(entry.key, {}).get("windows", []))
        ordered = []
        seen = set()
        for entry in self.entries:
            if entry.key in groups and not entry.pinned and not entry.special:
                ordered.append(entry)
                seen.add(entry.key)
        for key, group in groups.items():
            if key in seen:
                continue
            entry = self._ensure_running_entry(key, group["name"], group["app"], group["windows"][-1])
            entry.windows = list(group["windows"])
            ordered.append(entry)
        # preserve pinned order, then running order, then trash
        pinned_entries = [entry for entry in self.entries if entry.pinned]
        trash_entries = [entry for entry in self.entries if entry.special == "trash"]
        running_entries = [entry for entry in ordered if not entry.pinned and not entry.special]
        self.entries = pinned_entries + running_entries + trash_entries
        self._trash_full_cached = not apps.trash_is_empty()
        self._dirty = True
        self.update()

    # ------------------------------------------------------------ geometry

    def _icon_size(self) -> float:
        return float(self.cfg.get("icon_size", 52))

    def _magnification(self) -> float:
        return float(self.cfg.get("magnification", 1.62))

    def _compute_sizes(self) -> tuple[float, float, float, int, int]:
        area = self._screen_area
        icon = self._icon_size()
        mag = self._magnification()
        gap = 9.0
        count = max(1, len(self.entries))
        usable = area.width() * 0.86
        base_total = count * icon + (count - 1) * gap
        if base_total > usable:
            icon = max(28.0, (usable - (count - 1) * gap) / count)
            base_total = count * icon + (count - 1) * gap
        capsule_height = icon + 20.0
        # Запас ~1 иконка с каждой стороны: увеличенная капсула не касается
        # краёв окна, поэтому маску не нужно перестраивать на каждом кадре.
        window_width = int(
            min(area.width() - 8, base_total + icon * (mag - 1) * 2.6 + 64 + icon * 2)
        )
        # +20 px сверху — место под подпись, чтобы она не обрезалась.
        window_height = int(icon * mag + 26 + 30 + 20)
        return icon, mag, capsule_height, window_width, window_height

    def _compute_window_geometry(self) -> None:
        icon, mag, capsule_height, window_width, window_height = self._compute_sizes()
        self._screen_area = (QGuiApplication.primaryScreen() or self._screen).availableGeometry()
        area = self._screen_area
        x = area.left() + (area.width() - window_width) // 2
        y = area.top() + area.height() - window_height
        self.setFixedSize(window_width, window_height)
        self._base_pos = QPoint(x, y)
        self._capsule_height = capsule_height
        self._capsule_top = window_height - 20 - 10 - capsule_height
        self._icon_size_effective = icon
        self._hidden_pos = QPoint(x, int(area.top() + area.height() - self._capsule_top + 2))
        self._static_mask = QRect(0, 0, window_width, window_height)
        if hasattr(self, "_show"):
            self._apply_show_state(force=True)
        else:
            self.move(self._base_pos)
        self._last_geometry_key = f"{area.width()}x{area.height()}:{window_width}x{window_height}"
        self._dirty = True
        self._blur_key = None
        self._mask_rect = None

    def _screen_changed(self, *_args) -> None:
        self._screen_area = (QGuiApplication.primaryScreen() or self._screen).availableGeometry()
        self._compute_window_geometry()

    def _reload_config(self) -> None:
        # Индексы иконок могли поменяться — старое наведение больше не валидно.
        self._hovered = -1
        self._label_alpha = 0.0
        old_icon = self._icon_size()
        self.cfg = config.load()
        theme = str(self.cfg.get("icon_theme") or "hicolor")
        if theme != self._icon_theme_name:
            self._icon_theme_name = theme
            apps.clear_icon_caches()
            apps.configure_icon_theme(theme)
            self.app_list = apps.load_cached_apps()
            for entry in self.entries:
                entry.pixmap_cache.clear()
        self.dpr = float(self.devicePixelRatioF() or 1.0)
        self.pinned_ids = list(self.cfg.get("pinned") or [])
        current_pinned = [
            entry.key for entry in self.entries if entry.pinned and entry.key != LAUNCHER_KEY
        ]
        if self.pinned_ids != current_pinned:
            for entry in self.entries:
                entry.pixmap_cache.clear()
            self._build_entries_preserving()
        if abs(old_icon - self._icon_size()) > 0.1:
            for entry in self.entries:
                entry.pixmap_cache.clear()
        self._compute_window_geometry()
        self.update()

    def _build_entries_preserving(self) -> None:
        running = [entry for entry in self.entries if not entry.pinned and not entry.special]
        trash = [entry for entry in self.entries if entry.special == "trash"]
        by_id = {app.id: app for app in self.app_list}
        pinned = []
        for app_id in self.pinned_ids:
            app = by_id.get(app_id)
            if app is None:
                continue
            existing = next((entry for entry in self.entries if entry.key == app_id), None)
            if existing is not None:
                existing.app = app
                pinned.append(existing)
            else:
                pinned.append(DockEntry(key=app_id, name=app.name, app=app, pinned=True))
        self.entries = (
            [launcher_entry()]
            + pinned
            + running
            + (trash or [DockEntry(key="__trash__", name="Корзина", special="trash")])
        )

    # ---------------------------------------------------------------- paint

    def _launcher_pixmap(self, size: int) -> QPixmap:
        """Rounded gray tile with a 3×3 grid of colorful app squares."""
        dpr = self.dpr
        pixmap = QPixmap(int(size * dpr), int(size * dpr))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        edge = max(1, int(size * 0.02))
        painter.setBrush(QColor(58, 60, 68, 245))
        painter.drawRoundedRect(
            QRectF(edge, edge, size - edge * 2, size - edge * 2), size * 0.22, size * 0.22
        )
        palette = [
            "#ff5f57", "#febc2e", "#ffe15a",
            "#28c840", "#34c759", "#5ac8fa",
            "#0a84ff", "#5e5ce6", "#bf5af2",
        ]
        pad = size * 0.17
        gap = size * 0.075
        cell = (size - pad * 2 - gap * 2) / 3
        for index, color in enumerate(palette):
            row, col = divmod(index, 3)
            x = pad + col * (cell + gap)
            y = pad + row * (cell + gap)
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(QRectF(x, y, cell, cell), cell * 0.28, cell * 0.28)
        painter.end()
        return pixmap

    def _pixmap_for(self, entry: DockEntry, size: float) -> QPixmap:
        key = (int(size), round(self.dpr, 2), tuple(entry.windows), entry.special, self._trash_full_cached)
        cached = entry.pixmap_cache.get(key)
        if cached is not None:
            return cached
        pixmap = None
        if entry.special == "launcher":
            pixmap = self._launcher_pixmap(int(size))
        elif entry.special == "trash":
            name = "user-trash-full" if self._trash_full else "user-trash"
            icon = apps.theme_icon(name)
            if icon.isNull():
                icon = apps.theme_icon("user-trash")
            if icon.isNull():
                icon = apps.theme_icon("folder")
            from glass import render_app_icon

            pixmap = render_app_icon(icon, int(size), self.dpr, gloss=True)
        else:
            if entry.windows:
                for wid in reversed(entry.windows):
                    candidate = apps.window_icon(wid, int(size), self.dpr, self.x11)
                    if candidate is not None:
                        pixmap = candidate
                        break
            if pixmap is None and entry.app is not None:
                pixmap = entry.app.pixmap(int(size), self.dpr)
            if pixmap is None:
                from glass import render_app_icon

                pixmap = render_app_icon(QIcon.fromTheme("application-x-executable"), int(size), self.dpr)
        entry.pixmap_cache[key] = pixmap
        if len(entry.pixmap_cache) > 12:
            for stale in list(entry.pixmap_cache)[:4]:
                entry.pixmap_cache.pop(stale, None)
        return pixmap

    @property
    def _trash_full(self) -> bool:
        return self._trash_full_cached

    def _layout(self) -> None:
        count = len(self.entries)
        if count == 0:
            self._icon_rects = []
            self._scales = []
            return
        icon = self._icon_size_effective
        gap = 9.0
        mag = self._magnification()
        mouse = self._smooth_mouse
        radius = icon * 2.15
        cx_window = self.width() / 2.0

        base_widths = [icon] * count
        total_base = sum(base_widths) + gap * (count - 1)
        base_start = cx_window - total_base / 2.0
        base_centers = []
        cursor = base_start
        for width in base_widths:
            base_centers.append(cursor + width / 2.0)
            cursor += width + gap

        scales = [1.0] * count
        if mouse is not None:
            for index, center in enumerate(base_centers):
                distance = abs(mouse - center)
                if distance < radius:
                    factor = 1.0 + (mag - 1.0) * (0.5 + 0.5 * math.cos(math.pi * distance / radius))
                    scales[index] = max(1.0, factor)

        for _ in range(2):
            widths = [icon * scale for scale in scales]
            total = sum(widths) + gap * (count - 1)
            start = cx_window - total / 2.0
            centers = []
            pos = start
            for width in widths:
                centers.append(pos + width / 2.0)
                pos += width + gap
            if mouse is None:
                break
            new_scales = [1.0] * count
            for index, center in enumerate(centers):
                distance = abs(mouse - center)
                if distance < radius:
                    new_scales[index] = max(
                        1.0, 1.0 + (mag - 1.0) * (0.5 + 0.5 * math.cos(math.pi * distance / radius))
                    )
            scales = new_scales

        widths = [icon * scale for scale in scales]
        total = sum(widths) + gap * (count - 1)
        start = cx_window - total / 2.0
        capsule = QRectF(
            cx_window - (total + 24) / 2.0,
            self._capsule_top,
            total + 24,
            self._capsule_height,
        )
        self._capsule = capsule
        icon_bottom = capsule.bottom() - 10.0
        rects = []
        x = start
        for width, scale in zip(widths, scales):
            height = icon * scale
            rect = QRectF(x, icon_bottom - height, width, height)
            rects.append(rect)
            x += width + gap
        self._icon_rects = rects
        self._scales = scales
        self._update_mask()
        self._update_blur_region(capsule)

    def _update_blur_region(self, capsule: QRectF) -> None:
        if not config.blur_enabled():
            return
        if capsule.width() < 4 or capsule.height() < 4:
            return
        # Чуть больше капсулы: тёмная кромка blur-региона прячется под тенью,
        # а не рисуется прямоугольником вокруг дока.
        rect = capsule.adjusted(-10, -10, 10, 10).toRect()
        rect = rect.intersected(self.rect())
        key = (rect.x() // 8, rect.y(), rect.width() // 8, rect.height())
        if key == self._blur_key:
            return
        self._blur_key = key
        try:
            self.x11.set_blur_rects(
                int(self.winId()),
                [(rect.x(), rect.y(), rect.width(), rect.height())],
            )
        except Exception:
            pass

    def _update_mask(self) -> None:
        """Маска фиксируется по размеру окна.

        Раньше она следовала за капсулой и менялась на каждом кадре
        увеличения — из-за этого по краям дока появлялись чёрные полосы.
        Прозрачные поля вокруг капсулы при этом должны пропускать клики,
        поэтому отдельно обновляется XShape-область ввода.
        """
        rect = self._static_mask
        if rect is None or rect.isEmpty():
            return
        if self._mask_rect != rect:
            self._mask_rect = rect
            self.setMask(QRegion(rect))
        self._update_input_region()

    def _update_input_region(self) -> None:
        capsule = self._capsule
        rects: list[tuple[int, int, int, int]] = []
        if self._show > 0.5 and capsule.width() > 4:
            # Вверх — с запасом под увеличенные иконки и подпись.
            hit = capsule.adjusted(-14, -46, 14, 14)
            hit = hit.intersected(QRectF(self.rect()))
            if hit.width() > 2 and hit.height() > 2:
                rects.append((int(hit.x()), int(hit.y()), int(hit.width()), int(hit.height())))
        key = tuple(rects)
        if key == self._input_key:
            return
        self._input_key = key
        try:
            self.x11.set_input_rects(int(self.winId()), rects)
        except Exception:
            pass

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self.entries:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        self._layout()
        dark = bool(self.cfg.get("dark", False))
        radius = self._capsule.height() / 2.0
        paint_glass(painter, self._capsule, radius, float(self.cfg.get("glass", 0.32)), dark, shadow=True)

        hovered_rect = None
        for index, entry in enumerate(self.entries):
            rect = self._icon_rects[index]
            scale = self._scales[index]
            offset = 0.0
            if entry.bounce_start:
                elapsed = time.monotonic() - entry.bounce_start
                if elapsed > 0.9:
                    entry.bounce_start = 0.0
                else:
                    offset = -abs(math.sin(elapsed * math.pi * 3.2)) * 16.0 * (1.0 - elapsed / 0.9)
            target = QRectF(rect.x(), rect.y() + offset, rect.width(), rect.height())
            pixmap = self._pixmap_for(entry, max(16, int(self._icon_size() * self._magnification()) + 6))
            if pixmap is not None and not pixmap.isNull():
                painter.drawPixmap(target, pixmap, QRectF(0, 0, pixmap.width(), pixmap.height()))
            if abs(scale - 1.0) > 0.02:
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            if entry.windows:
                dot_y = self._capsule.bottom() - 5.5
                dot_alpha = 235 if index == self._hovered else 170
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(rgba(255, 255, 255, dot_alpha) if dark else rgba(20, 22, 28, dot_alpha))
                painter.drawEllipse(QPointF(rect.center().x(), dot_y), 2.1, 2.1)
            if index == self._hovered:
                hovered_rect = QRectF(rect.x(), rect.y() + offset, rect.width(), rect.height())
        self._paint_separators(painter)
        if hovered_rect is not None and self._label_alpha > 0.02:
            self._paint_label(painter, self.entries[self._hovered].name, hovered_rect)
        painter.end()

    def _paint_separators(self, painter: QPainter) -> None:
        if len(self._icon_rects) < 2:
            return
        running_first = next(
            (index for index, entry in enumerate(self.entries) if not entry.pinned and not entry.special),
            None,
        )
        trash_first = next(
            (index for index, entry in enumerate(self.entries) if entry.special == "trash"),
            None,
        )
        boundaries = []
        if running_first:
            boundaries.append(running_first)
        if trash_first and trash_first > 0:
            boundaries.append(trash_first)
        top = self._capsule.top() + self._capsule.height() * 0.22
        bottom = self._capsule.bottom() - self._capsule.height() * 0.22
        dark = bool(self.cfg.get("dark"))
        for boundary in sorted(set(boundaries)):
            if boundary <= 0 or boundary >= len(self._icon_rects):
                continue
            x = (self._icon_rects[boundary - 1].right() + self._icon_rects[boundary].left()) / 2.0
            painter.setPen(QPen(rgba(255, 255, 255, 68) if dark else rgba(20, 22, 28, 58), 1.0))
            painter.drawLine(QPointF(x, top), QPointF(x, bottom))

    def _paint_label(self, painter: QPainter, text: str, icon_rect: QRectF) -> None:
        font = ui_font(12, QFont.Weight.Medium)
        width = QFontMetricsF(font).horizontalAdvance(text) + 20
        height = 22.0
        center = icon_rect.center().x()
        # Отступ сверху оставляем под тень подписи: иначе она обрезается
        # верхней кромкой окна дока.
        top = max(22.0, icon_rect.top() - height - 8)
        left = max(4.0, min(center - width / 2, self.width() - width - 4.0))
        rect = QRectF(left, top, width, height)
        painter.save()
        painter.setOpacity(max(0.0, min(1.0, self._label_alpha)))
        paint_glass(painter, rect, 8.0, min(0.8, float(self.cfg.get("glass", 0.32)) + 0.2), bool(self.cfg.get("dark")), shadow=True)
        painter.setFont(font)
        painter.setPen(QPen(rgba(245, 246, 250) if self.cfg.get("dark") else rgba(25, 27, 32)))
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), text)
        painter.restore()

    # --------------------------------------------------------------- events

    def _hit(self, position: QPointF) -> int:
        for index, rect in enumerate(self._icon_rects):
            if rect.adjusted(-3, -4, 3, 3).contains(position):
                return index
        return -1

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._mouse_x = event.position().x()
        index = self._hit(event.position())
        if index != self._hovered:
            self._hovered = index
            self._hover_since = time.monotonic()
            self._label_alpha = 0.0
        self._dirty = True

    def enterEvent(self, event) -> None:  # noqa: N802
        self._dirty = True
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._mouse_x = None
        self._hovered = -1
        self._label_alpha = 0.0
        self._dirty = True
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        index = self._hit(event.position())
        if index < 0:
            if self.cfg.get("autohide", True) and event.button() == Qt.MouseButton.LeftButton:
                self._show = 0.0
                self._target_show = 0.0
                self._apply_show_state()
                self._dirty = True
            return
        entry = self.entries[index]
        if event.button() == Qt.MouseButton.LeftButton:
            self._activate(entry)
        elif event.button() == Qt.MouseButton.RightButton:
            self._open_menu(entry, index)

    def wheelEvent(self, event) -> None:  # noqa: N802
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            step = 1 if event.angleDelta().y() > 0 else -1
            config.update(icon_size=max(32, min(80, int(self._icon_size() + step * 2))))
            self._reload_config()

    # ------------------------------------------------------------- actions

    def _dock_target(self, entry: DockEntry) -> QRectF | None:
        """Глобальный прямоугольник иконки дока — цель анимации сворачивания."""
        try:
            index = self.entries.index(entry)
        except ValueError:
            return None
        if index < 0 or index >= len(self._icon_rects):
            return None
        rect = QRectF(self._icon_rects[index])
        rect.translate(float(self.x()), float(self.y()))
        return rect

    def _target_for_wid(self, wid: int) -> QRectF | None:
        for entry in self.entries:
            if wid in entry.windows:
                return self._dock_target(entry)
        return None

    def _minimize(self, wid: int, entry: DockEntry | None = None) -> None:
        target = self._dock_target(entry) if entry is not None else None
        if not minimize_anim.minimize(wid, target):
            self.x11.minimize(wid)

    def _activate(self, entry: DockEntry) -> None:
        if entry.special == "launcher":
            system.request_applications()
            return
        if entry.special == "trash":
            apps.open_uri("trash://")
            self._dirty = True
            return
        valid = [wid for wid in entry.windows if wid]
        if not valid:
            if entry.app is not None:
                if entry.app.launch():
                    entry.bounce_start = time.monotonic()
                    entry.windows = []
                    self._dirty = True
                    QTimer.singleShot(900, self.refresh_windows)
            return
        active = self.x11.active_window()
        if active in valid:
            if len(valid) > 1:
                try:
                    current = valid.index(active)
                except ValueError:
                    current = -1
                self.x11.activate(valid[(current + 1) % len(valid)])
            else:
                self._minimize(active, entry)
        else:
            target_wid = valid[-1]
            target = self._dock_target(entry)
            if not (
                self.x11.is_minimized(target_wid)
                and minimize_anim.restore(target_wid, target)
            ):
                self.x11.activate(target_wid)
        self._dirty = True

    def _open_menu(self, entry: DockEntry, index: int) -> None:
        if self._popup is not None:
            try:
                self._popup.close()
            except RuntimeError:
                pass
            self._popup = None
        items: list[MenuItem] = [MenuItem(label=entry.name, enabled=False)]
        items.append(MenuItem(separator=True))
        if entry.special == "launcher":
            items.append(MenuItem(label="Открыть Launchpad", callback=system.request_applications))
            items.append(MenuItem(separator=True))
            items.append(MenuItem(label="Горячая клавиша: Win", enabled=False))
        elif entry.special == "trash":
            items.append(MenuItem(label="Открыть корзину", callback=lambda: apps.open_uri("trash://")))
            items.append(MenuItem(label="Очистить корзину", callback=apps.empty_trash, danger=True))
            items.append(MenuItem(separator=True))
            items.append(MenuItem(label="Свойства", callback=lambda: apps.open_uri("trash://")))
        else:
            if entry.app is not None:
                items.append(MenuItem(label="Новое окно", callback=lambda: self._launch_new(entry)))
            if entry.windows:
                items.append(MenuItem(label="Показать все окна", callback=lambda: self._show_all(entry)))
                items.append(MenuItem(label="Свернуть", callback=lambda: [self._minimize(wid, entry) for wid in entry.windows]))
            if entry.app is not None:
                if entry.pinned:
                    items.append(MenuItem(label="Убрать из Dock", callback=lambda: self._toggle_pin(entry)))
                else:
                    items.append(MenuItem(label="Оставить в Dock", callback=lambda: self._toggle_pin(entry)))
            else:
                if entry.key.startswith("win:"):
                    items.append(MenuItem(label="Оставить в Dock", callback=lambda: self._toggle_pin(entry)))
            if entry.windows or entry.app is not None:
                items.append(MenuItem(separator=True))
            if entry.windows:
                items.append(MenuItem(label="Завершить", callback=lambda: [self.x11.close(wid) for wid in entry.windows], danger=True))
        menu = PopupMenu(items, None)
        menu.closed.connect(self._menu_closed)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._popup = menu
        self._menu_open = True
        icon_rect = self._icon_rects[index]
        anchor = self.mapToGlobal(QPoint(int(icon_rect.center().x()), int(self._capsule.top())))
        menu.show_at(anchor, above=True)
        self._target_show = 1.0

    def _menu_closed(self) -> None:
        self._menu_open = False
        self._popup = None

    def _launch_new(self, entry: DockEntry) -> None:
        if entry.app is not None and entry.app.launch():
            entry.bounce_start = time.monotonic()
            QTimer.singleShot(900, self.refresh_windows)

    def _show_all(self, entry: DockEntry) -> None:
        for wid in entry.windows:
            self.x11.activate(wid)

    def _toggle_pin(self, entry: DockEntry) -> None:
        if entry.app is None:
            return
        pinned = list(self.cfg.get("pinned") or [])
        if entry.pinned:
            pinned = [app_id for app_id in pinned if app_id != entry.key]
        else:
            if entry.key not in pinned:
                pinned.append(entry.key)
        config.update(pinned=pinned)

    # ----------------------------------------------------------------- tick

    def _on_tick(self) -> None:
        now = time.monotonic()
        self._tick_count += 1
        if self._menu_open:
            target_show = 1.0
        elif self._tick_count % 6 == 0:
            target_show = 1.0 if self._should_show() else 0.0
            self._last_target = target_show
        else:
            target_show = self._last_target
        self._target_show = target_show
        difference = target_show - self._show
        if abs(difference) > 0.002:
            speed = 0.22 if target_show > self._show else 0.3
            self._show += difference * speed
            self._show = max(0.0, min(1.0, self._show))
            self._apply_show_state()
            self._dirty = True
        elif abs(difference) > 0.0001:
            self._show = target_show
            self._apply_show_state()
            self._dirty = True

        # Док может подняться под неподвижным курсором (после рывка к нижней
        # кромке) — тогда событий мыши нет. Опроса позиции достаточно, чтобы
        # наведение, увеличение и подпись включались сразу.
        if (
            self._show > 0.5
            and self._tick_count % 3 == 0
            and hasattr(self, "_base_pos")
            and self._capsule.width() > 4
        ):
            cursor = QCursor.pos()
            local = QPointF(cursor.x() - self.x(), cursor.y() - self.y())
            if self._capsule.adjusted(-14, -46, 14, 14).contains(local):
                self._mouse_x = local.x()
                index = self._hit(local)
                if index != self._hovered:
                    self._hovered = index
                    self._hover_since = now
                    self._label_alpha = 0.0
                self._dirty = True

        if self._mouse_x is not None:
            if self._smooth_mouse is None:
                self._smooth_mouse = self._mouse_x
            self._smooth_mouse += (self._mouse_x - self._smooth_mouse) * 0.45
            self._dirty = True
        else:
            self._smooth_mouse = None

        if self._hovered >= 0:
            if now - self._hover_since > 0.32 and self._label_alpha < 1.0:
                self._label_alpha = min(1.0, self._label_alpha + 0.12)
                self._dirty = True
        elif self._label_alpha > 0.0:
            self._label_alpha = max(0.0, self._label_alpha - 0.15)
            self._dirty = True

        if any(entry.bounce_start for entry in self.entries):
            self._dirty = True
        if self._dirty:
            self._dirty = False
            self.update()

    def _should_show(self) -> bool:
        if not self.cfg.get("autohide", True):
            return True
        if self._menu_open or (self._popup is not None and self._popup.isVisible()):
            return True
        now = time.monotonic()
        cursor = QCursor.pos()
        area = self._screen_area

        # Курсор на доке (капсула или подпись над ней) — держим, пока он там.
        hovering = False
        if (
            self._show > 0.5
            and self._capsule.width() > 4
            and hasattr(self, "_base_pos")
        ):
            zone = self._capsule.adjusted(-14, -70, 14, 14).translated(
                float(self._base_pos.x()), float(self._base_pos.y())
            )
            hovering = zone.contains(QPointF(cursor))
        if hovering:
            self._dock_hovering = True
            self._keep_until = now + 1.0
        elif self._dock_hovering:
            # Увели курсор с дока — даём ещё секунду и только потом прячем.
            self._dock_hovering = False
            self._keep_until = now + 1.0

        # Только самый низ экрана: последние 2 пикселя.
        at_edge = cursor.y() >= area.bottom() - 1
        if at_edge:
            moved = (
                self._last_edge_pos is None
                or (cursor - self._last_edge_pos).manhattanLength() >= 2
            )
            self._last_edge_pos = cursor
            # Движение у самой кромки продлевает показ; стоишь неподвижно —
            # через секунду док прячется.
            if not hovering and moved:
                self._keep_until = now + 1.0
        else:
            self._last_edge_pos = None

        if hovering or now < self._keep_until:
            return True

        active = self.x11.active_window()
        if active:
            geometry = self.x11.window_geometry(active)
            if geometry is not None:
                x, y, width, height = geometry
                # Окно во весь экран или окно прижато к низу — не мешаем.
                if height >= area.height() * 0.92 and y <= area.top() + 2:
                    return False
                if y + height >= area.bottom() - 4 and width > area.width() * 0.6:
                    return False
        return False

    def _apply_show_state(self, force: bool = False) -> None:
        if not hasattr(self, "_base_pos"):
            return
        base = self._base_pos
        hidden = self._hidden_pos
        y = int(base.y() + (1.0 - self._show) * (hidden.y() - base.y()))
        if force or y != self.pos().y():
            self.move(base.x(), y)
        if self._show <= 0.01:
            # Док ушёл за экран — сбрасываем наведение, иначе подпись
            # последней иконки «залипает» и появляется снова при показе.
            self._mouse_x = None
            self._hovered = -1
            self._label_alpha = 0.0

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._mask_rect = None
        self._blur_key = None
        self._dirty = True
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        try:
            self.x11.prepare_dock_window(int(self.winId()), 0)
        except Exception:
            pass
        self._blur_key = None
        self._mask_rect = None
        self._dirty = True
        self.update()


def main() -> int:
    import sys

    app = QApplication(sys.argv)
    app.setApplicationName("AppleDock")
    app.setDesktopFileName("appledock")
    apps.configure_icon_theme(str(config.load().get("icon_theme") or "hicolor"))
    system.start_picom()
    dock = Dock()
    dock.setWindowTitle("AppleDock Dock")
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
