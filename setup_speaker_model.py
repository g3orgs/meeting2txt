"""Download the optional gated speaker model into the normal Hugging Face cache."""
import argparse
import getpass
import sys

from speech import SPEAKER_MODEL, _cached_model

REQUIRED = ("config.yaml", "segmentation/pytorch_model.bin",
            "embedding/pytorch_model.bin", "plda/plda.npz", "plda/xvec_transform.npz")


def check():
    return _cached_model(SPEAKER_MODEL, REQUIRED)


def download():
    from huggingface_hub import snapshot_download
    token = (getpass.getpass("Hugging-Face-Lesetoken: ") if sys.stdin.isatty()
             else sys.stdin.readline().strip())
    if not token:
        raise ValueError("Ein persönlicher Hugging-Face-Lesetoken fehlt.")
    snapshot_download(SPEAKER_MODEL, token=token)
    del token
    path = check()
    from whisperx.diarize import DiarizationPipeline
    DiarizationPipeline(model_name=path, device="cpu")
    print("Sprechermodell ist lokal installiert und wurde geladen.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    try:
        if args.download:
            download()
        else:
            print(check())
    except Exception as error:
        # Authentication and network errors can contain private URL details.
        print("Sprechermodell nicht bereit. Bitte Modellbedingungen akzeptieren, "
              "Lesetoken und Internetverbindung prüfen. " + type(error).__name__, file=sys.stderr)
        sys.exit(1)
