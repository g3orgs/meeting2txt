"""Project marker for meeting2txt recording folders."""
import json
from pathlib import Path
from i18n import tr

PROJECT_FILE = ".meeting2txt-project.json"


def ensure_project(folder):
    folder = Path(folder)
    if not folder.is_dir():
        raise NotADirectoryError(folder)
    marker = folder / PROJECT_FILE
    if marker.exists():
        data = json.loads(marker.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or data.get("application") != "meeting2txt"
                or data.get("version") != 1):
            raise ValueError(tr("Ungültige Projektdatei: {marker}", marker=marker))
        return marker
    with marker.open("x", encoding="utf-8") as stream:
        json.dump({"application": "meeting2txt", "version": 1}, stream)
        stream.write("\n")
    return marker


def is_project(folder):
    marker = Path(folder) / PROJECT_FILE
    if not marker.is_file():
        return False
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
        return isinstance(data, dict) and data.get("application") == "meeting2txt" and data.get("version") == 1
    except (OSError, ValueError, TypeError):
        return False
