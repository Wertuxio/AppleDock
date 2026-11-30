"""Command line control for AppleDock: start, stop, restart, status, OSD helpers."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import config
import system

SRC = Path.home() / ".local" / "share" / "appledock"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        if ") Z" in stat:
            return False
    except OSError:
        pass
    return True


def _process_matches(pid: int, name: str) -> bool:
    if pid <= 0:
        return False
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace")
    except OSError:
        return False
    return f"/{name}.py" in cmdline or cmdline.rstrip("\x00").endswith(f"{name}.py")


def _read_pid(name: str) -> int:
    path = config.pid_path(name)
    try:
        return int(path.read_text().strip())
    except (OSError, ValueError):
        return 0


def _write_pid(name: str, pid: int) -> None:
    try:
        config.pid_path(name).write_text(str(pid))
    except OSError:
        pass


def _log_handle(name: str):
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = config.log_path(name)
    handle = open(path, "ab", buffering=0)
    handle.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} starting {name} ---\n".encode())
    return handle


def _spawn(name: str) -> subprocess.Popen:
    script = SRC / f"{name}.py"
    if not script.exists():
        raise FileNotFoundError(script)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SRC) + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")
    env.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    env["GTK_MODULES"] = (env.get("GTK_MODULES", "") + ":appmenu-gtk-module").strip(":")
    handle = _log_handle(name)
    process = subprocess.Popen(
        [sys.executable, str(script)],
        cwd=str(SRC),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=handle,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    _write_pid(name, process.pid)
    return process


def _running_pid(name: str) -> int:
    pid = _read_pid(name)
    if pid and _pid_alive(pid) and _process_matches(pid, name):
        return pid
    return 0


def _stop(name: str, timeout: float = 3.0) -> None:
    pid = _running_pid(name)
    if pid:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        deadline = time.time() + timeout
        while time.time() < deadline and _pid_alive(pid):
            time.sleep(0.06)
        if _pid_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    try:
        config.pid_path(name).unlink()
    except OSError:
        pass


def _tail(name: str, lines: int = 25) -> str:
    path = config.log_path(name)
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(content[-lines:])


def cmd_start(args: list[str]) -> int:
    system.start_picom()
    started = []
    for name in ("menubar", "dock"):
        pid = _running_pid(name)
        if pid:
            print(f"AppleDock: {name} уже запущен (pid {pid})")
            continue
        try:
            process = _spawn(name)
        except FileNotFoundError as error:
            print(f"AppleDock: не найден {error}. Запустите install_appledock.sh")
            return 1
        started.append((name, process))
        time.sleep(0.35)
    for name, process in started:
        time.sleep(0.5)
        code = process.poll()
        if code is not None:
            print(f"AppleDock: {name} завершился с кодом {code}. Последние строки журнала:")
            print(_tail(name))
            return 1
    if not started:
        print("AppleDock уже работает.")
    else:
        print("AppleDock запущен: " + ", ".join(name for name, _ in started))
    return 0


def cmd_stop(args: list[str]) -> int:
    for name in ("dock", "menubar"):
        _stop(name)
    try:
        Path(config.socket_path("menubar")).unlink()
    except OSError:
        pass
    print("AppleDock остановлен.")
    return 0


def cmd_restart(args: list[str]) -> int:
    cmd_stop(args)
    time.sleep(0.25)
    return cmd_start(args)


def cmd_status(args: list[str]) -> int:
    rows = []
    for name in ("menubar", "dock"):
        pid = _running_pid(name)
        alive = bool(pid)
        rows.append((name, pid, alive))
    print("AppleDock 27.2 · Liquid Glass")
    for name, pid, alive in rows:
        state = f"работает (pid {pid})" if alive else "остановлен"
        print(f"  {name:<8} {state}")
    print(f"  picom    {'работает' if system.picom_running() else 'остановлен'}")
    print(f"  конфиг   {config.CONFIG_FILE}")
    print(f"  журналы  {config.LOG_DIR}")
    return 0 if all(alive for _n, _p, alive in rows) else 1


def cmd_settings(args: list[str]) -> int:
    script = SRC / "settings.py"
    if not script.exists():
        print("AppleDock: settings.py не найден")
        return 1
    return subprocess.call([sys.executable, str(script)])


def cmd_spotlight(args: list[str]) -> int:
    system.request_spotlight()
    return 0


def cmd_applications(args: list[str]) -> int:
    system.request_applications()
    return 0


def cmd_layout(args: list[str]) -> int:
    """Переключить раскладку и сразу показать OSD (вызывается Openbox)."""
    system.cycle_keyboard()
    if config.load().get("layout_osd", True):
        system.osd_layout()
    return 0


def cmd_layout_apply(args: list[str]) -> int:
    """Применить языки и действие из настроек (вызывается сессией)."""
    layouts, label = system.apply_layouts()
    print("Раскладки: " + ", ".join(layouts) + " · переключение: " + label)
    return 0


def cmd_volume(args: list[str]) -> int:
    action = args[1] if len(args) > 1 else "up"
    if action == "up":
        value = system.volume_step(1)
    elif action == "down":
        value = system.volume_step(-1)
    elif action == "mute":
        system.toggle_mute()
        value = system.volume()
        system.osd_volume(value)
        return 0
    elif action == "set" and len(args) > 2:
        try:
            value = system.set_volume_percent(int(args[2]))
        except ValueError:
            return 2
    else:
        value = system.volume()
    system.osd_volume(value)
    return 0


def cmd_brightness(args: list[str]) -> int:
    action = args[1] if len(args) > 1 else "up"
    if action == "up":
        value = system.brightness_step(1)
    elif action == "down":
        value = system.brightness_step(-1)
    elif action == "set" and len(args) > 2:
        try:
            value = system.set_brightness(int(args[2]))
        except ValueError:
            return 2
    else:
        value = system.brightness()
    system.osd_brightness(value)
    return 0


def cmd_opacity(args: list[str]) -> int:
    if len(args) < 2:
        print(f"Плотность стекла: {config.load().get('glass')}")
        return 0
    try:
        value = max(5, min(90, int(args[1])))
    except ValueError:
        return 2
    config.update(glass=value / 100.0)
    print(f"Плотность Liquid Glass: {value}%")
    return 0


def cmd_blur(args: list[str]) -> int:
    if len(args) < 2:
        print(f"Размытие picom: {config.load().get('blur_strength')}")
        return 0
    try:
        value = max(2, min(16, int(args[1])))
    except ValueError:
        return 2
    config.update(blur_strength=value)
    system.set_blur_strength(value)
    print(f"Размытие picom: {value}")
    return 0


def cmd_dark(args: list[str]) -> int:
    settings = config.load()
    value = args[1] if len(args) > 1 else ("off" if settings.get("dark") else "on")
    config.update(dark=value in ("on", "1", "true", "yes"))
    return 0


def cmd_doctor(args: list[str]) -> int:
    print("AppleDock diagnostics")
    checks = [
        ("PyQt6", _has_module("PyQt6.QtWidgets")),
        ("python-xlib", _has_module("Xlib")),
        ("QtDBus", _has_module("PyQt6.QtDBus")),
        ("picom", shutil.which("picom") is not None),
        ("wmctrl", shutil.which("wmctrl") is not None),
        ("xdotool", shutil.which("xdotool") is not None),
        ("pactl", shutil.which("pactl") is not None),
        ("brightnessctl", shutil.which("brightnessctl") is not None),
        ("nmcli", shutil.which("nmcli") is not None),
        ("appmenu-gtk-module", _appmenu_present()),
        ("DISPLAY", bool(os.environ.get("DISPLAY"))),
    ]
    for label, ok in checks:
        print(f"  [{'ok' if ok else '!!'}] {label}")
    print(f"  сессия   {os.environ.get('XDG_CURRENT_DESKTOP', '?')} / {os.environ.get('XDG_SESSION_TYPE', '?')}")
    return 0


def _has_module(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:
        return False


def _appmenu_present() -> bool:
    for path in (
        Path("/usr/lib/gtk-3.0/modules/libappmenu-gtk-module.so"),
        Path("/usr/lib/x86_64-linux-gnu/gtk-3.0/modules/libappmenu-gtk-module.so"),
    ):
        if path.exists():
            return True
    return shutil.which("appmenu-gtk-module") is not None


COMMANDS = {
    "start": cmd_start,
    "stop": cmd_stop,
    "restart": cmd_restart,
    "status": cmd_status,
    "settings": cmd_settings,
    "spotlight": cmd_spotlight,
    "applications": cmd_applications,
    "launcher": cmd_applications,
    "layout": cmd_layout,
    "layout-apply": cmd_layout_apply,
    "volume": cmd_volume,
    "brightness": cmd_brightness,
    "opacity": cmd_opacity,
    "blur": cmd_blur,
    "dark": cmd_dark,
    "doctor": cmd_doctor,
}


def usage() -> None:
    print(
        """AppleDock 27.2 — Liquid Glass для LXQt

Использование: appledock <команда>

  start                запустить строку меню и Dock
  stop                 остановить AppleDock
  restart              перезапустить
  status               показать состояние процессов
  settings             открыть AppleDock Settings
  spotlight            открыть Spotlight
  applications         меню всех приложений (клавиша Win)
  layout               переключить раскладку с OSD
  layout-apply         применить языки и действие из настроек
  volume up|down|mute|set N
  brightness up|down|set N
  opacity [5-90]       плотность Liquid Glass
  blur [2-16]          сила размытия picom
  dark [on|off]        тёмное стекло
  doctor               диагностика окружения
"""
    )


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        usage()
        return 0
    command = args[0]
    handler = COMMANDS.get(command)
    if handler is None:
        print(f"Неизвестная команда: {command}\n")
        usage()
        return 2
    try:
        return handler(args)
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        print(f"AppleDock: ошибка — {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
