# Bash-only so diagnostics also work before Python is installed. Each UTF-8
# catalog line contains a German printf template, a tab, and its translation.
declare -gA cli_messages=()

load_cli_language() {
    local directory=$1 language=${MEETING2TXT_LANGUAGE:-} source translated
    local config="${XDG_CONFIG_HOME:-$HOME/.config}/meeting2txt/recorder.conf"
    if [[ -z $language && -r $config ]]; then
        language=$(awk '
            /^\[General\]$/ { general=1; next }
            /^\[/ { general=0 }
            general && /^language=/ { sub(/^language=/, ""); print; exit }
        ' "$config")
    fi
    language=${language:-${LC_ALL:-${LC_MESSAGES:-${LANG:-de}}}}
    language=${language%%[.@]*}
    if [[ $language =~ ^[a-z]{2,3}([-_][a-zA-Z0-9]+)*$ ]]; then
        if [[ ! -r $directory/locales/$language/installer.tsv ]]; then
            language=${language%%[-_]*}
        fi
        if [[ -r $directory/locales/$language/installer.tsv ]]; then
            while IFS=$'\t' read -r source translated; do
                if [[ -n $source && -n $translated ]]; then
                    cli_messages["$source"]=$translated
                fi
            done < "$directory/locales/$language/installer.tsv"
            export MEETING2TXT_LANGUAGE="$language"
            return
        fi
    fi
    export MEETING2TXT_LANGUAGE=de
}

cli_text() {
    local template=$1
    shift
    printf "${cli_messages[$template]:-$template}" "$@"
}
