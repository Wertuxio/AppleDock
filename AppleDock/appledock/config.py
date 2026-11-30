"""Shared configuration, paths and live-reload plumbing for AppleDock."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from PyQt6.QtCore import QFileSystemWatcher, QObject, QTimer, pyqtSignal

APPNAME = "AppleDock"


def _xdg(env: str, default: Path) -> Path:
    value = os.environ.get(env)
    return Path(value) if value else default


CONFIG_HOME = _xdg("XDG_CONFIG_HOME", Path.home() / ".config")
DATA_HOME = _xdg("XDG_DATA_HOME", Path.home() / ".local" / "share")
STATE_HOME = _xdg("XDG_STATE_HOME", Path.home() / ".local" / "state")
CACHE_HOME = _xdg("XDG_CACHE_HOME", Path.home() / ".cache")
RUNTIME_HOME = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))

CONFIG_DIR = CONFIG_HOME / "appledock"
CONFIG_FILE = CONFIG_DIR / "config.json"
LOG_DIR = STATE_HOME / "appledock"
CACHE_DIR = CACHE_HOME / "appledock"
RUN_DIR = RUNTIME_HOME / "appledock"

for _dir in (CONFIG_DIR, LOG_DIR, CACHE_DIR, RUN_DIR):
    try:
        _dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

DEFAULTS: dict = {
    "glass": 0.32,
    "dark": False,
    "icon_size": 52,
    "magnification": 1.62,
    "autohide": True,
    "show_running": True,
    "pinned": [],
    "font_family": "Inter",
    "blur": False,
    "blur_strength": 8,
    "menu_height": 28,
    "osd_segments": 16,
    "osd_timeout": 1500,
    "spotlight_max_results": 9,
    "show_tray": True,
    "show_seconds": False,
    "layouts": ["us", "ru"],
    "layout_switch": "alt_shift",
    "layout_osd": True,
    "open_at_login": True,
    "reduce_motion": False,
    "icon_theme": "WhiteSur-dark",
    # macOS Genie (порт funnel-геометрии с GitHub/macOS Genie)
    "genie_minimize_ms": 560,
    "genie_restore_ms": 480,
    "genie_curvature": 0.85,
    "genie_lead": 0.58,
    "genie_trail": 0.38,
    "genie_absorb": 0.6,
    "genie_fade": 0.08,
    "genie_strips": 128,
}

_dirty = False


def load() -> dict:
    data = dict(DEFAULTS)
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for key, value in raw.items():
                if key in DEFAULTS or key == "schema":
                    data[key] = value
    except (OSError, ValueError):
        pass
    return data


def blur_enabled() -> bool:
    """Размытие фона picom под стеклом. По умолчанию выключено."""
    return bool(load().get("blur", False))


def save(settings: dict) -> None:
    global _dirty
    payload = {k: settings[k] for k in DEFAULTS if k in settings}
    payload["schema"] = 1
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(CONFIG_DIR), prefix=".config-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
        os.replace(tmp, CONFIG_FILE)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    _dirty = True


def update(**changes) -> dict:
    settings = load()
    settings.update(changes)
    save(settings)
    return settings


class ConfigWatcher(QObject):
    """Watches config.json and emits a debounced change signal."""

    changed = pyqtSignal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._watcher = QFileSystemWatcher([str(CONFIG_DIR)], self)
        self._watcher.directoryChanged.connect(self._schedule)
        self._watcher.fileChanged.connect(self._schedule)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._rearm)
        if CONFIG_FILE.exists():
            self._watcher.addPath(str(CONFIG_FILE))

    def _schedule(self, *_args) -> None:
        self._timer.start()

    def _rearm(self) -> None:
        for path in self._watcher.files():
            if not Path(path).exists():
                self._watcher.removePath(path)
        if CONFIG_FILE.exists() and str(CONFIG_FILE) not in self._watcher.files():
            self._watcher.addPath(str(CONFIG_FILE))
        self.changed.emit()


def socket_path(name: str) -> str:
    return str(RUN_DIR / f"{name}.sock")


def pid_path(name: str) -> Path:
    return RUN_DIR / f"{name}.pid"


def log_path(name: str) -> Path:
    return LOG_DIR / f"{name}.log"
