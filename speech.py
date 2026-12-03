"""German WhisperX transcription and speaker attribution in the offline worker."""
import gc
import math
import os
import re
import sys
from collections.abc import Callable
from contextlib import contextmanager, redirect_stdout
from itertools import groupby
from pathlib import Path

from i18n import WorkerMessage
from cpu_limits import speech_threads

Progress = Callable[[str], None]
ASR_MODEL = "Systran/faster-whisper-small"
PREVIEW_CHUNK_SECONDS = 10
SPEAKER_MODEL = "pyannote/speaker-diarization-community-1"
ALIGNMENT_FILE = "wav2vec2_voxpopuli_base_10k_asr_de.pt"


def _runtime():
    # Set these before importing any model library in the worker process.
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      TRANSFORMERS_OFFLINE="1", PYANNOTE_METRICS_ENABLED="0")
    import torch
    import whisperx

    torch.set_num_threads(speech_threads())
    return whisperx


def _cached_model(repository, required_files):
    from model_cache import MissingCachedModel, default_cache, model_in_cache

    folder = model_in_cache(default_cache(), repository, required_files)
    if not folder:
        raise MissingCachedModel(repository)
    return folder


def _check_alignment_resources():
    # WhisperX's Torchaudio and NLTK code paths can download on a cache miss
    # even with HF_HUB_OFFLINE enabled. Check the resources they actually use.
    import nltk
    import torch

    checkpoint = Path(torch.hub.get_dir()) / "checkpoints" / ALIGNMENT_FILE
    if not checkpoint.is_file():
        raise RuntimeError(WorkerMessage("Das deutsche Zeitstempelmodell fehlt unter {checkpoint}.", checkpoint=checkpoint))
    try:
        nltk.data.load("tokenizers/punkt_tab/german.pickle")
    except (OSError, LookupError) as error:
        raise RuntimeError(WorkerMessage("Für deutsche Satzgrenzen fehlen die lokalen NLTK-Daten punkt_tab.")) from error


@contextmanager
def _loading(name):
    try:
        yield
    except ModuleNotFoundError:
        raise  # The worker reports missing Python dependencies separately.
    except Exception as error:
        raise RuntimeError(WorkerMessage("{name} konnte nicht geladen werden. {error}", name=name, error=error)) from error


def _sorted(segments):
    return sorted(segments, key=lambda segment: (segment["start"], segment["track"], segment["end"]))


def _word_data(words):
    result = []
    for word in words:
        data = {"word": word["word"]}
        for key in ("start", "end", "score"):
            value = word.get(key)
            if value is not None and math.isfinite(value):
                data[key] = float(value)
        result.append(data)
    return result


def _aligned_parts(whisperx, raw, audio, model, metadata):
    # Keep the ASR text and its coarse times when alignment fails for a chunk.
    aligned = whisperx.align([raw], model, metadata, audio, "cpu")["segments"]
    original = "".join(raw["text"].split())
    recovered = "".join("".join(part["text"].split()) for part in aligned)
    valid = all(math.isfinite(part["start"]) and math.isfinite(part["end"])
                and part["end"] > part["start"] for part in aligned)
    return aligned if recovered == original and valid else [raw]


class _WhisperPreview:
    # WhisperX 3.8 exposes each decoded segment via verbose print(). Its
    # progress_callback only reports a percentage, not the recognised text.
    segment_line = re.compile(r"Transcript: \[(\d+(?:\.\d+)?) --> (\d+(?:\.\d+)?)\] (.*)", re.DOTALL)

    def __init__(self, track, speaker, publish):
        self.track = track
        self.speaker = speaker
        self.publish = publish
        self.output = sys.stdout

    def write(self, data):
        match = self.segment_line.fullmatch(data)
        if not match:
            return self.output.write(data)
        text = " ".join(match[3].split())
        if text:
            with redirect_stdout(self.output):
                self.publish({"start": float(match[1]), "end": float(match[2]), "text": text,
                              "track": self.track, "speaker": self.speaker})
        return len(data)

    def flush(self):
        self.output.flush()


def transcribe(paths: list[Path], progress: Progress, *,
               preview: Callable[[dict], None] | None = None,
               percent: Callable[[str, int], None] | None = None) -> list[dict]:
    """Recognise each source separately, retaining times on the shared recording clock."""
    if len(paths) not in (1, 2):
        raise ValueError(WorkerMessage("Eine Audiodatei oder ein Spurpaar wird benötigt."))
    labels = ("Ich", "Gespräch") if len(paths) == 2 else ("",)
    names = ("Mikrofon", "Gesprächston") if len(paths) == 2 else ("Audiodatei",)
    progress(WorkerMessage("Lokale Sprachmodelle werden geladen …"))
    whisperx = _runtime()
    _check_alignment_resources()
    snapshot = _cached_model(ASR_MODEL, ("model.bin", "tokenizer.json"))
    with _loading(WorkerMessage("Das Sprachmodell {model}", model=ASR_MODEL)):
        model = whisperx.load_model(snapshot, "cpu", language="de", compute_type="int8",
                                    local_files_only=True, threads=speech_threads())
    transcripts = []
    for track, path in enumerate(paths):
        progress(WorkerMessage("{track} · Sprache erkennen", track=WorkerMessage(names[track])))
        if percent:
            percent("Spracherkennung", round(track / len(paths) * 100))
        audio = whisperx.load_audio(str(path))
        if not len(audio):
            raise ValueError(WorkerMessage("Die Datei {filename} enthält keine Audiodaten.", filename=path.name))
        raw = []
        if audio.any():
            if preview is None:
                raw = model.transcribe(audio, batch_size=4, progress_callback=(
                    lambda value, track=track: percent(
                        "Spracherkennung", round((track + value / 100) / len(paths) * 100))
                    if percent else None))["segments"]
            else:
                # Let the VAD choose speech boundaries within shorter preview chunks.
                with redirect_stdout(_WhisperPreview(track, labels[track], preview)):
                    raw = model.transcribe(audio, batch_size=1, chunk_size=PREVIEW_CHUNK_SECONDS,
                                           verbose=True, progress_callback=(
                        lambda value, track=track: percent(
                            "Spracherkennung", round((track + value / 100) / len(paths) * 100))
                        if percent else None))["segments"]
        transcripts.append([segment for segment in raw if segment["text"].strip()])
        if percent:
            percent("Spracherkennung", round((track + 1) / len(paths) * 100))
        del audio
    del model
    gc.collect()
    if not any(transcripts):
        return []

    progress(WorkerMessage("Deutsches Zeitstempelmodell wird geladen …"))
    with _loading(WorkerMessage("Das deutsche Zeitstempelmodell")):
        align_model, metadata = whisperx.load_align_model("de", "cpu", model_cache_only=True)
    result = []
    total_parts = sum(map(len, transcripts))
    aligned_parts = 0
    for track, raw_segments in enumerate(transcripts):
        if not raw_segments:
            continue
        progress(WorkerMessage("{track} · Zeitstempel abgleichen", track=WorkerMessage(names[track])))
        audio = whisperx.load_audio(str(paths[track]))
        for raw in raw_segments:
            for part in _aligned_parts(whisperx, raw, audio, align_model, metadata):
                result.append({"start": float(part["start"]), "end": float(part["end"]),
                               "text": part["text"].strip(), "words": _word_data(part.get("words", [])),
                               "speaker": labels[track], "track": track})
            aligned_parts += 1
            if percent:
                percent("Zeitstempel", round(aligned_parts / total_parts * 100))
        del audio
    return _sorted(result)


def _speaker_turns(segment, names, fallback):
    """Split a sentence on word-level speaker changes, preserving every word."""
    words = segment["words"]
    speaker = names.get(segment.get("speaker"), fallback)
    segment["speaker"] = speaker
    if not words:
        return [segment]
    current = next((names[w["speaker"]] for w in words if w.get("speaker") in names), speaker)
    for word in words:
        current = names.get(word.get("speaker"), current)
        word["speaker"] = current

    # Some WhisperX versions emit partial/repeated words for unaligned text.
    # In that case preserve the exact sentence with its segment-level speaker.
    if [word["word"] for word in words] != segment["text"].split():
        return [segment]
    turns = []
    for label, group in groupby(words, key=lambda word: word["speaker"]):
        group_words = list(group)
        start = next((w["start"] for w in group_words if "start" in w), segment["start"])
        end = next((w["end"] for w in reversed(group_words) if "end" in w), segment["end"])
        turns.append({**segment, "start": start, "end": end, "speaker": label,
                      "text": " ".join(w["word"] for w in group_words), "words": group_words})
    turns[0]["start"] = segment["start"]
    turns[-1]["end"] = segment["end"]
    if any(turn["end"] <= turn["start"] for turn in turns):
        return [segment]
    return turns


def diarize(paths: list[Path], segments: list[dict], progress: Progress, *,
            percent=None) -> list[dict]:
    """Identify voices on the remote or imported audio, reusing an existing transcript."""
    if len(paths) not in (1, 2):
        raise ValueError(WorkerMessage("Eine Audiodatei oder ein Spurpaar wird benötigt."))
    track = len(paths) - 1
    # assign_word_speakers modifies segments and words in place.
    # Omit null word times as WhisperX treats any present timestamp as numeric.
    target = [{**segment, "words": _word_data(segment["words"])}
              for segment in segments if segment["track"] == track]
    if not target:
        return list(segments)
    progress(WorkerMessage("Basistranskript gespeichert. Sprechermodell wird geladen …"))
    whisperx = _runtime()
    from whisperx.diarize import DiarizationPipeline

    snapshot = _cached_model(SPEAKER_MODEL, ("config.yaml", "segmentation/pytorch_model.bin",
                                              "embedding/pytorch_model.bin", "plda/plda.npz",
                                              "plda/xvec_transform.npz"))
    with _loading(WorkerMessage("Das Sprechermodell {model}", model=SPEAKER_MODEL)):
        pipeline = DiarizationPipeline(model_name=snapshot, device="cpu")
    progress(WorkerMessage("Basistranskript gespeichert. Sprecherzuordnung läuft …"))
    last_percent = 0

    def report(value):
        nonlocal last_percent
        whole = int(value)
        if whole > last_percent:
            last_percent = whole
            percent("Sprecher erkennen", whole)

    intervals = pipeline(str(paths[track]), progress_callback=report if percent else None)
    names = {speaker: f"Sprecher {number}" for number, speaker in
             enumerate(intervals.sort_values("start")["speaker"].unique(), start=1)}
    progress(WorkerMessage("Sprecher werden den Textstellen zugeordnet …"))
    whisperx.assign_word_speakers(intervals, {"segments": target})
    result = [segment for segment in segments if segment["track"] != track]
    fallback = "Gespräch" if len(paths) == 2 else ""
    for segment in target:
        result.extend(_speaker_turns(segment, names, fallback))
    return _sorted(result)
