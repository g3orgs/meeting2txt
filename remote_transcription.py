"""Transcription through an OpenAI-compatible audio endpoint."""
import base64
import io
import json
import math
import subprocess
import uuid
import wave
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from i18n import WorkerMessage


OPENAI_URL = "https://api.openai.com/v1"
OPENAI_MODEL = "gpt-transcribe"
OPENAI_SPEAKER_MODEL = "gpt-4o-transcribe-diarize"
OPENAI_MODELS = (OPENAI_MODEL, "gpt-4o-transcribe", "gpt-4o-mini-transcribe",
                 "gpt-4o-mini-transcribe-2025-12-15", "whisper-1", OPENAI_SPEAKER_MODEL)
DEFAULT_SERVER_MODEL = "openai/whisper-large-v3-turbo"
SAMPLE_RATE = 16000
CHUNK_SECONDS = 600
TEXT_CHUNK_SECONDS = 30


def selected_openai_model(settings):
    return settings.value("transcript/openai_model", OPENAI_MODEL, type=str).strip() or OPENAI_MODEL


def selected_speaker_model(settings):
    return settings.value("transcript/openai_speaker_model", OPENAI_SPEAKER_MODEL, type=str).strip() or OPENAI_SPEAKER_MODEL


def validate_model(model):
    if not isinstance(model, str) or not model or any(char.isspace() or ord(char) < 32 for char in model):
        raise ValueError(WorkerMessage("Bitte eine gültige Modell-ID ohne Leerzeichen angeben."))


def is_diarization_model(model):
    return model.startswith(OPENAI_SPEAKER_MODEL)


def is_openai(base_url):
    return base_url.rstrip("/") == OPENAI_URL


def endpoint(base_url):
    parts = urlsplit(base_url)
    if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or any(char.isspace() for char in base_url)):
        raise ValueError(WorkerMessage("Eine HTTP(S)-Serveradresse ohne Zugangsdaten angeben."))
    return base_url.rstrip("/") + "/audio/transcriptions"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_segments(url, model, key, audio, duration, *, diarization=False, references=None):
    validate_model(model)
    cloud = url == endpoint(OPENAI_URL)
    diarization = cloud and (diarization or is_diarization_model(model))
    plain = cloud and model != "whisper-1" and not diarization
    response_format = "diarized_json" if diarization else "json" if plain else "verbose_json"
    boundary = uuid.uuid4().hex
    fields = [("model", model), ("response_format", response_format),
              ("languages[]" if cloud and model.startswith("gpt-transcribe") else "language", "de")]
    if diarization:
        fields.append(("chunking_strategy", "auto"))
        for name, reference in (references or {}).items():
            fields.extend((("known_speaker_names[]", name),
                           ("known_speaker_references[]", "data:audio/wav;base64," +
                            base64.b64encode(reference).decode("ascii"))))
    body = b"".join(
        (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
         f'{value}\r\n').encode()
        for name, value in fields
    )
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
             'Content-Type: audio/wav\r\n\r\n').encode()
    body += audio + f"\r\n--{boundary}--\r\n".encode()
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    if key:
        if urlsplit(url).scheme != "https":
            raise ValueError(WorkerMessage("Für einen API-Schlüssel ist eine HTTPS-Serveradresse erforderlich."))
        headers["Authorization"] = f"Bearer {key}"
    try:
        with build_opener(NoRedirect()).open(Request(url, data=body, headers=headers), timeout=300) as response:
            result = json.load(response)
    except HTTPError as error:
        hints = {
            401: "API-Schlüssel prüfen.",
            403: "Zugriffsrechte prüfen.",
            404: "Serveradresse und Modell prüfen.",
            429: "API-Limit oder Guthaben prüfen.",
        }
        hint = WorkerMessage(hints.get(error.code, "Server und Modellkonfiguration prüfen."))
        message = WorkerMessage("Transkriptionsserver meldet HTTP {code}. {hint}", code=error.code, hint=hint)
        raise RuntimeError(message) from None
    except (URLError, TimeoutError) as error:
        raise RuntimeError(WorkerMessage(
            "Verbindung zum Transkriptionsserver fehlgeschlagen oder Zeitlimit erreicht.")) from error
    except ValueError as error:
        raise ValueError(WorkerMessage("Der Transkriptionsserver hat kein gültiges JSON geliefert.")) from error

    try:
        if not isinstance(result, dict):
            raise TypeError
        if plain and "segments" not in result:
            text = result["text"].strip()
            if text:
                # This API does not provide segment times. Keep real request
                # boundaries and expose their approximate nature in the UI.
                yield {"start": 0, "end": duration, "text": text, "timing": "approximate"}
            return
        segments = result["segments"]
        if not isinstance(segments, list):
            raise TypeError
        for segment in segments:
            start, end = float(segment["start"]), float(segment["end"])
            if not (math.isfinite(start) and math.isfinite(end) and 0 <= start <= end):
                raise ValueError
            text = segment["text"].strip()
            speaker = segment.get("speaker", "")
            if diarization and (not isinstance(speaker, str) or not speaker.strip()):
                raise ValueError
            if text and start < duration:
                yield {"start": start, "end": min(end, duration), "text": text, "speaker": speaker}
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        message = (WorkerMessage("Die Cloud-Antwort enthält keine gültigen Sprechersegmente.") if diarization else
                   WorkerMessage("Die Cloud-Antwort enthält keinen gültigen Transkripttext.") if plain else
                   WorkerMessage("Der Server muss verbose_json mit Segment-Zeitstempeln liefern."))
        raise ValueError(message) from error


def _wav(pcm):
    audio = io.BytesIO()
    with wave.open(audio, "wb") as stream:
        stream.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        stream.writeframes(pcm)
    return audio.getvalue()


def transcribe(paths, progress, *, base_url, model, key, preview, percent=None, diarization=False):
    url = endpoint(base_url)
    validate_model(model)
    diarization = is_openai(base_url) and (diarization or is_diarization_model(model))
    plain = is_openai(base_url) and model != "whisper-1" and not diarization
    chunk_seconds = TEXT_CHUNK_SECONDS if plain else CHUNK_SECONDS
    result = []
    labels = ("Ich", "Gespräch") if len(paths) == 2 else ("",)
    for track, path in enumerate(paths):
        speaker_number = 0
        references = {}
        reference_names = {}
        offset = 0
        part = 0
        while True:
            part += 1
            progress(WorkerMessage("Spur {track} · Abschnitt {part} transkribieren …",
                        track=track + 1, part=part))
            command = ["ffmpeg", "-nostdin", "-v", "error", "-ss", str(offset),
                       "-i", str(path.resolve()), "-t", str(chunk_seconds), "-vn",
                       "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "pipe:1"]
            decoded = subprocess.run(command, capture_output=True, timeout=120)
            if decoded.returncode:
                raise RuntimeError(WorkerMessage("Die Audiodatei {filename} konnte nicht gelesen werden.",
                                                 filename=path.name))
            pcm = decoded.stdout
            duration = len(pcm) / (2 * SAMPLE_RATE)
            if not duration:
                if not offset:
                    raise ValueError(WorkerMessage("Die Datei {filename} enthält keine Audiodaten.", filename=path.name))
                break
            if any(pcm):
                # Letter labels can reset for each request. Only explicit voice
                # references establish an identity across chunks, never the letter.
                request_references = dict(references)
                request_names = dict(reference_names)
                speaker_labels = {}
                for item in request_segments(url, model, key, _wav(pcm), duration,
                                             diarization=diarization, references=request_references):
                    speaker = labels[track]
                    if diarization:
                        raw = item["speaker"]
                        if raw not in speaker_labels:
                            if raw in request_names:
                                speaker_labels[raw] = request_names[raw]
                            else:
                                speaker_number += 1
                                speaker_labels[raw] = f"Sprecher {speaker_number}"
                        speaker = speaker_labels[raw]
                        reference_id = "speaker_" + speaker.split()[-1]
                        if len(references) < 4 and reference_id not in references and item["end"] - item["start"] >= 2:
                            start = round(item["start"] * SAMPLE_RATE) * 2
                            end = round(min(item["end"], item["start"] + 8) * SAMPLE_RATE) * 2
                            references[reference_id] = _wav(pcm[start:end])
                            reference_names[reference_id] = speaker
                    segment = {**item, "start": offset + item["start"], "end": offset + item["end"],
                               "words": [], "speaker": speaker, "track": track}
                    result.append(segment)
                    preview(segment)
            if duration < chunk_seconds:
                break
            offset += chunk_seconds
        if percent:
            percent("Cloud-Sprechererkennung" if diarization else "API-Transkription", round((track + 1) / len(paths) * 100))
    return sorted(result, key=lambda segment: (segment["start"], segment["end"], segment["track"]))


def diarize(paths, segments, progress, *, base_url, model, key, percent=None):
    """Produce a separate cloud speaker transcript, keeping the base and microphone."""
    if not is_openai(base_url):
        raise ValueError(WorkerMessage("Cloud-Sprechererkennung erfordert die OpenAI-Quelle."))
    track = len(paths) - 1
    progress(WorkerMessage("Sprecherfassung wird in der OpenAI-Cloud erstellt …"))
    result = transcribe([paths[track]], progress, base_url=base_url, model=model, key=key,
                        preview=lambda _: None, percent=percent, diarization=True)
    return sorted([*[segment for segment in segments if segment["track"] != track],
                   *[{**segment, "track": track} for segment in result]],
                  key=lambda segment: (segment["start"], segment["track"]))
