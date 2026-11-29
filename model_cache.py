"""Find local Hugging Face hub caches used by meeting2txt."""
import json
import os
import sys
from pathlib import Path


MODELS = {
    "base": ("Systran/faster-whisper-small", ("model.bin", "tokenizer.json")),
    "speaker": ("pyannote/speaker-diarization-community-1",
                ("config.yaml", "segmentation/pytorch_model.bin", "embedding/pytorch_model.bin",
                 "plda/plda.npz", "plda/xvec_transform.npz")),
}
ALIGNMENT_FILE = "wav2vec2_voxpopuli_base_10k_asr_de.pt"


def alignment_checkpoint():
    cache_home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    torch_home = Path(os.environ.get("TORCH_HOME") or cache_home / "torch")
    checkpoint = torch_home / "hub" / "checkpoints" / ALIGNMENT_FILE
    return str(checkpoint) if checkpoint.is_file() else None


def default_cache():
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"]).expanduser()
    if os.environ.get("HF_HOME"):
        return Path(os.environ["HF_HOME"]).expanduser() / "hub"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "huggingface" / "hub"


def configured_cache(settings):
    path = str(settings.value("models/hf_hub_cache", "") or "").strip()
    return Path(path).expanduser() if path else None


def set_cache_environment(settings, process_environment):
    path = configured_cache(settings)
    if path:
        process_environment.insert("HF_HUB_CACHE", str(path))


def model_in_cache(cache, repository, required):
    folder = cache / ("models--" + repository.replace("/", "--")) / "snapshots"
    if not folder.is_dir():
        return None
    for snapshot in sorted(folder.iterdir(), reverse=True):
        if snapshot.is_dir() and all((snapshot / name).is_file() for name in required):
            return str(snapshot)
    return None


def scan(directory):
    root = Path(directory).expanduser().resolve()
    if not root.is_dir():
        return {"cache": str(root), "models": {key: None for key in MODELS},
                "names": {key: value[0] for key, value in MODELS.items()},
                "alignment": alignment_checkpoint()}
    candidates = {root}
    for current, directories, _ in os.walk(root):
        path = Path(current)
        depth = len(path.relative_to(root).parts)
        if depth > 4:
            directories[:] = []
            continue
        if path.name.startswith("models--"):
            candidates.add(path.parent)
            directories[:] = []
        else:
            directories[:] = [name for name in directories if name not in (".git", ".venv", "venv")]
    best = None
    for candidate in candidates:
        found = {key: model_in_cache(candidate, repo, required)
                 for key, (repo, required) in MODELS.items()}
        score = sum(bool(value) for value in found.values())
        if best is None or score > best[0] or (score == best[0] and candidate == root):
            best = score, candidate, found
    _, cache, found = best
    return {"cache": str(cache), "models": found,
            "names": {key: value[0] for key, value in MODELS.items()},
            "alignment": alignment_checkpoint()}


if __name__ == "__main__":
    try:
        print(json.dumps(scan(sys.argv[1] if len(sys.argv) > 1 else default_cache()), ensure_ascii=False))
    except (OSError, ValueError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
