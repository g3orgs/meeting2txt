#!/usr/bin/env bash
# Remove this user's meeting2txt installation and its specific model caches.
set -euo pipefail

data_dir="${XDG_DATA_HOME:-$HOME/.local/share}/meeting2txt"
config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/meeting2txt"
cache_home="${XDG_CACHE_HOME:-$HOME/.cache}"
hf_hub="${HF_HUB_CACHE:-${HF_HOME:-$cache_home/huggingface}/hub}"
torch_home="${TORCH_HOME:-$cache_home/torch}"
launcher="$HOME/.local/bin/meeting2txt"
launcher_target="$data_dir/app/start.sh"
keep_models=0
confirmed=0
dry_run=0

configured_hf_hub() {
    local settings_file="$config_dir/recorder.conf"
    [[ -f $settings_file ]] || return 0
    awk '
        /^\[models\]$/ { in_models=1; next }
        /^\[/ { in_models=0 }
        in_models && /^hf_hub_cache=/ { sub(/^hf_hub_cache=/, ""); print; exit }
    ' "$settings_file"
}

usage() {
    printf '%s\n' "Aufruf: bash uninstall.sh [--dry-run] [--keep-models] [--yes]" \
        "  --dry-run      nur anzeigen, was gelöscht würde" \
        "  --keep-models  gemeinsam genutzte Modellcaches behalten" \
        "  --yes          Bestätigungsfrage überspringen"
}

for option in "$@"; do
    case "$option" in
        --dry-run) dry_run=1 ;;
        --keep-models) keep_models=1 ;;
        --yes) confirmed=1 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done

if [[ -t 1 && -z ${NO_COLOR:-} && ${TERM:-} != dumb ]]; then
    green=$'\033[32m'; amber=$'\033[33m'; reset=$'\033[0m'
else
    green=; amber=; reset=
fi

targets=("$data_dir" "$config_dir/recorder.conf" "$config_dir/openai-api-key"
         "$(dirname "$data_dir")/applications/io.github.g3orgs.meeting2txt.desktop")
labels=("Programm, Umgebungen und Installationsprotokoll" "Globale Einstellungen"
        "OpenAI API-Schlüssel" "Desktop-Menüeintrag")
if (( ! keep_models )); then
    targets+=("$hf_hub/models--Systran--faster-whisper-small"
              "$hf_hub/models--pyannote--speaker-diarization-community-1"
              "$hf_hub/models--Qwen--Qwen2.5-1.5B-Instruct"
              "$torch_home/hub/checkpoints/wav2vec2_voxpopuli_base_10k_asr_de.pt"
              "$HOME/nltk_data/tokenizers/punkt_tab")
    labels+=("Whisper-small-Modell" "pyannote-Sprechermodell" "Bereinigungsmodell"
             "Deutsches Zeitstempelmodell" "NLTK punkt_tab")
    selected_hf_hub=$(configured_hf_hub)
    if [[ -n $selected_hf_hub && $selected_hf_hub != "$hf_hub" ]]; then
        targets+=("$selected_hf_hub/models--Systran--faster-whisper-small"
                  "$selected_hf_hub/models--pyannote--speaker-diarization-community-1"
                  "$selected_hf_hub/models--Qwen--Qwen2.5-1.5B-Instruct")
        labels+=("Whisper-small-Modell im gewählten Cache"
                 "pyannote-Sprechermodell im gewählten Cache"
                 "Bereinigungsmodell im gewählten Cache")
    fi
fi

printf '\n%smeeting2txt · Deinstallation%s\n' "$amber" "$reset"
for index in "${!targets[@]}"; do
    if [[ -e ${targets[index]} || -L ${targets[index]} ]]; then
        printf '  ● %s: %s\n' "${labels[index]}" "${targets[index]}"
    fi
done
if [[ -L $launcher && $(readlink -- "$launcher") == "$launcher_target" ]]; then
    printf '  ● Startlink: %s\n' "$launcher"
fi
printf '  %s● Projektordner mit Aufnahmen und Transkripten werden nicht gelöscht.%s\n' \
    "$amber" "$reset"
if (( ! keep_models )); then
    printf '  %s● Modellcaches können auch von anderen Programmen genutzt werden.%s\n' \
        "$amber" "$reset"
fi

if (( dry_run )); then
    printf 'Vorschau abgeschlossen; es wurde nichts gelöscht.\n'
    exit 0
fi
if (( ! confirmed )); then
    if [[ ! -t 0 ]]; then
        echo "Ohne Terminal bitte --yes angeben oder --dry-run verwenden." >&2
        exit 2
    fi
    read -r -p 'Zum Löschen DEINSTALLIEREN eingeben: ' answer
    if [[ $answer != DEINSTALLIEREN ]]; then
        echo "Abgebrochen."
        exit 1
    fi
fi

if [[ -L $launcher && $(readlink -- "$launcher") == "$launcher_target" ]]; then
    rm -- "$launcher"
    printf '  %s●%s Startlink entfernt.\n' "$green" "$reset"
fi
for index in "${!targets[@]}"; do
    target=${targets[index]}
    if [[ -e $target || -L $target ]]; then
        rm -rf -- "$target"
        printf '  %s●%s %s entfernt.\n' "$green" "$reset" "${labels[index]}"
    fi
done
rmdir -- "$config_dir" 2>/dev/null || true
printf '%sDeinstallation abgeschlossen.%s\n' "$green" "$reset"
