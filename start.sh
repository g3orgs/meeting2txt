#!/bin/sh
set -eu
unset PYTHONPATH PYTHONHOME PYTHONUSERBASE
export PYTHONNOUSERSITE=1
cd "$(dirname "$(readlink -f "$0")")"
python_bin="${XDG_DATA_HOME:-$HOME/.local/share}/meeting2txt/venv/bin/python"
if [ ! -x "$python_bin" ]; then
    python_bin=python3
fi
exec "$python_bin" meeting2txt.py
