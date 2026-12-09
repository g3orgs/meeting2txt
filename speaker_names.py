"""Saved speaker choices for the user and for each transcript."""
import json
import re
from pathlib import Path

from i18n import WorkerMessage, tr
from transcripts import _atomic_write, directory_lock, render_result

VERSION = "4.0.28"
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
        raise ValueError(WorkerMessage("Die Sprecherdatei {file} ist beschädigt.", file=path.name)) from error
    if not isinstance(mapping, dict):
        raise ValueError(WorkerMessage("Ungültige Sprecherzuordnung."))
    return {key: value for key, value in mapping.items()
            if SPEAKER_LABEL.fullmatch(key) and isinstance(value, str) and value.strip()}


def save_assignments(files, mapping):
    path = names_path(files)
    cleaned = {key: value.strip() for key, value in mapping.items()
               if SPEAKER_LABEL.fullmatch(key) and value.strip()}
    with directory_lock(path.parent):
        _atomic_write(path, (json.dumps(cleaned, ensure_ascii=False) + "\n").encode("utf-8"),
                      overwrite=path.exists())


def display_speaker(speaker):
    """Translate built-in labels without changing speaker IDs or personal names."""
    if SPEAKER_LABEL.fullmatch(speaker):
        return tr("Sprecher {number}", number=speaker.split()[1])
    if speaker in ("Ich", "Gespräch"):
        return tr(speaker)
    return speaker


def apply_names(segments, mapping, *, localize=False):
    result = []
    for segment in segments:
        speaker = segment["speaker"]
        if speaker in mapping:
            speaker = mapping[speaker]
        elif localize:
            speaker = display_speaker(speaker)
        result.append({**segment, "speaker": speaker})
    return result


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
