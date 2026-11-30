"""System integration helpers: audio, brightness, network, battery, session."""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

import config


def run(command: list[str], timeout: float = 2.0) -> str:
    if not command:
        return ""
    if shutil.which(command[0]) is None:
        return ""
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return (result.stdout or "").strip()
    except Exception:
        return ""


def which(name: str) -> str | None:
    return shutil.which(name)


# ---------------------------------------------------------------- audio


def _pactl_volume() -> int:
    output = run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
    match = re.search(r"(\d+)%", output)
    if match:
        return max(0, min(100, int(match.group(1))))
    output = run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
    match = re.search(r"[\d.]+", output)
    if match:
        return max(0, min(100, int(round(float(match.group(0)) * 100))))
    return 0


def _pactl_muted() -> bool:
    output = run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"])
    if output:
        return "yes" in output.lower()
    output = run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"])
    return "[muted]" in output.lower()


def volume() -> int:
    return _pactl_volume()


def muted() -> bool:
    return _pactl_muted()


def volume_steps() -> int:
    return 16


def set_volume_percent(percent: int) -> int:
    percent = max(0, min(100, int(round(percent))))
    if which("pactl"):
        if percent == 0:
            run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "1"])
        else:
            run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "0"])
            run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{percent}%"])
    elif which("wpctl"):
        run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{percent / 100:.2f}"])
    return percent


def volume_step(delta: int) -> int:
    steps = volume_steps()
    current = volume()
    position = round(current / 100 * steps) + int(delta)
    position = max(0, min(steps, position))
    percent = int(round(position * 100 / steps))
    set_volume_percent(percent)
    return percent


def toggle_mute() -> bool:
    if which("pactl"):
        run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"])
        return muted()
    run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"])
    return muted()


# ------------------------------------------------------------ brightness


def brightness() -> int:
    output = run(["brightnessctl", "-m"])
    if output:
        parts = output.split(",")
        if len(parts) >= 4:
            match = re.search(r"(\d+)", parts[3])
            if match:
                return max(1, min(100, int(match.group(1))))
    return 0


def set_brightness(percent: int) -> int:
    percent = max(1, min(100, int(round(percent))))
    if which("brightnessctl"):
        run(["brightnessctl", "set", f"{percent}%"])
    return percent


def brightness_step(delta: int) -> int:
    steps = 16
    current = brightness() or 50
    position = round(current / 100 * steps) + int(delta)
    position = max(1, min(steps, position))
    return set_brightness(int(round(position * 100 / steps)))


# ---------------------------------------------------------------- network


def wifi_enabled() -> bool:
    output = run(["nmcli", "-t", "-f", "WIFI", "general"])
    if output:
        return "enabled" in output.lower()
    return False


def wifi_ssid() -> str:
    output = run(["nmcli", "-t", "-f", "ACTIVE,SSID", "device", "wifi"])
    for line in output.splitlines():
        active, _, ssid = line.partition(":")
        if active.strip().lower() == "yes":
            return ssid.replace("\\:", ":").strip()
    return ""


def set_wifi(enabled: bool) -> bool:
    run(["nmcli", "radio", "wifi", "on" if enabled else "off"], timeout=6.0)
    return wifi_enabled()


def _nmcli_fields(line: str) -> list[str]:
    """Split nmcli -t output, respecting escaped colons inside SSIDs."""
    fields: list[str] = []
    current: list[str] = []
    escaped = False
    for char in line:
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == ":":
            fields.append("".join(current))
            current = []
        else:
            current.append(char)
    fields.append("".join(current))
    return fields


def wifi_networks() -> list[dict]:
    """Visible Wi-Fi networks: ssid, signal (0-100), active, security."""
    output = run(
        ["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL,SECURITY", "device", "wifi", "list"],
        timeout=9.0,
    )
    networks: list[dict] = []
    seen: set[str] = set()
    for line in output.splitlines():
        fields = _nmcli_fields(line)
        if len(fields) < 3:
            continue
        ssid = fields[1].strip()
        if not ssid or ssid in seen:
            continue
        seen.add(ssid)
        try:
            signal = int(fields[2].strip())
        except ValueError:
            signal = 0
        networks.append(
            {
                "ssid": ssid,
                "signal": max(0, min(100, signal)),
                "active": fields[0].strip() == "*",
                "security": fields[3].strip() if len(fields) > 3 else "",
            }
        )
    networks.sort(key=lambda item: (-item["signal"], item["ssid"].lower()))
    return networks


def wifi_connect(ssid: str) -> None:
    """Start connecting in the background so the menu never blocks."""
    if not ssid or shutil.which("nmcli") is None:
        return
    subprocess.Popen(
        ["nmcli", "device", "wifi", "connect", ssid],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def wifi_rescan() -> None:
    subprocess.Popen(
        ["nmcli", "device", "wifi", "rescan"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def open_network_settings() -> None:
    editor = shutil.which("nm-connection-editor")
    if editor:
        subprocess.Popen([editor], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def bluetooth_enabled() -> bool:
    output = run(["bluetoothctl", "show"], timeout=3.0)
    return "powered: yes" in output.lower()


def set_bluetooth(enabled: bool) -> bool:
    run(["bluetoothctl", "power", "on" if enabled else "off"], timeout=4.0)
    return bluetooth_enabled()


# ---------------------------------------------------------------- battery


def battery() -> tuple[int, bool, bool]:
    """Returns (percentage, charging, present)."""
    base = Path("/sys/class/power_supply")
    if not base.is_dir():
        return (0, False, False)
    for entry in sorted(base.iterdir()):
        if not entry.name.upper().startswith("BAT"):
            continue
        try:
            capacity = int((entry / "capacity").read_text().strip())
        except (OSError, ValueError):
            continue
        status = ""
        try:
            status = (entry / "status").read_text().strip().lower()
        except OSError:
            pass
        return (max(0, min(100, capacity)), status in ("charging", "full"), True)
    return (0, False, False)


# --------------------------------------------------------------- keyboard


def keyboard_layout() -> tuple[str, str]:
    """Returns (current short label, comma separated layout list)."""
    current = ""
    output = run(["xkblayout-state", "print", "%s"])
    if output:
        current = output.strip()
    query = run(["setxkbmap", "-query"])
    layouts: list[str] = []
    for line in query.splitlines():
        if line.startswith("layout:"):
            layouts = [part for part in line.split(":", 1)[1].strip().split(",") if part]
    if not current and layouts:
        current = layouts[0]
    if not current:
        environment = run(["sh", "-c", "printf %s \"$XKB_DEFAULT_LAYOUT\""]) or ""
        current = environment.strip().split(",")[0] or "us"
        if not layouts:
            layouts = [current]
    label = current
    if not label:
        label = "us"
    short = label[:2].upper()
    return short, ",".join(layouts)


def cycle_keyboard() -> None:
    if which("xkblayout-state"):
        run(["xkblayout-state", "set", "+1"])
        return
    if which("setxkbmap") and which("xdotool"):
        run(["setxkbmap", "-option", "grp:alt_shift_toggle"])
        run(["xdotool", "key", "--clearmodifiers", "ISO_Next_Group"])


# Доступные способы переключения раскладки. Ключи Openbox описаны в second
# элементе; пустой список означает «только клик по индикатору в менюбаре».
LAYOUT_ACTIONS: dict[str, tuple[str, list[str]]] = {
    "alt_shift": ("Alt+Shift", ["A-Shift_L", "A-Shift_R", "S-Alt_L", "S-Alt_R"]),
    "super_shift": ("Super+Shift", ["W-Shift_L", "W-Shift_R"]),
    "ctrl_shift": ("Ctrl+Shift", ["C-Shift_L", "C-Shift_R", "S-Control_L", "S-Control_R"]),
    "caps": ("Caps Lock", ["Caps_Lock"]),
    "click": ("только кликом по индикатору", []),
}
LAYOUT_KEYS = sorted({key for _label, keys in LAYOUT_ACTIONS.values() for key in keys})

LANGUAGES: list[tuple[str, str]] = [
    ("us", "English (US)"),
    ("ru", "Русский"),
    ("ua", "Українська"),
    ("de", "Deutsch"),
    ("fr", "Français"),
    ("es", "Español"),
    ("pl", "Polski"),
    ("it", "Italiano"),
]


def layout_settings() -> tuple[list[str], str, bool]:
    cfg = config.load()
    layouts = [
        code for code in cfg.get("layouts") or []
        if isinstance(code, str) and re.fullmatch(r"[a-z]{2,5}", code)
    ]
    if len(layouts) < 2:
        layouts = ["us", "ru"]
    action = cfg.get("layout_switch", "alt_shift")
    if action not in LAYOUT_ACTIONS:
        action = "alt_shift"
    return layouts, action, bool(cfg.get("layout_osd", True))


def _cli_command() -> str:
    path = Path.home() / ".local/bin/appledock"
    if path.is_file() and os.access(path, os.X_OK):
        return str(path)
    return "appledock"


def configure_layout_keys() -> bool:
    """Переписать привязки смены раскладки в rc.xml под выбранное действие."""
    rc = Path.home() / ".config" / "openbox" / "rc.xml"
    if not rc.is_file():
        return False
    try:
        text = rc.read_text(encoding="utf-8")
        _, action, _ = layout_settings()
        for key in LAYOUT_KEYS:
            text = re.sub(
                r'\n\s*<keybind key="%s">.*?</keybind>' % re.escape(key),
                "", text, count=1, flags=re.S,
            )
        bindings = []
        for key in LAYOUT_ACTIONS[action][1]:
            bindings.append(
                '  <keybind key="%s">\n'
                '    <action name="Execute">\n'
                '      <command>%s layout</command>\n'
                '    </action>\n'
                '  </keybind>' % (key, _cli_command())
            )
        if "</keyboard>" not in text:
            return False
        text = text.replace("</keyboard>", "\n".join(bindings) + "\n  </keyboard>", 1)
        rc.write_text(text, encoding="utf-8")
        run(["openbox", "--reconfigure"])
        return True
    except Exception:
        return False


def apply_layouts() -> tuple[list[str], str]:
    """Применить выбранные языки и действие к XKB и Openbox."""
    layouts, action, _osd = layout_settings()
    if which("setxkbmap"):
        run(["setxkbmap", "-layout", ",".join(layouts), "-option", ""])
    if which("xkblayout-state"):
        run(["xkblayout-state", "set", "0"])
    configure_layout_keys()
    return layouts, LAYOUT_ACTIONS[action][0]


# --------------------------------------------------------------- session


def session_lock() -> None:
    for command in (
        ["loginctl", "lock-session"],
        ["lxqt-leave", "--lockscreen"],
        ["xdg-screensaver", "lock"],
        ["dm-tool", "lock"],
    ):
        if which(command[0]):
            subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
    if which("i3lock"):
        subprocess.Popen(["i3lock", "-c", "000000"])


def session_suspend() -> None:
    subprocess.Popen(["systemctl", "suspend"])


def session_reboot() -> None:
    subprocess.Popen(["systemctl", "reboot"])


def session_shutdown() -> None:
    subprocess.Popen(["systemctl", "poweroff"])


def _log_session(message: str) -> None:
    try:
        path = config.log_path("session")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
    except OSError:
        pass


def _dbus_service_present(name: str) -> bool:
    if not which("dbus-send"):
        return False
    output = run(
        [
            "dbus-send", "--session", "--dest=org.freedesktop.DBus",
            "--type=method_call", "--print-reply", "/org/freedesktop/DBus",
            "org.freedesktop.DBus.NameHasOwner", f"string:{name}",
        ],
        timeout=2.0,
    )
    return "boolean true" in output.lower()


def session_logout() -> None:
    """Log out gracefully and return to the display manager.

    `loginctl terminate-session` is deliberately only a last resort: it kills
    every process in the session without letting the session manager close
    windows, which can leave the display manager in a stuck state.
    """
    _log_session("logout requested")

    # 1) LXQt session manager — the same graceful path as lxqt-leave --logout.
    if _dbus_service_present("org.lxqt.session"):
        _log_session("using org.lxqt.session.logout (graceful)")
        subprocess.Popen(
            [
                "dbus-send", "--session", "--dest=org.lxqt.session",
                "--type=method_call", "/LXQtSession", "org.lxqt.session.logout",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return

    if which("lxqt-leave"):
        _log_session("using lxqt-leave --logout")
        subprocess.Popen(
            ["lxqt-leave", "--logout"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return

    # Standalone AppleDock session: its leader writes this PID on startup.
    pid_path = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "appledock" / "session.pid"
    try:
        pid = int(pid_path.read_text(encoding="utf-8").strip())
        if pid > 1:
            _log_session(f"stopping session leader {pid}")
            os.kill(pid, signal.SIGTERM)
            return
    except (OSError, ValueError):
        pass

    session_id = os.environ.get("XDG_SESSION_ID", "")
    if session_id and which("loginctl"):
        _log_session(f"last resort: loginctl terminate-session {session_id}")
        subprocess.Popen(
            ["loginctl", "terminate-session", session_id],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return
    if which("pkill"):
        _log_session("last resort: pkill openbox")
        subprocess.Popen(
            ["pkill", "-TERM", "-x", "openbox"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def system_settings_command() -> list[str]:
    for name in ("systemsettings", "lxqt-config", "gnome-control-center", "xfce4-settings-manager"):
        if which(name):
            return [name]
    return []


# ------------------------------------------------------------------ picom


def picom_running() -> bool:
    try:
        result = subprocess.run(["pgrep", "-x", "picom"], capture_output=True, timeout=2.0)
        return result.returncode == 0
    except Exception:
        return False


def start_picom() -> None:
    if picom_running() or shutil.which("picom") is None:
        return
    conf = Path.home() / ".config" / "picom.conf"
    command = ["picom", "--daemon"]
    if conf.exists():
        command += ["--config", str(conf)]
    try:
        subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        pass


def restart_picom() -> None:
    try:
        subprocess.run(["pkill", "-x", "picom"], timeout=2.0)
    except Exception:
        pass
    if shutil.which("picom") is None:
        return
    conf = Path.home() / ".config" / "picom.conf"
    command = ["picom", "--daemon"]
    if conf.exists():
        command += ["--config", str(conf)]
    try:
        subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception:
        pass


def set_blur_strength(strength: int) -> bool:
    strength = max(2, min(16, int(strength)))
    path = Path.home() / ".config" / "picom.conf"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return False
    text, count = re.subn(r"blur-strength\s*=\s*\d+\s*;", f"blur-strength = {strength};", text)
    if count == 0:
        text = text.replace("blur-method", f"blur-strength = {strength};\nblur-method", 1)
    try:
        path.write_text(text, encoding="utf-8")
    except OSError:
        return False
    restart_picom()
    return True


def notify_appledock(message: str, timeout: int = 1500) -> None:
    """Sends an OSD request to the running menu bar over its local socket."""
    try:
        from PyQt6.QtNetwork import QLocalSocket

        socket = QLocalSocket()
        socket.connectToServer(config.socket_path("menubar"))
        if not socket.waitForConnected(250):
            return
        payload = f'{{"osd": "{message}", "timeout": {int(timeout)}}}\n'.encode("utf-8")
        socket.write(payload)
        socket.flush()
        socket.waitForBytesWritten(250)
        socket.disconnectFromServer()
    except Exception:
        pass


def osd_volume(value: int | None = None) -> None:
    try:
        from PyQt6.QtNetwork import QLocalSocket

        value = volume() if value is None else value
        payload = f'{{"osd": "volume", "value": {int(value)}}}\n'
        _send(payload)
    except Exception:
        pass


def _send(payload: str) -> None:
    import socket

    path = config.socket_path("menubar")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(0.6)
    try:
        sock.connect(path)
        sock.sendall(payload.encode("utf-8"))
    except OSError:
        pass
    finally:
        try:
            sock.close()
        except OSError:
            pass


def osd_brightness(value: int | None = None) -> None:
    value = brightness() if value is None else value
    _send(f'{{"osd": "brightness", "value": {int(value)}}}\n')


def osd_layout() -> None:
    _send('{"osd": "layout"}\n')


def request_spotlight() -> None:
    _send('{"spotlight": true}\n')


def request_applications() -> None:
    _send('{"applications": true}\n')


def request_control_center() -> None:
    _send('{"control_center": true}\n')
