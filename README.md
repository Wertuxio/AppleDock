# AppleDock 27.2 «Golden Gate»

macOS 27 **Liquid Glass** для CachyOS / Arch Linux с LXQt + Openbox + X11:
парящий Dock с параболическим увеличением и 28-пиксельная строка меню с
настоящим глобальным меню, треем, Spotlight и Пунктом управления.

Всё написано на PyQt6. Стекло — полупрозрачные слои без размытия фона
(blur в picom по умолчанию выключен), оконная интеграция — через python-xlib
(EWMH), без xdotool/wmctrl в горячем пути.

---

## Установка

```bash
chmod +x install_appledock.sh
./install_appledock.sh
```

Скрипт самодостаточен: исходники AppleDock встроены в него в виде
base64-архива, поэтому рядом ничего не нужно. Если рядом есть каталог
`appledock/`, установщик возьмёт код из него (удобно для разработки).

Параметры:

| Параметр | Значение |
|---|---|
| `--venv` | поставить PyQt6 и python-xlib через pip в `~/.local/share/appledock/venv` (без root); если PyPI недоступен — автоматически поставит `python-pyqt6` из репозитория |
| `--download-deps[=DIR]` | только скачать пакеты Arch в `DIR` (по умолчанию `./appledock-pkgs`), ничего не устанавливая |
| `--manual-deps` | не ставить пакеты автоматически: показать команды, дождаться ручной установки и проверить |
| `--print-deps` | только вывести команды установки зависимостей и выйти |
| `--skip-deps` | не устанавливать пакеты (считать, что всё уже стоит) |
| `--no-aur` | не использовать paru/yay и не собирать AUR-пакеты |
| `--no-launch` | установить, но не запускать |
| `--uninstall` | удалить AppleDock (конфиг остаётся) |
| `--help` | справка |

### Что делает установщик

1. Сохраняет резервные копии в `~/.config/appledock_backup/<дата>/`
   (`lxqt`, `openbox`, `picom.conf`, `autostart`, `gtk-3.0`, `gtk-4.0`,
   `fontconfig`, `.xprofile`) и кладёт рядом `restore.sh`.
2. Ставит зависимости из официальных репозиториев и AUR
   (`python-pyqt6`, `python-xlib`, `picom`, `libdbusmenu`, `brightnessctl`,
   `whitesur-icon-theme`, `whitesur-cursor-theme`, `inter-font`, …).
3. Разворачивает код в `~/.local/share/appledock/` и команду
   `~/.local/bin/appledock` (без прав root).
4. Пишет `~/.config/picom.conf` с прозрачными углами, исключениями для
   окон AppleDock и выключенным размытием фона (`blur-background = false`).
5. Создаёт тему Openbox `~/.themes/AppleDock`: кнопки закрыть/свернуть/
   развернуть переезжают влево и становятся красной, жёлтой и зелёной
   точками (`titleLayout CIML`).
6. Настраивает LXQt: тема иконок, курсоры, Inter, GTK, автозапуск,
   отключение `lxqt-panel`, горячие клавиши XF86 → `appledock`.
7. Перезапускает picom и запускает Dock со строкой меню.
8. Устанавливает отдельную X11-сессию «AppleDock» в
   `~/.local/share/xsessions/appledock.desktop` и
   `~/.local/bin/appledock-session` (без прав root). Системный Weston
   не изменяется.

### Отдельная сессия AppleDock

Это не LXQt с выключенной панелью, а свой вариант входа: Openbox + picom +
AppleDock + pcmanfm-qt (рабочий стол) + апплеты. LXQt-панель и автозапуск
LXQt здесь не участвуют — всё стартует из одного скрипта.

1. Перезайдите в систему. В меню сессий SDDM выберите **AppleDock**.
2. Проверить скрипт можно без выхода:
   ```bash
   ~/.local/bin/appledock-session --check
   ```
3. Вернуть старый вход — выберите **LXQt** (или **Weston**) в том же меню.

Скрипт сессии сам поднимает `dbus-session` (если его нет), запускает
`nm-applet`, `lxqt-policykit-agent`, `blueman-applet`, picom и Openbox,
а затем AppleDock. При выходе он корректно останавливает Dock и демонов.
Пункт в SDDM появляется сразу после установки — перезагрузка SDDM не нужна.

### Если зависимости не ставятся

Установщик не молчит при ошибках: он сохраняет полный вывод pacman в
`~/.config/appledock/install-deps.log` и показывает последние строки с
подсказкой (нет сети, устаревшие зеркала, ключи, конфликт версий).

Порядок попыток установки:

1. `pacman -S --needed --noconfirm <пакет>`;
2. `pacman -Sy` и повторная попытка;
3. `paru` или `yay`, если они есть;
4. для AUR-пакетов — `git clone https://aur.archlinux.org/<пакет>.git`
   и `makepkg -si` без helper (при необходимости доставятся `git` и
   `base-devel`).

Пароль sudo установщик спрашивает **один раз** в начале установки
пакетов и дальше обновляет его ticket в фоне — посреди установки
приглашений `[sudo] password for ...` больше не появляется. Поэтому
запускать его лучше из обычного терминала (не из скрипта без tty).

Если автоматически поставить не удалось, установщик выведет готовые
команды и **остановится**, пока вы не поставите пакеты вручную. После
установки нажмите Enter — он проверит пакеты и продолжит.

Только посмотреть команды, ничего не меняя:

```bash
./install_appledock.sh --print-deps
```

Ручной режим (показать пакеты, дождаться вашей установки и продолжить):

```bash
./install_appledock.sh --manual-deps
```

Типичные причины и решения:

| Симптом в журнале | Что сделать |
|---|---|
| `failed retrieving file`, таймауты | проверить интернет и зеркала: `sudo pacman -Syu` или обновить зеркала через `reflector` |
| `invalid or corrupted package`, `signature`, `keyring` | `sudo pacman -S archlinux-keyring cachyos-keyring && sudo pacman -Sy` |
| `target not found` | пакета нет в репозитории — поставить из AUR через `paru`/`yay` или `git` + `makepkg` |
| `conflicting dependencies`, `breaks dependency` | полное обновление системы: `sudo pacman -Syu` |
| `AUR-пакет не собирается` | установить `base-devel` и `git`, затем `git clone … && makepkg -si` |
| `ReadTimeoutError`, `pypi.org`, `No matching distribution` | PyPI недоступен (бывает в РФ/за прокси). `--venv` сам поставит `python-pyqt6` из репозитория; вручную: `sudo pacman -S python-pyqt6 python-xlib`. Свой индекс: `APPLEDOCK_PIP_INDEX=https://…/simple ./install_appledock.sh --venv` |
| `Sorry, try again`, `a password is required` | установщик запущен без терминала или пароль sudo не принят — запустите из терминала или используйте `--manual-deps` |

Если вы уже поставили всё сами, пропустите автоматическую установку:

```bash
./install_appledock.sh --skip-deps
```

### Скачать пакеты вручную (без paru/yay)

`paru`/`yay` — только обёртки над pacman. Скачать пакеты (с зависимостями)
в папку, ничего не устанавливая и не запрашивая root:

```bash
./install_appledock.sh --download-deps
# или в свою папку:
./install_appledock.sh --download-deps=~/appledock-pkgs
```

Скрипт использует `pacman -Sp` (получить ссылки) и `curl`/`wget`
(скачать), копирует уже закэшированные пакеты из `/var/cache/pacman/pkg`
и в конце печатает готовую команду установки:

```bash
sudo pacman -U --needed ./appledock-pkgs/*.pkg.tar.zst
```

Ту же папку можно перенести на другую машину без интернета.

Вручную то же самое, для отдельных пакетов:

```bash
pacman -Sp python-xlib picom
# https://.../python-xlib-0.33-7-any.pkg.tar.zst
# https://.../picom-13-2-x86_64.pkg.tar.zst
curl -fLO https://.../python-xlib-0.33-7-any.pkg.tar.zst
```

Строки `file://...` означают, что пакет уже лежит в кэше
`/var/cache/pacman/pkg` — его достаточно скопировать.

AUR-пакеты без helper (сборка идёт от обычного пользователя,
root нужен только для `pacman -U`):

```bash
curl -L -o /tmp/pkg.tar.gz \
  https://aur.archlinux.org/cgit/aur.git/snapshot/<имя>.tar.gz
tar -xzf /tmp/pkg.tar.gz -C /tmp
cd /tmp/<имя>
makepkg -s          # соберёт пакет и поставит зависимости сборки
sudo pacman -U --needed *.pkg.tar.zst
```

### Полностью без sudo (venv + ~/.local)

Системные пакеты Arch без root установить нельзя, но Python-часть
AppleDock ставится в домашний каталог:

```bash
./install_appledock.sh --venv
```

Установщик создаст `~/.local/share/appledock/venv`, поставит туда
`PyQt6` и `python-xlib` через pip и исключит `python-pyqt6`/`python-xlib`
из списка пакетов pacman. Если PyPI недоступен (таймауты `pypi.org`),
он автоматически поставит `python-pyqt6` из репозитория Arch — venv
создаётся с `--system-site-packages`, поэтому увидит системный PyQt6.
Всё остальное (picom, темы, шрифты) можно поставить вручную — см.
`--print-deps` и `--download-deps`.

Свой pip-индекс (зеркало PyPI), если он у вас есть:

```bash
APPLEDOCK_PIP_INDEX=https://mirror.example/simple ./install_appledock.sh --venv
```

Вручную то же самое:

```bash
python3 -m venv --system-site-packages ~/.local/share/appledock/venv
~/.local/share/appledock/venv/bin/pip install PyQt6 python-xlib

./install_appledock.sh --skip-deps --no-launch
```

Обёртка `appledock` берёт venv только если в нём реально импортируется
`PyQt6.QtWidgets`; иначе используется системный `python3` (или
`APPLEDOCK_PYTHON`). Так сломанный venv не блокирует запуск.

Офлайн-установка Python-зависимостей: на машине с интернетом выполните
`python3 -m pip download PyQt6 python-xlib -d appledock-wheels`, перенесите
папку и запустите установщик:

```bash
./install_appledock.sh --venv --skip-deps   # подхватит ./appledock-wheels
# или укажите папку с колёсами явно:
APPLEDOCK_WHEELS=~/appledock-wheels ./install_appledock.sh --venv --skip-deps
```

Темы и шрифты ставятся в домашний каталог без root:

```bash
git clone https://github.com/vinceliuice/WhiteSur-icon-theme
(cd WhiteSur-icon-theme && ./install.sh -d ~/.local/share/icons)

git clone https://github.com/vinceliuice/WhiteSur-gtk-theme
(cd WhiteSur-gtk-theme && ./install.sh -d ~/.themes)

git clone https://github.com/vinceliuice/WhiteSur-cursors
(cd WhiteSur-cursors && ./install.sh -d ~/.local/share/icons)

# Inter: скачать архив с https://github.com/rsms/inter/releases
mkdir -p ~/.local/share/fonts
cp Inter*.ttf ~/.local/share/fonts/
fc-cache -f
```

Без `picom` Dock и меню работают, но без теней и прозрачности. Без `pactl`,
`nmcli` и `bluetoothctl` не будут работать громкость, Wi-Fi и Bluetooth
в Пункте управления. `brightnessctl` и `xkblayout-state` можно собрать
в `~/.local/bin`, но управление подсветкой может требовать прав root/udev.

После установки один раз перезайдите в сессию LXQt — применятся шрифты,
темы и автозапуск.

---

## Управление

### Dock

| Действие | Результат |
|---|---|
| ЛКМ по иконке | запуск / активация / сворачивание |
| ЛКМ по активному приложению с несколькими окнами | переключение окон |
| ПКМ по иконке | меню: новое окно, показать все, свернуть, закрепить, завершить |
| Ctrl + колесо | размер иконок |
| Наведение | параболическое увеличение и подпись |
| Курсор внизу экрана | Dock выезжает; уход — прячется (intellihide) |
| ЛКМ по пустому месту | Dock прячется |

Точки под иконками — запущенные приложения. Разделители отделяют
закреплённые приложения от запущенных и Корзину.

### Строка меню

* **Яблоко** — «О системе», Настройки AppleDock, Системные
  настройки, Обои и рабочий стол, Сон, Перезагрузка, Выключение,
  **Выйти из сессии**, Блокировка, Завершить AppleDock.
* **Имя приложения** (жирное) — меню приложения: о программе, свернуть,
  развернуть, завершить.
* **Заголовки меню** — настоящее глобальное меню через
  `com.canonical.dbusmenu` (GTK-приложения с `appmenu-gtk-module`);
  для Qt-приложений без AppMenu остаётся меню по имени приложения.
* **Трей** — собственный StatusNotifierItem-хост, панель LXQt не нужна.
* **Wi-Fi** — ЛКМ открывает Пункт управления. ПКМ открывает меню сетей:
  включение/выключение Wi-Fi, список доступных сетей с уровнем сигнала и
  типом защиты, подключение, обновление списка и «Настройки сети…».
* **Громкость** — ЛКМ mute, колесо ±1/16, OSD под иконкой.
* **Батарея** — процент и состояние заряда.
* **Раскладка** — клик переключает, OSD показывает новую.
* **Spotlight** (лупа) — поиск приложений и файлов.
* **Пункт управления** — Wi-Fi, Bluetooth, тёмное стекло, звук,
  яркость, плотность стекла, блокировка, сон.
* **Часы** — `Сб 28 нояб. 20:15` (секунды включаются в настройках).

### Горячие клавиши

| Клавиши | Действие |
|---|---|
| `XF86AudioRaiseVolume` / `LowerVolume` | громкость ±1/16 с OSD |
| `XF86AudioMute` | без звука |
| `XF86MonBrightnessUp` / `Down` | яркость ±1/16 с OSD |
| `Win` | «Все приложения» — Launchpad в стиле macOS: все программы, поиск и страницы |
| `Super+Space` | Spotlight |
| `Alt+Shift` / `Super+Shift` | раскладка с OSD (действие настраивается) |

Launchpad также открывается кликом по первому значку в Dock — иконке с сеткой
из девяти цветных квадратиков (как в macOS).

«Все приложения» открывается и из яблока → **Все приложения…**. Меню
сделано в стиле **Launchpad macOS**: полупрозрачная затемняющая вуаль на весь
экран, строка поиска по центру вверху, сетка иконок с подписями и точки
страниц внизу. Пока Launchpad открыт, Dock заморожен и не реагирует на клики —
после закрытия он сразу возвращается в обычный режим. Можно искать по имени,
переключать страницы стрелками ←/→ или кликом по точкам, выбирать иконки
стрелками, `Enter` запускает приложение, `Esc` или клик по фону закрывает меню.

### Настройки

«Настройки AppleDock» (яблоко → пункт настроек) теперь с вкладками:

* **Оформление** — стекло, размер иконок, увеличение, тема иконок;
* **Рабочий стол** — обои из библиотеки или свой файл, режим, переход
  в настройки PCManFM;
* **Языки** — отметкой выбираете языки в нужном порядке (English, Русский,
  Українська, Deutsch, Français, Español, Polski, Italiano), selects
  действие переключения (`Alt+Shift`, `Super+Shift`, `Ctrl+Shift`,
  `Caps Lock` или только клик по индикатору) и включаете/выключаете OSD.
  Кнопка «Применить языки» сразу меняет XKB и горячие клавиши Openbox.

В отдельной сессии AppleDock раскладки и действие берутся из
`~/.config/appledock/config.json` (`layouts`, `layout_switch`,
`layout_osd`) через `appledock layout-apply`, поэтому индикатор в строке
меню и OSD обновляются мгновенно, а система не использует `grp:*`-опции.

Media-клавиши обрабатывает Openbox, а соответствующие дубли в
`~/.config/lxqt/globalkeyshortcuts.conf` отключаются установщиком,
чтобы шаг не удваивался.

---

## Команды

```bash
appledock start            # запустить строку меню и Dock
appledock stop
appledock restart
appledock status           # процессы, picom, пути
appledock settings         # окно настроек
appledock spotlight
appledock volume up|down|mute|set N
appledock brightness up|down|set N
appledock opacity [5-90]   # плотность Liquid Glass
appledock blur [2-16]      # сила размытия picom (если включено)
appledock dark [on|off]
appledock doctor           # диагностика окружения
```

## Настройки

Окно `appledock settings` меняет `~/.config/appledock/config.json`,
остальные процессы подхватывают изменения через `QFileSystemWatcher`
без перезапуска.

| Ключ | По умолчанию | Смысл |
|---|---|---|
| `glass` | `0.32` | плотность стекла, 0.05–0.9 |
| `dark` | `false` | тёмное стекло |
| `icon_size` | `52` | размер иконок Dock |
| `magnification` | `1.62` | увеличение при наведении |
| `autohide` | `true` | intellihide |
| `pinned` | `[]` | закреплённые `.desktop` |
| `blur` | `false` | размытие фона под стеклом |
| `blur_strength` | `8` | `blur-strength` picom, 2–16 |
| `osd_segments` | `16` | сегментов в OSD |
| `osd_timeout` | `1500` | мс до скрытия OSD |
| `show_seconds` | `false` | секунды в часах |
| `icon_theme` | `WhiteSur-dark` | тема иконок |

## Файлы

```
~/.local/share/appledock/     dock.py menubar.py osd_popup.py
                              control_center.py settings.py spotlight.py
                              glass.py popup.py x11.py apps.py system.py
                              config.py dbusmenu.py tray.py cli.py
~/.config/appledock/config.json
~/.local/state/appledock/*.log
$XDG_RUNTIME_DIR/appledock/   menubar.sock, *.pid
~/.themes/AppleDock/          тема Openbox
~/.local/bin/appledock-session           скрипт входа
~/.local/share/xsessions/appledock.desktop пункт в SDDM
~/.config/appledock_backup/   резервные копии и restore.sh
```

## Восстановление и удаление

```bash
~/.config/appledock_backup/<дата>/restore.sh   # вернуть конфигурацию
./install_appledock.sh --uninstall             # удалить AppleDock
```

`restore.sh` возвращает `lxqt`, `openbox`, `picom.conf`, `autostart`,
GTK и шрифты, включает панель LXQt и убирает автозапуск AppleDock.
`--uninstall` дополнительно удаляет пункт сессии и скрипт входа.

## Диагностика

* **Нужно вернуть размытие.** Размытие фона выключено намеренно. Чтобы
  включить: `"blur": true` в `~/.config/appledock/config.json` **и**
  `blur-background = true` в `~/.config/picom.conf`, затем
  `appledock restart` и перезапуск picom. На LLVMpipe/софт-рендере
  `dual_kawase` может быть недоступен — используйте `appledock blur 4`.
* **Dock не видит окна.** Установите `python-xlib`; проверьте
  `appledock doctor`.
* **Нет трея.** Приложения должны поддерживать StatusNotifierItem;
  старые XEmbed-треи не поддерживаются.
* **Глобальное меню пустое у Qt-приложений.** Это ожидаемо: нужен
  AppMenu-плагин; GTK-приложения работают через `appmenu-gtk-module`.
* **Странный шаг громкости.** Убедитесь, что LXQt-шорткаты с теми же
  XF86-клавишами выключены (`Enabled=false`), как делает установщик.
* **Всё сломалось.** `appledock status`, затем
  `~/.local/state/appledock/menubar.log` и `dock.log`.

## Примечания

Проект — визуальный клон интерфейса macOS для Linux и не связан с Apple.
Названия macOS, Apple и связанные элементы являются товарными знаками
Apple Inc.; темы иконок WhiteSur распространяются под своими лицензиями.
