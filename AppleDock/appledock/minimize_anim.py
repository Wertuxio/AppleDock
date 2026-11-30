"""Genie-анимация сворачивания/восстановления окон.

Математика воронки (funnel) портирована из проекта macOS Genie
https://github.com/SekiroKenjii/macos-genie (GPL-2.0-or-later): geometry.js
и layoutStrips из genie.js. Вместо Clutter-гомографий здесь каждый слой
рисуется аффинным QPainter-преобразованием — при 128 полосах контур
практически не отличается от проективного.

Openbox не умеет анимировать сворачивание, поэтому AppleDock делает снимок
окна, «всасывает» его в иконку дока и проигрывает эффект в обратную сторону
при восстановлении.
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import (
    QCoreApplication,
    QEasingCurve,
    QObject,
    QPointF,
    QRectF,
    QTimer,
    QVariantAnimation,
    Qt,
)
from PyQt6.QtGui import QGuiApplication, QPainter, QPixmap
from PyQt6.QtWidgets import QWidget

import config

SIDE_BOTTOM, SIDE_TOP, SIDE_RIGHT, SIDE_LEFT = range(4)

_CACHE: dict[int, tuple[float, QPixmap, QRectF]] = {}
_ANIMATOR: "GenieOverlay | None" = None
_TARGET_RESOLVER: Callable[[int], QRectF | None] | None = None
_EXPECTED: dict[int, float] = {}
_MONITOR: "MinimizeMonitor | None" = None


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return min(high, max(low, value))


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def smooth(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def side_curve(t: float, c1: float, c2: float) -> float:
    mt = 1.0 - t
    return 3.0 * mt * mt * t * c1 + 3.0 * mt * t * t * c2 + t * t * t


def _to_funnel(side: int, x: float, y: float, w: float, h: float) -> tuple[float, float, float, float]:
    if side == SIDE_BOTTOM:
        return x, x + w, y, y + h
    if side == SIDE_TOP:
        return x, x + w, -(y + h), -y
    if side == SIDE_RIGHT:
        return y, y + h, x, x + w
    return y, y + h, -(x + w), -x


def funnel_rect_to_local(
    side: int, a0: float, a1: float, b0: float, b1: float
) -> QRectF:
    if side == SIDE_BOTTOM:
        x0, x1, y0, y1 = a0, a1, b0, b1
    elif side == SIDE_TOP:
        x0, x1, y0, y1 = a0, a1, -b1, -b0
    elif side == SIDE_RIGHT:
        x0, x1, y0, y1 = b0, b1, a0, a1
    else:
        x0, x1, y0, y1 = -b1, -b0, a0, a1
    return QRectF(min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))


def knobs() -> dict:
    cfg = config.load()
    return {
        "curvature": float(cfg.get("genie_curvature", 0.85)),
        "absorb": float(cfg.get("genie_absorb", 0.6)),
        "leadFrac": float(cfg.get("genie_lead", 0.58)),
        "trailFrac": float(cfg.get("genie_trail", 0.38)),
        "tailFade": float(cfg.get("genie_fade", 0.08)),
        "strips": int(cfg.get("genie_strips", 128)),
        "minimize_ms": int(cfg.get("genie_minimize_ms", 560)),
        "restore_ms": int(cfg.get("genie_restore_ms", 480)),
    }


def funnel_geometry(win: QRectF, icon: QRectF, settings: dict) -> dict:
    dx = icon.center().x() - win.center().x()
    dy = icon.center().y() - win.center().y()
    if abs(dy) >= abs(dx):
        side = SIDE_BOTTOM if dy >= 0 else SIDE_TOP
    else:
        side = SIDE_RIGHT if dx >= 0 else SIDE_LEFT

    wa0, wa1, wb0, wb1 = _to_funnel(side, 0.0, 0.0, win.width(), win.height())
    ia0, ia1, ib0, ib1 = _to_funnel(
        side,
        icon.left() - win.left(),
        icon.top() - win.top(),
        icon.width(),
        icon.height(),
    )
    curvature = clamp(settings["curvature"], 0.0, 1.0)
    absorb = clamp(settings["absorb"], 0.0, 1.0)
    return {
        "side": side,
        "wa0": wa0,
        "wa1": wa1,
        "wb0": wb0,
        "wb1": wb1,
        "ia0": ia0,
        "ia1": ia1,
        "ib": ib0,
        "depth": max(1.0, ib0 - wb0),
        "bEnd": ib0 + absorb * max(0.0, ib1 - ib0),
        "c1": 0.04 + 0.10 * (1.0 - curvature),
        "c2": lerp(0.55, 0.24, curvature),
        "lead": clamp(settings["leadFrac"], 0.2, 1.0),
        "trail": clamp(settings["trailFrac"], 0.0, 0.8),
    }


def layout_strips(g: dict, progress: float, count: int) -> list[tuple[QRectF, QRectF]]:
    """Возвращает пары (исходная полоса, целевая полоса) в локальных координатах окна."""
    p = clamp(progress, 0.0, 1.0)
    side = g["side"]
    lead = smooth(clamp(p / g["lead"], 0.0, 1.0))
    trail = smooth(clamp((p - g["trail"]) / (1.0 - g["trail"]), 0.0, 1.0))
    b_lead = lerp(g["wb1"], g["bEnd"], lead)
    b_trail = lerp(g["wb0"], g["bEnd"], trail)

    def width_at(b: float) -> tuple[float, float]:
        tau = clamp((b - g["wb0"]) / g["depth"], 0.0, 1.0)
        c = side_curve(tau, g["c1"], g["c2"]) * lead
        return lerp(g["wa0"], g["ia0"], c), lerp(g["wa1"], g["ia1"], c)

    result: list[tuple[QRectF, QRectF]] = []
    step = (g["wb1"] - g["wb0"]) / count
    for index in range(count):
        v0 = index / count
        v1 = (index + 1) / count
        sb0 = g["wb0"] + index * step
        sb1 = sb0 + step + (0.6 if index < count - 1 else 0.0)
        source = funnel_rect_to_local(side, g["wa0"], g["wa1"], sb0, sb1)

        b0 = lerp(b_trail, b_lead, v0)
        b1 = lerp(b_trail, b_lead, v1)
        a_left0, a_right0 = width_at(b0)
        a_left1, a_right1 = width_at(b1)
        # Аффинная аппроксимация трапеции: по 128 полосам разница с
        # гомографией из genie.js незаметна.
        target = funnel_rect_to_local(
            side,
            (a_left0 + a_left1) / 2.0,
            (a_right0 + a_right1) / 2.0,
            b0,
            b1,
        )
        result.append((source, target))
    return result


class GenieOverlay(QWidget):
    def __init__(self) -> None:
        flags = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.NoDropShadowWindowHint
        )
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(False)

        self._pixmap = QPixmap()
        self._origin = QPointF()
        self._geometry: dict | None = None
        self._strip_count = 128
        self._tail_fade = 0.08
        self._progress = 1.0
        self._wid: int | None = None
        self._on_finish: Callable[[], None] | None = None

        self._animation = QVariantAnimation(self)
        self._animation.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._animation.valueChanged.connect(self._set_progress)
        self._animation.finished.connect(self._finished)

    def _set_progress(self, value) -> None:
        self._progress = clamp(float(value))
        self.update()

    def play(
        self,
        wid: int,
        pixmap: QPixmap,
        source: QRectF,
        target: QRectF,
        geometry: dict,
        settings: dict,
        reverse: bool = False,
        on_finish: Callable[[], None] | None = None,
    ) -> None:
        self._animation.stop()
        self._pixmap = pixmap
        self._origin = QPointF(source.topLeft())
        self._geometry = geometry
        self._strip_count = max(16, min(192, settings["strips"]))
        self._tail_fade = clamp(settings["tailFade"], 0.0, 0.3)
        self._wid = wid
        self._on_finish = on_finish
        screen = QGuiApplication.screenAt(source.center().toPoint()) or QGuiApplication.primaryScreen()
        self.setGeometry(screen.geometry())
        self.raise_()
        self.show()
        self._animation.setDuration(settings["restore_ms"] if reverse else settings["minimize_ms"])
        self._animation.setStartValue(1.0 if reverse else 0.0)
        self._animation.setEndValue(0.0 if reverse else 1.0)
        self._animation.start()

    def _finished(self) -> None:
        self.hide()
        callback, self._on_finish = self._on_finish, None
        if callback is not None:
            callback()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._pixmap.isNull() or self._geometry is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        if self._tail_fade > 0 and self._progress > 1.0 - self._tail_fade:
            fade = 1.0 - (self._progress - (1.0 - self._tail_fade)) / self._tail_fade
            painter.setOpacity(clamp(fade))
        for source, target in layout_strips(self._geometry, self._progress, self._strip_count):
            if source.isEmpty() or target.isEmpty():
                continue
            painter.drawPixmap(target.translated(self._origin), self._pixmap, source)
        painter.end()


def set_target_resolver(resolver: Callable[[int], QRectF | None]) -> None:
    """Dock сообщает, куда именно сворачивать окно (иконка этого приложения)."""
    global _TARGET_RESOLVER
    _TARGET_RESOLVER = resolver


def _target_for(wid: int, screen) -> QRectF:
    if _TARGET_RESOLVER is not None:
        try:
            rect = _TARGET_RESOLVER(wid)
            if rect is not None and not rect.isEmpty():
                # Док может быть автоскрыт: тогда иконка физически лежит ниже
                # экрана. Прижимаем цель к нижней кромке, чтобы воронка не
                # уходила за экран.
                area = screen.availableGeometry()
                w, h = rect.width(), rect.height()
                if w <= area.width() and h <= area.height():
                    cx = clamp(rect.center().x(), area.left() + w / 2.0, area.right() - w / 2.0)
                    cy = clamp(rect.center().y(), area.top() + h / 2.0, area.bottom() - h / 2.0)
                    return QRectF(cx - w / 2.0, cy - h / 2.0, w, h)
                return QRectF(rect)
        except Exception:
            pass
    return _default_icon(screen)


class MinimizeMonitor(QObject):
    """Ловит сворачивание, инициированное Openbox (жёлтая кнопка шапки).

    Openbox не шлёт client message для своей кнопки минимизации — он просто
    анмапит окно. Поэтому держим свежий снимок активного окна и по появлению
    признака Iconic проигрываем ту же воронку. Свои собственные сворачивания
    помечаются в ``_EXPECTED``, чтобы анимация не запускалась дважды.
    """

    def __init__(self) -> None:
        super().__init__(QCoreApplication.instance())
        self._timer = QTimer(self)
        self._timer.setInterval(110)
        self._timer.timeout.connect(self._poll)
        self._snapshots: dict[int, tuple[float, QPixmap, QRectF]] = {}
        self._states: dict[int, bool] = {}
        self._last_capture = 0.0

    def start(self) -> None:
        self._timer.start()

    def _poll(self) -> None:
        from x11 import x11

        connection = x11()
        if not connection.ok:
            return
        now = time.monotonic()
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        active = connection.active_window()

        for wid in connection.client_list():
            hidden = connection.is_minimized(wid)
            was_hidden = self._states.get(wid, False)

            if hidden and not was_hidden:
                expected = _EXPECTED.get(wid, 0.0)
                # Если сворачивание уже анимировал menubar (другой процесс),
                # не запускаем вторую воронку.
                meta = _read_meta(wid)
                already_animated = meta is not None and time.time() - float(meta.get("time", 0)) < 1.2
                if now - expected > 1.2 and not already_animated:
                    snapshot = self._snapshots.get(wid)
                    if snapshot is not None and now - snapshot[0] < 0.8:
                        pixmap, rect = snapshot[1], snapshot[2]
                        target = _target_for(wid, screen)
                        settings = knobs()
                        geometry = funnel_geometry(rect, target, settings)
                        _animator().play(
                            wid, pixmap, rect, target, geometry, settings
                        )
                        _store_cache(wid, pixmap, target, now)
                    self._snapshots.pop(wid, None)
            elif not hidden and wid == active and now - self._last_capture >= 0.22:
                rect = frame_rect(wid, connection)
                if rect is not None and rect.width() > 8 and rect.height() > 8:
                    pixmap = screen.grabWindow(
                        0,
                        int(rect.left()),
                        int(rect.top()),
                        int(rect.width()),
                        int(rect.height()),
                    )
                    if not pixmap.isNull():
                        self._snapshots[wid] = (now, pixmap, QRectF(rect))
                        self._last_capture = now

            self._states[wid] = hidden

        for stale in [key for key, value in self._snapshots.items() if now - value[0] > 2.0]:
            self._snapshots.pop(stale, None)
        for stale in [key for key, state in self._states.items() if state and key not in connection.client_list()]:
            self._states.pop(stale, None)


def start_monitor() -> None:
    """Включает отслеживание кнопки сворачивания Openbox."""
    global _MONITOR
    if _MONITOR is None:
        _MONITOR = MinimizeMonitor()
    _MONITOR.start()


def _animator() -> GenieOverlay:
    global _ANIMATOR
    if _ANIMATOR is None:
        _ANIMATOR = GenieOverlay()
    return _ANIMATOR


def _cache_dir() -> Path:
    path = Path(config.CACHE_DIR) / "minimize"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return path


def _image_path(wid: int) -> Path:
    return _cache_dir() / f"{wid}.png"


def _meta_path(wid: int) -> Path:
    return _cache_dir() / f"{wid}.json"


def _read_meta(wid: int) -> dict | None:
    try:
        meta = json.loads(_meta_path(wid).read_text(encoding="utf-8"))
        if time.time() - float(meta.get("time", 0)) > 60.0:
            return None
        return meta
    except (OSError, ValueError, TypeError):
        return None


def has_cached(wid: int) -> bool:
    item = _CACHE.get(wid)
    in_memory = item is not None and time.monotonic() - item[0] < 60.0
    return in_memory or (_image_path(wid).exists() and _read_meta(wid) is not None)


def _store_cache(wid: int, pixmap: QPixmap, target: QRectF, now: float) -> None:
    _CACHE[wid] = (now, pixmap, QRectF(target))
    try:
        pixmap.save(str(_image_path(wid)))
        _meta_path(wid).write_text(
            json.dumps(
                {
                    "time": time.time(),
                    "target": [target.left(), target.top(), target.width(), target.height()],
                }
            ),
            encoding="utf-8",
        )
    except (OSError, TypeError, ValueError):
        pass


def frame_rect(wid: int, x11) -> QRectF | None:
    geometry = x11.window_geometry(wid)
    if geometry is None:
        return None
    x, y, width, height = geometry
    left = top = right = bottom = 0
    prop = x11._prop(wid, "_NET_FRAME_EXTENTS")
    if prop is not None and prop.value and len(prop.value) >= 4:
        left, right, top, bottom = (int(value) for value in prop.value[:4])
    return QRectF(x - left, y - top, width + left + right, height + top + bottom)


def _default_icon(screen) -> QRectF:
    area = screen.availableGeometry()
    return QRectF(area.center().x() - 32, area.bottom() - 12, 64, 12)


def minimize(wid: int, target: QRectF | None = None) -> bool:
    """Сворачивает окно с genie-анимацией. False — если снимок не удался."""
    from x11 import x11

    connection = x11()
    source = frame_rect(wid, connection)
    screen = QGuiApplication.primaryScreen()
    if source is None or screen is None:
        return False
    pixmap = screen.grabWindow(0, *[int(v) for v in (source.left(), source.top(), source.width(), source.height())])
    if pixmap.isNull():
        return False

    if target is None or target.isEmpty():
        target = _default_icon(screen)

    settings = knobs()
    geometry = funnel_geometry(source, target, settings)

    _EXPECTED[wid] = time.monotonic()
    _store_cache(wid, pixmap, target, time.monotonic())
    for old in [key for key, value in _CACHE.items() if time.monotonic() - value[0] > 60.0]:
        _CACHE.pop(old, None)

    _animator().play(wid, pixmap, source, target, geometry, settings)
    connection.minimize(wid)
    return True


def restore(wid: int, target: QRectF | None = None) -> bool:
    """Разворачивает окно из иконки дока с genie-анимацией."""
    from x11 import x11

    cached = _CACHE.get(wid)
    if cached is not None and time.monotonic() - cached[0] > 60.0:
        cached = None
    pixmap = cached[1] if cached is not None else QPixmap()
    saved_target = cached[2] if cached is not None else None
    meta = _read_meta(wid) if pixmap.isNull() else None
    if pixmap.isNull():
        path = _image_path(wid)
        pixmap = QPixmap(str(path)) if path.exists() else QPixmap()
    if meta is not None:
        try:
            x, y, w, h = (float(value) for value in meta["target"])
            saved_target = QRectF(x, y, w, h)
        except (KeyError, TypeError, ValueError):
            pass
    if pixmap.isNull():
        return False

    connection = x11()
    source = frame_rect(wid, connection)
    if source is None:
        return False
    if target is None:
        target = saved_target
    screen = QGuiApplication.primaryScreen()
    if target is None or target.isEmpty():
        target = _default_icon(screen)

    settings = knobs()
    geometry = funnel_geometry(source, target, settings)

    _EXPECTED[wid] = time.monotonic()
    _CACHE.pop(wid, None)
    try:
        _image_path(wid).unlink(missing_ok=True)
        _meta_path(wid).unlink(missing_ok=True)
    except OSError:
        pass

    _animator().play(
        wid,
        pixmap,
        source,
        target,
        geometry,
        settings,
        reverse=True,
        on_finish=lambda: connection.activate(wid),
    )
    return True
