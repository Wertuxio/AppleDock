"""com.canonical.dbusmenu client used by the global menu and the tray."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from typing import Any

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from popup import MenuItem

try:
    from PyQt6.QtCore import QMetaType
    from PyQt6.QtDBus import (
        QDBus,
        QDBusArgument,
        QDBusConnection,
        QDBusMessage,
        QDBusVariant,
    )

    DBUS_AVAILABLE = True
except Exception:  # pragma: no cover
    QMetaType = None
    QDBus = QDBusArgument = QDBusConnection = QDBusMessage = QDBusVariant = None
    DBUS_AVAILABLE = False

DBUSMENU_IFACE = "com.canonical.dbusmenu"
LAYOUT_PROPS = [
    "label",
    "enabled",
    "visible",
    "type",
    "children-display",
    "toggle-type",
    "toggle-state",
    "shortcut",
]

_ETYPE = getattr(QDBusArgument, "ElementType", None) if QDBusArgument is not None else None
ARRAY_TYPE = getattr(_ETYPE, "ArrayType", 3)
MAP_TYPE = getattr(_ETYPE, "MapType", 5)
STRUCT_TYPE = getattr(_ETYPE, "StructureType", 4)


def session_bus():
    if not DBUS_AVAILABLE:
        return None
    return QDBusConnection.sessionBus()


def _split_fields(signature: str) -> list[str]:
    fields: list[str] = []
    index = 0
    length = len(signature)
    while index < length:
        start = index
        char = signature[index]
        if char == "a":
            index += 1
            if index >= length:
                fields.append(signature[start:])
                break
            if signature[index] in "({":
                depth = 0
                while index < length:
                    if signature[index] in "({":
                        depth += 1
                    elif signature[index] in "})":
                        depth -= 1
                        if depth == 0:
                            index += 1
                            break
                    index += 1
            else:
                index += 1
            fields.append(signature[start:index])
        elif char in "({":
            depth = 0
            while index < length:
                if signature[index] in "({":
                    depth += 1
                elif signature[index] in "})":
                    depth -= 1
                    if depth == 0:
                        index += 1
                        break
                index += 1
            fields.append(signature[start:index])
        else:
            fields.append(char)
            index += 1
    return fields


def demarshal(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, QDBusVariant):
        return demarshal(value.variant())
    if isinstance(value, QDBusArgument):
        try:
            signature = str(value.currentSignature())
        except Exception:
            signature = ""
        if signature.startswith("a"):
            if signature[1:2] == "{":
                result: dict = {}
                value.beginMap()
                while not value.atEnd():
                    value.beginMapEntry()
                    key = demarshal(value)
                    item = demarshal(value)
                    value.endMapEntry()
                    try:
                        result[key] = item
                    except TypeError:
                        pass
                value.endMap()
                return result
            items: list = []
            value.beginArray()
            while not value.atEnd():
                items.append(demarshal(value))
            value.endArray()
            return items
        if signature.startswith("("):
            value.beginStructure()
            result_list: list = []
            for _field in _split_fields(signature[1:-1]):
                result_list.append(demarshal(value))
            value.endStructure()
            return result_list
        if signature.startswith("{"):
            value.beginMapEntry()
            pair = [demarshal(value) for _field in _split_fields(signature[1:-1])]
            value.endMapEntry()
            return tuple(pair)
        return value.asVariant()
    if isinstance(value, list):
        return [demarshal(item) for item in value]
    if isinstance(value, dict):
        return {key: demarshal(item) for key, item in value.items()}
    return value


def call_sync(service: str, path: str, interface: str, method: str, args: list | None = None, timeout: int = 1500):
    bus = session_bus()
    if bus is None:
        return None
    message = QDBusMessage.createMethodCall(service, path, interface, method)
    if args:
        message.setArguments(args)
    reply = bus.call(message, QDBus.CallMode.Block, timeout)
    if reply is None or reply.type() != QDBusMessage.MessageType.ReplyMessage:
        return None
    try:
        return [demarshal(argument) for argument in reply.arguments()]
    except Exception:
        return None


def service_registered(name: str) -> bool:
    result = call_sync(
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "NameHasOwner",
        [name],
        800,
    )
    if not result:
        return False
    return bool(result[0])


def _decode_busctl(value: Any) -> Any:
    """Turns busctl's typed JSON into plain Python values."""
    if isinstance(value, dict) and "type" in value and "data" in value:
        kind = str(value.get("type", ""))
        data = value.get("data")
        if kind == "v":
            return _decode_busctl(data)
        if isinstance(data, list):
            return [_decode_busctl(item) for item in data]
        if isinstance(data, dict):
            return {key: _decode_busctl(item) for key, item in data.items()}
        return data
    if isinstance(value, list):
        return [_decode_busctl(item) for item in value]
    if isinstance(value, dict):
        return {key: _decode_busctl(item) for key, item in value.items()}
    return value


def busctl_address_args() -> list[str]:
    address = os.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
    if address:
        return [f"--address={address}"]
    return ["--user"]


def busctl_call(
    service: str,
    path: str,
    interface: str,
    method: str,
    signature: str,
    args: list[str],
    timeout: float = 2.0,
) -> Any | None:
    """Calls a D-Bus method with busctl --json so unusual signatures marshal."""
    if shutil.which("busctl") is None:
        return None
    command = [
        "busctl",
        *busctl_address_args(),
        "--json=short",
        "call",
        service,
        path,
        interface,
        method,
        signature,
    ] + [str(arg) for arg in args]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    except Exception:
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    try:
        return _decode_busctl(json.loads(result.stdout))
    except ValueError:
        return None


def _dbus_send(arguments: list[str], timeout: float = 1.6) -> str | None:
    if shutil.which("dbus-send") is None:
        return None
    try:
        result = subprocess.run(
            ["dbus-send", "--session", "--print-reply"] + arguments,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except Exception:
        return None
    if result.returncode != 0:
        return ""
    return result.stdout


def get_menu_for_window(wid: int) -> tuple[str, str] | None:
    """Registrar call with an explicit uint32 argument."""
    result = busctl_call(
        "com.canonical.AppMenu.Registrar",
        "/com/canonical/AppMenu/Registrar",
        "com.canonical.AppMenu.Registrar",
        "GetMenuForWindow",
        "u",
        [str(int(wid))],
        1.2,
    )
    if isinstance(result, list) and len(result) >= 2 and result[0]:
        return (str(result[0]), str(result[1]))
    output = _dbus_send(
        [
            "--dest=com.canonical.AppMenu.Registrar",
            "/com/canonical/AppMenu/Registrar",
            "com.canonical.AppMenu.Registrar.GetMenuForWindow",
            f"uint32:{int(wid)}",
        ]
    )
    if output:
        names = re.findall(r'(?:string|object path) "([^"]*)"', output)
        if len(names) >= 2 and names[0]:
            return (names[0], names[1])
    result = call_sync(
        "com.canonical.AppMenu.Registrar",
        "/com/canonical/AppMenu/Registrar",
        "com.canonical.AppMenu.Registrar",
        "GetMenuForWindow",
        [int(wid)],
        700,
    )
    if result and len(result) >= 2 and result[0]:
        return (str(result[0]), str(result[1]))
    return None


def send_menu_event(service: str, path: str, node_id: int) -> None:
    """dbusmenu Event needs an exact (isvu) signature, so prefer dbus-send."""
    output = _dbus_send(
        [
            f"--dest={service}",
            path,
            "com.canonical.dbusmenu.Event",
            f"int32:{int(node_id)}",
            "string:clicked",
            "variant:int32:0",
            "uint32:0",
        ],
        timeout=1.4,
    )
    if output is not None:
        return
    bus = session_bus()
    if bus is None:
        return
    message = QDBusMessage.createMethodCall(service, path, DBUSMENU_IFACE, "Event")
    message.setArguments([int(node_id), "clicked", QDBusVariant(0), 0])
    bus.send(message)


def clean_label(label: str) -> str:
    if not label:
        return ""
    text = label.replace("&&", "\x00")
    output = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "_" and index + 1 < len(text) and text[index + 1] != "_":
            index += 1
            continue
        if char == "_" and index + 1 < len(text) and text[index + 1] == "_":
            output.append("_")
            index += 2
            continue
        output.append(char)
        index += 1
    return "".join(output).replace("\x00", "&").strip()


KEY_SYMBOLS = {
    "Control": "⌃",
    "Ctrl": "⌃",
    "Alt": "⌥",
    "Shift": "⇧",
    "Super": "⌘",
    "Meta": "⌘",
    "Mod1": "⌥",
    "Mod4": "⌘",
    "Return": "↩",
    "Enter": "↩",
    "BackSpace": "⌫",
    "Delete": "⌦",
    "Escape": "⎋",
    "Tab": "⇥",
    "space": "Space",
    "Up": "↑",
    "Down": "↓",
    "Left": "←",
    "Right": "→",
}


def format_shortcut(raw: Any) -> str:
    if not isinstance(raw, list) or not raw:
        return ""
    parts: list[str] = []
    try:
        for group in raw:
            if isinstance(group, list):
                for key in group:
                    parts.append(KEY_SYMBOLS.get(str(key), str(key).upper()))
            elif group:
                parts.append(KEY_SYMBOLS.get(str(group), str(group).upper()))
    except Exception:
        return ""
    return "".join(parts)


class DBusMenu(QObject):
    updated = pyqtSignal()
    activated = pyqtSignal(int)

    def __init__(self, service: str, path: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.service = service
        self.path = path
        self.nodes: dict[int, tuple[dict, list[int]]] = {}
        self.root_id = 0
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(260)
        self._debounce.timeout.connect(self.load)
        bus = session_bus()
        if bus is not None:
            try:
                bus.connect(service, path, DBUSMENU_IFACE, "LayoutUpdated", self._on_layout_updated)
                bus.connect(service, path, DBUSMENU_IFACE, "ItemsPropertiesUpdated", self._on_layout_updated)
            except Exception:
                pass
        self.load()

    def _on_layout_updated(self, *_args) -> None:
        self._debounce.start()

    def _layout_via_qdbus(self) -> Any | None:
        bus = session_bus()
        if bus is None:
            return None
        message = QDBusMessage.createMethodCall(self.service, self.path, DBUSMENU_IFACE, "GetLayout")
        names = QDBusArgument()
        try:
            names.beginArray(QMetaType(QMetaType.Type.QString.value))
            for prop in LAYOUT_PROPS:
                names.add(prop)
            names.endArray()
        except Exception:
            return None
        message.setArguments([0, 10, names])
        try:
            reply = bus.call(message, QDBus.CallMode.Block, 1600)
        except Exception:
            return None
        if reply.type() != QDBusMessage.MessageType.ReplyMessage:
            return None
        args = reply.arguments()
        if len(args) >= 2:
            return args[1]
        return None

    def _layout_via_busctl(self) -> Any | None:
        args = [str(len(LAYOUT_PROPS)), *LAYOUT_PROPS]
        layout = busctl_call(
            self.service,
            self.path,
            DBUSMENU_IFACE,
            "GetLayout",
            "iias",
            ["0", "10"] + args,
            2.6,
        )
        if isinstance(layout, list) and len(layout) >= 2:
            return layout[1]
        return None

    def load(self) -> None:
        layout = self._layout_via_qdbus()
        if layout is None:
            layout = self._layout_via_busctl()
        if layout is None:
            self.nodes = {}
            self.updated.emit()
            return
        nodes: dict[int, tuple[dict, list[int]]] = {}

        def walk(node: Any) -> int | None:
            if not isinstance(node, (list, tuple)) or len(node) < 3:
                return None
            node_id, props, children = node[0], node[1], node[2]
            try:
                node_id = int(node_id)
            except (TypeError, ValueError):
                return None
            props = props if isinstance(props, dict) else {}
            cleaned: dict[str, Any] = {}
            for key, value in props.items():
                cleaned[str(key)] = value.value() if isinstance(value, QDBusVariant) else value
            child_ids: list[int] = []
            for child in children if isinstance(children, (list, tuple)) else []:
                child_id = walk(child)
                if child_id is not None:
                    child_ids.append(child_id)
            nodes[node_id] = (cleaned, child_ids)
            return node_id

        root = walk(layout)
        self.root_id = root if root is not None else 0
        self.nodes = nodes
        self.updated.emit()

    def _props(self, node_id: int) -> dict:
        entry = self.nodes.get(node_id)
        return entry[0] if entry else {}

    def _children(self, node_id: int) -> list[int]:
        entry = self.nodes.get(node_id)
        return entry[1] if entry else []

    def about_to_show(self, node_id: int) -> None:
        bus = session_bus()
        if bus is None:
            return
        message = QDBusMessage.createMethodCall(self.service, self.path, DBUSMENU_IFACE, "AboutToShow")
        message.setArguments([int(node_id)])
        bus.send(message)

    def trigger(self, node_id: int) -> None:
        send_menu_event(self.service, self.path, node_id)
        self.activated.emit(node_id)

    def _make_item(self, node_id: int, depth: int = 0) -> MenuItem | None:
        props = self._props(node_id)
        visible = props.get("visible", True)
        if str(visible).lower() in ("false", "0"):
            return None
        item_type = str(props.get("type", "standard"))
        if item_type == "separator":
            return MenuItem(separator=True)
        label = clean_label(str(props.get("label", "")))
        if not label and item_type == "standard" and not self._children(node_id):
            return None
        enabled = props.get("enabled", True)
        if isinstance(enabled, str):
            enabled = enabled.lower() not in ("false", "0")
        toggle = str(props.get("toggle-type", ""))
        checkable = toggle in ("checkmark", "radio")
        checked = str(props.get("toggle-state", "0")) in ("1", "-1")
        children: list[MenuItem] = []
        if depth < 2:
            for child_id in self._children(node_id):
                child = self._make_item(child_id, depth + 1)
                if child is not None:
                    children.append(child)
        if not children:
            children = []
        return MenuItem(
            label=label,
            shortcut=format_shortcut(props.get("shortcut")),
            enabled=bool(enabled),
            checkable=checkable,
            checked=checked,
            children=children,
            callback=(lambda nid=node_id: self.trigger(nid)),
            data=node_id,
        )

    def menu_items(self) -> list[MenuItem]:
        items: list[MenuItem] = []
        for child_id in self._children(self.root_id):
            item = self._make_item(child_id)
            if item is not None:
                items.append(item)
        return items

    def top_level_titles(self) -> list[tuple[int, str]]:
        titles: list[tuple[int, str]] = []
        for child_id in self._children(self.root_id):
            props = self._props(child_id)
            if str(props.get("visible", True)).lower() in ("false", "0"):
                continue
            label = clean_label(str(props.get("label", "")))
            if label:
                titles.append((child_id, label))
        return titles

    def submenu_items(self, node_id: int) -> list[MenuItem]:
        items: list[MenuItem] = []
        for child_id in self._children(node_id):
            item = self._make_item(child_id, 1)
            if item is not None:
                items.append(item)
        return items
