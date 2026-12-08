"""Per-user credential storage for OpenAI and custom server endpoints."""
from pathlib import Path
from tempfile import NamedTemporaryFile


KEY_FILES = {
    "openai": "openai-api-key",
    "server": "server-api-key",
    "text-server": "text-server-api-key",
}


def key_path(settings, provider="openai"):
    return Path(settings.fileName()).with_name(KEY_FILES[provider])


def saved_api_key(settings, provider):
    try:
        return key_path(settings, provider).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


def save_api_key(settings, provider, key):
    path = key_path(settings, provider)
    key = key.strip()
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


def saved_openai_key(settings):
    return saved_api_key(settings, "openai")


def save_openai_key(settings, key):
    save_api_key(settings, "openai", key)
