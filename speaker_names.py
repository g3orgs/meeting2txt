"""Saved speaker choices for the user and for each transcript."""
import json
import re
from pathlib import Path

from transcripts import _atomic_write, directory_lock, render_result

VERSION = "4.0.18"
SPEAKER_LABEL = re.compile(r"Sprecher [1-9][0-9]*\Z")


def names_path(files):
    return files.prefix.with_name(files.prefix.name + ".namen.json")


def named_srt_path(files):
    return files.prefix.with_name(files.prefix.name + ".namen.srt")


def saved_names(settings):
    try:
        names = json.loads(settings.value("speakers/names", "[]"))
    except (TypeError, ValueError):
        return []
    return [name for name in names if isinstance(name, str) and name.strip()]


def save_names(settings, names):
    unique = list(dict.fromkeys(name.strip() for name in names if name.strip()))
    settings.setValue("speakers/names", json.dumps(unique, ensure_ascii=False))
    settings.sync()


def load_assignments(files):
    path = names_path(files)
    try:
        mapping = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as error:
        raise ValueError(f"Die Sprecherdatei {path.name} ist beschädigt.") from error
    if not isinstance(mapping, dict):
        raise ValueError("Ungültige Sprecherzuordnung.")
    return {key: value for key, value in mapping.items()
            if SPEAKER_LABEL.fullmatch(key) and isinstance(value, str) and value.strip()}


def save_assignments(files, mapping):
    path = names_path(files)
    cleaned = {key: value.strip() for key, value in mapping.items()
               if SPEAKER_LABEL.fullmatch(key) and value.strip()}
    with directory_lock(path.parent):
        _atomic_write(path, (json.dumps(cleaned, ensure_ascii=False) + "\n").encode("utf-8"),
                      overwrite=path.exists())


def apply_names(segments, mapping):
    return [{**segment, "speaker": mapping.get(segment["speaker"], segment["speaker"])}
            for segment in segments]


def refresh_speaker_exports(files, segments):
    """Update app-generated views while keeping the original speaker IDs."""
    with directory_lock(files.prefix.parent):
        mapping = load_assignments(files)
        named = apply_names(segments, mapping)
        outputs = [(files.speakers_txt, "txt")]
        srt = named_srt_path(files)
        if mapping or srt.exists():
            outputs.append((srt, "srt"))
        for path, fmt in outputs:
            content = render_result(named, fmt).encode("utf-8")
            if not path.is_symlink() and path.is_file() and path.read_bytes() == content:
                continue
            _atomic_write(path, content, overwrite=True)
