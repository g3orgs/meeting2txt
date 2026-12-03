"""Report local speech resource availability without downloading anything."""
import json

from i18n import tr
from speech import ASR_MODEL, SPEAKER_MODEL, _cached_model, _check_alignment_resources


def status():
    checks = {}
    try:
        import whisperx  # noqa: F401
        _cached_model(ASR_MODEL, ("model.bin", "tokenizer.json"))
        _check_alignment_resources()
        checks["base"] = {"ready": True, "detail": tr("Sprachmodell und Zeitstempelmodell vorhanden")}
    except Exception as error:
        checks["base"] = {"ready": False, "detail": str(error) or type(error).__name__}
    try:
        _cached_model(SPEAKER_MODEL, ("config.yaml", "segmentation/pytorch_model.bin",
                                      "embedding/pytorch_model.bin", "plda/plda.npz",
                                      "plda/xvec_transform.npz"))
        checks["speaker"] = {"ready": True, "detail": tr("Sprechermodell vorhanden")}
    except Exception as error:
        checks["speaker"] = {"ready": False, "detail": str(error) or type(error).__name__}
    return checks


if __name__ == "__main__":
    print(json.dumps(status(), ensure_ascii=False))
