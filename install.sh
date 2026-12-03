#!/usr/bin/env bash
# Install the Linux app and its token-free, local CPU transcription stack.
set -Eeuo pipefail

# Keep package resolution and runtime checks inside the app's environments.
unset PYTHONPATH PYTHONHOME PYTHONUSERBASE PIP_USER PIP_TARGET PIP_PREFIX PIP_ROOT
export PYTHONNOUSERSITE=1

source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
data_dir="${XDG_DATA_HOME:-$HOME/.local/share}/meeting2txt"
app_dir="$data_dir/app"
gui_env="$data_dir/venv"
speech_env="$data_dir/whisperx-env"
gui_python="$gui_env/bin/python"
speech_python="$speech_env/bin/python"
launcher="$HOME/.local/bin/meeting2txt"
log_file="$data_dir/install.log"

# Pre-4.0.19 updaters unpacked only a subset of the application files.
if [[ -f $source_dir/cli_i18n.sh ]]; then
    source "$source_dir/cli_i18n.sh"
    load_cli_language "$source_dir"
else
    cli_text() { local template=$1; shift; printf "$template" "$@"; }
fi
cli_line() { cli_text "$@"; printf '\n'; }

total_steps=8
completed_steps=0
busy_stage=0

if [[ -t 1 && -z ${NO_COLOR:-} && ${TERM:-} != dumb ]]; then
    green=$'\033[32m'; red=$'\033[31m'; amber=$'\033[33m'
    cyan=$'\033[36m'; muted=$'\033[2m'; reset=$'\033[0m'
else
    green=; red=; amber=; cyan=; muted=; reset=
fi

usage() {
    cli_line 'Aufruf: bash install.sh [--check | --dry-run | --version]'
    cli_line '  --check    installierte Version und Laufzeitumgebungen prüfen'
    cli_line '  --dry-run  geplante Schritte anzeigen'
    cli_line '  --version  Version dieses Installationspakets anzeigen'
}

case "${1:-}" in
    --check) mode=check ;;
    --dry-run) mode=dry_run ;;
    --version) mode=version ;;
    "") mode=install ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
esac

status() {
    local kind=$1 label color
    shift
    case "$kind" in
        ok) label=OK; color=$green ;;
        fail) label=$(cli_text 'FEHLER'); color=$red ;;
        note) label=$(cli_text 'HINWEIS'); color=$amber ;;
    esac
    if [[ $kind == fail ]]; then
        printf '  %s●%s %s · %s\n' "$color" "$reset" "$label" "$(cli_text "$@")" >&2
    else
        printf '  %s●%s %s · %s\n' "$color" "$reset" "$label" "$(cli_text "$@")"
    fi
}

read_app_version() {
    local file=$1/speaker_names.py version
    [[ -r $file ]] || return 1
    version=$(sed -nE 's/^VERSION = "([0-9]+\.[0-9]+\.[0-9]+)"$/\1/p' "$file")
    [[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || return 1
    printf '%s\n' "$version"
}

stage_done() {
    printf '%s[%d/%d]%s %s●%s OK · %s\n' "$cyan" "$((completed_steps + 1))" "$total_steps" "$reset" "$green" "$reset" "$1"
    printf 'OK · %s\n' "$1" >> "$log_file"
    completed_steps=$((completed_steps + 1))
}

stage_failed() {
    local retry_path=$source_dir/install.sh
    printf '%s[%d/%d]%s %s●%s %s · %s\n' "$cyan" "$((completed_steps + 1))" "$total_steps" "$reset" "$red" "$reset" "$(cli_text 'FEHLER')" "$1" >&2
    cli_line 'FEHLER · %s fehlgeschlagen.' "$1" >> "$log_file"
    if ((busy_stage)) && [[ -s $log_file ]]; then
        cli_line '  Letzte Meldungen aus %s:' "$log_file" >&2
        tail -n 25 "$log_file" >&2
    fi
    cli_line '  Erneuter Versuch: bash %q' "$retry_path" >&2
}

run_stage() {
    local title result
    title=$(cli_text "$1")
    busy_stage=0
    shift
    printf '\n[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$title" >> "$log_file"
    if "$@" > >(tee -a "$log_file") 2> >(tee -a "$log_file" >&2); then
        stage_done "$title"
    else
        result=$?
        stage_failed "$title"
        return "$result"
    fi
}

run_busy_stage() {
    local title result
    title=$(cli_text "$1")
    busy_stage=1
    shift
    printf '\n[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$title" >> "$log_file"
    if "$@" >> "$log_file" 2>&1; then
        stage_done "$title"
    else
        result=$?
        stage_failed "$title"
        return "$result"
    fi
}

system_tools() {
    local missing=() tool
    for tool in python3 ffmpeg ffplay ffprobe pactl; do
        command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
    done
    if ((${#missing[@]})); then
        cli_line 'Fehlende Systemprogramme: %s' "${missing[*]}"
        return 1
    fi
}

install_system_packages() {
    local packages=()
    if command -v apt-get >/dev/null 2>&1; then
        packages=(python3 python3-venv ffmpeg pulseaudio-utils)
        sudo apt-get update || return
        sudo apt-get install -y "${packages[@]}" || return
    elif command -v dnf >/dev/null 2>&1; then
        packages=(python3 python3-pip ffmpeg pulseaudio-utils)
        sudo dnf install -y "${packages[@]}" || return
    elif command -v pacman >/dev/null 2>&1; then
        packages=(python ffmpeg libpulse)
        sudo pacman -S --needed --noconfirm "${packages[@]}" || return
    else
        cli_line 'Bitte python3, venv, ffmpeg, ffplay, ffprobe und pactl mit dem Paketmanager installieren.' >&2
        return 1
    fi
}

ensure_system() {
    if ! system_tools; then
        status note 'Fehlende Systempakete werden installiert. Dafür kann sudo fragen.'
        install_system_packages || return
        system_tools || return
    fi
}

check_ffmpeg() {
    local encoder encoders devices
    if ! encoders=$(ffmpeg -hide_banner -encoders 2>&1); then
        cli_line 'FFmpeg konnte die Encoder nicht auflisten: %s' "$encoders" >&2
        return 1
    fi
    for encoder in libopus flac libmp3lame libvorbis; do
        if ! grep -Eq "^[[:space:]]*A[^[:space:]]*[[:space:]]+$encoder([[:space:]]|$)" \
            <<< "$encoders"; then
            cli_line 'FFmpeg benötigt den Encoder %s.' "$encoder" >&2
            return 1
        fi
    done
    if ! devices=$(ffmpeg -hide_banner -devices 2>&1); then
        cli_line 'FFmpeg konnte die Eingabegeräte nicht auflisten: %s' "$devices" >&2
        return 1
    fi
    if ! grep -Eq '^[[:space:]]*DE[[:space:]]+pulse([[:space:]]|$)' \
        <<< "$devices"; then
        cli_line 'FFmpeg benötigt PulseAudio-Eingabe (libpulse).' >&2
        return 1
    fi
}

repair_ffmpeg() {
    local issue
    if issue=$(check_ffmpeg 2>&1); then
        return 0
    fi
    status note '%s' "$issue"
    status note 'Das passende FFmpeg-Paket wird nachinstalliert. Dafür kann sudo fragen.'
    if command -v apt-get >/dev/null 2>&1; then
        sudo apt-get update || return
        sudo apt-get install -y ffmpeg libavcodec-extra || return
    elif command -v dnf >/dev/null 2>&1; then
        sudo dnf install -y ffmpeg || return
    elif command -v pacman >/dev/null 2>&1; then
        sudo pacman -S --noconfirm ffmpeg libpulse || return
    else
        cli_line 'Für diese Distribution ist keine automatische FFmpeg-Reparatur bekannt.' >&2
        return 1
    fi
    if ! check_ffmpeg; then
        cli_line 'Das FFmpeg-Paket dieser Distribution enthält weiterhin nicht alle benötigten Funktionen.' >&2
        return 1
    fi
}

python_command() {
    local candidate path version found=0
    path="$data_dir/python-bin/python3.12"
    if [[ -x $path ]] && "$path" -c 'import sys; assert (3, 10) <= sys.version_info[:2] < (3, 14)' 2>/dev/null; then
        printf '%s\n' "$path"
        return 0
    fi
    for candidate in python3.12 python3.13 python3.11 python3.10 python3; do
        if path=$(command -v "$candidate" 2>/dev/null); then
            if "$path" -c 'import sys; assert (3, 10) <= sys.version_info[:2] < (3, 14)' 2>/dev/null; then
                printf '%s\n' "$path"
                return 0
            fi
        fi
    done
    cli_line 'Kein geeignetes Python gefunden (benötigt: 3.10 bis 3.13).' >&2
    cli_line 'Gefundene Interpreter im PATH:' >&2
    for candidate in python3.13 python3.12 python3.11 python3.10 python3; do
        if path=$(command -v "$candidate" 2>/dev/null); then
            found=1
            version=$("$path" --version 2>&1) || version=$(cli_text 'Start fehlgeschlagen: %s' "$version")
            printf '  %-12s %s · %s\n' "$candidate" "$path" "$version" >&2
        fi
    done
    ((found)) || cli_line '  Kein python3-Befehl gefunden.' >&2
    if [[ -r /etc/os-release ]]; then
        ( . /etc/os-release; printf 'Distribution: %s %s\n' "${ID:-$(cli_text 'unbekannt')}" "${VERSION_ID:-}" ) >&2
    fi
    cli_line 'Zur Prüfung auf dieser VM: command -v python3; python3 --version; cat /etc/os-release' >&2
    return 1
}

install_managed_python() {
    local uv="$data_dir/uv-bin/uv" installer
    status note 'Python 3.12 wird im Benutzerverzeichnis installiert; das System-Python bleibt unverändert.'
    mkdir -p "$data_dir/uv-bin" "$data_dir/python" "$data_dir/python-bin" || return
    if [[ ! -x $uv ]]; then
        installer=$(mktemp) || return
        if command -v curl >/dev/null 2>&1; then
            curl -fLsS --retry 3 https://astral.sh/uv/0.13.10/install.sh -o "$installer" || { rm -f "$installer"; return 1; }
        elif command -v wget >/dev/null 2>&1; then
            wget -q --tries=3 -O "$installer" https://astral.sh/uv/0.13.10/install.sh || { rm -f "$installer"; return 1; }
        else
            cli_line 'Für die automatische Python-Installation wird curl oder wget benötigt.' >&2
            return 1
        fi
        if ! UV_UNMANAGED_INSTALL="$data_dir/uv-bin" sh "$installer"; then
            rm -f "$installer"
            return 1
        fi
        rm -f "$installer"
    fi
    UV_PYTHON_INSTALL_DIR="$data_dir/python" UV_PYTHON_BIN_DIR="$data_dir/python-bin" \
        "$uv" python install 3.12 || return
    python=$(python_command 2>/dev/null) || {
        cli_line 'Das verwaltete Python 3.12 wurde nicht gefunden.' >&2
        return 1
    }
}

ensure_python() {
    local candidate diagnostic
    if python=$(python_command 2>/dev/null); then
        return 0
    fi
    status note 'Ein passendes Python wird über den Paketmanager gesucht. Dafür kann sudo fragen.'
    if command -v apt-get >/dev/null 2>&1 && command -v apt-cache >/dev/null 2>&1; then
        sudo apt-get update || return
        for candidate in python3.12 python3.13 python3.11 python3.10; do
            if apt-cache show "$candidate" >/dev/null 2>&1 &&
               apt-cache show "$candidate-venv" >/dev/null 2>&1; then
                if sudo apt-get install -y "$candidate" "$candidate-venv"; then
                    python=$(python_command 2>/dev/null) && return 0
                fi
            fi
        done
    elif command -v dnf >/dev/null 2>&1; then
        for candidate in python3.12 python3.13 python3.11 python3.10; do
            if dnf info "$candidate" >/dev/null 2>&1 &&
               sudo dnf install -y "$candidate"; then
                python=$(python_command 2>/dev/null) && return 0
            fi
        done
    fi
    if diagnostic=$(python_command 2>&1); then
        python=$diagnostic
        return 0
    fi
    if install_managed_python; then return 0; fi
    printf '%s\n' "$diagnostic" >&2
    cli_line 'Auch die automatische Installation von Python 3.12 ist fehlgeschlagen.' >&2
    return 1
}

verify_prerequisites() {
    repair_ffmpeg || return
    ensure_python || return
    status ok 'Python: %s' "$("$python" --version)"
}

prepare_app() {
    local resources=$source_dir archive url name
    stage_dir=$(mktemp -d "$data_dir/.update-XXXXXXXX") || return
    staged_app="$stage_dir/app"
    mkdir -- "$staged_app" || return
    # Older updaters extracted only top-level program files and the German manual.
    # Recover the missing resources together from this exact version's release.
    if [[ ! -s $resources/locales/en/language.json ]]; then
        resources="$stage_dir/resources"
        archive="$stage_dir/resources.tar.gz"
        url="https://github.com/g3orgs/meeting2txt/releases/download/v$app_version/meeting2txt-$app_version.tar.gz"
        status note 'Ergänze Programmressourcen aus dem GitHub-Release v%s.' "$app_version"
        if command -v curl >/dev/null 2>&1; then
            curl -fLSs --max-time 60 "$url" -o "$archive" || return
        else
            wget -q --timeout=60 -O "$archive" "$url" || return
        fi
        mkdir -- "$resources" || return
        (cd -- "$source_dir" && "$python" - "$archive" "$resources" "$app_version" <<'PY_RESOURCES'
from pathlib import Path
import sys
from app_update import extract_app

archive, destination, version = sys.argv[1:]
with Path(archive).open("rb") as stream:
    payload = stream.read(16_000_001)
if len(payload) > 16_000_000:
    sys.exit(1)
extract_app(payload, Path(destination), f"meeting2txt-{version}")
PY_RESOURCES
        ) || return
        [[ $(read_app_version "$resources") == "$app_version" ]] || return 1
        source "$resources/cli_i18n.sh" || return
        load_cli_language "$resources" || return
    fi
    cp -- "$source_dir"/*.py "$source_dir"/*.svg "$source_dir/requirements.txt" \
       "$source_dir/start.sh" "$source_dir/install.sh" "$source_dir/uninstall.sh" "$staged_app/" || return
    cp -- "$resources"/{cli_i18n.sh,LICENSE,THIRD_PARTY_NOTICES.md,README.md,ANLEITUNG.md} \
       "$resources"/MANUAL.*.md "$staged_app/" || return
    mkdir -- "$staged_app/docs" || return
    cp -- "$resources/docs/"{hauptfenster,main-window-en}.png "$staged_app/docs/" || return
    cp -R -- "$resources/locales" "$staged_app/" || return
    for name in MANUAL.en.md locales/en/language.json locales/en/installer.tsv; do
        [[ -s $staged_app/$name ]] || return 1
    done
    chmod +x "$staged_app/start.sh" "$staged_app/install.sh" "$staged_app/uninstall.sh"
}

cleanup_installation() {
    if [[ -n $stage_dir ]]; then
        if [[ -e $stage_dir/previous || -L $stage_dir/previous ]] &&
           [[ ! -e $app_dir && ! -L $app_dir ]]; then
            if ! mv -T -- "$stage_dir/previous" "$app_dir"; then
                status fail 'Vorherige Programmdateien liegen unter %s.' "$stage_dir/previous"
                return
            fi
        fi
        rm -rf -- "$stage_dir"
    fi
}

create_environments() {
    local environment config
    for environment in "$gui_env" "$speech_env"; do
        config="$environment/pyvenv.cfg"
        if [[ -f $config ]] && grep -iqE '^include-system-site-packages[[:space:]]*=[[:space:]]*true[[:space:]]*$' "$config"; then
            status note 'Globale Python-Pakete werden für %s ausgeblendet.' "$environment"
            sed -i -E 's/^include-system-site-packages[[:space:]]*=[[:space:]]*true[[:space:]]*$/include-system-site-packages = false/I' "$config" || return
        fi
    done
    if [[ $python == "$data_dir/python-bin/"* ]]; then
        local uv="$data_dir/uv-bin/uv"
        if [[ ! -x $gui_python ]]; then
            UV_PYTHON_INSTALL_DIR="$data_dir/python" "$uv" venv --seed --python "$python" "$gui_env" || return
        fi
        if [[ ! -x $speech_python ]]; then
            UV_PYTHON_INSTALL_DIR="$data_dir/python" "$uv" venv --seed --python "$python" "$speech_env" || return
        fi
        return 0
    fi
    if [[ ! -x $gui_python ]]; then
        if ! "$python" -m venv "$gui_env"; then
            status note 'Python-venv fehlt; Systempakete werden ergänzt.'
            install_system_packages || return
            "$python" -m venv "$gui_env" || return
        fi
    fi
    if [[ ! -x $speech_python ]]; then
        "$python" -m venv "$speech_env" || return
    fi
}

gui_check() {
    if [[ ! -x $gui_python ]]; then
        cli_line 'GUI-Umgebung fehlt: %s' "$gui_python"
        return 1
    fi
    "$gui_python" -c 'import PySide6.QtWidgets'
}

speech_check() {
    local program_dir=${1:-$app_dir}
    if [[ ! -x $speech_python ]]; then
        cli_line 'WhisperX-Umgebung fehlt: %s' "$speech_python"
        return 1
    fi
    if [[ ! -f $program_dir/prepare_models.py ]]; then
        cli_line 'Modellprüfung fehlt: %s' "$program_dir/prepare_models.py"
        return 1
    fi
    "$speech_python" "$program_dir/prepare_models.py" --runtime-check
}

check_item() {
    local title=$1 result
    shift
    if result=$("$@" 2>&1); then
        status ok "$title"
        if [[ $title == "WhisperX-Laufzeitumgebung" && -n $result ]]; then
            printf '    %s\n' "$result"
        fi
    else
        status fail '%s: %s' "$(cli_text "$title")" "${result:-$(cli_text 'fehlt')}"
        return 1
    fi
}

check_installation() {
    local program_dir=${1:-$app_dir} errors=0 installed_version version_label
    version_label=$(cli_text 'Installierte Version')
    [[ $program_dir != "$app_dir" ]] && version_label=$(cli_text 'Vorbereitete Version')
    if ! installed_version=$(read_app_version "$program_dir"); then
        status fail '%s nicht lesbar. Paketversion: %s.' "$version_label" "$app_version"
        errors=$((errors + 1))
    elif [[ $installed_version != "$app_version" ]]; then
        status fail '%s: %s. Paketversion: %s.' "$version_label" "$installed_version" "$app_version"
        errors=$((errors + 1))
    else
        status ok '%s: %s' "$version_label" "$installed_version"
    fi
    check_item "Systemprogramme" system_tools || errors=$((errors + 1))
    check_item "FFmpeg-Formate und PulseAudio-Eingabe" check_ffmpeg || errors=$((errors + 1))
    check_item "Python 3.10–3.13" python_command || errors=$((errors + 1))
    check_item "PySide6-Oberfläche" gui_check || errors=$((errors + 1))
    check_item "WhisperX-Laufzeitumgebung" speech_check "$program_dir" || errors=$((errors + 1))
    if [[ $program_dir == "$app_dir" ]]; then
        if [[ -L $launcher && $(readlink -- "$launcher") == "$app_dir/start.sh" ]]; then
            status ok 'Startbefehl %s' "$launcher"
        else
            status fail 'Startbefehl fehlt: %s' "$launcher"
            errors=$((errors + 1))
        fi
    fi
    if pactl info >/dev/null 2>&1; then
        status ok 'Audiositzung erreichbar'
    else
        status note 'Audiositzung derzeit nicht erreichbar; nach der Anmeldung prüfen.'
    fi
    ((errors == 0))
}

register_desktop_entry() {
    local applications desktop temporary exec_path icon_path
    applications="$(dirname "$data_dir")/applications"
    desktop="$applications/io.github.g3orgs.meeting2txt.desktop"
    mkdir -p -- "$applications" || return
    temporary=$(mktemp "$applications/.meeting2txt-XXXXXXXX") || return
    # Quote Exec as one argument and escape it again for the desktop-entry string format.
    exec_path=$(printf '%s' "$launcher" | sed -e 's/[\\"$`]/\\&/g' -e 's/%/%%/g' -e 's/\\/\\\\/g')
    icon_path=$(printf '%s' "$app_dir/meeting2txt.svg" | sed 's/\\/\\\\/g')
    if ! printf '[Desktop Entry]\nType=Application\nName=meeting2txt\nExec="%s"\nIcon=%s\nTerminal=false\nCategories=AudioVideo;Audio;\nStartupWMClass=meeting2txt\n' \
            "$exec_path" "$icon_path" > "$temporary" ||
        ! chmod 644 "$temporary" || ! mv -fT -- "$temporary" "$desktop"; then
        rm -f -- "$temporary"
        return 1
    fi
}

finish_installation() {
    if [[ -e $launcher && ! -L $launcher ]]; then
        cli_line 'Startdatei %s existiert bereits; sie wird nicht überschrieben.' "$launcher" >&2
        return 1
    fi
    if [[ -L $launcher && $(readlink -- "$launcher") != "$app_dir/start.sh" ]]; then
        cli_line 'Startlink %s gehört zu einem anderen Programm.' "$launcher" >&2
        return 1
    fi
    check_installation "$staged_app" || return
    mkdir -p "$(dirname "$launcher")" || return
    if [[ ! -L $launcher ]]; then
        ln -s "$app_dir/start.sh" "$launcher" || return
    fi
    if [[ -e $app_dir || -L $app_dir ]]; then
        mv -T -- "$app_dir" "$stage_dir/previous" || return
    fi
    mv -T -- "$staged_app" "$app_dir" || return
    if ! register_desktop_entry; then
        status note 'Desktop-Menüeintrag konnte nicht angelegt werden.'
    fi
    status ok 'Installierte Version: %s' "$app_version"
}

if ! app_version=$(read_app_version "$source_dir"); then
    status fail 'Paketversion fehlt oder ist ungültig. Bitte das vollständige Projektarchiv entpacken.'
    exit 1
fi

if [[ $mode == version ]]; then
    printf 'meeting2txt %s\n' "$app_version"
    exit 0
fi

cli_line '\n%smeeting2txt %s · Einrichtung%s' "$cyan" "$app_version" "$reset"
cli_line 'Ziel: %s' "$data_dir"

if [[ $(uname -s) != Linux || $(uname -m) != x86_64 ]]; then
    status fail 'Dieser Installer unterstützt zunächst Linux auf x86_64.'
    exit 1
fi

if [[ $mode == check ]]; then
    check_installation
    exit
fi
if [[ $mode == dry_run ]]; then
    local_step=0
    for title in "Systemprogramme prüfen" "Audio und Python prüfen" \
        "Programmdateien vorbereiten" "Python-Umgebungen erstellen" \
        "PySide6 installieren" "PyTorch CPU installieren" \
        "WhisperX installieren" "Start und Diagnose"; do
        local_step=$((local_step + 1))
        printf '  [%d/%d] %s\n' "$local_step" "$total_steps" "$(cli_text "$title")"
    done
    status note 'Sprechererkennung ist optional; kein Token wird abgefragt.'
    exit
fi

if [[ $EUID -eq 0 ]]; then
    status fail 'Bitte als normaler Benutzer starten; nur Systempakete benötigen sudo.'
    exit 1
fi
if [[ ! -f $source_dir/meeting2txt.py || ! -f $source_dir/prepare_models.py ]]; then
    status fail 'install.sh muss aus dem vollständigen Projektarchiv gestartet werden.'
    exit 1
fi

mkdir -p "$data_dir"
exec 9>"$data_dir/install.lock"
if ! flock -n 9; then
    status fail 'Eine Einrichtung läuft bereits.'
    exit 1
fi
stage_dir=
trap cleanup_installation EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
cli_line '\n[%s] meeting2txt %s · Installation gestartet; Quelle: %s' \
    "$(date '+%Y-%m-%d %H:%M:%S')" "$app_version" "$source_dir" >> "$log_file"
cli_line 'Ausführliche Meldungen: %s' "$log_file"
run_stage "Systemprogramme prüfen" ensure_system
run_stage "Audio und Python prüfen" verify_prerequisites
run_stage "Programmdateien vorbereiten" prepare_app
run_stage "Python-Umgebungen erstellen" create_environments
run_busy_stage "PySide6 installieren" "$gui_python" -m pip install -r "$staged_app/requirements.txt"
run_busy_stage "PyTorch CPU installieren" "$speech_python" -m pip install \
    --index-url https://download.pytorch.org/whl/cpu \
    torch==2.8.0 torchaudio==2.8.0 torchvision==0.23.0
run_busy_stage "WhisperX installieren" "$speech_python" -m pip install \
    whisperx==3.8.6 transformers==4.57.6 tokenizers==0.22.1
run_stage "Start und Diagnose" finish_installation
cli_line '\n%sFertig. meeting2txt %s.%s Start: %s' "$green" "$app_version" "$reset" "$launcher"
status note 'Beim ersten Start können die Basismodelle heruntergeladen werden.'
