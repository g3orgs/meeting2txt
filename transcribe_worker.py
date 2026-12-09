"""Background entry point for local and API transcription."""
import argparse
import json
import os
import sys
from pathlib import Path

from cpu_limits import limit_transcription

from i18n import WorkerMessage, tr
from session_log import diagnostic_fields
from model_cache import MissingCachedModel
from recording import Recording
from remote_transcription import OPENAI_SPEAKER_MODEL, is_diarization_model, is_openai
from result_status import inspect_results, read_existing_srt, source_details
from speaker_names import apply_names, refresh_speaker_exports
from transcripts import adopt_base_srt, export_result, load_result, render_result, save_result, source_fingerprint

AUDIO_EXTENSIONS = {".flac", ".wav", ".ogg", ".opus", ".mp3"}
EVENT_PREFIX = "meeting2txt-event "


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
            raise ValueError(WorkerMessage("Bitte eine FLAC-, WAV-, OGG-, MP3- oder Opus-Datei auswählen."))
        return path
    return Recording(Path(data["folder"]), data["stamp"], data["title"])


def notify(event, text, **details):
    if isinstance(text, WorkerMessage):
        details["message"] = text.payload
    print(EVENT_PREFIX + json.dumps({"event": event, "text": text, **details}, ensure_ascii=False), flush=True)


def run(source, speakers, *, remote=None):
    def progress(message):
        notify("progress", message)

    def preview(segment):
        partial = {key: segment[key] for key in ("start", "end", "track", "speaker", "text")}
        notify("partial", render_result(apply_names([partial], {}, localize=True), "txt").rstrip(),
               segment=partial)

    def percent(phase, value):
        notify("percentage", {"phase": phase, "value": value})

    paths, files = source_details(source)
    cloud = remote is not None and is_openai(remote["base_url"])
    direct_speakers = cloud and is_diarization_model(remote["model"])
    speakers = speakers or direct_speakers
    cloud_result = None
    fingerprint = source_fingerprint(paths)
    def base_checkpoint():
        return load_result(files, paths, verified_sources=fingerprint, with_revision=True)

    base = base_checkpoint()
    if base is None and not files.base_json.exists():
        status = inspect_results(source)
        if status["legacy_base"]:
            segments, _ = read_existing_srt(source, Path(status["legacy_base"]))
            adopt_base_srt(files, paths, segments, expected_sources=fingerprint)
            base = base_checkpoint()
    if base is None:
        if not os.access(files.prefix.parent, os.W_OK):
            raise PermissionError(WorkerMessage("Im Ordner der Aufnahme fehlt die Schreibberechtigung: {folder}",
                                     folder=files.prefix.parent))
        if remote:
            from remote_transcription import transcribe
            options = {key: remote[key] for key in ("base_url", "model", "key")}
            segments = transcribe(paths, progress, preview=preview, percent=percent, **options)
            if direct_speakers:
                cloud_result = segments
                labels = ("Ich", "Gespräch") if len(paths) == 2 else ("",)
                segments = [{**segment, "speaker": labels[segment["track"]]} for segment in segments]
        else:
            import speech
            segments = speech.transcribe(paths, progress, preview=preview, percent=percent)
        if isinstance(source, Recording) and len(paths) == 1:
            for segment in segments:
                segment["speaker"] = "Ich" if source.tracks[0] == "Mikro" else "Gespräch"
        progress(WorkerMessage("Basistranskript und SRT werden gespeichert …"))
        save_result(files, paths, segments, expected_sources=fingerprint, reuse_current=True)
        base = base_checkpoint()
        if base is None:
            raise RuntimeError(WorkerMessage("Die Aufnahme wurde während der Verarbeitung geändert."))
    segments, revision = base
    export_result(files.base_txt, segments, "txt", overwrite=True)
    notify("base", WorkerMessage("Basistranskript gespeichert." if segments else "Keine Sprache erkannt."))
    if speakers and load_result(files, paths, speakers=True, verified_sources=fingerprint) is None:
        if isinstance(source, Recording) and source.tracks == ("Mikro",):
            enriched = segments
        elif cloud_result is not None:
            track = len(paths) - 1
            enriched = [*[segment for segment in segments if segment["track"] != track],
                        *[segment for segment in cloud_result if segment["track"] == track]]
        elif cloud:
            from remote_transcription import diarize
            enriched = diarize(paths, segments, progress, base_url=remote["base_url"], key=remote["key"],
                               model=remote.get("speaker_model", OPENAI_SPEAKER_MODEL), percent=percent)
        else:
            import speech
            enriched = speech.diarize(paths, segments, progress, percent=percent)
        progress(WorkerMessage("Transkript mit Sprecherzuordnung wird gespeichert …"))
        save_result(files, paths, enriched, speakers=True, expected_sources=fingerprint,
                    expected_base_revision=revision)
    if speakers:
        enriched = load_result(files, paths, speakers=True, verified_sources=fingerprint)
        if enriched is not None:
            refresh_speaker_exports(files, enriched)


def main():
    if os.environ.pop("MEETING2TXT_WORKER_SESSION", "") == "1":
        os.setsid()
    parser = argparse.ArgumentParser(description=tr("Audio lokal oder über eine API transkribieren."))
    parser.add_argument("--speakers", action="store_true")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--api-url")
    parser.add_argument("--api-model")
    parser.add_argument("--api-speaker-model", default=OPENAI_SPEAKER_MODEL)
    parser.add_argument("request")
    args = parser.parse_args()
    try:
        limit_transcription(args.threads)
        remote = None
        if args.api_url:
            remote = {"base_url": args.api_url, "model": args.api_model,
                      "key": os.environ.pop("MEETING2TXT_WORKER_API_KEY", ""),
                      "speaker_model": args.api_speaker_model}
        run(source_from_request(args.request), args.speakers, remote=remote)
    except ModuleNotFoundError as error:
        message = WorkerMessage("Der gewählten WhisperX-Umgebung fehlt das Python-Modul {module}.", module=error.name)
        notify("error", message, **diagnostic_fields(error))
        return 1
    except Exception as error:
        message = (error.args[0] if error.args and isinstance(error.args[0], WorkerMessage)
                   else str(error).strip() or type(error).__name__)
        details = diagnostic_fields(error)
        if isinstance(error, MissingCachedModel):
            details["missing_model"] = error.repository
        notify("error", message, **details)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
