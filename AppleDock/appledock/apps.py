"""XDG desktop-entry index, icon lookup and process launching."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from PyQt6.QtCore import QFileInfo, QStandardPaths, Qt
from PyQt6.QtGui import QIcon, QImage, QPixmap

from glass import render_app_icon

APPLICATION_DIRS = [
    Path.home() / ".local" / "share" / "applications",
    Path("/usr/local/share/applications"),
    Path("/usr/share/applications"),
    Path("/var/lib/flatpak/exports/share/applications"),
    Path.home() / ".local" / "share" / "flatpak" / "exports" / "share" / "applications",
    Path("/var/lib/snapd/desktop/applications"),
]

FIELD_CODES = re.compile(r"%[fFuUdDnNickvm]")
LANG = (os.environ.get("LANG") or "en_US.UTF-8").split(".")[0]


@dataclass
class DesktopApp:
    id: str
    name: str
    exec_line: str
    icon: str
    comment: str = ""
    categories: str = ""
    wm_class: str = ""
    terminal: bool = False
    path: str = ""
    keywords: str = ""
    no_display: bool = False
    _icon_cache: dict = field(default_factory=dict, repr=False)

    @property
    def command(self) -> list[str]:
        line = FIELD_CODES.sub("", self.exec_line or "").replace("%%", "%").strip()
        try:
            argv = shlex.split(line)
        except ValueError:
            argv = line.split()
        if not argv:
            return []
        if self.terminal:
            term = _terminal_command()
            if term:
                argv = term + argv
        return argv

    def launch(self) -> bool:
        argv = self.command
        if not argv:
            return False
        env = os.environ.copy()
        env.setdefault("DISPLAY", os.environ.get("DISPLAY", ":0"))
        env["GTK_MODULES"] = (env.get("GTK_MODULES", "") + ":appmenu-gtk-module").strip(":")
        try:
            subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=env,
                cwd=str(Path.home()),
            )
            return True
        except Exception:
            return False

    def icon_file(self) -> str | None:
        value = (self.icon or "").strip()
        if not value:
            return None
        if value.startswith("/") and Path(value).exists():
            return value
        found = _find_icon_file(value)
        return found

    def pixmap(self, size: int, dpr: float = 1.0) -> QPixmap:
        key = (int(size), round(float(dpr), 2))
        cached = self._icon_cache.get(key)
        if cached is not None:
            return cached
        icon = QIcon()
        value = (self.icon or "").strip()
        if value.startswith("/") and Path(value).exists():
            icon = QIcon(value)
        elif value:
            icon = QIcon.fromTheme(value)
            if icon.isNull():
                found = _find_icon_file(value)
                if found:
                    icon = QIcon(found)
        if icon.isNull():
            icon = QIcon.fromTheme("application-x-executable")
            if icon.isNull():
                icon = QIcon.fromTheme("application-default-icon")
        pixmap = render_app_icon(icon, size, dpr, gloss=True)
        self._icon_cache[key] = pixmap
        return pixmap


_ICON_FILE_CACHE: dict[str, str | None] = {}
_ICON_DIRS: list[Path] | None = None


def _icon_search_dirs() -> list[Path]:
    global _ICON_DIRS
    if _ICON_DIRS is not None:
        return _ICON_DIRS
    dirs: list[Path] = []
    roots = [
        Path.home() / ".local" / "share" / "icons",
        Path.home() / ".icons",
        Path("/usr/local/share/icons"),
        Path("/usr/share/icons"),
    ]
    subdirs = (
        "apps",
        "applications",
        "devices",
        "places",
        "status",
        "categories",
        "mimetypes",
        "actions",
    )
    # Prefer the configured Qt theme, then the classic system themes.
    preferred = ("WhiteSur-dark", "WhiteSur", "MacTahoe", "macOS-27", "hicolor", "Adwaita", "breeze")
    themes: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        dirs.append(root)  # flat layouts such as /usr/share/icons/apps
        try:
            for child in root.iterdir():
                if not child.is_dir() or child.name in ("cursor.theme", "index.theme"):
                    continue
                themes.append(child)
        except OSError:
            continue
    themes.sort(key=lambda path: (preferred.index(path.name) if path.name in preferred else 99, str(path)))
    for theme in themes:
        dirs.append(theme)
        try:
            sizes = [entry for entry in theme.iterdir() if entry.is_dir()]
        except OSError:
            continue
        sizes.sort(key=lambda path: (path.name != "scalable", path.name))
        for size_dir in sizes:
            is_category = size_dir.name in subdirs
            if is_category or any(part in size_dir.name for part in ("x", "scalable", "symbolic", "apps")):
                dirs.append(size_dir)
            if is_category:
                try:
                    for inner in size_dir.iterdir():
                        if inner.is_dir():
                            dirs.append(inner)
                except OSError:
                    pass
            for sub in subdirs:
                candidate = size_dir / sub
                if candidate.is_dir():
                    dirs.append(candidate)
    pixmaps = Path("/usr/share/pixmaps")
    if pixmaps.is_dir():
        dirs.append(pixmaps)
    _ICON_DIRS = dirs
    return dirs


def _find_icon_file(name: str) -> str | None:
    if name in _ICON_FILE_CACHE:
        return _ICON_FILE_CACHE[name]
    extensions = (".png", ".svg", ".xpm", ".jpg")
    for directory in _icon_search_dirs():
        for extension in extensions:
            candidate = directory / f"{name}{extension}"
            if candidate.is_file():
                _ICON_FILE_CACHE[name] = str(candidate)
                return str(candidate)
    _ICON_FILE_CACHE[name] = None
    return None


def theme_icon(name: str) -> QIcon:
    """Theme lookup with a filesystem fallback for category-style icon themes."""
    icon = QIcon.fromTheme(name)
    if icon.isNull():
        found = _find_icon_file(name)
        if found:
            icon = QIcon(found)
    return icon


def configure_icon_theme(name: str) -> None:
    """Point QIcon at the system icon dirs and the configured theme."""
    global _ICON_DIRS
    try:
        current = QIcon.themeSearchPaths()
        extra = [
            str(Path.home() / ".local" / "share" / "icons"),
            str(Path.home() / ".icons"),
            "/usr/local/share/icons",
            "/usr/share/icons",
            "/usr/share/pixmaps",
        ]
        for path in extra:
            if path not in current and Path(path).is_dir():
                current.append(path)
        QIcon.setThemeSearchPaths(current)
        QIcon.setThemeName(str(name or "hicolor"))
    except Exception:
        pass
    _ICON_DIRS = None


def clear_icon_caches() -> None:
    global _ICON_DIRS
    _ICON_FILE_CACHE.clear()
    _ICON_DIRS = None
    for app in _APPS_CACHE or []:
        app._icon_cache.clear()


def _terminal_command() -> list[str]:
    for candidate in (
        ["qterminal", "-e"],
        ["xterm", "-e"],
        ["alacritty", "-e"],
        ["kitty"],
        ["konsole", "-e"],
        ["xfce4-terminal", "-x"],
    ):
        if QStandardPaths.findExecutable(candidate[0]):
            return candidate
    return []


def _localized(entries: dict[str, str], key: str) -> str:
    for candidate in (f"{key}[{LANG}]", f"{key}[{LANG.split('_')[0]}]", key):
        if candidate in entries:
            return entries[candidate]
    return ""


def _parse_desktop_file(path: Path, app_id: str) -> DesktopApp | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    in_main = False
    entries: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_main = line == "[Desktop Entry]"
            continue
        if not in_main or "=" not in line:
            continue
        key, _, value = line.partition("=")
        entries[key.strip()] = value.strip()
    if entries.get("Type", "Application") != "Application":
        return None
    if entries.get("Hidden", "").lower() == "true":
        return None
    name = _localized(entries, "Name")
    exec_line = entries.get("Exec", "")
    if not name or not exec_line:
        return None
    return DesktopApp(
        id=app_id,
        name=name,
        exec_line=exec_line,
        icon=entries.get("Icon", ""),
        comment=_localized(entries, "Comment"),
        categories=entries.get("Categories", ""),
        wm_class=entries.get("StartupWMClass", ""),
        terminal=entries.get("Terminal", "").lower() == "true",
        path=str(path),
        keywords=_localized(entries, "Keywords"),
        no_display=entries.get("NoDisplay", "").lower() == "true",
    )


def scan_apps() -> list[DesktopApp]:
    seen: dict[str, DesktopApp] = {}
    for directory in APPLICATION_DIRS:
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.desktop")):
            app_id = path.name[: -len(".desktop")]
            if app_id in seen:
                continue
            app = _parse_desktop_file(path, app_id)
            if app is not None:
                seen[app_id] = app
    return list(seen.values())


def default_pinned(apps: list[DesktopApp] | None = None, limit: int = 7) -> list[str]:
    apps = apps if apps is not None else scan_apps()
    by_id = {app.id: app for app in apps}
    preferences = [
        "firefox",
        "org.mozilla.firefox",
        "chromium",
        "google-chrome",
        "brave-browser",
        "microsoft-edge",
        "thunderbird",
        "org.telegram.desktop",
        "telegram-desktop",
        "org.kde.dolphin",
        "pcmanfm-qt",
        "thunar",
        "nautilus",
        "qterminal",
        "org.kde.konsole",
        "lxterminal",
        "alacritty",
        "kitty",
        "code",
        "code-oss",
        "featherpad",
        "org.gnome.TextEditor",
        "vlc",
        "mpv",
        "spotify",
        "gimp",
        "libreoffice-writer",
        "org.libreoffice.LibreOffice",
        "io.github.celluloid_player.Celluloid",
    ]
    chosen: list[str] = []
    for candidate in preferences:
        if candidate in by_id and candidate not in chosen:
            chosen.append(candidate)
        if len(chosen) >= limit:
            break
    if len(chosen) < limit:
        skip_categories = ("Settings", "System", "Utility", "Game", "Development")
        preferred_categories = ("Network", "AudioVideo", "Graphics", "Office", "Education", "FileManager")
        skip_tokens = ("avahi", "bssh", "bvnc", "cmake", "qv4l2", "qtconfig", "assistant")
        candidates: list[tuple[int, DesktopApp]] = []
        for app in apps:
            if app.no_display or app.id in chosen:
                continue
            if any(category in app.categories for category in skip_categories):
                continue
            haystack = f"{app.id} {app.name}".lower()
            if any(token in haystack for token in skip_tokens):
                continue
            score = sum(1 for category in preferred_categories if category in app.categories)
            candidates.append((score, app))
        candidates.sort(key=lambda pair: (-pair[0], pair[1].name.lower()))
        for _score, app in candidates:
            chosen.append(app.id)
            if len(chosen) >= limit:
                break
    return chosen


def _normalize(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def match_window(apps: list[DesktopApp], instance: str, klass: str, title: str = "") -> DesktopApp | None:
    instance_l = (instance or "").lower()
    klass_l = (klass or "").lower()
    if not instance_l and not klass_l:
        return None
    best: tuple[int, DesktopApp] | None = None
    for app in apps:
        score = 0
        wm_class = (app.wm_class or "").lower()
        app_id = app.id.lower()
        if wm_class:
            if wm_class == klass_l or wm_class == instance_l:
                score = 100
            elif wm_class in klass_l or klass_l in wm_class:
                score = 80
        if not score:
            for token in (app_id, app_id.split(".")[-1], _normalize(app.name)):
                if not token:
                    continue
                if token == klass_l or token == instance_l:
                    score = max(score, 90)
                elif len(token) >= 3 and (token in klass_l or klass_l in token):
                    score = max(score, 60)
                elif len(token) >= 3 and (token in instance_l or instance_l in token):
                    score = max(score, 55)
        if score and (best is None or score > best[0]):
            best = (score, app)
    return best[1] if best else None


def window_icon(wid: int, size: int, dpr: float, x11_module=None) -> QPixmap | None:
    if x11_module is None:
        return None
    image: QImage | None = x11_module.wm_icon(wid)
    if image is None or image.isNull():
        return None
    pixmap = QPixmap.fromImage(image)
    scaled = pixmap.scaled(
        int(size * dpr),
        int(size * dpr),
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    scaled.setDevicePixelRatio(dpr)
    return scaled


def open_uri(uri: str) -> None:
    try:
        subprocess.Popen(
            ["xdg-open", uri],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        pass


def empty_trash() -> None:
    try:
        subprocess.Popen(
            ["gio", "trash", "--empty"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def trash_is_empty() -> bool:
    files_dir = Path.home() / ".local" / "share" / "Trash" / "files"
    try:
        return not any(files_dir.iterdir())
    except OSError:
        return True


def search_files(query: str, limit: int = 5) -> list[tuple[str, str]]:
    """Best-effort local file search using plocate / fd when available."""
    query = (query or "").strip()
    if len(query) < 2:
        return []
    results: list[tuple[str, str]] = []
    plocate = QStandardPaths.findExecutable("plocate") or QStandardPaths.findExecutable("locate")
    fd = QStandardPaths.findExecutable("fd")
    try:
        if plocate:
            output = subprocess.run(
                [plocate, "-i", "-l", str(limit), "--", query],
                capture_output=True,
                text=True,
                timeout=2.5,
            ).stdout
        elif fd:
            output = subprocess.run(
                [fd, "-i", "--max-results", str(limit), query, str(Path.home())],
                capture_output=True,
                text=True,
                timeout=2.5,
            ).stdout
        else:
            output = ""
    except Exception:
        output = ""
    for line in output.splitlines():
        path = line.strip()
        if not path or not Path(path).exists():
            continue
        results.append((Path(path).name, path))
        if len(results) >= limit:
            break
    return results


def file_icon(path: str, size: int, dpr: float) -> QPixmap:
    from PyQt6.QtWidgets import QFileIconProvider

    info = QFileInfo(path)
    icon = QFileIconProvider().icon(info)
    return render_app_icon(icon, size, dpr, gloss=False)


def load_cached_apps(max_age: float = 30.0) -> list[DesktopApp]:
    global _APPS_CACHE, _APPS_STAMP
    now = time.monotonic()
    if _APPS_CACHE is None or now - _APPS_STAMP > max_age:
        _APPS_CACHE = scan_apps()
        _APPS_STAMP = now
    return _APPS_CACHE


_APPS_CACHE: list[DesktopApp] | None = None
_APPS_STAMP: float = 0.0
