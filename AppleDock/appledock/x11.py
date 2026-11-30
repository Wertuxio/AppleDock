"""Thin python-xlib wrapper for the EWMH bits AppleDock needs."""

from __future__ import annotations

import struct

from PyQt6.QtGui import QImage

try:
    from Xlib import X, Xatom, display as xdisplay, protocol
    from Xlib.ext import shape as xshape
except Exception:  # pragma: no cover
    X = Xatom = xdisplay = protocol = xshape = None

ATOM = getattr(Xatom, "ATOM", 4) if Xatom is not None else 4
CARDINAL = getattr(Xatom, "CARDINAL", 6) if Xatom is not None else 6
STRING = getattr(Xatom, "STRING", 31) if Xatom is not None else 31
ANY_PROPERTY_TYPE = getattr(X, "AnyPropertyType", 0) if X is not None else 0

WINDOW_TYPE_NAMES = (
    "_NET_WM_WINDOW_TYPE_NORMAL",
    "_NET_WM_WINDOW_TYPE_DIALOG",
    "_NET_WM_WINDOW_TYPE_UTILITY",
    "_NET_WM_WINDOW_TYPE_SPLASH",
    "_NET_WM_WINDOW_TYPE_DOCK",
    "_NET_WM_WINDOW_TYPE_DESKTOP",
    "_NET_WM_WINDOW_TYPE_TOOLBAR",
    "_NET_WM_WINDOW_TYPE_MENU",
    "_NET_WM_WINDOW_TYPE_DROPDOWN_MENU",
    "_NET_WM_WINDOW_TYPE_POPUP_MENU",
    "_NET_WM_WINDOW_TYPE_TOOLTIP",
    "_NET_WM_WINDOW_TYPE_NOTIFICATION",
    "_NET_WM_WINDOW_TYPE_COMBO",
    "_NET_WM_WINDOW_TYPE_DND",
)


class X11:
    def __init__(self) -> None:
        self.display = None
        self.root = None
        self._atoms: dict[str, int] = {}
        self.screen_width = 1920
        self.screen_height = 1080
        if xdisplay is None:
            return
        try:
            self.display = xdisplay.Display()
            screen = self.display.screen()
            self.root = screen.root
            self.screen_width = screen.width_in_pixels
            self.screen_height = screen.height_in_pixels
        except Exception:
            self.display = None

    @property
    def ok(self) -> bool:
        return self.display is not None

    def atom(self, name: str) -> int:
        if not self.ok:
            return 0
        cached = self._atoms.get(name)
        if cached is None:
            cached = self.display.intern_atom(name)
            self._atoms[name] = cached
        return cached

    def _prop(self, wid: int, name: str, prop_type=None):
        if not self.ok:
            return None
        try:
            window = self.display.create_resource_object("window", wid)
            return window.get_full_property(
                self.atom(name), ANY_PROPERTY_TYPE if prop_type is None else prop_type
            )
        except Exception:
            return None

    def active_window(self) -> int | None:
        if not self.ok:
            return None
        prop = self._prop(self.root.id, "_NET_ACTIVE_WINDOW")
        if prop is None or not prop.value:
            return None
        try:
            wid = int(prop.value[0])
        except Exception:
            return None
        return wid or None

    def client_list(self) -> list[int]:
        if not self.ok:
            return []
        prop = self._prop(self.root.id, "_NET_CLIENT_LIST_STACKING")
        if prop is None or not len(prop.value):
            prop = self._prop(self.root.id, "_NET_CLIENT_LIST")
        if prop is None:
            return []
        try:
            return [int(value) for value in prop.value]
        except Exception:
            return []

    def window_name(self, wid: int) -> str:
        prop = self._prop(wid, "_NET_WM_NAME")
        if prop is not None and prop.value:
            value = prop.value
            if isinstance(value, bytes):
                return value.decode("utf-8", "replace")
            return str(value)
        if not self.ok:
            return ""
        try:
            window = self.display.create_resource_object("window", wid)
            name = window.get_wm_name()
            if isinstance(name, bytes):
                return name.decode("utf-8", "replace")
            return name or ""
        except Exception:
            return ""

    def window_class(self, wid: int) -> tuple[str, str]:
        if not self.ok:
            return ("", "")
        try:
            window = self.display.create_resource_object("window", wid)
            klass = window.get_wm_class()
            if klass and len(klass) >= 2:
                return (str(klass[0]), str(klass[1]))
        except Exception:
            pass
        return ("", "")

    def window_pid(self, wid: int) -> int | None:
        prop = self._prop(wid, "_NET_WM_PID")
        if prop is not None and prop.value:
            try:
                return int(prop.value[0])
            except Exception:
                return None
        return None

    def window_type(self, wid: int) -> list[str]:
        prop = self._prop(wid, "_NET_WM_WINDOW_TYPE", ATOM)
        if prop is None or not prop.value:
            return []
        lookup: dict[int, str] = {}
        for name in WINDOW_TYPE_NAMES:
            lookup[self.atom(name)] = name
        names = []
        for value in prop.value:
            name = lookup.get(int(value))
            if name:
                names.append(name)
        return names

    def is_normal_window(self, wid: int) -> bool:
        types = self.window_type(wid)
        if not types:
            return True
        # У pcmanfm-qt рабочий стол объявлен сразу как DESKTOP и NORMAL.
        # Такой «окно» нельзя считать запущенным приложением в доке.
        if "_NET_WM_WINDOW_TYPE_DESKTOP" in types:
            return False
        return any(
            name
            in (
                "_NET_WM_WINDOW_TYPE_NORMAL",
                "_NET_WM_WINDOW_TYPE_DIALOG",
                "_NET_WM_WINDOW_TYPE_UTILITY",
                "_NET_WM_WINDOW_TYPE_SPLASH",
            )
            for name in types
        )

    def window_geometry(self, wid: int) -> tuple[int, int, int, int] | None:
        if not self.ok:
            return None
        try:
            window = self.display.create_resource_object("window", wid)
            geo = window.get_geometry()
            coords = self.root.translate_coords(window, 0, 0)
            x = int(getattr(coords, "dst_x", getattr(coords, "x", 0)))
            y = int(getattr(coords, "dst_y", getattr(coords, "y", 0)))
            return (x, y, int(geo.width), int(geo.height))
        except Exception:
            return None

    def wm_icon(self, wid: int) -> QImage | None:
        prop = self._prop(wid, "_NET_WM_ICON")
        if prop is None or not prop.value:
            return None
        try:
            values = list(prop.value)
        except Exception:
            return None
        best: tuple[int, QImage] | None = None
        index = 0
        count = len(values)
        while index + 1 < count:
            width = int(values[index])
            height = int(values[index + 1])
            if width <= 0 or height <= 0 or width > 512 or height > 512:
                break
            pixels = values[index + 2 : index + 2 + width * height]
            if len(pixels) < width * height:
                break
            try:
                raw = struct.pack(f"<{width * height}I", *[int(pixel) & 0xFFFFFFFF for pixel in pixels])
                image = QImage(raw, width, height, width * 4, QImage.Format.Format_ARGB32).copy()
            except Exception:
                index += 2 + width * height
                continue
            if best is None or width > best[0]:
                best = (width, image)
            index += 2 + width * height
        return best[1] if best else None

    def _client_message(self, wid: int, message_type: str, data: list[int], mask: int | None = None) -> None:
        if not self.ok:
            return
        try:
            window = self.display.create_resource_object("window", wid)
            event = protocol.event.ClientMessage(
                window=window,
                client_type=self.atom(message_type),
                data=(32, [int(value) & 0xFFFFFFFF for value in data]),
            )
            self.root.send_event(
                event,
                event_mask=mask
                if mask is not None
                else (X.SubstructureRedirectMask | X.SubstructureNotifyMask),
            )
            self.display.flush()
        except Exception:
            pass

    def activate(self, wid: int) -> None:
        self._client_message(wid, "_NET_ACTIVE_WINDOW", [1, 0, 0, 0, 0])

    def close(self, wid: int) -> None:
        self._client_message(wid, "_NET_CLOSE_WINDOW", [0, 2, 0, 0, 0])

    def is_minimized(self, wid: int) -> bool:
        prop = self._prop(wid, "_NET_WM_STATE")
        if prop is not None and prop.value:
            for atom in prop.value:
                if self.atom("_NET_WM_STATE_HIDDEN") == int(atom):
                    return True
        if not self.ok:
            return False
        try:
            window = self.display.create_resource_object("window", wid)
            state = window.get_wm_state()
            if isinstance(state, dict):
                return int(state.get("state", 0)) == 3
        except Exception:
            pass
        return False

    def minimize(self, wid: int) -> None:
        if not self.ok:
            return
        try:
            window = self.display.create_resource_object("window", wid)
            event = protocol.event.ClientMessage(
                window=window,
                client_type=self.atom("WM_CHANGE_STATE"),
                data=(32, [3, 1, 0, 0, 0]),
            )
            self.root.send_event(event, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
            self.display.flush()
        except Exception:
            pass

    def set_state(self, wid: int, add: bool, atom_name: str, second_atom: str = "") -> None:
        self._client_message(
            wid,
            "_NET_WM_STATE",
            [1 if add else 0, self.atom(atom_name), self.atom(second_atom) if second_atom else 0, 1, 0],
        )

    def change_property(self, wid: int, name: str, prop_type: int, fmt: int, values: list[int]) -> None:
        if not self.ok:
            return
        try:
            window = self.display.create_resource_object("window", wid)
            window.change_property(self.atom(name), prop_type, fmt, values)
            self.display.flush()
        except Exception:
            pass

    def append_property(self, wid: int, name: str, prop_type: int, fmt: int, values: list[int]) -> None:
        if not self.ok:
            return
        try:
            window = self.display.create_resource_object("window", wid)
            window.change_property(self.atom(name), prop_type, fmt, values, mode=X.PropModeAppend)
            self.display.flush()
        except Exception:
            pass

    def set_blur_region(self, wid: int, width: int, height: int) -> None:
        """Tell picom which rectangle of this window must be blurred."""
        self.set_blur_rects(wid, [(0, 0, int(width), int(height))])

    def set_input_rects(self, wid: int, rects: list[tuple[int, int, int, int]]) -> None:
        """Ограничивает область, которая ловит клики (XShape Input).

        Нужно, чтобы прозрачные поля вокруг капсулы дока были click-through,
        хотя маска окна остаётся статичной (это убирает полосы при анимации).
        """
        if not self.ok or xshape is None:
            return
        cleaned = [
            (int(x), int(y), int(width), int(height))
            for x, y, width, height in rects
            if width > 0 and height > 0
        ]
        if not cleaned:
            cleaned = [(-1, -1, 1, 1)]
        try:
            window = self.display.create_resource_object("window", wid)
            window.shape_rectangles(xshape.SO.Set, xshape.SK.Input, 0, 0, 0, cleaned)
            self.display.flush()
        except Exception:
            pass

    def set_blur_rects(self, wid: int, rects: list[tuple[int, int, int, int]]) -> None:
        values: list[int] = []
        for x, y, width, height in rects:
            if int(width) > 0 and int(height) > 0:
                values.extend([int(x), int(y), int(width), int(height)])
        if not values:
            return
        self.change_property(wid, "_KDE_NET_WM_BLUR_BEHIND_REGION", CARDINAL, 32, values)

    def set_window_class(self, wid: int, instance: str = "appledock", klass: str = "AppleDock") -> None:
        if not self.ok:
            return
        try:
            window = self.display.create_resource_object("window", wid)
            window.change_property(self.atom("WM_CLASS"), STRING, 8, f"{instance}\x00{klass}\x00".encode())
            self.display.flush()
        except Exception:
            pass

    def prepare_dock_window(self, wid: int, top_strut: int = 0) -> None:
        if not self.ok:
            return
        self.set_window_class(wid)
        self.change_property(wid, "_NET_WM_WINDOW_TYPE", ATOM, 32, [self.atom("_NET_WM_WINDOW_TYPE_DOCK")])
        self.change_property(
            wid,
            "_NET_WM_STATE",
            ATOM,
            32,
            [
                self.atom("_NET_WM_STATE_ABOVE"),
                self.atom("_NET_WM_STATE_STICKY"),
                self.atom("_NET_WM_STATE_SKIP_TASKBAR"),
                self.atom("_NET_WM_STATE_SKIP_PAGER"),
            ],
        )
        self.change_property(wid, "_NET_WM_DESKTOP", CARDINAL, 32, [0xFFFFFFFF])
        if top_strut > 0:
            values = [0, 0, top_strut, 0, 0, 0, 0, 0, 0, self.screen_width - 1, 0, 0]
            self.change_property(wid, "_NET_WM_STRUT_PARTIAL", CARDINAL, 32, values)
            self.change_property(wid, "_NET_WM_STRUT", CARDINAL, 32, [0, 0, top_strut, 0])

    def set_above(self, wid: int) -> None:
        self.change_property(
            wid,
            "_NET_WM_STATE",
            ATOM,
            32,
            [self.atom("_NET_WM_STATE_ABOVE"), self.atom("_NET_WM_STATE_STICKY")],
        )

    def raise_window(self, wid: int) -> None:
        if not self.ok:
            return
        try:
            window = self.display.create_resource_object("window", wid)
            window.configure(stack_mode=X.Above)
            self.display.flush()
        except Exception:
            pass


_singleton: X11 | None = None


def x11() -> X11:
    global _singleton
    if _singleton is None:
        _singleton = X11()
    return _singleton
