"""Liquid Glass painting primitives shared by every AppleDock window."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)

import config

_FONT_CACHE: dict[tuple[int, int], QFont] = {}
_RESOLVED_FAMILY: str | None = None

FALLBACK_FAMILIES = (
    "SF Pro Display",
    "SF Pro Text",
    "Inter",
    "SF Pro Rounded",
    "Helvetica Neue",
    "Noto Sans",
    "DejaVu Sans",
    "Sans Serif",
)


def _families() -> set[str]:
    try:
        return set(QFontDatabase.families())
    except Exception:
        return set()


def font_family() -> str:
    global _RESOLVED_FAMILY
    if _RESOLVED_FAMILY is not None:
        return _RESOLVED_FAMILY
    available = _families()
    preferred = str(config.load().get("font_family") or "Inter")
    for family in (preferred,) + FALLBACK_FAMILIES:
        if family in available:
            _RESOLVED_FAMILY = family
            break
    else:
        _RESOLVED_FAMILY = QFont().defaultFamily()
    return _RESOLVED_FAMILY


def ui_font(pixel_size: int = 13, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    key = (int(pixel_size), int(weight.value))
    font = _FONT_CACHE.get(key)
    if font is None:
        font = QFont(font_family())
        font.setPixelSize(int(pixel_size))
        font.setWeight(weight)
        font.setHintingPreference(QFont.HintingPreference.PreferFullHinting)
        _FONT_CACHE[key] = font
    return font


def rgba(r: int, g: int, b: int, a: float | int = 255) -> QColor:
    color = QColor(int(r), int(g), int(b))
    color.setAlpha(max(0, min(255, int(a))))
    return color


def with_alpha(color: QColor, alpha: int) -> QColor:
    copy = QColor(color)
    copy.setAlpha(max(0, min(255, int(alpha))))
    return copy


def squircle_path(rect: QRectF, radius: float) -> QPainterPath:
    """Superellipse-ish rounded rectangle (smooth macOS style corners)."""
    rect = QRectF(rect)
    radius = max(0.0, min(radius, min(rect.width(), rect.height()) / 2.0))
    if radius <= 0.01:
        path = QPainterPath()
        path.addRect(rect)
        return path
    k = radius * 0.72
    left, top = rect.left(), rect.top()
    right, bottom = rect.right(), rect.bottom()
    path = QPainterPath()
    path.moveTo(left + radius, top)
    path.lineTo(right - radius, top)
    path.cubicTo(right - radius + k, top, right, top + radius - k, right, top + radius)
    path.lineTo(right, bottom - radius)
    path.cubicTo(right, bottom - radius + k, right - radius + k, bottom, right - radius, bottom)
    path.lineTo(left + radius, bottom)
    path.cubicTo(left + radius - k, bottom, left, bottom - radius + k, left, bottom - radius)
    path.lineTo(left, top + radius)
    path.cubicTo(left, top + radius - k, left + radius - k, top, left + radius, top)
    path.closeSubpath()
    return path


def glass_base(dark: bool) -> tuple[QColor, QColor]:
    if dark:
        return rgba(64, 70, 84), rgba(26, 28, 36)
    return rgba(255, 255, 255), rgba(226, 232, 242)


def glass_colors(density: float, dark: bool) -> tuple[QColor, QColor, int]:
    """Непрозрачные цвета стеклянной поверхности.

    Прозрачность мешала: сквозь док, менюбар и всплывающие панели
    просвечивал рабочий стол и окна. Поверхности теперь всегда плотные,
    а ``density`` оставлен в API только для совместимости.
    """
    top, bottom = glass_base(dark)
    return top, bottom, 255


def paint_shadow(painter: QPainter, rect: QRectF, radius: float, strength: float = 1.0) -> None:
    """Мягкая тень, которая всегда помещается в окно виджета.

    Раньше слои тени выходили за пределы окна (до ~19 px в стороны и ~24 px
    вниз), а у всплывающих панелей поля вокруг стекла всего 5–10 px. Из-за
    этого тень обрезалась прямой линией по краю окна. Здесь разлёт тени
    ограничивается свободным местом вокруг ``rect``, поэтому у выезжающих
    панелей, OSD, подписей и дока тень получается ровной, без «отрезанных»
    краёв и ступенчатых полос.
    """
    rect = QRectF(rect)
    device = painter.device()
    bounds = QRectF(0, 0, float(device.width()), float(device.height()))
    free = min(
        rect.left() - bounds.left(),
        rect.top() - bounds.top(),
        bounds.right() - rect.right(),
        bounds.bottom() - rect.bottom(),
    )
    max_spread = max(0.0, min(16.0, free))
    if max_spread < 1.0:
        return

    # Небольшой сдвиг вниз, как у нативной тени macOS; влезает в тот же запас.
    offset = min(1.5, max_spread * 0.12)
    span = max_spread - offset
    layers = 18
    strength = max(0.0, min(1.5, float(strength)))

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    for index in range(layers, 0, -1):
        t = index / layers
        spread = span * t
        # Внешние слои почти прозрачные, внутренние плотнее — плавный спад.
        alpha = int((1.0 + 5.0 * (1.0 - t)) * strength)
        if alpha <= 0:
            continue
        painter.setBrush(rgba(0, 0, 0, alpha))
        shadow_rect = rect.adjusted(-spread, -spread, spread, spread + offset * t)
        painter.drawPath(squircle_path(shadow_rect, radius + spread))
    painter.restore()


def paint_glass(
    painter: QPainter,
    rect: QRectF,
    radius: float,
    density: float,
    dark: bool,
    tint: QColor | None = None,
    shadow: bool = True,
) -> None:
    """Draws the layered liquid-glass material inside ``rect``."""
    rect = QRectF(rect)
    if shadow:
        paint_shadow(painter, rect, radius, 1.0)
    path = squircle_path(rect, radius)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setClipPath(path)
    top, bottom, alpha = glass_colors(density, dark)

    gradient = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.bottom()))
    gradient.setColorAt(0.0, top)
    gradient.setColorAt(0.55, with_alpha(top, alpha))
    gradient.setColorAt(1.0, bottom)
    painter.fillPath(path, gradient)

    if tint is not None:
        painter.fillPath(path, with_alpha(tint, 46))

    sheen = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + rect.height() * 0.52))
    sheen.setColorAt(0.0, rgba(255, 255, 255, 46 if dark else 74))
    sheen.setColorAt(1.0, rgba(255, 255, 255, 0))
    painter.fillPath(path, sheen)

    glow = QRadialGradient(QPointF(rect.center().x(), rect.top() + rect.height() * 0.12), rect.width() * 0.62)
    glow.setColorAt(0.0, rgba(255, 255, 255, 30 if dark else 42))
    glow.setColorAt(1.0, rgba(255, 255, 255, 0))
    painter.fillPath(path, glow)

    floor = QLinearGradient(QPointF(rect.left(), rect.bottom() - rect.height() * 0.42), QPointF(rect.left(), rect.bottom()))
    floor.setColorAt(0.0, rgba(0, 0, 0, 0))
    floor.setColorAt(1.0, rgba(0, 0, 0, 58 if dark else 30))
    painter.fillPath(path, floor)
    painter.restore()

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(rgba(255, 255, 255, 46 if dark else 74), 1.0))
    painter.drawPath(squircle_path(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius))

    spec = QLinearGradient(QPointF(rect.left() + radius * 1.2, 0), QPointF(rect.right() - radius * 1.2, 0))
    spec.setColorAt(0.0, rgba(255, 255, 255, 0))
    spec.setColorAt(0.18, rgba(255, 255, 255, 200 if dark else 235))
    spec.setColorAt(0.82, rgba(255, 255, 255, 200 if dark else 235))
    spec.setColorAt(1.0, rgba(255, 255, 255, 0))
    painter.setPen(QPen(spec, 1.2))
    top_y = rect.top() + 1.0
    painter.drawLine(QPointF(rect.left() + radius * 1.1, top_y), QPointF(rect.right() - radius * 1.1, top_y))

    edge = QLinearGradient(QPointF(rect.left(), rect.top() + radius), QPointF(rect.left(), rect.bottom() - radius))
    edge.setColorAt(0.0, rgba(255, 255, 255, 0))
    edge.setColorAt(0.3, rgba(255, 255, 255, 120))
    edge.setColorAt(0.75, rgba(255, 255, 255, 40))
    edge.setColorAt(1.0, rgba(255, 255, 255, 0))
    painter.setPen(QPen(edge, 1.0))
    painter.drawLine(QPointF(rect.left() + 0.6, rect.top() + radius), QPointF(rect.left() + 0.6, rect.bottom() - radius))
    painter.drawLine(QPointF(rect.right() - 0.6, rect.top() + radius), QPointF(rect.right() - 0.6, rect.bottom() - radius))
    painter.restore()


def icon_rect_mask(path: QPainterPath, painter: QPainter) -> None:
    painter.setClipPath(path)


def render_app_icon(icon: QIcon, size: int, dpr: float = 1.0, gloss: bool = True) -> QPixmap:
    """Renders an application icon as a macOS squircle with a glass sheen."""
    px = max(8, int(round(size * dpr)))
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.GlobalColor.transparent)
    if icon.isNull():
        icon = QIcon.fromTheme("application-x-executable")
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    inner = QRectF(px * 0.035, px * 0.035, px * 0.93, px * 0.93)
    clip = squircle_path(inner, px * 0.225)
    painter.setClipPath(clip)
    icon.paint(painter, inner.toRect(), Qt.AlignmentFlag.AlignCenter)

    if gloss:
        sheen = QLinearGradient(QPointF(0, inner.top()), QPointF(0, inner.center().y()))
        sheen.setColorAt(0.0, rgba(255, 255, 255, 64))
        sheen.setColorAt(1.0, rgba(255, 255, 255, 0))
        painter.fillPath(clip, sheen)
    painter.setClipping(False)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(rgba(255, 255, 255, 52), max(1.0, px / 96.0)))
    painter.drawPath(squircle_path(inner.adjusted(0.5, 0.5, -0.5, -0.5), px * 0.222))
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


_GLYPH_CACHE: dict[tuple[str, int, str], QPixmap] = {}


def glyph_pixmap(name: str, size: int, color: str, dpr: float = 1.0) -> QPixmap:
    """Simple monochrome system glyphs used across the menu bar."""
    key = (name, int(size), color)
    cached = _GLYPH_CACHE.get(key)
    if cached is not None and cached.devicePixelRatio() == dpr:
        return cached
    px = max(6, int(round(size * dpr)))
    pixmap = QPixmap(px, px)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    col = QColor(color)
    painter.setBrush(col)
    scale = px / 18.0
    painter.scale(scale, scale)
    _draw_glyph(painter, name, col)
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    _GLYPH_CACHE[key] = pixmap
    return pixmap


def _draw_glyph(painter: QPainter, name: str, color: QColor) -> None:
    pen_width = 1.6
    stroked = QPen(color, pen_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)

    if name == "wifi":
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(stroked)
        for radius in (3.4, 6.6):
            rect = QRectF(9 - radius, 9.6 - radius * 0.62, radius * 2, radius * 2)
            painter.drawArc(rect, 35 * 16, 110 * 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(9, 13.6), 1.5, 1.5)
    elif name == "wifi-off":
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, pen_width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(3.5, 14.2), QPointF(14.5, 4.0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(9, 13.6), 1.4, 1.4)
    elif name == "volume-0" or name == "volume-1" or name == "volume-2" or name == "volume-3":
        waves = {"volume-0": 0, "volume-1": 1, "volume-2": 2, "volume-3": 3}[name]
        body = QPainterPath()
        body.moveTo(3.0, 7.2)
        body.lineTo(5.6, 7.2)
        body.lineTo(8.8, 4.4)
        body.lineTo(8.8, 13.6)
        body.lineTo(5.6, 10.8)
        body.lineTo(3.0, 10.8)
        body.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawPath(body)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, 1.45, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for index in range(waves):
            radius = 2.2 + index * 2.1
            painter.drawArc(QRectF(9.0 - radius * 0.5, 9 - radius, radius * 2, radius * 2), -52 * 16, 104 * 16)
    elif name == "volume-mute":
        body = QPainterPath()
        body.moveTo(3.0, 7.2)
        body.lineTo(5.6, 7.2)
        body.lineTo(8.8, 4.4)
        body.lineTo(8.8, 13.6)
        body.lineTo(5.6, 10.8)
        body.lineTo(3.0, 10.8)
        body.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawPath(body)
        painter.setPen(QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(10.4, 6.8), QPointF(14.6, 11.2))
        painter.drawLine(QPointF(14.6, 6.8), QPointF(10.4, 11.2))
    elif name == "bluetooth":
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(stroked)
        path = QPainterPath()
        path.moveTo(6.4, 6.0)
        path.lineTo(12.0, 12.0)
        path.lineTo(9.2, 14.6)
        path.lineTo(9.2, 3.4)
        path.lineTo(12.0, 6.0)
        path.lineTo(6.4, 12.0)
        painter.drawPath(path)
    elif name == "airdrop":
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(QRectF(2.6, 6.4, 12.8, 12.8), 20 * 16, 140 * 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(6.0, 12.6), 1.5, 1.5)
        painter.drawEllipse(QPointF(12.0, 12.6), 1.5, 1.5)
    elif name == "search":
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawEllipse(QPointF(8.0, 8.0), 4.6, 4.6)
        painter.drawLine(QPointF(11.4, 11.4), QPointF(15.0, 15.0))
    elif name == "control-center":
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(4.0, 6.0), QPointF(14.0, 6.0))
        painter.drawLine(QPointF(4.0, 12.0), QPointF(14.0, 12.0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(7.0, 6.0), 2.1, 2.1)
        painter.setBrush(color)
        painter.drawEllipse(QPointF(11.6, 12.0), 2.1, 2.1)
    elif name == "sun":
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawEllipse(QPointF(9, 9), 3.4, 3.4)
        for angle in range(0, 360, 45):
            from math import cos, radians, sin

            rad = radians(angle)
            painter.drawLine(
                QPointF(9 + cos(rad) * 5.4, 9 + sin(rad) * 5.4),
                QPointF(9 + cos(rad) * 7.2, 9 + sin(rad) * 7.2),
            )
    elif name == "display":
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, 1.5))
        painter.drawRoundedRect(QRectF(2.4, 4.0, 13.2, 8.6), 1.6, 1.6)
        painter.drawLine(QPointF(6.4, 15.4), QPointF(11.6, 15.4))
        painter.drawLine(QPointF(9.0, 12.6), QPointF(9.0, 15.0))
    elif name == "battery":
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, 1.2))
        painter.drawRoundedRect(QRectF(2.0, 5.6, 12.4, 6.8), 2.0, 2.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(14.8, 7.8, 1.6, 2.4), 0.8, 0.8)
    elif name == "apple":
        _draw_apple(painter, color)
    elif name == "lock":
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, 1.5))
        painter.drawRoundedRect(QRectF(4.2, 8.2, 9.6, 7.0), 1.8, 1.8)
        painter.drawArc(QRectF(5.9, 3.4, 6.2, 7.2), 0, 180 * 16)
    elif name == "moon":
        path = QPainterPath()
        path.addEllipse(QPointF(9, 9), 6.6, 6.6)
        cut = QPainterPath()
        cut.addEllipse(QPointF(12.6, 6.4), 6.0, 6.0)
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPath(path.subtracted(cut))
    elif name == "power":
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(QRectF(3.6, 3.8, 10.8, 10.8), 300 * 16, 300 * 16)
        painter.drawLine(QPointF(9.0, 2.6), QPointF(9.0, 8.2))
    elif name == "restart":
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(QRectF(3.2, 3.6, 11.6, 11.6), 40 * 16, 290 * 16)
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        tri = QPainterPath()
        tri.moveTo(12.4, 2.2)
        tri.lineTo(16.2, 5.0)
        tri.lineTo(12.0, 6.6)
        tri.closeSubpath()
        painter.drawPath(tri)
    elif name == "sleep":
        painter.setBrush(color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(2.4, 4.6, 10.0, 8.8), 2.0, 2.0)
        painter.drawRoundedRect(QRectF(13.2, 6.0, 2.4, 6.0), 0.8, 0.8)


def _draw_apple(painter: QPainter, color: QColor) -> None:
    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.translate(0.4, -0.4)
    painter.scale(0.0365, 0.0365)
    path = QPainterPath()
    path.moveTo(318.7, 268.7)
    path.cubicTo(318.5, 232.0, 335.1, 204.3, 368.7, 183.9)
    path.cubicTo(349.9, 157.0, 321.5, 142.2, 284.0, 139.3)
    path.cubicTo(248.5, 136.5, 209.7, 160.0, 195.5, 160.0)
    path.cubicTo(180.5, 160.0, 146.1, 140.3, 119.1, 140.3)
    path.cubicTo(63.3, 141.2, 4.0, 184.8, 4.0, 273.5)
    path.cubicTo(4.0, 299.7, 8.8, 326.8, 18.4, 354.7)
    path.cubicTo(31.2, 391.4, 77.4, 481.4, 125.6, 479.9)
    path.cubicTo(150.8, 479.3, 168.6, 462.0, 201.4, 462.0)
    path.cubicTo(233.2, 462.0, 249.7, 479.9, 277.8, 479.9)
    path.cubicTo(326.4, 479.2, 368.2, 397.4, 380.4, 360.6)
    path.cubicTo(315.2, 329.9, 318.7, 270.6, 318.7, 268.7)
    path.closeSubpath()
    path.moveTo(262.1, 104.5)
    path.cubicTo(289.4, 72.1, 286.9, 42.6, 286.1, 32.0)
    path.cubicTo(262.0, 33.4, 234.1, 48.4, 218.2, 66.9)
    path.cubicTo(200.7, 86.7, 190.4, 111.2, 192.6, 138.8)
    path.cubicTo(218.7, 140.8, 242.5, 127.4, 262.1, 104.5)
    path.closeSubpath()
    painter.drawPath(path)
    painter.restore()
