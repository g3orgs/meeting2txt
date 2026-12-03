"""Download and verify the token-free German transcription resources."""
import argparse
import importlib.metadata
import json
import sys
import tempfile
import wave
from pathlib import Path

from session_log import diagnostic_fields
from speech import ASR_MODEL, _cached_model, _check_alignment_resources


def runtime_check():
    version = importlib.metadata.version("whisperx")
    if version != "3.8.6":
        raise RuntimeError(f"WhisperX 3.8.6 wird benötigt; installiert ist {version}.")
    try:
        import tokenizers
        print(f"WhisperX-Python: {sys.executable}", flush=True)
        print(f"tokenizers {tokenizers.__version__}: {tokenizers.__file__}", flush=True)
        # WhisperX loads the actual speech backend lazily.
        from whisperx.asr import load_model  # noqa: F401
    except (ImportError, RuntimeError, OSError) as error:
        raise RuntimeError(
            f"WhisperX-Spracherkennung kann nicht starten: {error}\n"
            "Bitte install.sh aus dem aktuellen Projektpaket erneut ausführen."
        ) from error
    print("Bereit: WhisperX-Laufzeitumgebung.")


def check():
    runtime_check()
    _cached_model(ASR_MODEL, ("model.bin", "tokenizer.json"))
    _check_alignment_resources()
    print("Bereit: WhisperX, deutsches Sprachmodell, Zeitstempelmodell und NLTK-Daten.")


def download(model=None):
    def stage(percent, label, estimate_mb=0, limit=None):
        print(json.dumps({"percent": percent, "label": label, "estimate_mb": estimate_mb,
                          "limit": limit}, ensure_ascii=False), flush=True)

    stage(0, "WhisperX-Laufzeitumgebung wird geprüft …")
    runtime_check()
    if model != "alignment":
        from huggingface_hub import snapshot_download

        stage(5, "Sprachmodell wird geladen …", 486, 95 if model else 55)
        snapshot_download(ASR_MODEL)
    if model != "base":
        import nltk
        import torchaudio

        stage(5 if model else 55, "Deutsches Zeitstempelmodell wird geladen …", 378, 93)
        torchaudio.pipelines.VOXPOPULI_ASR_BASE_10K_DE.get_model()
        stage(93, "Deutsche Satzgrenzen werden geladen …")
        if not nltk.download("punkt_tab", quiet=True):
            raise RuntimeError("NLTK-Daten punkt_tab konnten nicht geladen werden.")
    stage(96, "Modelldateien werden geprüft …")
    if model == "base":
        _cached_model(ASR_MODEL, ("model.bin", "tokenizer.json"))
    elif model == "alignment":
        _check_alignment_resources()
    else:
        check()
        stage(99, "Spracherkennung und Zeitstempel werden offline getestet …")
        smoke()


def smoke():
    import speech

    # Exercise the exact offline path used by the worker without using a
    # person's recording. Silence still loads WhisperX and its bundled VAD.
    with tempfile.TemporaryDirectory(prefix="meeting2txt-modeltest-") as folder:
        audio = Path(folder) / "probe.wav"
        with wave.open(str(audio), "wb") as recording:
            recording.setnchannels(1)
            recording.setsampwidth(2)
            recording.setframerate(16000)
            recording.writeframes(bytes(16000 * 2))
        speech.transcribe([audio], lambda _: None)
    whisperx = speech._runtime()
    speech._check_alignment_resources()
    _, metadata = whisperx.load_align_model("de", "cpu", model_cache_only=True)
    if metadata.get("language") != "de":
        raise RuntimeError("Das deutsche Zeitstempelmodell konnte nicht geprüft werden.")
    print("Offline-Test bestanden: Spracherkennung und deutsches Zeitstempelmodell starten.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--download", action="store_true", help="fehlende Modelle laden und testen")
    mode.add_argument("--smoke", action="store_true", help="vorhandene Modelle offline starten")
    mode.add_argument("--runtime-check", action="store_true", help="nur WhisperX-Umgebung prüfen")
    parser.add_argument("--model", choices=("base", "alignment"))
    args = parser.parse_args()
    try:
        if args.download:
            download(args.model)
        else:
            (smoke if args.smoke else runtime_check if args.runtime_check else check)()
    except Exception as error:
        if args.download:
            print(json.dumps(diagnostic_fields(error)), flush=True)
        print(f"Einrichtung unvollständig: {error}", file=sys.stderr)
        sys.exit(1)
