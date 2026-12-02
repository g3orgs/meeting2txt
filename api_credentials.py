"""Per-user credential storage for the OpenAI transcription endpoint."""
from pathlib import Path
from tempfile import NamedTemporaryFile


def key_path(settings):
    return Path(settings.fileName()).with_name("openai-api-key")


def saved_openai_key(settings):
    try:
        return key_path(settings).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


def save_openai_key(settings, key):
    path = key_path(settings)
    if not key:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(key)
            handle.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
