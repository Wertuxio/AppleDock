"""macOS 27 Control Center panel."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPen
from PyQt6.QtWidgets import (
    QAbstractButton,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

import config
import system
from glass import glyph_pixmap, rgba, ui_font
from popup import GlassPopup

ACCENT_TOP = QColor(64, 156, 255)
ACCENT_BOTTOM = QColor(10, 108, 235)


class Glyph(QWidget):
    def __init__(self, name: str, size: int = 18, color: str = "#f2f4f8", parent=None) -> None:
        super().__init__(parent)
        self.name = name
        self.size_value = size
        self.color = color
        self.setFixedSize(size + 4, size + 4)

    def set_color(self, color: str) -> None:
        self.color = color
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pixmap = glyph_pixmap(self.name, self.size_value, self.color, self.devicePixelRatioF())
        painter.drawPixmap(2, 2, pixmap)


class ToggleTile(QAbstractButton):
    def __init__(self, glyph: str, title: str, parent=None) -> None:
        super().__init__(parent)
        self.glyph_name = glyph
        self.title = title
        self.subtitle = ""
        self.dark = bool(config.load().get("dark", False))
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(74)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_subtitle(self, text: str) -> None:
        self.subtitle = text
        self.update()

    def set_dark(self, dark: bool) -> None:
        self.dark = dark
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = 13.0
        dark = self.dark
        checked = self.isChecked()
        if checked:
            gradient = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.bottom()))
            gradient.setColorAt(0.0, ACCENT_TOP)
            gradient.setColorAt(1.0, ACCENT_BOTTOM)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(gradient)
            painter.drawRoundedRect(rect, radius, radius)
            painter.setPen(QPen(rgba(255, 255, 255, 70), 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
            title_color = rgba(255, 255, 255)
            subtitle_color = rgba(255, 255, 255, 205)
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(rgba(255, 255, 255, 38) if dark else rgba(255, 255, 255, 96))
            painter.drawRoundedRect(rect, radius, radius)
            painter.setPen(QPen(rgba(255, 255, 255, 34) if dark else rgba(255, 255, 255, 170), 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
            title_color = rgba(240, 243, 250) if dark else rgba(26, 28, 34)
            subtitle_color = rgba(190, 196, 210) if dark else rgba(96, 100, 110)
        icon_color = "#ffffff" if checked else ("#e8ecf5" if dark else "#22252c")
        pixmap = glyph_pixmap(self.glyph_name, 19, icon_color, self.devicePixelRatioF())
        painter.drawPixmap(int(rect.left() + 12), int(rect.top() + 11), pixmap)
        painter.setFont(ui_font(12, QFont.Weight.DemiBold))
        painter.setPen(QPen(title_color))
        painter.drawText(
            QRectF(rect.left() + 12, rect.top() + 33, rect.width() - 20, 18),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            self.title,
        )
        painter.setFont(ui_font(10))
        painter.setPen(QPen(subtitle_color))
        metrics = painter.fontMetrics()
        subtitle = metrics.elidedText(self.subtitle, Qt.TextElideMode.ElideRight, int(rect.width() - 22))
        painter.drawText(
            QRectF(rect.left() + 12, rect.top() + 49, rect.width() - 20, 16),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            subtitle,
        )


class SliderRow(QWidget):
    def __init__(self, glyph: str, maximum: int = 100, value: int = 50, parent=None) -> None:
        super().__init__(parent)
        self.glyph = Glyph(glyph, 17)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, maximum)
        self.slider.setValue(value)
        self.slider.setMinimumHeight(22)
        self.label = QLabel(f"{value}%")
        self.label.setFont(ui_font(10))
        self.label.setFixedWidth(34)
        self.label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(8)
        layout.addWidget(self.glyph)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.label)
        self.slider.valueChanged.connect(lambda value: self.label.setText(f"{value}%"))

    def set_value(self, value: int) -> None:
        self.slider.blockSignals(True)
        self.slider.setValue(int(value))
        self.label.setText(f"{int(value)}%")
        self.slider.blockSignals(False)

    def refresh_theme(self, dark: bool) -> None:
        self.glyph.set_color("#eef1f7" if dark else "#23262d")
        self.label.setStyleSheet(f"color: {'#e6eaf2' if dark else '#3a3e46'}; background: transparent;")


class ControlCenter(GlassPopup):
    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowTitle("Пункт управления")
        self.setFixedSize(352, 378)
        self._glass_guard = QTimer(self)
        self._glass_guard.setSingleShot(True)
        self._glass_guard.setInterval(300)
        self._glass_guard.timeout.connect(self._apply_glass)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 18, 18, 16)
        outer.setSpacing(10)

        grid = QGridLayout()
        grid.setSpacing(9)
        self.wifi_tile = ToggleTile("wifi", "Wi-Fi")
        self.bt_tile = ToggleTile("bluetooth", "Bluetooth")
        self.theme_tile = ToggleTile("moon", "Тёмное стекло")
        self.mute_tile = ToggleTile("volume-2", "Звук")
        grid.addWidget(self.wifi_tile, 0, 0)
        grid.addWidget(self.bt_tile, 0, 1)
        grid.addWidget(self.theme_tile, 1, 0)
        grid.addWidget(self.mute_tile, 1, 1)
        outer.addLayout(grid)

        self.brightness = SliderRow("sun", 100, system.brightness() or 50)
        self.volume = SliderRow("volume-2", 100, system.volume())
        self.glass = SliderRow("display", 100, int(float(self.cfg.get("glass", 0.32)) * 100))
        outer.addWidget(self.brightness)
        outer.addWidget(self.volume)
        outer.addWidget(self.glass)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.settings_button = self._footer_button("Настройки", "control-center")
        self.lock_button = self._footer_button("Заблокировать", "lock")
        self.sleep_button = self._footer_button("Сон", "sleep")
        footer.addWidget(self.settings_button, 1)
        footer.addWidget(self.lock_button)
        footer.addWidget(self.sleep_button)
        outer.addLayout(footer)

        self.wifi_tile.clicked.connect(self._toggle_wifi)
        self.bt_tile.clicked.connect(self._toggle_bluetooth)
        self.theme_tile.clicked.connect(self._toggle_theme)
        self.mute_tile.clicked.connect(self._toggle_mute)
        self.brightness.slider.valueChanged.connect(self._brightness_changed)
        self.volume.slider.valueChanged.connect(self._volume_changed)
        self.glass.slider.valueChanged.connect(lambda _value: self._glass_guard.start())
        self.glass.slider.sliderReleased.connect(self._apply_glass)
        self.settings_button.clicked.connect(self._open_settings)
        self.lock_button.clicked.connect(self._lock)
        self.sleep_button.clicked.connect(self._sleep)

        self._refresh()

    def _footer_button(self, text: str, glyph: str) -> QPushButton:
        button = QPushButton(text)
        button.setMinimumHeight(34)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        icon_color = "#e9eefb" if self.cfg.get("dark") else "#24272e"
        button.setIcon(QIcon(glyph_pixmap(glyph, 14, icon_color, self.devicePixelRatioF())))
        button.setIconSize(QSize(14, 14))
        button.setStyleSheet(self._footer_style(bool(self.cfg.get("dark"))))
        return button

    def _footer_style(self, dark: bool) -> str:
        if dark:
            return """
                QPushButton {
                    background: rgba(255,255,255,40);
                    border: 1px solid rgba(255,255,255,52);
                    border-radius: 10px;
                    color: #e9eefb;
                    font-size: 11px;
                    padding: 0 10px;
                }
                QPushButton:hover { background: rgba(255,255,255,74); }
                QPushButton:pressed { background: rgba(255,255,255,26); }
            """
        return """
            QPushButton {
                background: rgba(255,255,255,118);
                border: 1px solid rgba(255,255,255,190);
                border-radius: 10px;
                color: #24272e;
                font-size: 11px;
                padding: 0 10px;
            }
            QPushButton:hover { background: rgba(255,255,255,178); }
            QPushButton:pressed { background: rgba(255,255,255,96); }
        """

    def _refresh(self) -> None:
        self.cfg = config.load()
        dark = bool(self.cfg.get("dark", False))
        wifi = system.wifi_enabled()
        self.wifi_tile.setChecked(wifi)
        ssid = system.wifi_ssid() if wifi else ""
        self.wifi_tile.set_subtitle(ssid or ("Включён" if wifi else "Выключен"))
        bt = system.bluetooth_enabled()
        self.bt_tile.setChecked(bt)
        self.bt_tile.set_subtitle("Включён" if bt else "Выключен")
        self.theme_tile.setChecked(dark)
        self.theme_tile.set_subtitle("Тёмный режим" if dark else "Светлый режим")
        is_muted = system.muted()
        self.mute_tile.setChecked(is_muted)
        self.mute_tile.set_subtitle("Без звука" if is_muted else f"Громкость {system.volume()}%")
        for tile in (self.wifi_tile, self.bt_tile, self.theme_tile, self.mute_tile):
            tile.set_dark(dark)
        self.brightness.set_value(system.brightness() or self.brightness.slider.value())
        self.volume.set_value(system.volume())
        self.glass.set_value(int(float(self.cfg.get("glass", 0.32)) * 100))
        self.brightness.refresh_theme(dark)
        self.volume.refresh_theme(dark)
        self.glass.refresh_theme(dark)
        icon_color = "#e9eefb" if dark else "#24272e"
        self.settings_button.setIcon(QIcon(glyph_pixmap("control-center", 14, icon_color, self.devicePixelRatioF())))
        self.lock_button.setIcon(QIcon(glyph_pixmap("lock", 14, icon_color, self.devicePixelRatioF())))
        self.sleep_button.setIcon(QIcon(glyph_pixmap("sleep", 14, icon_color, self.devicePixelRatioF())))
        for button in (self.settings_button, self.lock_button, self.sleep_button):
            button.setStyleSheet(self._footer_style(dark))
        self._apply_slider_style(dark)
        self.update()

    def _apply_slider_style(self, dark: bool) -> None:
        groove = "rgba(255,255,255,55)" if dark else "rgba(20,24,32,55)"
        fill = "#f2f5fb" if dark else "#24272e"
        stylesheet = f"""
            QSlider {{ background: transparent; }}
            QSlider::groove:horizontal {{
                height: 7px; background: {groove}; border-radius: 3px;
            }}
            QSlider::sub-page:horizontal {{
                background: {fill}; border-radius: 3px;
            }}
            QSlider::handle:horizontal {{
                width: 18px; height: 18px; margin: -6px 0;
                border-radius: 9px; background: #ffffff;
                border: 1px solid rgba(0,0,0,40);
            }}
            QSlider::handle:horizontal:hover {{ background: #ffffff; }}
        """
        for row in (self.brightness, self.volume, self.glass):
            row.slider.setStyleSheet(stylesheet)

    def showEvent(self, event) -> None:  # noqa: N802
        self._refresh()
        super().showEvent(event)

    def _toggle_wifi(self) -> None:
        system.set_wifi(self.wifi_tile.isChecked())
        self._refresh()

    def _toggle_bluetooth(self) -> None:
        system.set_bluetooth(self.bt_tile.isChecked())
        self._refresh()

    def _toggle_theme(self) -> None:
        config.update(dark=self.theme_tile.isChecked())
        self.cfg = config.load()
        self._refresh()

    def _toggle_mute(self) -> None:
        system.toggle_mute()
        self._refresh()

    def _brightness_changed(self, value: int) -> None:
        system.set_brightness(value)

    def _volume_changed(self, value: int) -> None:
        system.set_volume_percent(value)

    def _apply_glass(self) -> None:
        value = self.glass.slider.value()
        config.update(glass=max(0.05, min(0.9, value / 100.0)))
        self.cfg = config.load()
        self.update()

    def _lock(self) -> None:
        system.session_lock()
        self.close()

    def _sleep(self) -> None:
        system.session_suspend()
        self.close()

    def _open_settings(self) -> None:
        self.close()
        script = Path.home() / ".local" / "share" / "appledock" / "settings.py"
        if script.exists():
            subprocess.Popen([sys.executable, str(script)], start_new_session=True)
        else:
            subprocess.Popen(["appledock", "settings"], start_new_session=True)
