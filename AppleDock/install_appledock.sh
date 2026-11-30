#!/usr/bin/env bash
# ============================================================================
#  AppleDock 27.2 «Golden Gate» — Liquid Glass для CachyOS / Arch + LXQt
#
#  Устанавливает Dock в стиле macOS 27 и 28-пиксельную строку меню,
#  настраивает picom (dual_kawase), Openbox («светофор» слева), темы,
#  горячие клавиши и автозапуск. Скрипт самодостаточен: код AppleDock
#  встроен в конец файла в виде base64-архива.
#
#  Использование:
#     ./install_appledock.sh                  установить и запустить
#     ./install_appledock.sh --venv           PyQt6/python-xlib через pip в venv (без root)
#     ./install_appledock.sh --download-deps  скачать пакеты Arch в ./appledock-pkgs, не ставить
#     ./install_appledock.sh --manual-deps    показать пакеты и ждать ручной установки
#     ./install_appledock.sh --print-deps     только показать команды установки пакетов
#     ./install_appledock.sh --skip-deps      не устанавливать пакеты
#     ./install_appledock.sh --no-aur         без paru/yay и сборки AUR
#     ./install_appledock.sh --no-launch      только установить
#     ./install_appledock.sh --uninstall      удалить AppleDock
# ============================================================================
set -Eeuo pipefail

VERSION="27.2"
APPDIR="$HOME/.local/share/appledock"
CONFIGDIR="$HOME/.config/appledock"
CONFIGFILE="$CONFIGDIR/config.json"
PICOM="$HOME/.config/picom.conf"
LXQT="$HOME/.config/lxqt"
OPENBOX="$HOME/.config/openbox"
AUTOSTART="$HOME/.config/autostart"
BACKUP_ROOT="$HOME/.config/appledock_backup"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="$BACKUP_ROOT/$STAMP"
LOCAL_CLI="$HOME/.local/bin/appledock"
CLI_CMD="$LOCAL_CLI"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

SKIP_DEPS=0
MANUAL_DEPS=0
PRINT_DEPS=0
VENV_MODE=0
DOWNLOAD_DEPS=0
DEPS_DIR=""
NO_AUR=0
NO_LAUNCH=0
UNINSTALL=0

REQUIRED_PKGS=(
    python-pyqt6 python-xlib picom wmctrl xdotool
    libdbusmenu-glib libdbusmenu-gtk3 libpulse
    brightnessctl networkmanager bluez-utils
    xdg-utils qt6-svg xorg-xrandr xorg-xdpyinfo xorg-setxkbmap
    hicolor-icon-theme
)
OPTIONAL_PKGS=(appmenu-gtk-module inter-font)
AUR_THEMES=(whitesur-icon-theme whitesur-gtk-theme whitesur-cursor-theme)
AUR_EXTRA=(appmenu-registrar-git xkblayout-state-git)
AUR_PKGS=("${AUR_EXTRA[@]}" "${AUR_THEMES[@]}")

for arg in "$@"; do
    case "$arg" in
        --skip-deps)   SKIP_DEPS=1 ;;
        --manual-deps) MANUAL_DEPS=1 ;;
        --print-deps)  PRINT_DEPS=1 ;;
        --venv|--user-python) VENV_MODE=1 ;;
        --download-deps) DOWNLOAD_DEPS=1 ;;
        --download-deps=*) DOWNLOAD_DEPS=1; DEPS_DIR="${arg#*=}" ;;
        --no-aur)      NO_AUR=1 ;;
        --no-launch)   NO_LAUNCH=1 ;;
        --uninstall)   UNINSTALL=1 ;;
        -h|--help)
            sed -n '3,19p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        --version)
            echo "AppleDock $VERSION"
            exit 0
            ;;
        *)
            echo "Неизвестный параметр: $arg (см. --help)" >&2
            exit 2
            ;;
    esac
done

MSG_BOLD=$'\033[1m'; MSG_CYAN=$'\033[1;36m'; MSG_GREEN=$'\033[1;32m'
MSG_YELLOW=$'\033[1;33m'; MSG_RED=$'\033[1;31m'; MSG_OFF=$'\033[0m'

msg()  { printf '%s::%s %s\n' "$MSG_CYAN" "$MSG_OFF" "$*"; }
ok()   { printf '%s  ✔%s %s\n' "$MSG_GREEN" "$MSG_OFF" "$*"; }
warn() { printf '%s  !%s %s\n' "$MSG_YELLOW" "$MSG_OFF" "$*" >&2; }
die()  { printf '%s  ✖%s %s\n' "$MSG_RED" "$MSG_OFF" "$*" >&2; exit 1; }

have() { command -v "$1" >/dev/null 2>&1; }
pkg_installed() { pacman -Qq "$1" >/dev/null 2>&1; }

if [[ "${EUID}" -eq 0 ]]; then
    die "Запустите скрипт от обычного пользователя: он сам вызовет sudo."
fi

if [[ -z "${DISPLAY:-}" ]]; then export DISPLAY=":0"; fi
if [[ -z "${XDG_RUNTIME_DIR:-}" ]]; then export XDG_RUNTIME_DIR="/run/user/$(id -u)"; fi
if [[ "${XDG_SESSION_TYPE:-x11}" == "wayland" ]]; then
    warn "Обнаружен Wayland. AppleDock работает только в X11 (LXQt/Openbox)."
fi

SUDO=""
if have sudo; then SUDO="sudo"; fi
as_root() { if [[ -n "$SUDO" ]]; then "$SUDO" "$@"; else "$@"; fi; }

SUDO_KEEPALIVE_PID=""

# Спрашиваем пароль sudo один раз и обновляем его ticket в фоне,
# чтобы посреди установки не появлялось приглашений "password for ...".
sudo_preauth() {
    [[ -z "$SUDO" ]] && return 0
    if "$SUDO" -n true 2>/dev/null; then
        start_sudo_keepalive
        return 0
    fi
    if ( : </dev/tty ) 2>/dev/null; then
        msg "Для установки системных пакетов нужен пароль sudo — спросим один раз"
        if "$SUDO" -v </dev/tty; then
            start_sudo_keepalive
            ok "Права root подтверждены"
            return 0
        fi
        warn "Пароль sudo не принят — автоматическая установка пакетов невозможна"
        return 1
    fi
    warn "sudo требует пароль, а терминала для ввода нет"
    return 1
}

start_sudo_keepalive() {
    [[ -n "$SUDO_KEEPALIVE_PID" ]] && return 0
    ( while sleep 50; do "$SUDO" -n true 2>/dev/null || exit 0; done ) &
    SUDO_KEEPALIVE_PID=$!
}

stop_sudo_keepalive() {
    [[ -n "$SUDO_KEEPALIVE_PID" ]] && kill "$SUDO_KEEPALIVE_PID" 2>/dev/null || true
    SUDO_KEEPALIVE_PID=""
}

DEPS_LOG="$CONFIGDIR/install-deps.log"
LAST_PKG_ERROR=""
DB_REFRESHED=0
MISSING_PKGS=()

print_manual_commands() {
    local -a pkgs=("$@") repo=() aur=()
    local pkg candidate
    if [[ ${#pkgs[@]} -eq 0 ]]; then
        pkgs=("${REQUIRED_PKGS[@]}")
    fi
    for pkg in "${pkgs[@]}"; do
        local in_aur=0
        for candidate in "${AUR_PKGS[@]}"; do
            if [[ "$pkg" == "$candidate" ]]; then
                in_aur=1
                break
            fi
        done
        if [[ "$in_aur" -eq 1 ]]; then
            aur+=("$pkg")
        else
            repo+=("$pkg")
        fi
    done
    if [[ ${#repo[@]} -gt 0 ]]; then
        printf '\n  Официальные репозитории:\n'
        printf '    sudo pacman -S --needed %s\n' "${repo[*]}"
        printf '    # если базы устарели или ругается на ключи:\n'
        printf '    sudo pacman -Syu\n'
    fi
    if [[ ${#aur[@]} -gt 0 ]]; then
        printf '\n  AUR (если пакета нет в репозитории):\n'
        printf '    paru -S --needed %s\n' "${aur[*]}"
        printf '    # или: yay -S --needed %s\n' "${aur[*]}"
        printf '    # или вручную, без helper:\n'
        for pkg in "${aur[@]}"; do
            printf '    git clone https://aur.archlinux.org/%s.git && (cd %s && makepkg -si)\n' "$pkg" "$pkg"
        done
    fi
    printf '\n  Проверка:\n'
    printf '    pacman -Q %s\n' "${pkgs[*]}"
}

if [[ "$PRINT_DEPS" -eq 1 ]]; then
    echo "AppleDock $VERSION — зависимости"
    print_manual_commands "${REQUIRED_PKGS[@]}"
    echo
    echo "  Необязательные (улучшают интеграцию и тему):"
    print_manual_commands "${OPTIONAL_PKGS[@]}"
    echo
    echo "  AUR-компоненты (необязательно):"
    printf '    paru -S --needed %s\n' "${AUR_EXTRA[*]}"
    echo
    echo "  AUR-темы (необязательно):"
    printf '    paru -S --needed %s\n' "${AUR_THEMES[*]}"
    echo
    echo "  Альтернативы без sudo/paru/yay:"
    echo "    ./install_appledock.sh --download-deps          скачать пакеты в ./appledock-pkgs"
    echo "    ./install_appledock.sh --download-deps=~/pkgs   скачать в свою папку"
    echo "    ./install_appledock.sh --venv                   PyQt6 + python-xlib через pip (venv)"
    echo
    echo "  После ручной установки запустите: ./install_appledock.sh --skip-deps"
    exit 0
fi

# ---------------------------------------------------------------------------
#  Скачивание пакетов без установки и без root
# ---------------------------------------------------------------------------

download_deps() {
    local dest="${1:-$PWD/appledock-pkgs}"
    local -a pkgs=("${REQUIRED_PKGS[@]}" "${OPTIONAL_PKGS[@]}")
    local pkg name url got=0 failed=0 skipped=0 list
    local downloader=""

    have pacman || die "pacman не найден: это не Arch/CachyOS?"
    if have curl; then
        downloader="curl"
    elif have wget; then
        downloader="wget"
    else
        die "Нужен curl или wget, чтобы скачать пакеты."
    fi

    dest="${dest/#\~/$HOME}"
    mkdir -p "$dest" || die "Не удалось создать $dest"
    list="$(mktemp)"
    : > "$list"
    for pkg in "${pkgs[@]}"; do
        pacman -Sp --print-format '%n %l' "$pkg" >>"$list" 2>/dev/null || skipped=$((skipped + 1))
    done
    sort -u -o "$list" "$list"

    msg "Скачивание пакетов в $dest"
    while read -r name url; do
        [[ -z "${name:-}" || -z "${url:-}" ]] && continue
        if [[ "$url" == file://* ]]; then
            if cp -f "${url#file://}" "$dest/" 2>/dev/null; then
                got=$((got + 1))
            else
                failed=$((failed + 1)); echo "  ✖ $name (нет доступа к кэшу pacman)"
            fi
        elif [[ "$url" == http://* || "$url" == https://* ]]; then
            if [[ "$downloader" == "curl" ]]; then
                ( cd "$dest" && curl -fsSL --retry 2 -O "$url" ) >/dev/null 2>&1 \
                    && got=$((got + 1)) || { failed=$((failed + 1)); echo "  ✖ $name"; }
            else
                ( cd "$dest" && wget -q "$url" ) \
                    && got=$((got + 1)) || { failed=$((failed + 1)); echo "  ✖ $name"; }
            fi
        else
            skipped=$((skipped + 1))
        fi
    done < "$list"
    rm -f "$list"

    echo
    ok "Скачано файлов: $got"
    [[ "$failed" -gt 0 ]] && warn "Не удалось скачать: $failed"
    [[ "$skipped" -gt 0 ]] && warn "Пропущено (нет в базе pacman или источник AUR): $skipped"

    if compgen -G "$dest/*.pkg.tar.*" >/dev/null; then
        echo "  Установка скачанных файлов (нужен root):"
        echo "    sudo pacman -U --needed $dest/*.pkg.tar.zst"
        echo "  Без интернета на другой машине: скопируйте папку $dest и выполните ту же команду."
    fi
    if [[ "$skipped" -gt 0 ]]; then
        echo "  AUR-пакеты так не скачиваются, для них:"
        echo "    curl -L -o /tmp/pkg.tar.gz https://aur.archlinux.org/cgit/aur.git/snapshot/<имя>.tar.gz"
        echo "    tar -xzf /tmp/pkg.tar.gz -C /tmp && cd /tmp/<имя> && makepkg -s"
    fi
    echo
    echo "  Если база pacman устарела, список будет неполным: sudo pacman -Sy"
}

# ---------------------------------------------------------------------------
#  PyQt6 без root: распаковка pacman-пакета в ~/.local/share/appledock/pylibs
# ---------------------------------------------------------------------------

PYLIBS_DIR="$APPDIR/pylibs"
PYQT6_LOCAL_SITE=""

pyqt6_system_ok() { python3 -c 'import PyQt6.QtWidgets' >/dev/null 2>&1; }

pyqt6_local_site() {
    if [[ -z "$PYQT6_LOCAL_SITE" ]]; then
        local pure
        pure="$(python3 -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])' 2>/dev/null)"
        [[ -n "$pure" ]] && PYQT6_LOCAL_SITE="$PYLIBS_DIR$pure"
    fi
    [[ -n "$PYQT6_LOCAL_SITE" ]]
}

pyqt6_local_ok() {
    pyqt6_local_site || return 1
    [[ -d "$PYQT6_LOCAL_SITE/PyQt6" ]] || return 1
    PYTHONPATH="$PYQT6_LOCAL_SITE${PYTHONPATH:+:$PYTHONPATH}" \
        python3 -c 'import PyQt6.QtWidgets' >/dev/null 2>&1
}

pyqt6_available() { pyqt6_system_ok || pyqt6_local_ok; }

# Версии python-pyqt6 из архива Arch, собранные не новее установленного Qt.
pyqt6_archive_candidates() {
    local qt_mm="$1" listing pkgver pkg_mm verrel
    have curl || return 0
    listing="$(curl -fsSL --max-time 20 \
        https://archive.archlinux.org/packages/p/python-pyqt6/ 2>/dev/null)" || return 0
    [[ -n "$listing" ]] || return 0
    printf '%s\n' "$listing" \
        | grep -oE 'python-pyqt6-[0-9][A-Za-z0-9._]*-[0-9]+-x86_64\.pkg\.tar\.zst' \
        | sed 's/^python-pyqt6-//; s/-x86_64\.pkg\.tar\.zst$//' \
        | sort -uVr \
        | while read -r verrel; do
            pkgver="${verrel%-*}"
            pkg_mm="$(printf '%s' "$pkgver" | cut -d. -f1,2)"
            if [[ -n "$qt_mm" ]] \
                && [[ "$(printf '%s\n%s\n' "$pkg_mm" "$qt_mm" | sort -V | tail -n 1)" != "$qt_mm" ]]; then
                continue
            fi
            printf '%s %s\n' "$verrel" \
                "https://archive.archlinux.org/packages/p/python-pyqt6/python-pyqt6-${verrel}-x86_64.pkg.tar.zst"
        done \
        | head -n 4
    }

# Распаковать пакет во временный каталог и проверить импорт
pyqt6_try_package() {
    local src="$1" tmp site
    tmp="$(mktemp -d)"
    if ! bsdtar -xf "$src" -C "$tmp" 2>/dev/null; then
        if ! tar --zstd -xf "$src" -C "$tmp" 2>/dev/null; then
            rm -rf "$tmp"; return 1
        fi
    fi
    site="$tmp$(python3 -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
    if [[ ! -d "$site/PyQt6" ]]; then
        rm -rf "$tmp"; return 1
    fi
    if ! PYTHONPATH="$site" python3 -c 'import PyQt6.QtWidgets' >/dev/null 2>&1; then
        rm -rf "$tmp"; return 1
    fi
    mkdir -p "$PYLIBS_DIR"
    cp -a "$tmp/usr" "$PYLIBS_DIR/" 2>/dev/null
    rm -f "$PYLIBS_DIR/.PKGINFO" "$PYLIBS_DIR/.BUILDINFO" "$PYLIBS_DIR/.MTREE" 2>/dev/null || true
    rm -rf "$tmp"
    pyqt6_local_ok
}

install_pyqt6_local() {
    pyqt6_local_ok && return 0
    have bsdtar || have tar || { warn "Нужен bsdtar (пакет libarchive) или tar с zstd"; return 1; }

    local qt_mm="" url verrel dl tmp ok=0
    qt_mm="$(pacman -Q qt6-base 2>/dev/null | awk '{print $2}' | sed 's/-[^-]*$//' | cut -d. -f1,2)"

    mkdir -p "$PYLIBS_DIR"

    # 1) пакет из текущего репозитория
    url="$(pacman -Sp python-pyqt6 2>/dev/null | head -n 1)"
    if [[ -n "$url" ]]; then
        if [[ "$url" == file://* ]]; then
            src="${url#file://}"
        else
            tmp="$(mktemp -d)"
            if have curl && curl -fsSL --retry 1 --max-time 120 -o "$tmp/pkg.tar.zst" "$url" 2>/dev/null; then
                src="$tmp/pkg.tar.zst"
            else
                src=""
            fi
        fi
        if [[ -n "${src:-}" ]] && pyqt6_try_package "$src"; then
            ok=1
        fi
        [[ -n "${tmp:-}" ]] && rm -rf "$tmp"
        unset src tmp
    fi

    # 2) архив Arch: версии, совместимые с установленным Qt
    if [[ "$ok" -eq 0 && -n "$qt_mm" ]] && have curl; then
        msg "Подбираю python-pyqt6 под Qt $qt_mm (архив Arch)"
        local candidates
        candidates="$(pyqt6_archive_candidates "$qt_mm")"
        while read -r verrel url; do
            [[ -z "$verrel" ]] && continue
            msg "Пробую python-pyqt6 $verrel"
            tmp="$(mktemp -d)"
            if curl -fsSL --retry 1 --max-time 120 -o "$tmp/pkg.tar.zst" "$url" 2>/dev/null \
                && pyqt6_try_package "$tmp/pkg.tar.zst"; then
                ok=1
                rm -rf "$tmp"
                break
            fi
            rm -rf "$tmp"
        done <<< "$candidates"
    fi

    if [[ "$ok" -eq 1 ]]; then
        ok "PyQt6 установлен локально: $PYLIBS_DIR"
        return 0
    fi
    warn "Не удалось поставить PyQt6 локально (нет пакета под вашу версию Qt)"
    return 1
}

ensure_pyqt6_available() {
    pyqt6_available && return 0
    msg "PyQt6 отсутствует — ставлю локально, без root"
    install_pyqt6_local
}

# ---------------------------------------------------------------------------
#  Python-зависимости в venv (без root)
# ---------------------------------------------------------------------------

setup_venv() {
    local venv="$APPDIR/venv"
    local wheels="" pip_args=() index="${APPLEDOCK_PIP_INDEX:-}"

    if [[ -n "${APPLEDOCK_WHEELS:-}" && -d "${APPLEDOCK_WHEELS}" ]]; then
        wheels="$APPLEDOCK_WHEELS"
    elif [[ -d "$SCRIPT_DIR/appledock-wheels" ]]; then
        wheels="$SCRIPT_DIR/appledock-wheels"
    fi

    mkdir -p "$CONFIGDIR"
    export PIP_DISABLE_PIP_VERSION_CHECK=1
    msg "Python-окружение: $venv"
    if ! python3 -m venv --system-site-packages "$venv" >>"$DEPS_LOG" 2>&1; then
        if ! python3 -m venv "$venv" >>"$DEPS_LOG" 2>&1; then
            warn "Не удалось создать venv (нужен пакет python и рабочий модуль venv)"
            return 1
        fi
    fi

    # Системные PyQt6/python-xlib видны в venv благодаря --system-site-packages
    if "$venv/bin/python" -c 'import PyQt6.QtWidgets, Xlib' >/dev/null 2>&1; then
        ok "PyQt6 и python-xlib уже доступны (системные пакеты)"
        return 0
    fi

    if [[ -n "$wheels" ]]; then
        pip_args=(--no-index --find-links "$wheels")
        msg "Офлайн-режим: колёса из $wheels"
    elif [[ -n "$index" ]]; then
        pip_args=(--index-url "$index")
        msg "Использую pip-индекс: $index"
    fi

    msg "Установка PyQt6 и python-xlib через pip"
    if "$venv/bin/python" -m pip install "${pip_args[@]}" \
            --disable-pip-version-check --timeout 10 --retries 1 \
            PyQt6 python-xlib >>"$DEPS_LOG" 2>&1; then
        if "$venv/bin/python" -c 'import PyQt6.QtWidgets, Xlib' >/dev/null 2>&1; then
            ok "PyQt6 и python-xlib установлены в venv"
            return 0
        fi
        warn "Пакеты в venv есть, но не импортируются (не хватает системных библиотек Qt/X11)"
    else
        warn "pip не смог скачать пакеты (PyPI недоступен или заблокирован)"
    fi

    # Запасной путь: системные пакеты из репозитория Arch
    if [[ "$SKIP_DEPS" -eq 0 && "$MANUAL_DEPS" -eq 0 && -n "$SUDO" ]]; then
        msg "Пробую системные пакеты python-pyqt6 и python-xlib"
        install_pkg python-pyqt6 || true
        install_pkg python-xlib || true
        if "$venv/bin/python" -c 'import PyQt6.QtWidgets' >/dev/null 2>&1; then
            ok "PyQt6 установлен системно и виден из venv"
            return 0
        fi
        if python3 -c 'import PyQt6.QtWidgets' >/dev/null 2>&1; then
            ok "PyQt6 установлен системно (venv не нужен)"
            return 0
        fi
    fi

    warn "Python-зависимости не установлены. Варианты:"
    echo "    sudo pacman -S python-pyqt6 python-xlib"
    echo "    ./install_appledock.sh --venv --skip-deps   # попробовать pip ещё раз"
    echo "    ./install_appledock.sh --download-deps=~/pkgs && sudo pacman -U --needed ~/pkgs/*.pkg.tar.zst"
    return 1
}

if [[ "$DOWNLOAD_DEPS" -eq 1 ]]; then
    download_deps "$DEPS_DIR"
    exit 0
fi

# ---------------------------------------------------------------------------
#  Удаление
# ---------------------------------------------------------------------------

uninstall() {
    msg "Удаление AppleDock"
    if [[ -x "$CLI_CMD" ]]; then "$CLI_CMD" stop >/dev/null 2>&1 || true; fi
    if have appledock; then appledock stop >/dev/null 2>&1 || true; fi
    rm -rf "$APPDIR"
    rm -f "$AUTOSTART/appledock.desktop" "$AUTOSTART/picom.desktop" \
          "$HOME/.local/share/applications/appledock-settings.desktop" \
          "$HOME/.local/bin/appledock-session" \
          "$HOME/.local/share/xsessions/appledock.desktop" \
          "$HOME/.local/share/xsessions/weston.desktop" \
          "$HOME/.local/share/wayland-sessions/weston.desktop"
    rm -rf "$HOME/.themes/AppleDock"
    rm -f "$HOME/.local/share/icons/hicolor/scalable/apps/appledock.svg"
    rm -f "$LOCAL_CLI"
    ok "Файлы AppleDock удалены (конфиг сохранён: $CONFIGDIR)"
    echo "  Резервные копии конфигурации: $BACKUP_ROOT"
    echo "  Панель LXQt снова включится после удаления $AUTOSTART/lxqt-panel.desktop"
    rm -f "$AUTOSTART/lxqt-panel.desktop"
    exit 0
}
[[ "$UNINSTALL" -eq 1 ]] && uninstall

# ---------------------------------------------------------------------------
#  Резервные копии
# ---------------------------------------------------------------------------

backup_configs() {
    msg "Резервная копия конфигурации"
    mkdir -p "$BACKUP"
    local item
    for item in lxqt openbox autostart gtk-3.0 gtk-4.0 fontconfig picom.conf; do
        if [[ -e "$HOME/.config/$item" ]]; then
            cp -a "$HOME/.config/$item" "$BACKUP/" 2>/dev/null || true
        fi
    done
    [[ -f "$HOME/.xprofile" ]] && cp -a "$HOME/.xprofile" "$BACKUP/" 2>/dev/null || true
    [[ -d "$CONFIGDIR" ]] && cp -a "$CONFIGDIR" "$BACKUP/appledock" 2>/dev/null || true
    [[ -d "$HOME/.themes/AppleDock" ]] && cp -a "$HOME/.themes/AppleDock" "$BACKUP/openbox-AppleDock" 2>/dev/null || true

    cat > "$BACKUP/restore.sh" <<RESTORE
#!/usr/bin/env bash
# Восстановление конфигурации, сохранённой установщиком AppleDock ($STAMP)
set -e
BACKUP="$BACKUP"
command -v appledock >/dev/null && appledock stop || true
for item in lxqt openbox autostart gtk-3.0 gtk-4.0 fontconfig picom.conf; do
    if [[ -e "\$BACKUP/\$item" ]]; then
        rm -rf "\$HOME/.config/\$item"
        cp -a "\$BACKUP/\$item" "\$HOME/.config/"
    fi
done
[[ -e "\$BACKUP/.xprofile" ]] && cp -a "\$BACKUP/.xprofile" "\$HOME/.xprofile"
rm -f "\$HOME/.config/autostart/appledock.desktop"
rm -f "\$HOME/.config/autostart/picom.desktop"
rm -f "\$HOME/.config/autostart/lxqt-panel.desktop"
rm -rf "\$HOME/.themes/AppleDock"
echo "Готово. Перезайдите в сессию LXQt. Резервная копия: \$BACKUP"
RESTORE
    chmod +x "$BACKUP/restore.sh"
    printf '%s\n' "$BACKUP" > "$BACKUP_ROOT/latest"
    ok "Сохранено в $BACKUP (внутри restore.sh)"
}

# ---------------------------------------------------------------------------
#  Пакеты
# ---------------------------------------------------------------------------

install_pkg() {
    local pkg="$1" log
    pkg_installed "$pkg" && return 0
    log="$(mktemp)"
    if as_root pacman -S --needed --noconfirm "$pkg" >>"$log" 2>&1; then
        rm -f "$log"
        return 0
    fi
    LAST_PKG_ERROR="$(tail -n 3 "$log" | tr '\n' ' ')"
    {
        printf '\n--- pacman -S %s ---\n' "$pkg"
        cat "$log"
    } >>"$DEPS_LOG" 2>/dev/null || true
    rm -f "$log"
    return 1
}

refresh_databases() {
    [[ "$DB_REFRESHED" -eq 1 ]] && return 0
    DB_REFRESHED=1
    msg "Обновление баз pacman (pacman -Sy)"
    if as_root pacman -Sy --noconfirm >>"$DEPS_LOG" 2>&1; then
        ok "Базы pacman обновлены"
        warn "Если после установки появятся конфликты версий, выполните: sudo pacman -Syu"
    else
        warn "Не удалось обновить базы pacman — смотрите $DEPS_LOG"
    fi
}

is_aur_pkg() {
    local candidate
    for candidate in "${AUR_PKGS[@]}"; do
        [[ "$1" == "$candidate" ]] && return 0
    done
    return 1
}

ensure_aur_tools() {
    have git && have makepkg && have fakeroot && have make && return 0
    msg "Установка git и base-devel для сборки AUR"
    install_pkg git || return 1
    install_pkg base-devel || return 1
    have git && have makepkg && have fakeroot && have make
}

build_aur_pkg() {
    local pkg="$1" dir built
    [[ "$NO_AUR" -eq 1 ]] && return 1
    ensure_aur_tools || return 1
    dir="$(mktemp -d)"
    msg "Сборка AUR-пакета $pkg (git + makepkg)"
    if git clone --depth=1 --single-branch "https://aur.archlinux.org/${pkg}.git" "$dir/$pkg" >>"$DEPS_LOG" 2>&1 \
        && [[ -f "$dir/$pkg/PKGBUILD" ]] \
        && ( cd "$dir/$pkg" && makepkg -s --noconfirm >>"$DEPS_LOG" 2>&1 ); then
        built="$(find "$dir/$pkg" -maxdepth 1 -name '*.pkg.tar.*' | head -n 1)"
        if [[ -n "$built" ]] && as_root pacman -U --needed --noconfirm "$built" >>"$DEPS_LOG" 2>&1; then
            rm -rf "$dir"
            return 0
        fi
    fi
    rm -rf "$dir"
    return 1
}

install_aur_pkg() {
    local pkg="$1" helper=""
    pkg_installed "$pkg" && return 0
    [[ "$NO_AUR" -eq 1 ]] && return 1
    if have paru; then
        helper="paru"
    elif have yay; then
        helper="yay"
    fi
    if [[ -n "$helper" ]]; then
        local -a hargs=(-S --needed --noconfirm)
        # paru спрашивает "Proceed to review?", если не передать --skipreview
        if [[ "$helper" == "paru" ]] && paru --help 2>/dev/null | grep -q -- '--skipreview'; then
            hargs+=(--skipreview)
        fi
        "$helper" "${hargs[@]}" "$pkg" >>"$DEPS_LOG" 2>&1 && return 0
    fi
    if is_aur_pkg "$pkg"; then
        build_aur_pkg "$pkg" && return 0
    fi
    return 1
}

attempt_packages() {
    local -a failed=() retry=()
    local pkg
    MISSING_PKGS=()
    for pkg in "$@"; do
        install_pkg "$pkg" || failed+=("$pkg")
    done
    if [[ ${#failed[@]} -gt 0 ]]; then
        refresh_databases
        retry=()
        for pkg in "${failed[@]}"; do
            install_pkg "$pkg" || retry+=("$pkg")
        done
        failed=("${retry[@]}")
    fi
    if [[ ${#failed[@]} -gt 0 ]]; then
        retry=()
        for pkg in "${failed[@]}"; do
            install_aur_pkg "$pkg" || retry+=("$pkg")
        done
        failed=("${retry[@]}")
    fi
    MISSING_PKGS=("${failed[@]}")
}

diagnose_deps() {
    [[ -s "$DEPS_LOG" ]] || return 0
    echo
    echo "  Последние строки журнала ($DEPS_LOG):"
    tail -n 8 "$DEPS_LOG" | sed 's/^/    /'
    echo
    if grep -qiE 'failed retrieving file|failed to synchronize|could not resolve|network is unreachable|connection timed out' "$DEPS_LOG"; then
        echo "  • Похоже, нет сети или зеркала pacman недоступны."
        echo "    Проверьте интернет и зеркала: sudo pacman -Syu (или reflector)."
    fi
    if grep -qiE 'invalid or corrupted package|signature from|unknown trust|keyring' "$DEPS_LOG"; then
        echo "  • Проблема с ключами/подписями пакетов."
        echo "    Выполните: sudo pacman -S archlinux-keyring cachyos-keyring && sudo pacman -Sy"
    fi
    if grep -qiE 'target not found' "$DEPS_LOG"; then
        echo "  • Часть пакетов отсутствует в репозитории — нужен AUR (paru/yay)."
    fi
    if grep -qiE 'conflicting dependencies|breaks dependency|unable to satisfy' "$DEPS_LOG"; then
        echo "  • Конфликт зависимостей. Обычно помогает полное обновление: sudo pacman -Syu"
    fi
}

manual_deps_gate() {
    local -a needed=() still=()
    local pkg
    for pkg in "$@"; do
        pkg_installed "$pkg" || needed+=("$pkg")
    done
    if [[ ${#needed[@]} -eq 0 ]]; then
        ok "Все обязательные пакеты уже установлены"
        return 0
    fi
    warn "Не хватает пакетов: ${needed[*]}"
    print_manual_commands "${needed[@]}"
    echo
    if [[ ! -t 0 ]]; then
        die "Установите пакеты вручную и запустите установщик снова (или используйте --skip-deps, если всё уже есть)."
    fi
    read -r -p "Установите пакеты вручную, затем нажмите Enter для повторной проверки (Ctrl+C — выход)… " _ || true
    for pkg in "${needed[@]}"; do
        pkg_installed "$pkg" || still+=("$pkg")
    done
    if [[ ${#still[@]} -gt 0 ]]; then
        die "Всё ещё не установлены: ${still[*]}. Журнал: $DEPS_LOG"
    fi
    ok "Недостающие пакеты установлены"
}

install_dependencies() {
    local -a repo_pkgs=("${REQUIRED_PKGS[@]}")
    local pkg

    mkdir -p "$CONFIGDIR"

    if [[ "$VENV_MODE" -eq 1 ]]; then
        # PyQt6 и python-xlib поставит pip, из pacman их убираем
        repo_pkgs=()
        for pkg in "${REQUIRED_PKGS[@]}"; do
            case "$pkg" in
                python-pyqt6|python-xlib) continue ;;
            esac
            repo_pkgs+=("$pkg")
        done
    fi

    if [[ "$SKIP_DEPS" -eq 1 ]]; then
        warn "Установка пакетов пропущена (--skip-deps)"
        mkdir -p "$CONFIGDIR"
        : > "$DEPS_LOG"
        if [[ "$VENV_MODE" -eq 1 ]]; then
            setup_venv || warn "venv не готов: AppleDock попробует системный python3 с PyQt6"
        fi
        ensure_pyqt6_available || warn "PyQt6 не найден: запустите установщик без --skip-deps"
        return 0
    fi

    : > "$DEPS_LOG"

    if [[ "$MANUAL_DEPS" -eq 1 ]]; then
        msg "Ручной режим: пакеты устанавливаются вами"
        print_manual_commands "${repo_pkgs[@]}"
        echo
        echo "  Необязательные пакеты (глобальное меню, раскладка, темы):"
        print_manual_commands "${OPTIONAL_PKGS[@]}"
        echo
        manual_deps_gate "${repo_pkgs[@]}"
        if [[ "$VENV_MODE" -eq 1 ]]; then
            setup_venv || warn "venv не готов: нужен системный python-pyqt6"
        else
            pkg_installed python-xlib || warn "python-xlib не установлен: интеграция с окнами будет ограничена."
        fi
        ensure_pyqt6_available || warn "PyQt6 не найден: поставьте python-pyqt6 вручную"
        return 0
    fi

    msg "Установка зависимостей"
    local sudo_ok=1 pkg base
    sudo_preauth || sudo_ok=0
    if [[ "$sudo_ok" -eq 0 ]]; then
        warn "Автоматическая установка пакетов пропущена: нет доступа к sudo"
        print_manual_commands "${repo_pkgs[@]}"
        if [[ "$VENV_MODE" -ne 1 ]]; then
            echo
            manual_deps_gate "${repo_pkgs[@]}"
        fi
    else
        attempt_packages "${repo_pkgs[@]}"
        if [[ ${#MISSING_PKGS[@]} -gt 0 ]]; then
            warn "Не удалось автоматически установить: ${MISSING_PKGS[*]}"
            diagnose_deps
            manual_deps_gate "${MISSING_PKGS[@]}"
        else
            ok "Основные пакеты установлены"
        fi

        # Необязательные, но желательные компоненты
        attempt_packages "${OPTIONAL_PKGS[@]}"
        if [[ ${#MISSING_PKGS[@]} -gt 0 ]]; then
            warn "Необязательные пакеты не установлены: ${MISSING_PKGS[*]}"
            echo "  Их можно поставить позже:"
            print_manual_commands "${MISSING_PKGS[@]}"
        else
            ok "Дополнительные компоненты установлены"
        fi

        if [[ "$NO_AUR" -eq 0 ]]; then
            for pkg in "${AUR_PKGS[@]}"; do
                base="${pkg%-git}"
                pkg_installed "$pkg" && continue
                pkg_installed "$base" && continue
                install_aur_pkg "$pkg" || warn "AUR-пакет $pkg недоступен — шаг пропущен"
            done
        fi
    fi

    if [[ "$VENV_MODE" -eq 1 ]]; then
        setup_venv || pkg_installed python-pyqt6 || ensure_pyqt6_available \
            || die "PyQt6 не установлен ни в venv, ни в системе, ни локально — AppleDock не сможет запуститься.
  Поставьте вручную: sudo pacman -S python-pyqt6 python-xlib
  Или скачайте пакеты: ./install_appledock.sh --download-deps && sudo pacman -U --needed ./appledock-pkgs/*.pkg.tar.zst"
    else
        pkg_installed python-pyqt6 || ensure_pyqt6_available \
            || die "python-pyqt6 не установлен — AppleDock не сможет запуститься.
  Поставьте вручную: sudo pacman -S python-pyqt6
  Или скачайте пакеты: ./install_appledock.sh --download-deps && sudo pacman -U --needed ./appledock-pkgs/*.pkg.tar.zst"
        pkg_installed python-xlib || warn "python-xlib не установлен: интеграция с окнами будет ограничена."
    fi
}

# ---------------------------------------------------------------------------
#  Код приложения
# ---------------------------------------------------------------------------

extract_embedded() {
    local target="$1"
    sed -n "/^: <<'APPLEDOCK_PAYLOAD'$/,/^APPLEDOCK_PAYLOAD$/p" "${BASH_SOURCE[0]}" \
        | sed '1d;$d' \
        | base64 -d \
        | tar -xz -C "$target"
}

install_code() {
    msg "Разворачивание AppleDock в $APPDIR"
    mkdir -p "$APPDIR"
    rm -f "$APPDIR"/*.py
    if [[ -f "$SCRIPT_DIR/appledock/dock.py" ]]; then
        install -m 0644 "$SCRIPT_DIR"/appledock/*.py "$APPDIR"/
    else
        local tmp
        tmp="$(mktemp -d)"
        if ! extract_embedded "$tmp"; then
            rm -rf "$tmp"
            die "Не удалось распаковать встроенный архив AppleDock"
        fi
        install -m 0644 "$tmp"/appledock/*.py "$APPDIR"/
        rm -rf "$tmp"
    fi
    [[ -f "$APPDIR/dock.py" ]] || die "dock.py не найден после установки"

    local module
    for module in dock menubar osd_popup control_center settings spotlight cli dbusmenu tray glass x11 apps popup system config; do
        [[ -f "$APPDIR/$module.py" ]] || warn "Отсутствует модуль $module.py"
    done
    ok "Код установлен ($(ls -1 "$APPDIR"/*.py | wc -l) модулей)"

    mkdir -p "$CONFIGDIR"
    if [[ ! -f "$CONFIGFILE" ]]; then
        python3 - "$CONFIGFILE" <<'PY'
import json, sys
json.dump({"schema": 1}, open(sys.argv[1], "w", encoding="utf-8"), indent=2)
PY
    fi

    local wrapper
    wrapper="$(mktemp)"
    cat > "$wrapper" <<'WRAPPER'
#!/usr/bin/env bash
set -e
APP_DIR="${APPLEDOCK_HOME:-$HOME/.local/share/appledock}"
# PyQt6, распакованный без root в $APP_DIR/pylibs
for d in "$APP_DIR"/pylibs/usr/lib/python*/site-packages; do
    [[ -d "$d" ]] || continue
    case ":$PYTHONPATH:" in
        *":$d:"*) ;;
        *) PYTHONPATH="$d${PYTHONPATH:+:$PYTHONPATH}" ;;
    esac
done
export PYTHONPATH
PYTHON_BIN=""
if [[ -x "$APP_DIR/venv/bin/python" ]] \
    && "$APP_DIR/venv/bin/python" -c 'import PyQt6.QtWidgets' >/dev/null 2>&1; then
    PYTHON_BIN="$APP_DIR/venv/bin/python"
elif [[ -n "${APPLEDOCK_PYTHON:-}" ]] \
    && command -v "$APPLEDOCK_PYTHON" >/dev/null 2>&1 \
    && "$APPLEDOCK_PYTHON" -c 'import PyQt6.QtWidgets' >/dev/null 2>&1; then
    PYTHON_BIN="$APPLEDOCK_PYTHON"
elif command -v python3 >/dev/null 2>&1 \
    && python3 -c 'import PyQt6.QtWidgets' >/dev/null 2>&1; then
    PYTHON_BIN="python3"
fi
if [[ -z "$PYTHON_BIN" ]]; then
    echo "AppleDock: не найден Python с PyQt6." >&2
    echo "Поставьте: sudo pacman -S python-pyqt6" >&2
    echo "Или: APPLEDOCK_PYTHON=/path/to/python appledock ..." >&2
    exit 1
fi
exec "$PYTHON_BIN" "$APP_DIR/cli.py" "$@"
WRAPPER
    chmod 0755 "$wrapper"

    # Всегда используем пользовательский путь: старые системные записи
    # в конфигах больше не поддерживаются, чтобы не было ошибок Openbox
    # «failed to execute child process».
    mkdir -p "$HOME/.local/bin"
    install -m 0755 "$wrapper" "$LOCAL_CLI"
    CLI_CMD="$LOCAL_CLI"
    ok "Команда установлена: $LOCAL_CLI"
    case ":$PATH:" in
        *":$HOME/.local/bin:"*) ;;
        *) warn "Добавьте ~/.local/bin в PATH, чтобы команда appledock была доступна." ;;
    esac
    rm -f "$wrapper"
}

# ---------------------------------------------------------------------------
#  picom
# ---------------------------------------------------------------------------

configure_picom() {
    msg "Настройка picom: Liquid Glass (без размытия фона)"
    mkdir -p "$(dirname "$PICOM")"
    local strength=8
    if [[ -f "$CONFIGFILE" ]]; then
        strength="$(python3 - "$CONFIGFILE" <<'PY'
import json, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    print(max(2, min(16, int(data.get("blur_strength", 8)))))
except Exception:
    print(8)
PY
)"
    fi
    cat > "$PICOM" <<EOF
# ============================================================
#  AppleDock 27.2 — Liquid Glass (picom)
#  Резервная копия прежнего файла: $BACKUP
# ============================================================
backend = "glx";
vsync = true;
mark-wmwin-focused = true;
mark-ovredir-focused = true;
use-ewmh-active-win = true;
detect-client-opacity = true;
detect-rounded-corners = true;

corner-radius = 12;
rounded-corners-exclude = [
  "class_g = 'appledock'",
  "class_g = 'AppleDock'",
  "window_type = 'dock'",
  "window_type = 'desktop'"
];

shadow = true;
shadow-radius = 26;
shadow-opacity = 0.45;
shadow-offset-x = 0;
shadow-offset-y = 10;
shadow-exclude = [
  "class_g = 'appledock'",
  "class_g = 'AppleDock'",
  "window_type = 'dock'",
  "window_type = 'desktop'",
  "window_type = 'tooltip'",
  "_GTK_FRAME_EXTENTS@:c"
];

# Размытие фона отключено: стекло AppleDock рисуется без blur.
blur-background = false;
blur-method = "dual_kawase";
blur-strength = $strength;
blur-background-frame = false;
blur-background-fixed = false;
blur-background-exclude = [
  "class_g = 'appledock'",
  "class_g = 'AppleDock'",
  "window_type = 'desktop'",
  "_GTK_FRAME_EXTENTS@:c"
];

frame-opacity = 1.0;
inactive-opacity = 1.0;
active-opacity = 1.0;

opacity-rule = [
  "100:class_g = 'appledock'",
  "100:class_g = 'AppleDock'"
];

wintypes:
{
  tooltip = { fade = true; shadow = true; opacity = 0.95; focus = true; blur-background = false; };
  popup_menu = { opacity = 1.0; blur-background = false; shadow = true; };
  dropdown_menu = { opacity = 1.0; blur-background = false; shadow = true; };
  dock = { shadow = false; blur-background = false; };
  notification = { shadow = true; blur-background = false; };
};
EOF
    ok "picom.conf записан (blur выключен)"
}

restart_picom() {
    systemctl --user stop picom 2>/dev/null || true
    pkill -x picom 2>/dev/null || true
    sleep 0.3
    if have picom; then
        setsid picom --config "$PICOM" --daemon >/dev/null 2>&1 || true
        sleep 0.4
        if pgrep -x picom >/dev/null; then
            ok "picom запущен"
        else
            warn "picom не запустился (проверьте GPU/драйвер; backend glx обязателен для dual_kawase)"
        fi
    fi
}

# ---------------------------------------------------------------------------
#  Openbox: тема «светофор» и горячие клавиши
# ---------------------------------------------------------------------------

configure_openbox() {
    msg "Настройка Openbox: кнопки-«светофор» слева, горячие клавиши"
    mkdir -p "$OPENBOX"
    if [[ ! -f "$OPENBOX/rc.xml" ]]; then
        if [[ -f /etc/xdg/openbox/rc.xml ]]; then
            cp /etc/xdg/openbox/rc.xml "$OPENBOX/rc.xml"
        else
            die "Не найден /etc/xdg/openbox/rc.xml — установите openbox."
        fi
    fi

    python3 - "$OPENBOX/rc.xml" "$CLI_CMD" <<'PY'
import json
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
cli = sys.argv[2]
text = path.read_text(encoding="utf-8")

# --- тема и расположение кнопок: закрыть, свернуть, развернуть, заголовок
theme = re.search(r"<theme>.*?</theme>", text, re.S)
if theme:
    block = theme.group(0)
    block = re.sub(r"<name>.*?</name>", "<name>AppleDock</name>", block, count=1, flags=re.S)
    if "<titleLayout>" in block:
        block = re.sub(r"<titleLayout>.*?</titleLayout>", "<titleLayout>CIML</titleLayout>", block, flags=re.S)
    else:
        block = block.replace("</name>", "</name>\n    <titleLayout>CIML</titleLayout>", 1)
    text = text[: theme.start()] + block + text[theme.end():]
else:
    text = text.replace(
        "</openbox_config>",
        "  <theme>\n    <name>AppleDock</name>\n    <titleLayout>CIML</titleLayout>\n  </theme>\n</openbox_config>",
        1,
    )

# --- горячие клавиши (Openbox обрабатывает их глобально)
all_layout_keys = [
    "A-Shift_L", "A-Shift_R", "S-Alt_L", "S-Alt_R",
    "W-Shift_L", "W-Shift_R", "C-Shift_L", "C-Shift_R",
    "S-Control_L", "S-Control_R", "Caps_Lock",
]
action_keys = {
    "alt_shift": ["A-Shift_L", "A-Shift_R", "S-Alt_L", "S-Alt_R"],
    "super_shift": ["W-Shift_L", "W-Shift_R"],
    "ctrl_shift": ["C-Shift_L", "C-Shift_R", "S-Control_L", "S-Control_R"],
    "caps": ["Caps_Lock"],
    "click": [],
}
try:
    saved = json.loads((Path.home() / ".config/appledock/config.json").read_text(encoding="utf-8"))
except Exception:
    saved = {}
switch_action = saved.get("layout_switch", "alt_shift")
if switch_action not in action_keys:
    switch_action = "alt_shift"
# Сначала вычищаем все возможные привязки смены раскладки.
for key in all_layout_keys:
    text = re.sub(
        r'\n\s*<keybind key="%s">.*?</keybind>' % re.escape(key),
        "", text, count=1, flags=re.S,
    )
keys = [
    ("XF86AudioRaiseVolume", f"{cli} volume up"),
    ("XF86AudioLowerVolume", f"{cli} volume down"),
    ("XF86AudioMute", f"{cli} volume mute"),
    ("XF86MonBrightnessUp", f"{cli} brightness up"),
    ("XF86MonBrightnessDown", f"{cli} brightness down"),
    ("W-space", f"{cli} spotlight"),
    ("Super_L", f"{cli} applications"),
    ("Super_R", f"{cli} applications"),
] + [(key, f"{cli} layout") for key in action_keys[switch_action]]
bindings = []
for key, command in keys:
    text = re.sub(
        r'\n\s*<keybind key="%s">.*?</keybind>' % re.escape(key),
        "", text, count=1, flags=re.S,
    )
    bindings.append(
        '    <keybind key="%s">\n'
        '      <action name="Execute">\n'
        '        <command>%s</command>\n'
        '      </action>\n'
        '    </keybind>' % (key, command)
    )
if bindings and "</keyboard>" in text:
    text = text.replace("</keyboard>", "\n".join(bindings) + "\n  </keyboard>", 1)

# --- правила для окон AppleDock
if 'class="appledock"' not in text and "</applications>" in text:
    rule = (
        '    <application name="appledock" class="appledock" type="dock">\n'
        '      <decor>no</decor>\n'
        '      <layer>above</layer>\n'
        '      <focus>no</focus>\n'
        '      <skip_taskbar>yes</skip_taskbar>\n'
        '      <skip_pager>yes</skip_pager>\n'
        '    </application>\n'
    )
    text = text.replace("</applications>", rule + "  </applications>", 1)

path.write_text(text, encoding="utf-8")
PY
    ok "rc.xml обновлён"

    local theme_dir="$HOME/.themes/AppleDock/openbox-3"
    mkdir -p "$theme_dir"
    python3 - "$theme_dir" <<'PY'
import sys
from pathlib import Path

target = Path(sys.argv[1])
size = 12

def circle_xbm(name: str) -> str:
    rows = []
    radius2 = (size / 2.0 - 0.6) ** 2
    for y in range(size):
        bits = [0] * ((size + 7) // 8)
        for x in range(size):
            dx = x - (size - 1) / 2.0
            dy = y - (size - 1) / 2.0
            if dx * dx + dy * dy <= radius2:
                bits[x // 8] |= 1 << (x % 8)
        rows.extend(bits)
    body = ",\n    ".join("0x%02x" % byte for byte in rows)
    return (
        "#define %s_width %d\n#define %s_height %d\n"
        "static unsigned char %s_bits[] = {\n    %s };\n"
    ) % (name, size, name, size, name, body)

for button in ("close", "iconify", "max"):
    (target / f"{button}.xbm").write_text(circle_xbm(button), encoding="utf-8")

themerc = """# AppleDock — macOS 27 traffic lights
border.width: 0
padding.width: 9
padding.height: 7
window.handle.width: 0
window.client.padding.width: 0
window.client.padding.height: 0
*.justify: center

window.active.title.separator.color: #00000000
window.inactive.title.separator.color: #00000000

window.active.title.bg: flat solid
window.active.title.bg.color: #2b2d33
window.active.label.bg: parentrelative
window.active.label.text.color: #eceff6
window.inactive.title.bg: flat solid
window.inactive.title.bg.color: #24262c
window.inactive.label.bg: parentrelative
window.inactive.label.text.color: #8f96a3

window.active.border.color: #00000000
window.inactive.border.color: #00000000
window.active.handle.bg: flat solid
window.active.handle.bg.color: #2b2d33

window.active.button.unpressed.bg: parentrelative
window.active.button.hover.bg: parentrelative
window.active.button.pressed.bg: parentrelative
window.inactive.button.unpressed.bg: parentrelative
window.inactive.button.hover.bg: parentrelative
window.inactive.button.pressed.bg: parentrelative

window.active.button.unpressed.image.color: #c9ced8
window.inactive.button.unpressed.image.color: #5c616b

window.active.button.close.unpressed.image.color: #ff5f57
window.active.button.close.hover.image.color: #ff837c
window.active.button.close.pressed.image.color: #d94b43
window.inactive.button.close.unpressed.image.color: #7a5553

window.active.button.iconify.unpressed.image.color: #febc2e
window.active.button.iconify.hover.image.color: #ffd166
window.active.button.iconify.pressed.image.color: #d9a125
window.inactive.button.iconify.unpressed.image.color: #7a6d4d

window.active.button.max.unpressed.image.color: #28c840
window.active.button.max.hover.image.color: #63dd72
window.active.button.max.pressed.image.color: #1fa832
window.inactive.button.max.unpressed.image.color: #4d6b52

menu.items.bg: flat solid
menu.items.bg.color: #2b2d33
menu.items.text.color: #eceff6
menu.items.disabled.text.color: #7c828d
menu.items.active.bg: flat solid
menu.items.active.bg.color: #0a84ff
menu.items.active.text.color: #ffffff
menu.separator.color: #4a4d55
menu.border.color: #3a3d44
menu.border.width: 1
"""
(target / "themerc").write_text(themerc, encoding="utf-8")
PY
    ok "Тема AppleDock для Openbox установлена"
}

# ---------------------------------------------------------------------------
#  LXQt, GTK, темы, шрифты, автозапуск
# ---------------------------------------------------------------------------

configure_lxqt() {
    msg "Интеграция с LXQt, темами и автозапуском"
    mkdir -p "$LXQT" "$AUTOSTART" "$HOME/.config/gtk-3.0" "$HOME/.config/gtk-4.0"

    local icon_theme="WhiteSur-dark" cursor_theme="WhiteSur-cursors" gtk_theme="WhiteSur-Dark" candidate
    for candidate in MacTahoe-light MacTahoe MacTahoe-dark WhiteSur-dark WhiteSur macOS-27-dark Papirus-Dark hicolor; do
        if [[ -d "/usr/share/icons/$candidate" || -d "$HOME/.local/share/icons/$candidate" ]]; then
            icon_theme="$candidate"; break
        fi
    done
    for candidate in MacTahoe-cursors MacTahoe-dark-cursors WhiteSur-cursors mcmojave-cursors macOS-cursors Adwaita; do
        if [[ -d "/usr/share/icons/$candidate" || -d "$HOME/.local/share/icons/$candidate" || -d "$HOME/.icons/$candidate" ]]; then
            cursor_theme="$candidate"; break
        fi
    done
    for candidate in MacTahoe-Light MacTahoe-Dark WhiteSur-Dark WhiteSur-dark Adwaita-dark; do
        if [[ -d "/usr/share/themes/$candidate" || -d "$HOME/.themes/$candidate" ]]; then gtk_theme="$candidate"; break; fi
    done

    python3 - "$LXQT/lxqt.conf" "$icon_theme" <<'PY'
import sys
from pathlib import Path

path = Path(sys.argv[1])
icon = sys.argv[2]
lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
out, in_general, done = [], False, False
for line in lines:
    stripped = line.strip()
    if stripped.startswith("[") and stripped.endswith("]"):
        if in_general and not done:
            out.append("icon_theme=" + icon)
            done = True
        in_general = stripped == "[General]"
        out.append(line)
        continue
    if in_general and stripped.startswith("icon_theme="):
        out.append("icon_theme=" + icon)
        done = True
        continue
    out.append(line)
if not done:
    if "[General]" not in out:
        out.insert(0, "[General]")
    out.append("icon_theme=" + icon)
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text("\n".join(out) + "\n", encoding="utf-8")
PY

    cat > "$HOME/.config/gtk-3.0/settings.ini" <<EOF
[Settings]
gtk-theme-name=$gtk_theme
gtk-icon-theme-name=$icon_theme
gtk-font-name=Inter 10
gtk-cursor-theme-name=$cursor_theme
gtk-application-prefer-dark-theme=1
gtk-modules=appmenu-gtk-module
EOF
    cp "$HOME/.config/gtk-3.0/settings.ini" "$HOME/.config/gtk-4.0/settings.ini" 2>/dev/null || true

    mkdir -p "$HOME/.icons/default"
    cat > "$HOME/.icons/default/index.theme" <<EOF
[Icon Theme]
Name=Default
Inherits=$cursor_theme
EOF

    mkdir -p "$HOME/.config/fontconfig"
    cat > "$HOME/.config/fontconfig/fonts.conf" <<'EOF'
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
<fontconfig>
  <alias binding="same"><family>SF Pro Display</family><prefer><family>Inter</family></prefer></alias>
  <alias binding="same"><family>SF Pro Text</family><prefer><family>Inter</family></prefer></alias>
  <alias binding="same"><family>SF Pro</family><prefer><family>Inter</family></prefer></alias>
  <alias><family>sans-serif</family><prefer><family>Inter</family><family>Noto Sans</family></prefer></alias>
</fontconfig>
EOF
    have fc-cache && fc-cache -f >/dev/null 2>&1 || true

    # --- панель LXQt отключается: её место занимает строка меню AppleDock
    cat > "$AUTOSTART/lxqt-panel.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=LXQt Panel (disabled by AppleDock)
Exec=lxqt-panel
Hidden=true
X-AppleDock-Disabled=true
EOF

    cat > "$AUTOSTART/appledock.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=AppleDock
Comment=macOS 27 Liquid Glass dock and menu bar
Exec=$CLI_CMD start
Icon=appledock
Terminal=false
Categories=Utility;
X-GNOME-Autostart-enabled=true
X-LXQt-Need-Tray=false
EOF

    cat > "$AUTOSTART/picom.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Picom (AppleDock Liquid Glass)
Comment=Compositor for AppleDock glass (no background blur)
Exec=sh -c "pgrep -x picom >/dev/null || exec picom --config $PICOM --daemon"
Terminal=false
X-GNOME-Autostart-enabled=true
EOF

    mkdir -p "$HOME/.local/share/applications"
    cat > "$HOME/.local/share/applications/appledock-settings.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=AppleDock Settings
Comment=Liquid Glass density, icons and behavior
Exec=$CLI_CMD settings
Icon=appledock
Terminal=false
Categories=Settings;
EOF

    # --- иконка приложения
    local icon_dir="$HOME/.local/share/icons/hicolor/scalable/apps"
    mkdir -p "$icon_dir"
    cat > "$icon_dir/appledock.svg" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#7ec8ff"/>
      <stop offset="0.5" stop-color="#3f8ef7"/>
      <stop offset="1" stop-color="#1f5fd0"/>
    </linearGradient>
  </defs>
  <rect x="4" y="4" width="120" height="120" rx="28" fill="url(#g)"/>
  <rect x="5" y="5" width="118" height="118" rx="27" fill="none" stroke="#ffffff" stroke-opacity="0.55"/>
  <g fill="#ffffff">
    <circle cx="40" cy="82" r="9"/>
    <circle cx="64" cy="82" r="9"/>
    <circle cx="88" cy="82" r="9"/>
  </g>
  <rect x="26" y="70" width="76" height="26" rx="13" fill="#ffffff" fill-opacity="0.18"/>
</svg>
EOF

    # --- окружение GTK-модуля глобального меню
    mkdir -p "$HOME/.config/environment.d"
    cat > "$HOME/.config/environment.d/90-appledock.conf" <<'EOF'
GTK_MODULES=appmenu-gtk-module
EOF
    if [[ -f "$HOME/.xprofile" ]]; then
        if ! grep -q "AppleDock environment" "$HOME/.xprofile"; then
            cat >> "$HOME/.xprofile" <<'EOF'

# AppleDock environment
export GTK_MODULES="${GTK_MODULES:+$GTK_MODULES:}appmenu-gtk-module"
EOF
        fi
    else
        cat > "$HOME/.xprofile" <<'EOF'
# AppleDock environment
export GTK_MODULES="${GTK_MODULES:+$GTK_MODULES:}appmenu-gtk-module"
EOF
    fi

    # --- горячие клавиши LXQt: отключаем дубли XF86 (их обрабатывает Openbox)
    local shortcuts="$LXQT/globalkeyshortcuts.conf"
    if [[ -f "$shortcuts" ]]; then
        python3 - "$shortcuts" <<'PY'
import sys
from pathlib import Path

MEDIA = {
    "XF86AudioRaiseVolume",
    "XF86AudioLowerVolume",
    "XF86AudioMute",
    "XF86MonBrightnessUp",
    "XF86MonBrightnessDown",
}
path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8")

lines = text.splitlines()
current: list[str] = []
current_key = ""
current_is_media = False
output: list[str] = []


def flush() -> None:
    global current
    if not current:
        return
    if current_is_media:
        replaced = False
        for index, line in enumerate(current):
            if line.strip().startswith("Enabled="):
                indent = line[: len(line) - len(line.lstrip())]
                current[index] = indent + "Enabled=false"
                replaced = True
        if not replaced:
            current.append("Enabled=false")
    output.extend(current)
    current = []


for line in lines:
    if line.lstrip().startswith("[") and line.rstrip().endswith("]"):
        flush()
        current_key = line.strip()[1:-1]
        current_is_media = False
        current = [line]
        continue
    current.append(line)
    stripped = line.strip()
    if stripped.startswith("Key="):
        value = stripped.split("=", 1)[1].strip()
        if value in MEDIA:
            current_is_media = True
flush()
path.write_text("\n".join(output) + "\n", encoding="utf-8")
PY
        ok "Медиа-клавиши LXQt отключены (обрабатывает Openbox)"
    fi

    ok "Темы: иконки $icon_theme, курсоры $cursor_theme, GTK $gtk_theme"
}

install_session() {
    msg "Установка отдельной X11-сессии AppleDock"
    mkdir -p "$HOME/.local/bin" "$HOME/.local/share/xsessions"
    local src="$SCRIPT_DIR/session"
    local tmp=""
    if [[ ! -f "$src/appledock-session" || ! -f "$src/appledock.desktop" ]]; then
        tmp="$(mktemp -d)"
        if ! extract_embedded "$tmp"; then
            rm -rf "$tmp"
            die "Не удалось распаковать файлы сессии из встроенного архива"
        fi
        src="$tmp/session"
    fi

    sed "s|@HOME@|$HOME|g" "$src/appledock-session" \
        > "$HOME/.local/bin/appledock-session"
    chmod +x "$HOME/.local/bin/appledock-session"
    sed "s|@HOME@|$HOME|g" "$src/appledock.desktop" \
        > "$HOME/.local/share/xsessions/appledock.desktop"

    # SDDM запускает greeter от пользователя sddm и читает только
    # /usr/share/xsessions. Если root доступен без пароля — ставим сразу.
    if [[ "$(id -u)" -eq 0 ]] || sudo -n true 2>/dev/null; then
        as_root install -m 0644 "$src/appledock.desktop" \
            /usr/share/xsessions/appledock.desktop 2>/dev/null || true
        [[ -f /usr/share/xsessions/appledock.desktop ]] && \
            ok "Системный пункт AppleDock установлен в /usr/share/xsessions/"
    else
        warn "SDDM не видит ~/.local/share/xsessions. Чтобы появился пункт AppleDock, выполните:"
        echo "    sudo install -m 0644 $HOME/.local/share/xsessions/appledock.desktop /usr/share/xsessions/appledock.desktop"
    fi

    # Убираем следы прежней схемы, если она была установлена.
    rm -f "$HOME/.local/share/xsessions/weston.desktop" \
          "$HOME/.local/share/wayland-sessions/weston.desktop"
    [[ -z "$tmp" ]] || rm -rf "$tmp"
    ok "Сессия AppleDock доступна в меню SDDM"
}

# ---------------------------------------------------------------------------
#  Запуск
# ---------------------------------------------------------------------------

stop_old_session() {
    msg "Отключение стандартной панели LXQt"
    pkill -x lxqt-panel 2>/dev/null || true
    sleep 0.4
    ok "Панель LXQt остановлена"
}

launch_appledock() {
    msg "Запуск AppleDock"
    local cli="$CLI_CMD"
    if [[ ! -x "$cli" ]]; then cli="appledock"; fi
    if [[ ! -x "$cli" ]] && ! have "$cli"; then
        warn "Команда appledock не найдена"
        return 1
    fi
    "$cli" stop >/dev/null 2>&1 || true
    sleep 0.2
    if "$cli" start; then
        ok "Dock и строка меню запущены"
    else
        warn "Не удалось запустить AppleDock. Журнал: $HOME/.local/state/appledock/"
        return 1
    fi
}

main() {
    trap 'stop_sudo_keepalive' EXIT
    printf '\n%sAppleDock %s — macOS 27 Golden Gate для CachyOS / LXQt%s\n\n' "$MSG_BOLD" "$VERSION" "$MSG_OFF"
    msg "Система: $(. /etc/os-release 2>/dev/null && echo "${PRETTY_NAME:-Arch Linux}") · $(uname -r)"

    backup_configs
    install_dependencies
    install_code
    configure_picom
    configure_openbox
    configure_lxqt
    install_session

    if have openbox; then openbox --reconfigure 2>/dev/null || true; fi
    restart_picom
    stop_old_session

    if [[ "$NO_LAUNCH" -eq 0 ]]; then
        launch_appledock || true
    else
        warn "Автозапуск настроен, запуск пропущен (--no-launch)"
    fi

    printf '\n%sГотово!%s\n\n' "$MSG_GREEN" "$MSG_OFF"
    cat <<EOF
  appledock start | stop | restart | status
  appledock settings      — настройки Liquid Glass
  appledock spotlight     — строка поиска
  appledock doctor        — диагностика

  Журналы:  ~/.local/state/appledock/
  Конфиг:   ~/.config/appledock/config.json
  Бэкап:    $BACKUP (внутри restore.sh)
  Сессия:   выберите «AppleDock» в меню сессий SDDM

  Перезайдите в сессию, чтобы применились шрифты, темы и автозапуск.
EOF
    pkg_installed python-xlib || warn "Установите python-xlib для полноценной работы Dock."
}

main

# ===========================================================================
#  Встроенный архив с исходниками AppleDock (base64 tar.gz)
# ===========================================================================
: <<'APPLEDOCK_PAYLOAD'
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
APPLEDOCK_PAYLOAD
