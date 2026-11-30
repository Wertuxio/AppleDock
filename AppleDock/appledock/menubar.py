"""AppleDock menu bar — Liquid Glass panel with global menu, tray and OSDs."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QDateTime, QLocale, QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
)
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QMessageBox, QWidget

import apps
import config
import minimize_anim
import system
from dbusmenu import DBusMenu, call_sync, get_menu_for_window, service_registered
from glass import glyph_pixmap, rgba, ui_font
from osd_popup import OSD
from popup import ACCENT, MenuItem, PopupMenu
from tray import TrayHost
from x11 import x11

BAR_HEIGHT = 28
MENU_HEIGHT = 28

_RU_DAYS = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")
_RU_MONTHS = (
    "янв.",
    "февр.",
    "мар.",
    "апр.",
    "мая",
    "июн.",
    "июл.",
    "авг.",
    "сент.",
    "окт.",
    "нояб.",
    "дек.",
)


def _valid_locale_name(value: str) -> bool:
    value = (value or "").strip()
    if not value or not any(char.isalpha() for char in value):
        return False
    # Some incomplete locales return CLDR placeholders such as "M11".
    return not re.fullmatch(r"[A-Za-zА-Яа-я]?\d+", value)


class BarButton(QWidget):
    clicked = pyqtSignal()
    right_clicked = pyqtSignal()
    scrolled = pyqtSignal(int)

    def __init__(self, glyph: str = "", width: int = 26, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.glyph = glyph
        self._hover = False
        self._pixmap: QPixmap | None = None
        self._pixmap_key = ""
        self.setFixedSize(width, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def set_glyph(self, name: str) -> None:
        if name != self.glyph:
            self.glyph = name
            self._pixmap = None
            self.update()

    def set_pixmap(self, pixmap: QPixmap | None) -> None:
        self._pixmap = pixmap
        self.update()

    def _icon_color(self) -> str:
        return "#eef1f7" if config.load().get("dark") else "#1f2229"

    def _ensure_pixmap(self) -> None:
        if self._pixmap is not None:
            return
        color = self._icon_color()
        dpr = self.devicePixelRatioF()
        self._pixmap_key = f"{self.glyph}:{color}:{dpr}"
        self._pixmap = glyph_pixmap(self.glyph, 16, color, dpr) if self.glyph else None

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._hover:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(rgba(255, 255, 255, 44) if config.load().get("dark") else rgba(20, 22, 28, 34))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 5.0, 5.0)
        self._ensure_pixmap()
        if self._pixmap is not None:
            size = self._pixmap.size() / self._pixmap.devicePixelRatio()
            painter.drawPixmap(
                QPointF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2),
                self._pixmap,
            )

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        elif event.button() == Qt.MouseButton.RightButton:
            self.right_clicked.emit()

    def wheelEvent(self, event) -> None:  # noqa: N802
        self.scrolled.emit(1 if event.angleDelta().y() > 0 else -1)


class BatteryButton(BarButton):
    def __init__(self) -> None:
        super().__init__("", 60)
        self.percent = 0
        self.charging = False
        self.present = False

    def set_battery(self, percent: int, charging: bool, present: bool) -> None:
        self.percent = percent
        self.charging = charging
        self.present = present
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dark = bool(config.load().get("dark"))
        if self._hover:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(rgba(255, 255, 255, 44) if dark else rgba(20, 22, 28, 34))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 5.0, 5.0)
        color = QColor("#eef1f7" if dark else "#1f2229")
        if not self.present:
            painter.setPen(QPen(color, 1.2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(4, 6, 26, 11), 3.0, 3.0)
            painter.setPen(QPen(color, 1.0, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(7, 14), QPointF(26, 7))
        else:
            body = QRectF(3, 6, 27, 11)
            painter.setPen(QPen(rgba(color.red(), color.green(), color.blue(), 150), 1.1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(body, 3.0, 3.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(body.right() + 1.4, body.center().y() - 2, 2.0, 4.0), 1.0, 1.0)
            fill_width = max(1.5, (body.width() - 3) * (self.percent / 100.0))
            fill_color = QColor("#ff453a") if self.percent <= 20 and not self.charging else color
            painter.setBrush(fill_color)
            painter.drawRoundedRect(QRectF(body.left() + 1.5, body.top() + 1.5, fill_width, body.height() - 3), 1.6, 1.6)
            if self.charging:
                painter.setBrush(QColor("#ffd60a"))
                bolt = QPointF(body.center().x(), body.center().y())
                from PyQt6.QtGui import QPolygonF

                polygon = QPolygonF(
                    [
                        QPointF(bolt.x() - 1.5, bolt.y() - 4.5),
                        QPointF(bolt.x() + 2.5, bolt.y() - 4.5),
                        QPointF(bolt.x() - 0.5, bolt.y() - 0.5),
                        QPointF(bolt.x() + 2.0, bolt.y() - 0.5),
                        QPointF(bolt.x() - 0.6, bolt.y() + 4.5),
                        QPointF(bolt.x() + 0.4, bolt.y() + 0.5),
                        QPointF(bolt.x() - 2.0, bolt.y() + 0.5),
                    ]
                )
                painter.drawPolygon(polygon)
        painter.setFont(ui_font(11))
        painter.setPen(QPen(color))
        text = f"{self.percent}%" if self.present else "—"
        painter.drawText(
            QRectF(33, 0, 25, self.height()),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            text,
        )


class MenuTitle(QLabel):
    clicked = pyqtSignal()

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("menuTitle")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setContentsMargins(7, 2, 7, 2)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


class ClickLabel(QLabel):
    clicked = pyqtSignal()

    def __init__(self, text: str, object_name: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName(object_name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setContentsMargins(6, 0, 8, 0)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()


class TrayWidget(BarButton):
    def __init__(self, item, parent: QWidget | None = None) -> None:
        super().__init__("", 24, parent)
        self.item = item
        self.item.changed.connect(self._sync)
        self._sync()

    def _sync(self) -> None:
        self.item.configure(16, self.devicePixelRatioF())
        self.set_pixmap(self.item.pixmap)
        self.setToolTip(self.item.title)
        self.setVisible(self.item.status != "Passive" or self.item.pixmap is not None)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        position = self.mapToGlobal(self.rect().bottomLeft())
        if event.button() == Qt.MouseButton.LeftButton:
            if self.item.item_is_menu and self.item.menu is not None:
                self._show_menu(position)
            else:
                self.item.activate(position.x(), position.y())
        elif event.button() == Qt.MouseButton.RightButton:
            self._show_menu(position)

    def _show_menu(self, position: QPoint) -> None:
        window = self.window()
        items = self.item.menu_items()
        if items and hasattr(window, "_present_menu"):
            window._present_menu(items, position)
        else:
            self.item.context_menu(position.x(), position.y())

    def wheelEvent(self, event) -> None:  # noqa: N802
        self.item.scroll(1 if event.angleDelta().y() > 0 else -1)


class MenuBar(QWidget):
    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowTitle("AppleDock Menu Bar")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.cfg = config.load()
        self.x11 = x11()
        self._popup: PopupMenu | None = None
        self._titles: list[MenuTitle] = []
        self._active_wid: int | None = None
        self._active_app: apps.DesktopApp | None = None
        self._menu: DBusMenu | None = None
        self._menu_key = ""
        self._menu_attempt = 0.0
        self._last_volume = system.volume()
        self._last_brightness = system.brightness()
        self._last_muted = system.muted()
        self._last_layout = ""
        self._osd_anchor_volume = 100
        self._osd_anchor_brightness = 100

        screen = QGuiApplication.primaryScreen()
        area = screen.geometry()
        self.setGeometry(area.left(), area.top(), area.width(), MENU_HEIGHT)
        self.setFixedHeight(MENU_HEIGHT)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 12, 0)
        layout.setSpacing(2)

        self.apple_button = BarButton("apple", 26)
        self.apple_button.setToolTip("Меню Apple")
        self.apple_button.clicked.connect(self._show_apple_menu)
        layout.addWidget(self.apple_button)

        self.app_name = ClickLabel("Рабочий стол", "appName")
        self.app_name.setMaximumWidth(244)
        self.app_name.clicked.connect(self._show_app_menu)
        layout.addWidget(self.app_name)

        self.titles_container = QWidget()
        self.titles_layout = QHBoxLayout(self.titles_container)
        self.titles_layout.setContentsMargins(0, 0, 0, 0)
        self.titles_layout.setSpacing(0)
        layout.addWidget(self.titles_container)

        layout.addStretch(1)

        self.tray_container = QWidget()
        self.tray_layout = QHBoxLayout(self.tray_container)
        self.tray_layout.setContentsMargins(0, 0, 0, 0)
        self.tray_layout.setSpacing(1)
        layout.addWidget(self.tray_container)
        self.tray_host = TrayHost(self)
        self.tray_host.changed.connect(self._rebuild_tray)
        self._tray_widgets: dict[str, TrayWidget] = {}

        self.layout_button = ClickLabel("US", "layoutLabel")
        self.layout_button.setToolTip("Раскладка клавиатуры")
        self.layout_button.setFont(ui_font(11, QFont.Weight.DemiBold))
        self.layout_button.setContentsMargins(5, 0, 5, 0)
        self.layout_button.clicked.connect(self._cycle_layout)
        layout.addWidget(self.layout_button)

        self.battery_button = BatteryButton()
        self.battery_button.clicked.connect(self._show_battery_menu)
        layout.addWidget(self.battery_button)

        self.wifi_button = BarButton("wifi", 26)
        self.wifi_button.clicked.connect(self._toggle_control_center)
        self.wifi_button.right_clicked.connect(self._show_wifi_menu)
        layout.addWidget(self.wifi_button)

        self.volume_button = BarButton("volume-2", 26)
        self.volume_button.clicked.connect(self._volume_clicked)
        self.volume_button.right_clicked.connect(self._toggle_mute)
        self.volume_button.scrolled.connect(self._volume_scrolled)
        layout.addWidget(self.volume_button)

        self.spotlight_button = BarButton("search", 26)
        self.spotlight_button.setToolTip("Spotlight")
        self.spotlight_button.clicked.connect(self._show_spotlight)
        layout.addWidget(self.spotlight_button)

        self.cc_button = BarButton("control-center", 28)
        self.cc_button.setToolTip("Пункт управления")
        self.cc_button.clicked.connect(self._toggle_control_center)
        layout.addWidget(self.cc_button)

        self.clock = QLabel("")
        self.clock.setObjectName("clock")
        self.clock.setContentsMargins(8, 0, 2, 0)
        self.clock.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.clock)

        self.osd = OSD(None)
        self.control_center = None
        self.spotlight = None
        self.launcher = None
        self._calendar = None

        self._apply_theme()
        self._start_osd_server()
        self._update_clock()

        self._timer_window = QTimer(self)
        self._timer_window.setInterval(380)
        self._timer_window.timeout.connect(self._poll_active_window)
        self._timer_window.start()

        self._timer_time = QTimer(self)
        self._timer_time.setInterval(1000)
        self._timer_time.timeout.connect(self._update_clock)
        self._timer_time.start()

        self._timer_system = QTimer(self)
        self._timer_system.setInterval(700)
        self._timer_system.timeout.connect(self._poll_system)
        self._timer_system.start()

        self._timer_layout = QTimer(self)
        self._timer_layout.setInterval(500)
        self._timer_layout.timeout.connect(self._poll_layout)
        self._timer_layout.start()

        self._timer_battery = QTimer(self)
        self._timer_battery.setInterval(20000)
        self._timer_battery.timeout.connect(self._update_battery)
        self._timer_battery.start()

        self._timer_wifi = QTimer(self)
        self._timer_wifi.setInterval(7000)
        self._timer_wifi.timeout.connect(self._update_wifi)
        self._timer_wifi.start()

        self._config_watcher = config.ConfigWatcher(self)
        self._config_watcher.changed.connect(self._reload_config)

        wid = int(self.winId())
        self.x11.prepare_dock_window(wid, MENU_HEIGHT)
        if config.blur_enabled():
            self.x11.set_blur_region(wid, self.width(), self.height())
        self.show()
        self._update_battery()
        self._update_wifi()
        self._update_layout()
        self._update_volume_glyph()
        self._poll_active_window()
        self._rebuild_tray()

    # -------------------------------------------------------------- appearance

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        dark = bool(self.cfg.get("dark"))
        # Менюбар непрозрачный: рабочий стол не должен просвечивать сквозь него.
        alpha = 255
        rect = self.rect()
        gradient = QLinearGradient(0, 0, 0, rect.height())
        if dark:
            gradient.setColorAt(0.0, QColor(44, 47, 58, min(255, alpha + 26)))
            gradient.setColorAt(1.0, QColor(22, 24, 31, min(255, alpha)))
        else:
            gradient.setColorAt(0.0, QColor(255, 255, 255, min(255, alpha + 40)))
            gradient.setColorAt(1.0, QColor(238, 242, 250, min(255, alpha)))
        painter.fillRect(rect, gradient)
        sheen = QColor(255, 255, 255, 40 if dark else 95)
        painter.setPen(QPen(sheen, 1))
        painter.drawLine(0, 0, rect.width(), 0)
        painter.setPen(QPen(QColor(255, 255, 255, 22) if dark else QColor(255, 255, 255, 150), 1))
        painter.drawLine(0, 1, rect.width(), 1)
        painter.setPen(QPen(QColor(0, 0, 0, 120) if dark else QColor(0, 0, 0, 42), 1))
        painter.drawLine(0, rect.height() - 1, rect.width(), rect.height() - 1)
        shadow = QLinearGradient(0, rect.height() - 8, 0, rect.height())
        shadow.setColorAt(0.0, QColor(0, 0, 0, 0))
        shadow.setColorAt(1.0, QColor(0, 0, 0, 26))
        painter.fillRect(QRectF(0, rect.height() - 8, rect.width(), 8), shadow)

    def _apply_theme(self) -> None:
        dark = bool(self.cfg.get("dark"))
        text = "#eef1f7" if dark else "#1f2229"
        muted = "#a8b0c0" if dark else "#5f646f"
        hover = "rgba(255,255,255,44)" if dark else "rgba(20,22,28,30)"
        family = ui_font(12).family()
        self.setStyleSheet(
            f"""
            QLabel#appName {{
                color: {text};
                font-family: "{family}";
                font-size: 13px;
                font-weight: 700;
                background: transparent;
            }}
            QLabel#menuTitle {{
                color: {text};
                font-family: "{family}";
                font-size: 12px;
                background: transparent;
                border-radius: 5px;
            }}
            QLabel#menuTitle:hover {{ background: {hover}; }}
            QLabel#layoutLabel {{
                color: {text};
                font-family: "{family}";
                font-size: 11px;
                font-weight: 600;
                background: transparent;
                border-radius: 5px;
            }}
            QLabel#layoutLabel:hover {{ background: {hover}; }}
            QLabel#clock {{
                color: {text};
                font-family: "{family}";
                font-size: 12px;
                background: transparent;
            }}
            QWidget {{ background: transparent; }}
            """
        )
        self.app_name.setFont(ui_font(13, QFont.Weight.Bold))
        self.clock.setFont(ui_font(12))
        for title in self._titles:
            title.setFont(ui_font(12))
        for button in self.findChildren(BarButton):
            button._pixmap = None
            button.update()
        self.update()

    def _reload_config(self) -> None:
        self.cfg = config.load()
        self._apply_theme()
        self._update_battery()
        self._update_wifi()
        self._update_layout()

    # --------------------------------------------------------------- menubar UI

    def _update_clock(self) -> None:
        now = datetime.now()
        locale = QLocale.system()
        day = locale.dayName(now.isoweekday(), QLocale.FormatType.ShortFormat)
        month = locale.monthName(now.month, QLocale.FormatType.ShortFormat)
        if not (_valid_locale_name(day) and _valid_locale_name(month)):
            day = _RU_DAYS[now.isoweekday() - 1]
            month = _RU_MONTHS[now.month - 1]
        day = day[:1].upper() + day[1:] if day else ""
        text = f"{day} {now.day} {month} {now.strftime('%H:%M')}"
        if self.cfg.get("show_seconds"):
            text += now.strftime(":%S")
        self.clock.setText(text)
        self.clock.setToolTip(
            locale.toString(QDateTime(now), QLocale.FormatType.LongFormat)
        )

    def _update_battery(self) -> None:
        percent, charging, present = system.battery()
        self.battery_button.set_battery(percent, charging, present)
        self.battery_button.setVisible(present)

    def _update_wifi(self) -> None:
        enabled = system.wifi_enabled()
        self.wifi_button.set_glyph("wifi" if enabled else "wifi-off")
        ssid = system.wifi_ssid() if enabled else ""
        self.wifi_button.setToolTip(ssid or ("Wi-Fi включён" if enabled else "Wi-Fi выключен"))

    def _update_layout(self) -> None:
        label, _layouts = system.keyboard_layout()
        self._last_layout = label
        self.layout_button.setText(label or "US")

    def _osd_layout_now(self) -> None:
        label, _layouts = system.keyboard_layout()
        if label and label != self._last_layout:
            self._last_layout = label
            self.layout_button.setText(label)
        anchor = self.layout_button.mapToGlobal(QPoint(self.layout_button.width() // 2, 0)).x()
        self.osd.show_value("layout", 0.0, anchor, MENU_HEIGHT, text=label)

    def _cycle_layout(self) -> None:
        system.cycle_keyboard()
        QTimer.singleShot(80, self._osd_layout_now)

    def _toggle_wifi(self) -> None:
        system.set_wifi(not system.wifi_enabled())
        QTimer.singleShot(300, self._update_wifi)
        if self._popup is not None:
            try:
                self._popup.close()
            except RuntimeError:
                pass

    @staticmethod
    def _wifi_signal_icon(percent: int, active: bool) -> QPixmap:
        """Four Wi-Fi bars, filled according to signal strength."""
        pixmap = QPixmap(18, 16)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        filled = 0 if percent < 15 else 1 if percent < 35 else 2 if percent < 60 else 3 if percent < 82 else 4
        color = QColor(10, 132, 255) if active else QColor(238, 241, 247)
        for index in range(4):
            height = 4 + index * 3
            x = 1 + index * 4
            painter.setBrush(color if index < filled else QColor(120, 124, 136, 110))
            painter.drawRoundedRect(x, 14 - height, 3, height, 1.0, 1.0)
        painter.end()
        return pixmap

    def _show_wifi_menu(self) -> None:
        """macOS-like Wi-Fi menu: toggle, networks, connect, rescan."""
        enabled = system.wifi_enabled()
        items: list[MenuItem] = [
            MenuItem(
                label="Выключить Wi-Fi" if enabled else "Включить Wi-Fi",
                callback=self._toggle_wifi,
            ),
            MenuItem(separator=True),
        ]
        if enabled:
            networks = system.wifi_networks()
            if not networks:
                items.append(MenuItem(label="Доступных сетей нет", enabled=False))
            for net in networks:
                ssid = str(net["ssid"])
                label = ssid
                if net["security"]:
                    label = f"{ssid}  ·  {net['security']}"
                items.append(
                    MenuItem(
                        label=label,
                        icon=self._wifi_signal_icon(int(net["signal"]), bool(net["active"])),
                        checkable=True,
                        checked=bool(net["active"]),
                        callback=lambda name=ssid: self._connect_wifi(name),
                    )
                )
            items.append(MenuItem(separator=True))
            items.append(MenuItem(label="Обновить список…", callback=self._rescan_wifi))
        else:
            items.append(MenuItem(label="Wi-Fi выключен", enabled=False))
        items.append(MenuItem(label="Настройки сети…", callback=system.open_network_settings))
        anchor = self.wifi_button.mapToGlobal(QPoint(self.wifi_button.width() // 2, self.wifi_button.height() + 3))
        self._present_menu(items, anchor)

    def _connect_wifi(self, ssid: str) -> None:
        system.wifi_connect(ssid)
        QTimer.singleShot(2500, self._update_wifi)

    def _rescan_wifi(self) -> None:
        system.wifi_rescan()
        QTimer.singleShot(1800, self._show_wifi_menu)

    # ------------------------------------------------------------ active window

    def _poll_active_window(self) -> None:
        wid = self.x11.active_window()
        if wid is not None and self.x11.window_pid(wid) == os.getpid():
            return
        if wid == self._active_wid:
            self._refresh_global_menu_if_needed()
            return
        self._active_wid = wid
        self._active_app = None
        self._menu = None
        self._menu_key = ""
        if wid is None:
            self.app_name.setText("Рабочий стол")
            self._clear_titles()
            return
        self._menu_attempt = time.monotonic()
        instance, klass = self.x11.window_class(wid)
        app_obj = apps.match_window(apps.load_cached_apps(), instance, klass, self.x11.window_name(wid))
        self._active_app = app_obj
        name = app_obj.name if app_obj is not None else (klass or instance or "Приложение")
        metrics = QFontMetricsF(self.app_name.font())
        elided = metrics.elidedText(name, Qt.TextElideMode.ElideRight, 220)
        self.app_name.setText(elided)
        self._attach_menu(wid)

    def _attach_menu(self, wid: int) -> None:
        if service_registered("com.canonical.AppMenu.Registrar"):
            found = get_menu_for_window(wid)
            if found is not None:
                service, path = found
                key = f"{service}{path}"
                if key != self._menu_key:
                    self._menu_key = key
                    menu = DBusMenu(str(service), str(path), self)
                    menu.updated.connect(self._rebuild_titles)
                    self._menu = menu
                    self._rebuild_titles()
                return
        self._clear_titles()

    def _refresh_global_menu_if_needed(self) -> None:
        if self._menu is None and self._active_wid is not None:
            now = time.monotonic()
            if now - self._menu_attempt < 4.0:
                return
            self._menu_attempt = now
            self._attach_menu(self._active_wid)

    def _clear_titles(self) -> None:
        for title in self._titles:
            title.setParent(None)
            title.deleteLater()
        self._titles = []
        self._menu = None

    def _rebuild_titles(self) -> None:
        for title in self._titles:
            title.setParent(None)
            title.deleteLater()
        self._titles = []
        if self._menu is None:
            return
        for node_id, label in self._menu.top_level_titles()[:7]:
            widget = MenuTitle(label)
            widget.setFont(ui_font(12))
            widget.clicked.connect(lambda nid=node_id, w=widget: self._open_global_menu(nid, w))
            self.titles_layout.addWidget(widget)
            self._titles.append(widget)

    def _open_global_menu(self, node_id: int, widget: MenuTitle) -> None:
        if self._menu is None:
            return
        self._menu.about_to_show(node_id)
        items = self._menu.submenu_items(node_id)
        if not items:
            return
        anchor = widget.mapToGlobal(QPoint(0, widget.height()))
        self._present_menu(items, anchor)

    def _present_menu(self, items: list[MenuItem], anchor: QPoint) -> None:
        if self._popup is not None:
            try:
                self._popup.close()
            except RuntimeError:
                pass
            self._popup = None
        menu = PopupMenu(items, None)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        menu.closed.connect(lambda: setattr(self, "_popup", None))
        self._popup = menu
        menu.show_at(anchor)

    def _show_app_menu(self) -> None:
        items: list[MenuItem] = []
        name = self._active_app.name if self._active_app is not None else self.app_name.text()
        items.append(MenuItem(label=f"О программе «{name}»", callback=self._about_app))
        items.append(MenuItem(separator=True))
        if self._active_wid is not None:
            def _minimize_active(wid: int = self._active_wid) -> None:
                if not minimize_anim.minimize(wid):
                    self.x11.minimize(wid)

            items.append(MenuItem(label="Свернуть", callback=_minimize_active))
            items.append(MenuItem(label="Развернуть", callback=self._maximize_active))
            items.append(MenuItem(separator=True))
            items.append(MenuItem(label=f"Завершить «{name}»", callback=self._quit_active, danger=True))
        else:
            items.append(MenuItem(label="Настройки AppleDock…", callback=self._open_settings))
        anchor = self.app_name.mapToGlobal(QPoint(0, self.app_name.height()))
        self._present_menu(items, anchor)

    def _maximize_active(self) -> None:
        if self._active_wid is None:
            return
        self.x11.set_state(
            self._active_wid,
            True,
            "_NET_WM_STATE_MAXIMIZED_VERT",
            "_NET_WM_STATE_MAXIMIZED_HORZ",
        )

    def _quit_active(self) -> None:
        if self._active_wid is None:
            return
        instance, klass = self.x11.window_class(self._active_wid)
        target = apps.match_window(apps.load_cached_apps(), instance, klass)
        if target is not None:
            for wid in self.x11.client_list():
                ins, cls = self.x11.window_class(wid)
                if apps.match_window([target], ins, cls) is not None:
                    self.x11.close(wid)
        else:
            self.x11.close(self._active_wid)

    def _about_app(self) -> None:
        name = self._active_app.name if self._active_app is not None else self.app_name.text()
        QMessageBox.information(self, "О программе", f"{name}\n\nAppleDock 27.2 · Liquid Glass")

    # ------------------------------------------------------------- apple menu

    def _show_apple_menu(self) -> None:
        items = [
            MenuItem(label="О системе", callback=self._about_computer),
            MenuItem(separator=True),
            MenuItem(label="Все приложения…", shortcut="Win", callback=self._show_applications),
            MenuItem(label="Настройки AppleDock…", callback=self._open_settings),
            MenuItem(label="Системные настройки…", callback=self._open_system_settings),
            MenuItem(label="Обои и рабочий стол…", callback=self._open_desktop_settings),
            MenuItem(separator=True),
            MenuItem(label="Сон", callback=system.session_suspend),
            MenuItem(label="Перезагрузка…", callback=self._confirm_reboot),
            MenuItem(label="Выключение…", callback=self._confirm_shutdown),
            MenuItem(label="Выйти из сессии…", callback=self._confirm_logout),
            MenuItem(separator=True),
            MenuItem(label="Заблокировать экран", callback=system.session_lock),
            MenuItem(label="Завершить AppleDock", callback=self._quit_appledock, danger=True),
        ]
        anchor = self.apple_button.mapToGlobal(QPoint(2, self.apple_button.height() + 2))
        self._present_menu(items, anchor)

    def _about_computer(self) -> None:
        from PyQt6.QtCore import QSysInfo

        kernel = QSysInfo.kernelVersion()
        os_name = "CachyOS Linux"
        try:
            for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
                if line.startswith("PRETTY_NAME="):
                    os_name = line.split("=", 1)[1].strip().strip('"')
                    break
        except OSError:
            pass
        message = (
            f"AppleDock 27.2\n"
            f"Liquid Glass Interface\n\n"
            f"{os_name}\n"
            f"Ядро {kernel}\n"
            f"Qt {QSysInfo.buildAbi()}\n\n"
            f"Процессор: {QSysInfo.currentCpuArchitecture()}"
        )
        QMessageBox.information(self, "О системе", message)

    def _open_settings(self) -> None:
        script = Path.home() / ".local" / "share" / "appledock" / "settings.py"
        if script.exists():
            subprocess.Popen([sys.executable, str(script)], start_new_session=True)
        else:
            subprocess.Popen(["appledock", "settings"], start_new_session=True)

    def _open_system_settings(self) -> None:
        command = system.system_settings_command()
        if command:
            subprocess.Popen(command, start_new_session=True)

    def _open_desktop_settings(self) -> None:
        subprocess.Popen(
            ["pcmanfm-qt", "--profile", "lxqt", "--desktop-pref", "bg"],
            start_new_session=True,
        )

    def _confirm_reboot(self) -> None:
        answer = QMessageBox.question(
            self,
            "Перезагрузка",
            "Перезагрузить компьютер?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            system.session_reboot()

    def _confirm_shutdown(self) -> None:
        answer = QMessageBox.question(
            self,
            "Выключение",
            "Выключить компьютер?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            system.session_shutdown()

    def _confirm_logout(self) -> None:
        answer = QMessageBox.question(
            self,
            "Выход из сессии",
            "Выйти из сессии?\nВсе приложения будут закрыты.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            system.session_logout()

    def _quit_appledock(self) -> None:
        subprocess.Popen(["appledock", "stop"])
        QApplication.quit()

    # ------------------------------------------------------------------- tray

    def _rebuild_tray(self) -> None:
        existing_keys = set()
        for item in self.tray_host.items:
            key = f"{item.service}{item.path}"

            widget = self._tray_widgets.get(key)
            if widget is None:
                widget = TrayWidget(item, self)
                self.tray_layout.addWidget(widget)
                self._tray_widgets[key] = widget
            existing_keys.add(key)
        for key in list(self._tray_widgets):
            if key not in existing_keys:
                widget = self._tray_widgets.pop(key)
                self.tray_layout.removeWidget(widget)
                widget.deleteLater()

    # -------------------------------------------------------------- control center

    def _toggle_control_center(self) -> None:
        if self.control_center is not None and self.control_center.isVisible():
            self.control_center.close()
            return
        from control_center import ControlCenter

        if self.control_center is None:
            self.control_center = ControlCenter()
        anchor = self.cc_button.mapToGlobal(QPoint(self.cc_button.width(), self.cc_button.height() + 4))
        self.control_center.show_at(QPoint(anchor.x() - self.control_center.width() + 8, anchor.y()))

    def _show_spotlight(self) -> None:
        from spotlight import SpotlightWindow

        if self.launcher is not None:
            try:
                self.launcher.close()
            except RuntimeError:
                pass
        if self.spotlight is None:
            self.spotlight = SpotlightWindow()
        self.spotlight.focus()
        center = self.geometry().center()
        self.spotlight.show_at(QPoint(center.x() - self.spotlight.width() // 2, 74))

    def _show_applications(self) -> None:
        from PyQt6.QtGui import QGuiApplication

        from launcher import LauncherWindow

        if self.spotlight is not None:
            try:
                self.spotlight.close()
            except RuntimeError:
                pass
        if self.launcher is None:
            self.launcher = LauncherWindow()
        area = QGuiApplication.primaryScreen().availableGeometry()
        self.launcher.show_at(QPoint(area.left(), area.top()))

    def _show_battery_menu(self) -> None:
        percent, charging, present = system.battery()
        status = "заряжается" if charging else "от батареи"
        if not present:
            status = "батарея не обнаружена"
        items = [MenuItem(label=f"Аккумулятор: {percent}%", enabled=False), MenuItem(label=status, enabled=False)]
        anchor = self.battery_button.mapToGlobal(QPoint(0, self.battery_button.height() + 2))
        self._present_menu(items, anchor)

    # -------------------------------------------------------------------- OSD

    def _volume_clicked(self) -> None:
        system.toggle_mute()
        self._last_muted = system.muted()
        self._last_volume = system.volume()
        self._update_volume_glyph()
        anchor = self.volume_button.mapToGlobal(QPoint(self.volume_button.width() // 2, 0)).x()
        self.osd.show_value("volume", self._last_volume / 100.0, anchor, MENU_HEIGHT)

    def _toggle_mute(self) -> None:
        system.toggle_mute()
        self._last_muted = system.muted()
        self._last_volume = system.volume()
        self._update_volume_glyph()
        anchor = self.volume_button.mapToGlobal(QPoint(self.volume_button.width() // 2, 0)).x()
        value = 0.0 if self._last_muted else self._last_volume / 100.0
        self.osd.show_value("volume", value, anchor, MENU_HEIGHT)

    def _volume_scrolled(self, direction: int) -> None:
        value = system.volume_step(direction)
        self._last_volume = value
        self._last_muted = system.muted()
        self._update_volume_glyph()
        anchor = self.volume_button.mapToGlobal(QPoint(self.volume_button.width() // 2, 0)).x()
        self.osd.show_value("volume", value / 100.0, anchor, MENU_HEIGHT)

    def _update_volume_glyph(self) -> None:
        if system.muted() or self._last_volume <= 0:
            self.volume_button.set_glyph("volume-mute")
        elif self._last_volume < 34:
            self.volume_button.set_glyph("volume-1")
        elif self._last_volume < 67:
            self.volume_button.set_glyph("volume-2")
        else:
            self.volume_button.set_glyph("volume-3")

    def _poll_system(self, force_osd: bool = False) -> None:
        # Only keep indicators in sync. OSD bubbles are shown explicitly by
        # hotkeys/CLI — automatic polling used to pop a sun/bar at random.
        del force_osd
        volume = system.volume()
        muted = system.muted()
        if volume != self._last_volume or muted != self._last_muted:
            self._last_volume = volume
            self._last_muted = muted
            self._update_volume_glyph()
        brightness = system.brightness()
        if brightness:
            self._last_brightness = brightness

    def _poll_layout(self) -> None:
        # OSD показывают явно CLI (`appledock layout`) и клик по индикатору;
        # здесь только синхронизируем индикатор, если раскладку сменили извне.
        layout, _ = system.keyboard_layout()
        if layout and layout != self._last_layout:
            self._last_layout = layout
            self.layout_button.setText(layout)

    def _start_osd_server(self) -> None:
        path = config.socket_path("menubar")
        QLocalServer.removeServer(path)
        self._server = QLocalServer(self)
        if not self._server.listen(path):
            return
        self._server.newConnection.connect(self._accept_osd)

    def _accept_osd(self) -> None:
        connection: QLocalSocket = self._server.nextPendingConnection()
        if connection is None:
            return

        def read() -> None:
            try:
                data = bytes(connection.readAll()).decode("utf-8", "replace")
            except Exception:
                connection.disconnectFromServer()
                return
            for line in data.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except ValueError:
                    continue
                self._handle_osd_request(payload)
            connection.disconnectFromServer()

        connection.readyRead.connect(read)
        QTimer.singleShot(250, read)

    def _handle_osd_request(self, payload: dict) -> None:
        if payload.get("control_center"):
            self._toggle_control_center()
            return
        if payload.get("spotlight"):
            self._show_spotlight()
            return
        if payload.get("applications"):
            self._show_applications()
            return
        kind = payload.get("osd", "")
        if kind == "volume":
            value = payload.get("value")
            if value is None:
                value = system.volume()
            self._last_volume = int(value)
            self._update_volume_glyph()
            anchor = self.volume_button.mapToGlobal(QPoint(self.volume_button.width() // 2, 0)).x()
            self.osd.show_value("volume", float(value) / 100.0, anchor, MENU_HEIGHT)
        elif kind == "brightness":
            value = payload.get("value")
            if value is None:
                value = system.brightness()
            self._last_brightness = int(value)
            anchor = self.cc_button.mapToGlobal(QPoint(self.cc_button.width() // 2, 0)).x()
            self.osd.show_value("brightness", float(value) / 100.0, anchor, MENU_HEIGHT)
        elif kind == "layout":
            layout, _ = system.keyboard_layout()
            self._last_layout = layout
            self.layout_button.setText(layout)
            anchor = self.layout_button.mapToGlobal(QPoint(self.layout_button.width() // 2, 0)).x()
            self.osd.show_value("layout", 0.0, anchor, MENU_HEIGHT, text=layout)
        elif kind == "text":
            anchor = self.cc_button.mapToGlobal(QPoint(self.cc_button.width() // 2, 0)).x()
            self.osd.show_value("text", 0.0, anchor, MENU_HEIGHT, text=str(payload.get("text", "")))
        elif kind == "spotlight":
            self._show_spotlight()
        elif kind == "applications":
            self._show_applications()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        try:
            self.x11.prepare_dock_window(int(self.winId()), MENU_HEIGHT)
            if config.blur_enabled():
                self.x11.set_blur_region(int(self.winId()), self.width(), self.height())
        except Exception:
            pass

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        try:
            self.x11.prepare_dock_window(int(self.winId()), MENU_HEIGHT)
            if config.blur_enabled():
                self.x11.set_blur_region(int(self.winId()), self.width(), self.height())
        except Exception:
            pass


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("AppleDock")
    app.setDesktopFileName("appledock")
    apps.configure_icon_theme(str(config.load().get("icon_theme") or "hicolor"))
    system.start_picom()
    bar = MenuBar()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
