"""AppleDock Settings — liquid glass, desktop and keyboard layout tuning."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PyQt6.QtCore import QRectF, QSettings, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import apps
import config
import system
from glass import paint_glass, rgba, ui_font
from popup import ACCENT

BASE_DIR = Path(__file__).resolve().parent


class LabeledSlider(QWidget):
    def __init__(self, title: str, minimum: int, maximum: int, value: int, suffix: str = "%") -> None:
        super().__init__()
        self.suffix = suffix
        self.title = QLabel(title)
        self.value_label = QLabel()
        self.value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(minimum, maximum)
        self.slider.setValue(value)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self.title, 1)
        top.addWidget(self.value_label)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addLayout(top)
        layout.addWidget(self.slider)
        self._update_label(value)
        self.slider.valueChanged.connect(self._update_label)

    def _update_label(self, value: int) -> None:
        if self.suffix == "%":
            self.value_label.setText(f"{value}%")
        else:
            self.value_label.setText(f"{value}{self.suffix}")

    def value(self) -> int:
        return self.slider.value()


class DockPreview(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(210)
        self._apps = apps.load_cached_apps()
        pinned = config.load().get("pinned") or apps.default_pinned(self._apps, 6)
        self._icons = []
        by_id = {app.id: app for app in self._apps}
        for app_id in pinned[:6]:
            app = by_id.get(app_id)
            if app is not None:
                self._icons.append(app)
        self._pixmaps: dict[tuple[str, int], QPixmap] = {}

    def _pixmap(self, app: apps.DesktopApp, size: int) -> QPixmap:
        key = (app.id, size)
        if key not in self._pixmaps:
            self._pixmaps[key] = app.pixmap(size, self.devicePixelRatioF())
        return self._pixmaps[key]

    def paintEvent(self, event) -> None:  # noqa: N802
        cfg = config.load()
        dark = bool(cfg.get("dark", False))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        gradient = QLinearGradient(0, 0, self.width(), self.height())
        if dark:
            gradient.setColorAt(0.0, QColor("#0f1b2f"))
            gradient.setColorAt(0.5, QColor("#3a2451"))
            gradient.setColorAt(1.0, QColor("#0a141f"))
        else:
            gradient.setColorAt(0.0, QColor("#6ea8fe"))
            gradient.setColorAt(0.5, QColor("#b48bd8"))
            gradient.setColorAt(1.0, QColor("#f4c9a8"))
        painter.fillRect(self.rect(), gradient)
        painter.setPen(QPen(rgba(255, 255, 255, 40) if dark else rgba(0, 0, 0, 26)))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))

        count = max(1, len(self._icons))
        size = max(26.0, min(54.0, float(cfg.get("icon_size", 52)) * 0.72))
        gap = 8.0
        total = count * size + (count - 1) * gap
        capsule_width = min(self.width() - 36, total + 24)
        capsule_height = size + 20
        capsule = QRectF(
            (self.width() - capsule_width) / 2,
            self.height() * 0.7,
            capsule_width,
            capsule_height,
        )
        paint_glass(painter, capsule, capsule_height / 2, float(cfg.get("glass", 0.32)), dark, shadow=True)
        start = capsule.center().x() - total / 2
        for index, app_obj in enumerate(self._icons):
            rect = QRectF(start + index * (size + gap), capsule.bottom() - 10 - size, size, size)
            pixmap = self._pixmap(app_obj, max(20, int(size * 1.15)))
            painter.drawPixmap(rect, pixmap, QRectF(0, 0, pixmap.width(), pixmap.height()))
        painter.setPen(QPen(rgba(240, 243, 250) if dark else rgba(32, 35, 42)))
        painter.setFont(ui_font(11))
        painter.drawText(
            QRectF(0, capsule.bottom() + 12, self.width(), 20),
            int(Qt.AlignmentFlag.AlignCenter),
            "Предпросмотр Liquid Glass",
        )


class SettingsWindow(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.cfg = config.load()
        self.setWindowTitle("AppleDock Settings")
        self.setWindowIcon(QIcon.fromTheme("preferences-desktop"))
        self.setFixedSize(760, 512)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(120)
        self._save_timer.timeout.connect(self._commit)

        root = QHBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(18)

        left = QVBoxLayout()
        self.preview = DockPreview()
        left.addWidget(self.preview, 1)
        self.hint = QLabel("Настройки применяются к доку и строке меню мгновенно.")
        self.hint.setWordWrap(True)
        self.hint.setFont(ui_font(11))
        left.addWidget(self.hint)
        root.addLayout(left, 3)

        right = QVBoxLayout()
        right.setSpacing(12)
        title = QLabel("Liquid Glass")
        title.setFont(ui_font(20, QFont.Weight.DemiBold))
        right.addWidget(title)
        subtitle = QLabel("macOS 27 Golden Gate · AppleDock 27.2")
        subtitle.setFont(ui_font(11))
        right.addWidget(subtitle)

        self.density = LabeledSlider("Плотность стекла", 5, 90, int(float(self.cfg.get("glass", 0.32)) * 100))
        self.blur = LabeledSlider("Размытие фона (picom)", 2, 16, int(self.cfg.get("blur_strength", 8)), " px")
        self.icon_size = LabeledSlider("Размер иконок", 32, 80, int(self.cfg.get("icon_size", 52)), " px")
        self.magnification = LabeledSlider("Увеличение при наведении", 100, 220, int(float(self.cfg.get("magnification", 1.62)) * 100))
        for widget in (self.density, self.blur, self.icon_size, self.magnification):
            right.addWidget(widget)

        self.autohide = QCheckBox("Умное автоскрытие (intellihide)")
        self.autohide.setChecked(bool(self.cfg.get("autohide", True)))
        self.dark = QCheckBox("Тёмное стекло (Dark Liquid Glass)")
        self.dark.setChecked(bool(self.cfg.get("dark", False)))
        self.seconds = QCheckBox("Показывать секунды в часах")
        self.seconds.setChecked(bool(self.cfg.get("show_seconds", False)))
        right.addWidget(self.autohide)
        right.addWidget(self.dark)
        right.addWidget(self.seconds)

        theme_row = QHBoxLayout()
        theme_label = QLabel("Тема иконок")
        self.theme_combo = QComboBox()
        self._fill_icon_themes()
        theme_row.addWidget(theme_label)
        theme_row.addWidget(self.theme_combo, 1)
        right.addLayout(theme_row)

        buttons = QHBoxLayout()
        self.reset_button = QPushButton("Сбросить")
        self.close_button = QPushButton("Закрыть")
        self.apply_button = QPushButton("Применить")
        self.apply_button.setDefault(True)
        buttons.addWidget(self.reset_button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        buttons.addWidget(self.apply_button)
        right.addStretch(1)
        right.addLayout(buttons)

        # Вкладки: оформление, рабочий стол и Languages.
        self.tabs = QTabWidget()
        appearance = QWidget()
        appearance.setLayout(right)
        self.tabs.addTab(appearance, "Оформление")
        self.tabs.addTab(self._build_desktop_tab(), "Рабочий стол")
        self.tabs.addTab(self._build_languages_tab(), "Языки")
        root.addWidget(self.tabs, 4)

        self.density.slider.valueChanged.connect(self._live)
        self.icon_size.slider.valueChanged.connect(self._live)
        self.magnification.slider.valueChanged.connect(self._live)
        self.autohide.toggled.connect(self._live)
        self.dark.toggled.connect(self._live)
        self.seconds.toggled.connect(self._live)
        self.blur.slider.sliderReleased.connect(self._apply_blur)
        self.apply_button.clicked.connect(self._apply_all)
        self.reset_button.clicked.connect(self._reset)
        self.close_button.clicked.connect(self.close)
        self.theme_combo.activated.connect(self._theme_selected)
        self._apply_style()

    # ------------------------------------------------------------ вкладки

    def _wallpaper_paths(self) -> list[str]:
        paths: list[str] = []
        for root in (
            Path.home() / ".local/share/backgrounds",
            Path.home() / ".local/share/wallpapers",
            Path("/usr/share/lxqt/wallpapers"),
            Path("/usr/share/backgrounds"),
        ):
            if not root.is_dir():
                continue
            for entry in sorted(root.iterdir()):
                if entry.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp") and str(entry) not in paths:
                    paths.append(str(entry))
        current = self._current_wallpaper()
        if current and current not in paths:
            paths.insert(0, current)
        return paths

    @staticmethod
    def _current_wallpaper() -> str:
        conf = Path.home() / ".config/pcmanfm-qt/lxqt/settings.conf"
        try:
            for line in conf.read_text(encoding="utf-8").splitlines():
                if line.startswith("Wallpaper="):
                    return line.split("=", 1)[1].strip()
        except OSError:
            pass
        return ""

    def _build_desktop_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(4, 6, 4, 4)
        lay.setSpacing(10)

        title = QLabel("Рабочий стол")
        title.setFont(ui_font(18, QFont.Weight.DemiBold))
        lay.addWidget(title)
        hint = QLabel("Обои применяются к рабочему столу PCManFM в этой сессии.")
        hint.setWordWrap(True)
        hint.setFont(ui_font(11))
        lay.addWidget(hint)

        self.wall_combo = QComboBox()
        self.wall_combo.addItems(self._wallpaper_paths() or [""])
        self.wall_combo.setCurrentText(self._current_wallpaper())
        lay.addWidget(QLabel("Обои"))
        lay.addWidget(self.wall_combo)

        self.wall_mode = QComboBox()
        for mode, label in (
            ("stretch", "Растянуть"),
            ("fit", "Вписать"),
            ("fill", "Заполнить"),
            ("center", "По центру"),
            ("tile", "Плитка"),
        ):
            self.wall_mode.addItem(label, mode)
        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Режим"))
        mode_row.addWidget(self.wall_mode, 1)
        lay.addLayout(mode_row)

        file_row = QHBoxLayout()
        choose = QPushButton("Выбрать файл…")
        choose.clicked.connect(self._choose_wallpaper)
        prefs = QPushButton("Настройки рабочего стола…")
        prefs.clicked.connect(self._open_desktop_prefs)
        file_row.addWidget(choose)
        file_row.addWidget(prefs)
        lay.addLayout(file_row)

        apply_wall = QPushButton("Применить обои")
        apply_wall.clicked.connect(self._apply_wallpaper)
        lay.addWidget(apply_wall)
        self.wall_hint = QLabel("")
        self.wall_hint.setWordWrap(True)
        self.wall_hint.setFont(ui_font(11))
        lay.addWidget(self.wall_hint)
        lay.addStretch(1)
        return tab

    def _build_languages_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(4, 6, 4, 4)
        lay.setSpacing(10)

        title = QLabel("Языки и переключение")
        title.setFont(ui_font(18, QFont.Weight.DemiBold))
        lay.addWidget(title)
        hint = QLabel("Отметьте языки в нужном порядке — они переключаются по кругу.")
        hint.setWordWrap(True)
        hint.setFont(ui_font(11))
        lay.addWidget(hint)

        self.lang_list = QListWidget()
        self.lang_list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        for _code, name in system.LANGUAGES:
            item = QListWidgetItem(f"{name} ({_code.upper()})")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setData(Qt.ItemDataRole.UserRole, _code)
            self.lang_list.addItem(item)
        lay.addWidget(self.lang_list, 1)

        action_row = QHBoxLayout()
        action_row.addWidget(QLabel("Переключать:"))
        self.switch_combo = QComboBox()
        for key, (label, _keys) in system.LAYOUT_ACTIONS.items():
            self.switch_combo.addItem(label, key)
        action_row.addWidget(self.switch_combo, 1)
        lay.addLayout(action_row)

        self.layout_osd = QCheckBox("Показывать OSD при смене раскладки")
        lay.addWidget(self.layout_osd)

        apply_lang = QPushButton("Применить языки")
        apply_lang.setDefault(False)
        apply_lang.clicked.connect(self._apply_languages)
        lay.addWidget(apply_lang)
        self.lang_hint = QLabel("")
        self.lang_hint.setWordWrap(True)
        self.lang_hint.setFont(ui_font(11))
        lay.addWidget(self.lang_hint)

        self._sync_language_tab()
        return tab

    def _sync_language_tab(self) -> None:
        selected = list(self.cfg.get("layouts") or ["us", "ru"])
        for index in range(self.lang_list.count()):
            item = self.lang_list.item(index)
            checked = item.data(Qt.ItemDataRole.UserRole) in selected
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        index = self.switch_combo.findData(self.cfg.get("layout_switch", "alt_shift"))
        self.switch_combo.setCurrentIndex(max(0, index))
        self.layout_osd.setChecked(bool(self.cfg.get("layout_osd", True)))

    def _apply_languages(self) -> None:
        selected: list[str] = []
        for index in range(self.lang_list.count()):
            item = self.lang_list.item(index)
            if item.checkState() == Qt.CheckState.Checked:
                selected.append(str(item.data(Qt.ItemDataRole.UserRole)))
        if len(selected) < 2:
            self.lang_hint.setText("Выберите хотя бы два языка.")
            return
        config.update(
            layouts=selected,
            layout_switch=str(self.switch_combo.currentData() or "alt_shift"),
            layout_osd=self.layout_osd.isChecked(),
        )
        layouts, label = system.apply_layouts()
        self.cfg = config.load()
        self._sync_language_tab()
        self.lang_hint.setText("Применено: " + ", ".join(x.upper() for x in layouts) + " · " + label)

    def _choose_wallpaper(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, "Выбрать обои", str(Path.home()), "Изображения (*.png *.jpg *.jpeg *.webp)"
        )
        if path:
            self.wall_combo.setCurrentText(path)
            self._apply_wallpaper()

    def _apply_wallpaper(self) -> None:
        path = self.wall_combo.currentText().strip()
        if not path:
            return
        try:
            subprocess.Popen(
                [
                    "pcmanfm-qt", "--profile", "lxqt",
                    "--set-wallpaper", path,
                    "--wallpaper-mode", str(self.wall_mode.currentData() or "stretch"),
                ],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
            )
            self.wall_hint.setText("Обои применены: " + Path(path).name)
        except OSError as error:
            self.wall_hint.setText(f"Не удалось применить обои: {error}")

    @staticmethod
    def _open_desktop_prefs() -> None:
        try:
            subprocess.Popen(
                ["pcmanfm-qt", "--profile", "lxqt", "--desktop-pref", "bg"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
            )
        except OSError:
            pass

    def _fill_icon_themes(self) -> None:
        names: list[str] = []
        for root in (Path.home() / ".local" / "share" / "icons", Path.home() / ".icons", Path("/usr/share/icons")):
            if not root.is_dir():
                continue
            for entry in sorted(root.iterdir()):
                if (entry / "index.theme").is_file() and entry.name not in names:
                    names.append(entry.name)
        current = self.cfg.get("icon_theme") or "WhiteSur-dark"
        self.theme_combo.addItems(names or ["hicolor"])
        index = self.theme_combo.findText(str(current))
        if index >= 0:
            self.theme_combo.setCurrentIndex(index)

    def _live(self, *_args) -> None:
        self.preview.update()
        self._save_timer.start()

    def _commit(self) -> None:
        config.update(
            glass=max(0.05, self.density.value() / 100.0),
            icon_size=self.icon_size.value(),
            magnification=self.magnification.value() / 100.0,
            autohide=self.autohide.isChecked(),
            dark=self.dark.isChecked(),
            show_seconds=self.seconds.isChecked(),
        )
        self.cfg = config.load()
        self._apply_style()
        self.preview.update()

    def _apply_blur(self) -> None:
        strength = self.blur.value()
        config.update(blur_strength=strength)
        system.set_blur_strength(strength)

    def _apply_all(self) -> None:
        self._commit()
        self._apply_blur()
        self._apply_icon_theme(self.theme_combo.currentText())
        self.cfg = config.load()
        self._apply_style()

    def _reset(self) -> None:
        config.save(dict(config.DEFAULTS))
        self.cfg = config.load()
        self.density.slider.setValue(int(float(self.cfg["glass"]) * 100))
        self.icon_size.slider.setValue(int(self.cfg["icon_size"]))
        self.magnification.slider.setValue(int(float(self.cfg["magnification"]) * 100))
        self.autohide.setChecked(bool(self.cfg["autohide"]))
        self.dark.setChecked(bool(self.cfg["dark"]))
        self.seconds.setChecked(bool(self.cfg["show_seconds"]))
        self._sync_language_tab()
        self.wall_combo.setCurrentText(self._current_wallpaper())
        self.lang_hint.setText("")
        self.wall_hint.setText("")
        self._apply_style()
        self.preview.update()

    def _theme_selected(self, _index: int) -> None:
        self._apply_icon_theme(self.theme_combo.currentText())

    def _apply_icon_theme(self, name: str) -> None:
        if not name:
            return
        config.update(icon_theme=name)
        try:
            lxqt = QSettings(str(Path.home() / ".config" / "lxqt" / "lxqt.conf"), QSettings.Format.IniFormat)
            lxqt.setValue("General/icon_theme", name)
            lxqt.sync()
        except Exception:
            pass
        settings_ini = Path.home() / ".config" / "gtk-3.0" / "settings.ini"
        try:
            settings_ini.parent.mkdir(parents=True, exist_ok=True)
            lines: list[str] = []
            if settings_ini.exists():
                lines = settings_ini.read_text(encoding="utf-8").splitlines()
            output = []
            found = False
            for line in lines:
                if line.strip().startswith("gtk-icon-theme-name"):
                    output.append(f"gtk-icon-theme-name={name}")
                    found = True
                else:
                    output.append(line)
            if not found:
                if not output:
                    output = ["[Settings]"]
                output.append(f"gtk-icon-theme-name={name}")
            settings_ini.write_text("\n".join(output) + "\n", encoding="utf-8")
        except Exception:
            pass
        apps.configure_icon_theme(name)
        apps.clear_icon_caches()
        self._refresh_icons()

    def _refresh_icons(self) -> None:
        self.preview._pixmaps.clear()
        for app_obj in self.preview._icons:
            app_obj._icon_cache.clear()
        self.preview.update()

    def _apply_style(self) -> None:
        dark = bool(self.cfg.get("dark", False))
        background = "#1b1d23" if dark else "#eef1f6"
        text = "#e8ecf5" if dark else "#22252c"
        muted = "#9aa2b3" if dark else "#6b7080"
        panel = "rgba(255,255,255,22)" if dark else "rgba(255,255,255,150)"
        self.setStyleSheet(
            f"""
            QWidget {{
                background: transparent;
                color: {text};
                font-family: "{ui_font(12).family()}";
                font-size: 12px;
            }}
            QWidget#root {{ background: {background}; }}
            QLabel {{ color: {text}; background: transparent; }}
            QCheckBox {{ color: {text}; spacing: 8px; }}
            QCheckBox::indicator {{
                width: 18px; height: 18px; border-radius: 5px;
                border: 1px solid {muted};
                background: {panel};
            }}
            QCheckBox::indicator:checked {{
                background: #0a84ff; border: 1px solid #0a84ff;
                image: none;
            }}
            QSlider::groove:horizontal {{
                height: 7px; border-radius: 3px;
                background: {'rgba(255,255,255,50)' if dark else 'rgba(20,24,32,40)'};
            }}
            QSlider::sub-page:horizontal {{
                background: #0a84ff; border-radius: 3px;
            }}
            QSlider::handle:horizontal {{
                width: 18px; height: 18px; margin: -6px 0;
                border-radius: 9px; background: #ffffff;
                border: 1px solid rgba(0,0,0,60);
            }}
            QComboBox {{
                background: {panel};
                border: 1px solid {'rgba(255,255,255,60)' if dark else 'rgba(0,0,0,40)'};
                border-radius: 7px; padding: 5px 8px; min-height: 20px;
            }}
            QComboBox QAbstractItemView {{
                background: {'#24262e' if dark else '#ffffff'};
                color: {text};
                selection-background-color: #0a84ff;
            }}
            QPushButton {{
                background: {panel};
                border: 1px solid {'rgba(255,255,255,60)' if dark else 'rgba(0,0,0,40)'};
                border-radius: 8px; padding: 7px 16px;
            }}
            QPushButton:hover {{ background: rgba(10,132,255,120); }}
            QPushButton:default {{ background: #0a84ff; color: white; border: none; }}
            QTabWidget::pane {{
                border: 1px solid {'rgba(255,255,255,60)' if dark else 'rgba(0,0,0,40)'};
                border-radius: 10px; margin-top: 6px;
            }}
            QTabBar::tab {{
                background: transparent; color: {muted};
                padding: 7px 14px; border-radius: 8px;
            }}
            QTabBar::tab:selected {{ background: {panel}; color: {text}; }}
            QListWidget {{
                background: {panel};
                border: 1px solid {'rgba(255,255,255,60)' if dark else 'rgba(0,0,0,40)'};
                border-radius: 9px; padding: 4px;
            }}
            QListWidget::item {{ padding: 5px 8px; border-radius: 6px; }}
            QListWidget::item:selected {{ background: rgba(10,132,255,90); }}
            """
        )
        self.hint.setStyleSheet(f"color: {muted};")
        self.setObjectName("root")
        for widget in (self.density, self.blur, self.icon_size, self.magnification):
            widget.title.setStyleSheet(f"color: {text};")
            widget.value_label.setStyleSheet(f"color: {muted};")
        self.setWindowIcon(QIcon.fromTheme("preferences-desktop"))

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#1b1d23") if self.cfg.get("dark") else QColor("#eef1f6"))
        accent = QColor(10, 132, 255)
        accent.setAlpha(26)
        painter.fillRect(self.rect(), accent)


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("AppleDock Settings")
    window = SettingsWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
