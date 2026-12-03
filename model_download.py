"""Download the pinned Qwen snapshot and report actual received bytes."""
import hashlib
import time
from urllib.request import Request, urlopen

from i18n import tr
from model_cache import REDACTION_FILES, REDACTION_REPOSITORY, REDACTION_REVISION, model_locations
from transcripts import directory_lock


def download_qwen(cache, report):
    from huggingface_hub import get_hf_file_metadata, hf_hub_url

    snapshot = model_locations(cache)["redaction"] / "snapshots" / REDACTION_REVISION
    snapshot.mkdir(parents=True, exist_ok=True)
    with directory_lock(snapshot):
        cached = 0
        pending = []
        for name in REDACTION_FILES:
            target = snapshot / name
            if target.is_file():
                cached += target.stat().st_size
                continue
            url = hf_hub_url(REDACTION_REPOSITORY, name, revision=REDACTION_REVISION)
            metadata = get_hf_file_metadata(url, token=False)
            if metadata.size is None or metadata.size <= 0:
                raise RuntimeError(tr("Dateigröße für {name} konnte nicht ermittelt werden.", name=name))
            pending.append((target, url, metadata.size, metadata.etag))
        total = cached + sum(size for _, _, size, _ in pending)
        received = 0
        report(stage="downloading", ready=cached, total=total, received=received)
        for target, url, size, etag in pending:
            partial = target.with_name(target.name + ".part")
            existing = partial.stat().st_size if partial.is_file() else 0
            if existing >= size:
                existing = 0
            headers = {"Accept-Encoding": "identity"}
            if existing:
                headers["Range"] = f"bytes={existing}-"
            with urlopen(Request(url, headers=headers), timeout=30) as response:
                if response.status == 206:
                    if response.headers.get("Content-Range") != f"bytes {existing}-{size - 1}/{size}":
                        raise RuntimeError(tr("Der Server liefert einen unerwarteten Dateibereich für {filename}.",
                                              filename=target.name))
                elif existing:
                    existing = 0
                done = existing
                tick = time.monotonic()
                report(stage="downloading", ready=cached + done, total=total, received=received)
                with partial.open("ab" if existing else "wb") as stream:
                    while chunk := response.read(256 * 1024):
                        done += len(chunk)
                        if done > size:
                            raise RuntimeError(tr("Der Server liefert zu viele Daten für {filename}.",
                                                  filename=target.name))
                        stream.write(chunk)
                        received += len(chunk)
                        now = time.monotonic()
                        if now - tick >= 0.25:
                            report(stage="downloading", ready=cached + done, total=total, received=received)
                            tick = now
            if done != size:
                raise RuntimeError(tr("Download unvollständig: {filename}.", filename=target.name))
            report(stage="checking", ready=cached + size, total=total, received=received)
            if etag and len(etag) == 64:
                with partial.open("rb") as stream:
                    digest = hashlib.sha256()
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(chunk)
                if digest.hexdigest() != etag:
                    partial.unlink()
                    raise RuntimeError(tr("Prüfsumme stimmt nicht: {filename}.", filename=target.name))
            partial.replace(target)
            cached += size
        report(stage="checking", ready=cached, total=total, received=received)
