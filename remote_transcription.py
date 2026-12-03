"""Transcription through an OpenAI-compatible audio endpoint."""
import io
import json
import math
import subprocess
import uuid
import wave
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

OPENAI_URL = "https://api.openai.com/v1"
OPENAI_MODEL = "whisper-1"
DEFAULT_SERVER_MODEL = "openai/whisper-large-v3-turbo"
SAMPLE_RATE = 16000
CHUNK_SECONDS = 600


def endpoint(base_url):
    parts = urlsplit(base_url)
    if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or any(char.isspace() for char in base_url)):
        raise ValueError("Eine HTTP(S)-Serveradresse ohne Zugangsdaten angeben.")
    return base_url.rstrip("/") + "/audio/transcriptions"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_segments(url, model, key, audio, duration):
    boundary = uuid.uuid4().hex
    fields = {"model": model, "language": "de", "response_format": "verbose_json"}
    body = b"".join(
        (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
         f'{value}\r\n').encode()
        for name, value in fields.items()
    )
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
             'Content-Type: audio/wav\r\n\r\n').encode()
    body += audio + f"\r\n--{boundary}--\r\n".encode()
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    if key:
        if urlsplit(url).scheme != "https":
            raise ValueError("Für einen API-Schlüssel ist eine HTTPS-Serveradresse erforderlich.")
        headers["Authorization"] = f"Bearer {key}"
    try:
        with build_opener(NoRedirect()).open(Request(url, data=body, headers=headers), timeout=300) as response:
            result = json.load(response)
    except HTTPError as error:
        hints = {401: "API-Schlüssel prüfen.", 403: "Zugriffsrechte prüfen.",
                 404: "Serveradresse und Modell prüfen.", 429: "API-Limit oder Guthaben prüfen."}
        raise RuntimeError(f"Transkriptionsserver meldet HTTP {error.code}. "
                           + hints.get(error.code, "Server und Modellkonfiguration prüfen.")) from None
    except (URLError, TimeoutError) as error:
        raise RuntimeError("Verbindung zum Transkriptionsserver fehlgeschlagen oder Zeitlimit erreicht.") from error
    except ValueError as error:
        raise ValueError("Der Transkriptionsserver hat kein gültiges JSON geliefert.") from error

    try:
        segments = result["segments"]
        if not isinstance(segments, list):
            raise TypeError
        for segment in segments:
            start, end = float(segment["start"]), float(segment["end"])
            if not (math.isfinite(start) and math.isfinite(end) and 0 <= start <= end):
                raise ValueError
            text = segment["text"].strip()
            if text and start < duration:
                yield start, min(end, duration), text
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise ValueError("Der Server muss verbose_json mit Segment-Zeitstempeln liefern.") from error


def transcribe(paths, progress, *, base_url, model, key, preview, percent=None):
    url = endpoint(base_url)
    if not model.strip() or any(char in model for char in "\r\n"):
        raise ValueError("Bitte ein gültiges Transkriptionsmodell angeben.")
    result = []
    labels = ("Ich", "Gespräch") if len(paths) == 2 else ("",)
    for track, path in enumerate(paths):
        offset = 0
        while True:
            progress(f"Spur {track + 1} · Abschnitt {offset // CHUNK_SECONDS + 1} transkribieren …")
            command = ["ffmpeg", "-nostdin", "-v", "error", "-ss", str(offset),
                       "-i", str(path.resolve()), "-t", str(CHUNK_SECONDS), "-vn",
                       "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "pipe:1"]
            decoded = subprocess.run(command, capture_output=True, timeout=120)
            if decoded.returncode:
                raise RuntimeError(f"Die Audiodatei {path.name} konnte nicht gelesen werden.")
            pcm = decoded.stdout
            duration = len(pcm) / (2 * SAMPLE_RATE)
            if not duration:
                if not offset:
                    raise ValueError(f"Die Datei {path.name} enthält keine Audiodaten.")
                break
            if any(pcm):
                audio = io.BytesIO()
                with wave.open(audio, "wb") as stream:
                    stream.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
                    stream.writeframes(pcm)
                for start, end, content in request_segments(url, model, key, audio.getvalue(), duration):
                    segment = {"start": offset + start, "end": offset + end, "text": content,
                               "words": [], "speaker": labels[track], "track": track}
                    result.append(segment)
                    preview(segment)
            if duration < CHUNK_SECONDS:
                break
            offset += CHUNK_SECONDS
        if percent:
            percent("API-Transkription", round((track + 1) / len(paths) * 100))
    return sorted(result, key=lambda segment: (segment["start"], segment["end"], segment["track"]))
