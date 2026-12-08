"""Read existing results without loading speech models or trusting plan flags."""
import json
import os
import re
import sys
from pathlib import Path

from recording import Recording
from speaker_names import load_assignments, named_srt_path, names_path
from transcripts import TranscriptFiles, load_result, read_srt, source_fingerprint


def source_details(source):
    if isinstance(source, Recording):
        return list(source.paths), TranscriptFiles.for_recording(source)
    return [source], TranscriptFiles.for_import(source)


def subtitle_candidates(source, files=None):
    files = files or source_details(source)[1]
    ordered = [named_srt_path(files), files.speakers_srt, files.base_srt]
    if isinstance(source, Recording):
        if source.folder.is_dir():
            ordered.extend(path for path in sorted(source.folder.iterdir())
                           if path.suffix.lower() == ".srt" and (
                               source.folder.name == source.stem or path.stem == source.stem
                               or path.name.startswith(source.stem + " – ")))
    else:
        ordered.append(source.with_suffix(".srt"))
    return list(dict.fromkeys(ordered))


def result_stamp(source):
    paths, files = source_details(source)
    candidates = [*paths, files.base_json, files.speakers_json, names_path(files),
                  *subtitle_candidates(source, files)]
    result = []
    for path in candidates:
        try:
            stat = path.stat()
            result.append([str(path), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_ino])
        except FileNotFoundError:
            result.append([str(path), None])
    return result


def read_existing_srt(source, path):
    """Keep speaker labels from older named exports; never mistake track labels for diarization."""
    paths, files = source_details(source)
    parts = read_srt(path)
    try:
        names = set(load_assignments(files).values())
    except (OSError, ValueError):
        names = set()
    speaker_file = path in (files.speakers_srt, named_srt_path(files))
    speakers = speaker_file
    for part in parts:
        label, separator, text = part["text"].partition(": ")
        recognized = bool(re.fullmatch(r"(?:Sprecher|Speaker) [1-9][0-9]*", label)) or label in names
        track_label = label in {"Ich", "Me", "Gespräch", "Conversation", "System audio"}
        if separator and text and (recognized or track_label or speaker_file):
            part.update(speaker=label, text=text)
            speakers = speakers or recognized
        part["track"] = (0 if label in {"Ich", "Me"} else len(paths) - 1)
    return parts, speakers


def inspect_results(source, *, verify_audio=False, _retry=False):
    paths, files = source_details(source)
    before = result_stamp(source)
    transcript = speakers = False
    base_native = speaker_native = False
    legacy_base = legacy_speakers = None
    base_checkpoint = os.path.lexists(files.base_json)
    speaker_checkpoint = os.path.lexists(files.speakers_json)
    if base_checkpoint:
        try:
            fingerprint = source_fingerprint(paths, refresh=True) if verify_audio else None
            transcript = load_result(files, paths, verified_sources=fingerprint) is not None
            base_native = transcript
            if transcript:
                try:
                    speakers = load_result(files, paths, speakers=True, verified_sources=fingerprint) is not None
                    speaker_native = speakers
                except (OSError, ValueError, RuntimeError):
                    pass
        except (OSError, ValueError, RuntimeError):
            pass
    for path in subtitle_candidates(source, files):
        if speakers:
            break
        try:
            _, labelled = read_existing_srt(source, path)
        except (OSError, ValueError):
            continue
        if not transcript:
            legacy_base = legacy_base or str(path)
            # Preview availability is independent of audio verification. A rejected
            # checkpoint must not become ready for automatic reuse through its SRT.
            transcript = not base_checkpoint
        if labelled:
            legacy_speakers = legacy_speakers or str(path)
            speakers = transcript and (not base_checkpoint or not speaker_checkpoint)
    after = result_stamp(source)
    if before != after and not _retry:
        return inspect_results(source, verify_audio=verify_audio, _retry=True)
    # Repairs may add a generated SRT. Audio changes during inspection invalidate this snapshot.
    if before[:len(paths)] != after[:len(paths)]:
        transcript = speakers = False
    return {"transcript": transcript, "speakers": speakers, "base_native": base_native,
            "speaker_native": speaker_native, "legacy_base": legacy_base,
            "legacy_speakers": legacy_speakers, "stamp": after}


def complete(status, *, speakers=False):
    return bool(status.get("transcript") and (not speakers or status.get("speakers")))


if __name__ == "__main__":
    data = json.loads(sys.argv[1])
    source = (Path(data["file"]) if "file" in data else
              Recording(Path(data["folder"]), data["stamp"], data["title"]))
    print(json.dumps(inspect_results(source)), flush=True)
