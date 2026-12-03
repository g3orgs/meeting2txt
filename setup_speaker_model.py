"""Download the optional gated speaker model into the normal Hugging Face cache."""
import argparse
import getpass
import json
import sys

from i18n import tr
from session_log import diagnostic_fields
from speech import SPEAKER_MODEL, _cached_model

REQUIRED = ("config.yaml", "segmentation/pytorch_model.bin",
            "embedding/pytorch_model.bin", "plda/plda.npz", "plda/xvec_transform.npz")


def check():
    return _cached_model(SPEAKER_MODEL, REQUIRED)


def progress(percent, label):
    print(json.dumps({"percent": percent, "label": label, "estimate_mb": 0}), flush=True)


def download():
    from huggingface_hub import snapshot_download
    from tqdm.auto import tqdm
    token = (getpass.getpass(tr("Hugging-Face-Lesetoken: ")) if sys.stdin.isatty()
             else sys.stdin.readline().strip())
    if not token:
        raise ValueError(tr("Ein persönlicher Hugging-Face-Lesetoken fehlt."))
    class FileProgress(tqdm):
        def __iter__(self):
            for index, result in enumerate(self.iterable, 1):
                label = tr("Modelldateien geladen: {index}/{total} …", index=index, total=self.total)
                progress(5 + 85 * index // self.total, label)
                yield result

    progress(5, tr("Hugging-Face-Zugriff wird geprüft und Modelldateien werden geladen …"))
    snapshot_download(SPEAKER_MODEL, token=token, tqdm_class=FileProgress)
    del token
    progress(95, tr("Dateien werden geprüft und das Sprechermodell wird lokal geladen …"))
    path = check()
    from whisperx.diarize import DiarizationPipeline
    DiarizationPipeline(model_name=path, device="cpu")
    print(tr("Sprechermodell ist lokal installiert und wurde geladen."), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=tr("Das optionale Sprechermodell im lokalen Hugging-Face-Cache einrichten."))
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    try:
        if args.download:
            download()
        else:
            print(check())
    except Exception as error:
        # Authentication and network errors can contain private URL details.
        if args.download:
            print(json.dumps(diagnostic_fields(error)), flush=True)
        print(tr("Sprechermodell nicht bereit. Bitte Modellbedingungen akzeptieren, "
              "Lesetoken und Internetverbindung prüfen. ") + type(error).__name__, file=sys.stderr)
        sys.exit(1)
