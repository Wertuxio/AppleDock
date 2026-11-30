"""StatusNotifierItem host (system tray) for the AppleDock menu bar."""

from __future__ import annotations

import sys

from PyQt6.QtCore import QObject, QTimer, pyqtProperty, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QIcon, QImage, QPixmap

import config
from dbusmenu import DBUS_AVAILABLE, DBusMenu, call_sync, demarshal, session_bus
from popup import MenuItem

SNI_IFACE = "org.kde.StatusNotifierItem"
PROPS_IFACE = "org.freedesktop.DBus.Properties"
WATCHER_SERVICE = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
WATCHER_IFACE = "org.kde.StatusNotifierWatcher"


def _network_argb_to_image(width: int, height: int, data) -> QImage | None:
    try:
        raw = bytes(int(value) & 0xFF for value in data)
    except Exception:
        try:
            raw = bytes(data)
        except Exception:
            return None
    if len(raw) < width * height * 4:
        return None
    if sys.byteorder == "little":
        buffer = bytearray(raw[: width * height * 4])
        buffer[0::4], buffer[1::4], buffer[2::4], buffer[3::4] = (
            buffer[3::4],
            buffer[2::4],
            buffer[1::4],
            buffer[0::4],
        )
        raw = bytes(buffer)
    image = QImage(raw, width, height, width * 4, QImage.Format.Format_ARGB32)
    return image.copy()


class TrayItem(QObject):
    changed = pyqtSignal()

    def __init__(self, service: str, path: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.service = service
        self.path = path or "/StatusNotifierItem"
        self.title = ""
        self.icon_name = ""
        self.status = "Active"
        self.menu_path = ""
        self.item_is_menu = False
        self.pixmap: QPixmap | None = None
        self._pixmap_source: QImage | None = None
        self.menu: DBusMenu | None = None
        self._dpr = 1.0
        self._icon_size = 18
        bus = session_bus()
        if bus is not None:
            for signal in ("NewIcon", "NewTitle", "NewStatus", "NewToolTip", "NewIconThemePath"):
                try:
                    bus.connect(service, self.path, SNI_IFACE, signal, self._on_signal)
                except Exception:
                    pass
            try:
                bus.connect(service, self.path, PROPS_IFACE, "PropertiesChanged", self._on_props)
            except Exception:
                pass
        self.reload()

    def _on_signal(self, *_args) -> None:
        self.reload()

    def _on_props(self, *_args) -> None:
        self.reload()

    def reload(self) -> None:
        result = call_sync(self.service, self.path, PROPS_IFACE, "GetAll", [SNI_IFACE], 1200)
        props = result[0] if result else None
        if not isinstance(props, dict):
            return
        self.title = str(props.get("Title") or props.get("Id") or "")
        self.icon_name = str(props.get("IconName") or "")
        self.status = str(props.get("Status") or "Active")
        menu = props.get("Menu")
        if hasattr(menu, "path"):
            menu = menu.path()
        self.menu_path = str(menu or "")
        flag = props.get("ItemIsMenu")
        self.item_is_menu = bool(flag) if not isinstance(flag, str) else flag.lower() == "true"
        self._pixmap_source = None
        pixmaps = props.get("IconPixmap")
        if isinstance(pixmaps, list) and pixmaps:
            best = None
            for entry in pixmaps:
                if not isinstance(entry, (list, tuple)) or len(entry) < 3:
                    continue
                width, height, data = entry[0], entry[1], entry[2]
                try:
                    width, height = int(width), int(height)
                except (TypeError, ValueError):
                    continue
                if width <= 0 or height <= 0 or width > 128:
                    continue
                if best is None or width > best[0]:
                    best = (width, height, data)
            if best is not None:
                self._pixmap_source = _network_argb_to_image(best[0], best[1], best[2])
        if self.menu_path and self.menu is None:
            self.menu = DBusMenu(self.service, self.menu_path, self)
        self._render()
        self.changed.emit()

    def _render(self) -> None:
        self.pixmap = None
        if self._pixmap_source is not None and not self._pixmap_source.isNull():
            pixmap = QPixmap.fromImage(self._pixmap_source)
        elif self.icon_name:
            icon = QIcon.fromTheme(self.icon_name)
            if icon.isNull():
                icon = QIcon.fromTheme(self.icon_name.replace("-symbolic", ""))
            if icon.isNull():
                return
            pixmap = icon.pixmap(self._icon_size, self._icon_size)
        else:
            return
        target = max(8, int(self._icon_size * self._dpr))
        scaled = pixmap.scaled(target, target)
        scaled.setDevicePixelRatio(self._dpr)
        self.pixmap = scaled

    def configure(self, size: int, dpr: float) -> None:
        self._icon_size = size
        self._dpr = dpr
        self._render()

    def activate(self, x: int = 0, y: int = 0, secondary: bool = False) -> None:
        bus = session_bus()
        if bus is None:
            return
        from PyQt6.QtDBus import QDBusMessage

        method = "SecondaryActivate" if secondary else "Activate"
        message = QDBusMessage.createMethodCall(self.service, self.path, SNI_IFACE, method)
        message.setArguments([int(x), int(y)])
        bus.send(message)

    def context_menu(self, x: int = 0, y: int = 0) -> None:
        bus = session_bus()
        if bus is None:
            return
        from PyQt6.QtDBus import QDBusMessage

        message = QDBusMessage.createMethodCall(self.service, self.path, SNI_IFACE, "ContextMenu")
        message.setArguments([int(x), int(y)])
        bus.send(message)

    def scroll(self, delta: int) -> None:
        bus = session_bus()
        if bus is None:
            return
        from PyQt6.QtDBus import QDBusMessage

        message = QDBusMessage.createMethodCall(self.service, self.path, SNI_IFACE, "Scroll")
        message.setArguments([int(delta), "vertical"])
        bus.send(message)

    def menu_items(self) -> list[MenuItem]:
        if self.menu is None:
            return []
        return self.menu.menu_items()


class TrayHost(QObject):
    changed = pyqtSignal()
    StatusNotifierItemRegistered = pyqtSignal(str)
    StatusNotifierItemUnregistered = pyqtSignal(str)
    StatusNotifierHostRegistered = pyqtSignal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.active = False
        self.items: list[TrayItem] = []
        self._registered: set[str] = set()
        self._external = False
        self._bus = session_bus()
        if not DBUS_AVAILABLE or self._bus is None:
            return
        self._register_object()
        if self._bus.registerService(WATCHER_SERVICE):
            self.active = True
            try:
                self._bus.connect(
                    "org.freedesktop.DBus",
                    "/org/freedesktop/DBus",
                    "org.freedesktop.DBus",
                    "NameOwnerChanged",
                    self._owner_changed,
                )
            except Exception:
                pass
        else:
            self._external = True
            self._load_external_items()
            self._poll = QTimer(self)
            self._poll.setInterval(4000)
            self._poll.timeout.connect(self._load_external_items)
            self._poll.start()

    def _load_external_items(self) -> None:
        result = call_sync(
            WATCHER_SERVICE,
            WATCHER_PATH,
            PROPS_IFACE,
            "Get",
            [WATCHER_IFACE, "RegisteredStatusNotifierItems"],
            900,
        )
        value = result[0] if result else None
        if not isinstance(value, list):
            return
        for entry in value:
            text = str(entry)
            if "/" in text:
                name, _, path = text.partition("/")
                self.add_item(name, "/" + path)
            elif text:
                self.add_item(text)

    def _register_object(self) -> None:
        from PyQt6.QtDBus import QDBusConnection

        options = (
            QDBusConnection.RegisterOption.ExportAllSlots
            | QDBusConnection.RegisterOption.ExportAllProperties
            | QDBusConnection.RegisterOption.ExportAllSignals
        )
        self._bus.registerObject(WATCHER_PATH, self, options)

    def _unregister_object(self) -> None:
        try:
            self._bus.unregisterObject(WATCHER_PATH)
        except Exception:
            pass

    def _owner_changed(self, name: str, old_owner: str, new_owner: str) -> None:
        if new_owner:
            return
        for item in list(self.items):
            if item.service == name:
                self.items.remove(item)
                item.deleteLater()
                self.changed.emit()

    def add_item(self, service: str, path: str = "") -> None:
        key = f"{service}{path}"
        if key in self._registered:
            return
        if not service:
            return
        if not path:
            path = "/StatusNotifierItem"
        self._registered.add(key)
        item = TrayItem(service, path, self)
        item.changed.connect(self._item_changed)
        self.items.append(item)
        self.changed.emit()

    def _item_changed(self) -> None:
        self.changed.emit()

    def configure(self, size: int, dpr: float) -> None:
        for item in self.items:
            item.configure(size, dpr)

    def remove_service(self, name: str) -> None:
        for item in list(self.items):
            if item.service == name:
                self.items.remove(item)
                item.deleteLater()
        self.changed.emit()

    # -- D-Bus exported API ------------------------------------------------

    @pyqtSlot(str)
    def RegisterStatusNotifierItem(self, service: str) -> None:
        if not service:
            return
        if "/" in service:
            name, _, path = service.partition("/")
            self.add_item(name, "/" + path)
        elif service.startswith("/"):
            return
        else:
            self.add_item(service, "/StatusNotifierItem")

    @pyqtSlot(str)
    def RegisterStatusNotifierHost(self, service: str) -> None:
        del service

    @pyqtSlot(str)
    def UnregisterStatusNotifierItem(self, service: str) -> None:
        self.remove_service(service)

    @pyqtProperty("QStringList")
    def RegisteredStatusNotifierItems(self):
        return [f"{item.service}{item.path}" for item in self.items]

    @pyqtProperty(bool)
    def IsStatusNotifierHostRegistered(self) -> bool:
        return True

    @pyqtProperty(int)
    def ProtocolVersion(self) -> int:
        return 0


def tray_available() -> bool:
    return DBUS_AVAILABLE
