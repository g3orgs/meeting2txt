"""Background entry point for local and API transcription."""
import argparse
import json
import os
import sys
from session_log import diagnostic_fields
from pathlib import Path
from cpu_limits import limit_transcription

from recording import Recording
from speaker_names import refresh_speaker_exports
from transcripts import TranscriptFiles, export_result, load_result, render_result, save_result, source_fingerprint

AUDIO_EXTENSIONS = {".flac", ".wav", ".ogg", ".opus", ".mp3"}
EVENT_PREFIX = "meeting2txt-event "


def source_details(source):
    if isinstance(source, Recording):
        return list(source.paths), TranscriptFiles.for_recording(source)
    return [source], TranscriptFiles.for_import(source)


def request_for(source):
    if isinstance(source, Recording):
        data = {"folder": str(source.folder.absolute()), "stamp": source.stamp, "title": source.title}
    else:
        data = {"file": str(source.absolute())}
    return json.dumps(data, ensure_ascii=False)


def source_from_request(request):
    data = json.loads(request)
    if "file" in data:
        path = Path(data["file"])
        if path.suffix.lower() not in AUDIO_EXTENSIONS:
            raise ValueError("Bitte eine FLAC-, WAV-, OGG-, MP3- oder Opus-Datei auswählen.")
        return path
    return Recording(Path(data["folder"]), data["stamp"], data["title"])


def notify(event, text, **details):
    print(EVENT_PREFIX + json.dumps({"event": event, "text": text, **details}, ensure_ascii=False), flush=True)


def run(source, speakers, *, remote=None):
    if not remote or speakers:
        import speech

    def progress(message):
        notify("progress", message)

    def preview(segment):
        notify("partial", render_result([segment], "txt").rstrip())

    def percent(phase, value):
        notify("percentage", {"phase": phase, "value": value})

    paths, files = source_details(source)
    fingerprint = source_fingerprint(paths)
    def base_checkpoint():
        return load_result(files, paths, verified_sources=fingerprint, with_revision=True)

    base = base_checkpoint()
    if base is None:
        if not os.access(files.prefix.parent, os.W_OK):
            raise PermissionError(f"Im Ordner der Aufnahme fehlt die Schreibberechtigung: {files.prefix.parent}")
        if remote:
            from remote_transcription import transcribe
            segments = transcribe(paths, progress, preview=preview, percent=percent, **remote)
        else:
            segments = speech.transcribe(paths, progress, preview=preview, percent=percent)
        if isinstance(source, Recording) and len(paths) == 1:
            for segment in segments:
                segment["speaker"] = "Ich" if source.tracks[0] == "Mikro" else "Gespräch"
        progress("Basistranskript und SRT werden gespeichert …")
        save_result(files, paths, segments, expected_sources=fingerprint, reuse_current=True)
        base = base_checkpoint()
        if base is None:
            raise RuntimeError("Die Aufnahme wurde während der Verarbeitung geändert.")
    segments, revision = base
    export_result(files.base_txt, segments, "txt", overwrite=True)
    notify("base", "Basistranskript gespeichert." if segments else "Keine Sprache erkannt.")
    if speakers and load_result(files, paths, speakers=True, verified_sources=fingerprint) is None:
        enriched = (segments if isinstance(source, Recording) and source.tracks == ("Mikro",)
                    else speech.diarize(paths, segments, progress, percent=percent))
        progress("Transkript mit Sprecherzuordnung wird gespeichert …")
        save_result(files, paths, enriched, speakers=True, expected_sources=fingerprint,
                    expected_base_revision=revision)
    if speakers:
        enriched = load_result(files, paths, speakers=True, verified_sources=fingerprint)
        if enriched is not None:
            refresh_speaker_exports(files, enriched)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--speakers", action="store_true")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--api-url")
    parser.add_argument("--api-model")
    parser.add_argument("request")
    args = parser.parse_args()
    try:
        limit_transcription(args.threads)
        remote = None
        if args.api_url:
            remote = {"base_url": args.api_url, "model": args.api_model,
                      "key": os.environ.pop("MEETING2TXT_WORKER_API_KEY", "")}
        run(source_from_request(args.request), args.speakers, remote=remote)
    except ModuleNotFoundError as error:
        notify("error", f"Der gewählten WhisperX-Umgebung fehlt das Python-Modul {error.name}.", **diagnostic_fields(error))
        return 1
    except Exception as error:
        notify("error", str(error).strip() or type(error).__name__, **diagnostic_fields(error))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
