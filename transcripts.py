"""Local WhisperX checkpoints and human-readable transcript exports."""
from contextlib import contextmanager
from dataclasses import astuple, dataclass
from decimal import Decimal, ROUND_HALF_UP
import errno
import fcntl
from functools import lru_cache
import hashlib
import html
import json
import math
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
import uuid

from i18n import WorkerMessage


@dataclass(frozen=True)
class TranscriptFiles:
    prefix: Path
    imported: bool

    @classmethod
    def for_recording(cls, entry):
        return cls(entry.folder / (entry.stem + ".meeting2txt"), False)

    @classmethod
    def for_import(cls, path):
        path = Path(path)
        name = path.name
        if len(os.fsencode(name + ".meeting2txt.sprecher.json")) > 255:
            digest = hashlib.sha256(os.fsencode(name)).hexdigest()[:16]
            short = path.stem.encode("utf-8")[:190].decode("utf-8", errors="ignore")
            name = f"{short}-{digest}{path.suffix}"
        return cls(path.with_name(name + ".meeting2txt"), True)

    @property
    def base_json(self):
        return self.prefix.with_name(self.prefix.name + ".json")

    @property
    def base_srt(self):
        return self.prefix.with_name(self.prefix.name + ".srt")

    @property
    def base_txt(self):
        return self.prefix.with_name(self.prefix.name + ".txt")

    @property
    def speakers_json(self):
        return self.prefix.with_name(self.prefix.name + ".sprecher.json")

    @property
    def speakers_srt(self):
        return self.prefix.with_name(self.prefix.name + ".sprecher.srt")

    @property
    def speakers_txt(self):
        return self.prefix.with_name(self.prefix.name + ".sprecher.txt")

    def pair(self, speakers):
        if speakers:
            return self.speakers_json, self.speakers_srt
        return self.base_json, self.base_srt


@contextmanager
def directory_lock(folder):
    """Serialize brief checkpoint and rename transactions across processes."""
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


@lru_cache(maxsize=32)
def _cifs(device):
    # SMB may report a new modification time after close or rename, even when
    # every audio byte is unchanged. Mount IDs need no path unescaping.
    identifier = f"{os.major(device)}:{os.minor(device)}"
    try:
        with open("/proc/self/mountinfo", encoding="utf-8", errors="replace") as mounts:
            for line in mounts:
                fields, _, fs = line.partition(" - ")
                if fields.split()[2] == identifier:
                    return fs.split()[0] in {"cifs", "smb3", "smbfs"}
    except FileNotFoundError:
        pass
    return False


@dataclass(frozen=True)
class _Signature:
    size: int
    mtime_ns: int
    inode: int | None = None
    sha256: str | None = None
    ctime_ns: int | None = None

    def same_stat(self, stat):
        return (self.size == stat.st_size and self.mtime_ns == stat.st_mtime_ns
                and self.inode in (None, stat.st_ino) and self.ctime_ns in (None, stat.st_ctime_ns))

    def same_audio(self, other):
        if self.size != other.size:
            return False
        if self.sha256 and other.sha256:
            return self.sha256 == other.sha256
        return (self.mtime_ns == other.mtime_ns and
                (self.inode is None or other.inode is None or self.inode == other.inode))


def _stat_key(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _hash_file(path, key):
    checksum = hashlib.sha256()
    with path.open("rb") as audio:
        for block in iter(lambda: audio.read(1024 * 1024), b""):
            checksum.update(block)
    # Cache only a consistent read. Large audio is hashed outside directory locks.
    if _stat_key(path.stat()) != key:
        raise InterruptedError(WorkerMessage("Die Audioquelle wurde während der Prüfung geändert."))
    return checksum.hexdigest()


_cached_hash = lru_cache(maxsize=32)(_hash_file)


def _signature(path, known=None, *, refresh=False, verify_changes=False):
    for _ in range(3):
        stat = path.stat()
        remote = _cifs(stat.st_dev)
        # SMB can temporarily report old metadata after edits. Preserve the
        # stricter checks there, while storing content hashes on every filesystem.
        direct = refresh or stat.st_size <= 1024 * 1024 or (remote and verify_changes)
        if not direct and known and known.sha256 and known.same_stat(stat):
            checksum = known.sha256
        else:
            try:
                read_hash = _hash_file if direct else _cached_hash
                checksum = read_hash(path, _stat_key(stat))
            except InterruptedError:
                continue
        return _Signature(stat.st_size, stat.st_mtime_ns, stat.st_ino, checksum, stat.st_ctime_ns)
    raise RuntimeError(WorkerMessage("Die Audioquelle ändert sich noch. Bitte erneut versuchen."))


def source_fingerprint(paths, *, refresh=False):
    """Use refresh=True to verify audio bytes directly for an explicit user action."""
    return tuple(_signature(Path(path), refresh=refresh) for path in paths)


@contextmanager
def _source_transaction(files, paths, known, *, refresh=False, verify_changes=False):
    for _ in range(3):
        signature = tuple(_signature(Path(path), reference, refresh=refresh, verify_changes=verify_changes)
                          for path, reference in zip(paths, known))
        with directory_lock(files.prefix.parent):
            if all(s.same_stat(Path(p).stat()) for s, p in zip(signature, paths)):
                yield signature
                return
    raise RuntimeError(WorkerMessage("Die Audioquelle ändert sich noch. Bitte erneut versuchen."))


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _validate(segments, track_count):
    if not isinstance(segments, list):
        raise ValueError(WorkerMessage("Die Segmentliste fehlt."))
    for part in segments:
        if not isinstance(part, dict):
            raise ValueError(WorkerMessage("Ungültiges Transkriptsegment."))
        start, end = part.get("start"), part.get("end")
        if not (_number(start) and _number(end) and 0 <= start <= end):
            raise ValueError(WorkerMessage("Ungültige Segmentzeiten."))
        track = part.get("track")
        if type(track) is not int or not 0 <= track < track_count:
            raise ValueError(WorkerMessage("Unbekannte Audiospur im Transkript."))
        if not isinstance(part.get("text"), str) or not isinstance(part.get("speaker"), str):
            raise ValueError(WorkerMessage("Text oder Sprecherlabel fehlt."))
        words = part.get("words")
        if not isinstance(words, list):
            raise ValueError(WorkerMessage("Die Wortliste fehlt."))
        for word in words:
            if not isinstance(word, dict) or not isinstance(word.get("word"), str):
                raise ValueError(WorkerMessage("Ungültiger Eintrag in der Wortliste."))
            if any(word.get(k) is not None and not _number(word[k]) for k in ("start", "end")):
                raise ValueError(WorkerMessage("Ungültige Wortzeiten."))


def _milliseconds(value):
    return int((Decimal(str(value)) * 1000).to_integral_value(rounding=ROUND_HALF_UP))


def _stamp(milliseconds):
    total, ms = divmod(milliseconds, 1000)
    minutes, seconds = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02},{ms:03}"


_SRT_TIMING = re.compile(
    r"(?P<start>\d+:\d{2}:\d{2}[,.]\d{3})[ \t]+-->[ \t]+"
    r"(?P<end>\d+:\d{2}:\d{2}[,.]\d{3})(?:[ \t].*)?"
)


def read_srt(path):
    """Read an existing subtitle export without registering it as a checkpoint."""
    text = Path(path).read_text(encoding="utf-8-sig")

    def seconds(stamp):
        hours, minutes, remainder = stamp.replace(",", ".").split(":")
        return int(hours) * 3600 + int(minutes) * 60 + float(remainder)

    segments = []
    for block in re.split(r"\n[ \t]*\n", text.strip()):
        lines = block.splitlines()
        if lines and lines[0].strip().isdigit():
            lines = lines[1:]
        if len(lines) < 2:
            continue
        match = _SRT_TIMING.fullmatch(lines[0].strip())
        if not match:
            continue
        start, end = seconds(match["start"]), seconds(match["end"])
        body = " ".join(line.strip() for line in lines[1:]).strip()
        if body and end >= start:
            segments.append({"start": start, "end": end, "text": body,
                             "speaker": "", "track": 0, "words": []})
    if not segments:
        raise ValueError(WorkerMessage("Keine lesbaren Untertitel in {file}.", file=Path(path).name))
    return segments


def render_result(segments, fmt):
    if fmt not in ("txt", "srt", "vtt", "audacity"):
        raise ValueError(WorkerMessage("Unbekanntes Exportformat: {fmt}", fmt=fmt))
    rows = []
    for part in sorted(segments, key=lambda s: (s["start"], s["track"])):
        text = " ".join(part["text"].split())
        if not text:
            continue
        speaker = " ".join(part["speaker"].split())
        line = f"{speaker}: {text}" if speaker else text
        start = _milliseconds(part["start"])
        end = max(start + 1, _milliseconds(part["end"]))
        if fmt == "srt":
            rows.append(f"{len(rows) + 1}\n{_stamp(start)} --> {_stamp(end)}\n{line}\n")
        elif fmt == "vtt":
            cue = html.escape(text, quote=False)
            if speaker:
                cue = f"<v {html.escape(speaker, quote=True)}>{cue}</v>"
            rows.append(f"{_stamp(start).replace(',', '.')} --> {_stamp(end).replace(',', '.')}\n{cue}\n")
        elif fmt == "audacity":
            rows.append(f"{start // 1000}.{start % 1000:03}\t{end // 1000}.{end % 1000:03}\t{line}")
        else:
            rows.append(f"[{_stamp(start).split(',')[0]}] {line}")
    body = "\n".join(rows) + ("\n" if rows else "")
    return "WEBVTT\n\n" + body if fmt == "vtt" else body


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _atomic_write(path, data, *, overwrite):
    """Publish complete bytes in the destination directory, including on SMB."""
    if path.is_symlink():
        raise FileExistsError(WorkerMessage("Das Ziel ist ein symbolischer Link: {path}", path=path))
    with NamedTemporaryFile(dir=path.parent, prefix=".meeting2txt-", suffix=".tmp",
                            delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        if overwrite:
            os.replace(temporary, path)
            return
        try:
            os.link(temporary, path)
        except OSError as exc:
            if exc.errno not in (errno.ENOTSUP, errno.EPERM, errno.ENOSYS):
                raise
            # Filesystems without hard links still support exclusive creation.
            with path.open("xb"):
                pass
            try:
                os.replace(temporary, path)
            except OSError:
                path.unlink()
                raise
    finally:
        temporary.unlink(missing_ok=True)


def export_result(path, segments, fmt, *, overwrite=False):
    _atomic_write(Path(path), render_result(segments, fmt).encode("utf-8"), overwrite=overwrite)


def _write_document(path, document, *, overwrite):
    data = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    _atomic_write(path, (data + "\n").encode("utf-8"), overwrite=overwrite)


def _finish_publication(path, document):
    # Expire permission to repair an old generated SRT once the pair is
    # published. A user may later restore exactly those old subtitle bytes.
    if document.pop("previous_srt_sha256", None) is not None:
        _write_document(path, document, overwrite=True)


def _document(files, speakers):
    path, _ = files.pair(speakers)
    if path.is_symlink():
        raise FileExistsError(WorkerMessage("Das Ziel ist ein symbolischer Link: {path}", path=path))
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    try:
        doc = json.loads(raw)
        if not isinstance(doc, dict) or doc.get("format") != "meeting2txt":
            raise ValueError(WorkerMessage("Keine meeting2txt-Ergebnisdatei."))
        if doc.get("version") != 1 or doc.get("variant") != ("speakers" if speakers else "base"):
            raise ValueError(WorkerMessage("Unbekannte Version oder Variante."))
        inputs = doc.get("sources")
        if not isinstance(inputs, list) or len(inputs) not in ((1,) if files.imported else (1, 2)):
            raise ValueError(WorkerMessage("Die gespeicherten Audiospuren passen nicht."))
        count = len(inputs)
        for values in inputs:
            if (not isinstance(values, list) or len(values) not in (2, 4, 5)
                    or any(type(i) is not int for i in values[:3])
                    or (len(values) >= 4 and values[3] is not None
                        and (not isinstance(values[3], str) or len(values[3]) != 64))
                    or (len(values) == 5 and type(values[4]) is not int)):
                raise ValueError(WorkerMessage("Ungültige Quelldaten."))
        if not isinstance(doc.get("revision"), str) or not doc["revision"]:
            raise ValueError(WorkerMessage("Die Revisionskennung fehlt."))
        if speakers and not isinstance(doc.get("base_revision"), str):
            raise ValueError(WorkerMessage("Die Referenz auf das Basistranskript fehlt."))
        _validate(doc.get("segments"), count)
        if _digest(render_result(doc["segments"], "srt").encode("utf-8")) != doc.get("srt_sha256"):
            raise ValueError(WorkerMessage("Die gespeicherten Untertiteldaten sind inkonsistent."))
    except (ValueError, UnicodeError) as exc:
        raise ValueError(WorkerMessage("Transkriptdatei {file} kann nicht gelesen werden. {error}", file=path.name, error=exc)) from exc
    return doc


def _srt_hash(path):
    if path.is_symlink():
        raise FileExistsError(WorkerMessage("Das Ziel ist ein symbolischer Link: {path}", path=path))
    try:
        return _digest(path.read_bytes())
    except FileNotFoundError:
        return None


def _stored_signatures(doc):
    return tuple(_Signature(*fields) for fields in doc["sources"])


def _same_audio(left, right):
    return len(left) == len(right) and all(a.same_audio(b) for a, b in zip(left, right))


def _current(doc, signature):
    return doc is not None and _same_audio(_stored_signatures(doc), signature)


def load_result(files, paths, *, speakers=False, verified_sources=None, with_revision=False):
    try:
        # Check the checkpoint again after potentially slow network reads.
        # Existing metadata lets an unchanged, large import skip the audio read.
        path, srt = files.pair(speakers)
        with directory_lock(files.prefix.parent):
            doc = _document(files, speakers)
            if doc is None:
                return None
            seen = _stat_key(path.stat())
        known = verified_sources if verified_sources is not None else _stored_signatures(doc)
        if len(known) != len(paths):
            return None
        with _source_transaction(files, paths, known, verify_changes=verified_sources is not None) as signature:
            if seen != _stat_key(path.stat()):
                doc = _document(files, speakers)
            if not _current(doc, signature):
                return None
            if speakers:
                base = _document(files, False)
                if not _current(base, signature) or doc["base_revision"] != base["revision"]:
                    return None
            # JSON commits first. Repair a missing/old generated SRT after an
            # interrupted write, leaving independent edits to the SRT alone.
            digest = _srt_hash(srt)
            if digest is None or (digest != doc["srt_sha256"] and digest == doc.get("previous_srt_sha256")):
                export_result(srt, doc["segments"], "srt", overwrite=digest is not None)
            _finish_publication(path, doc)
            if any(not source.sha256 for source in _stored_signatures(doc)):
                # Older results may lack hashes. Upgrade only after the old
                # signature matched, keeping the base/speaker revision link.
                doc["sources"] = list(map(astuple, signature))
                try:
                    _write_document(path, doc, overwrite=True)
                except OSError:
                    pass  # Existing results are still usable on read-only media.
            if with_revision:
                return doc["segments"], doc["revision"]
            return doc["segments"]
    except FileNotFoundError:
        return None


def save_result(files, paths, segments, *, speakers=False, expected_sources=None,
                expected_base_revision=None, reuse_current=False):
    track_count = len(paths)
    if track_count not in ((1,) if files.imported else (1, 2)):
        raise ValueError(WorkerMessage("Unpassende Anzahl Audioquellen."))
    _validate(segments, track_count)
    segments = sorted(segments, key=lambda s: (s["start"], s["track"]))
    subtitles = render_result(segments, "srt").encode("utf-8")
    references = expected_sources if expected_sources is not None else [None] * len(paths)
    if len(references) != len(paths):
        raise ValueError(WorkerMessage("Unpassende Anzahl von Audio-Prüfsummen."))
    with _source_transaction(files, paths, references, refresh=expected_sources is not None) as signature:
        if expected_sources is not None and not _same_audio(signature, expected_sources):
            raise RuntimeError(WorkerMessage("Die Audioquelle hat sich während der Verarbeitung geändert."))
        previous = _document(files, speakers)
        if reuse_current and not speakers and _current(previous, signature):
            return
        path, srt = files.pair(speakers)
        old_hash = _srt_hash(srt)
        if old_hash is not None and (previous is None or old_hash not in (
                previous["srt_sha256"], previous.get("previous_srt_sha256"))):
            raise FileExistsError(WorkerMessage("{file} existiert bereits und enthält eigene Änderungen.", file=srt.name))
        document = dict(format="meeting2txt", version=1, variant="speakers" if speakers else "base",
                        sources=list(map(astuple, signature)), revision=uuid.uuid4().hex, segments=segments,
                        srt_sha256=_digest(subtitles))
        if old_hash is not None and old_hash != document["srt_sha256"]:
            document["previous_srt_sha256"] = old_hash
        if speakers:
            base = _document(files, False)
            if (not _current(base, signature) or
                    (expected_base_revision is not None and base["revision"] != expected_base_revision)):
                raise RuntimeError(WorkerMessage("Das Basistranskript fehlt oder hat sich geändert."))
            document["base_revision"] = base["revision"]
        _write_document(path, document, overwrite=previous is not None)
        _atomic_write(srt, subtitles, overwrite=old_hash is not None)
        _finish_publication(path, document)


def adopt_base_srt(files, paths, segments, *, expected_sources):
    """Checkpoint readable legacy subtitles while preserving every original SRT byte."""
    _validate(segments, len(paths))
    with _source_transaction(files, paths, expected_sources, refresh=True) as signature:
        if not _same_audio(signature, expected_sources):
            raise RuntimeError(WorkerMessage("Die Audioquelle hat sich während der Verarbeitung geändert."))
        previous = _document(files, False)
        if previous is not None:
            if _current(previous, signature):
                return
            raise ValueError(WorkerMessage("Das Basistranskript fehlt oder hat sich geändert."))
        document = dict(format="meeting2txt", version=1, variant="base",
                        sources=list(map(astuple, signature)), revision=uuid.uuid4().hex,
                        segments=segments, srt_sha256=_digest(render_result(segments, "srt").encode("utf-8")))
        _write_document(files.base_json, document, overwrite=False)


def sidecars_to_move(before, after):
    """Caller holds the directory lock. Only move artifacts of known origin."""
    moves = []
    for speakers in (False, True):
        src_json, src_srt = before.pair(speakers)
        dst_json, dst_srt = after.pair(speakers)
        for target in (dst_json, dst_srt):
            if os.path.lexists(target):
                raise FileExistsError(WorkerMessage("Zieldatei existiert bereits: {file}", file=target.name))
        try:
            doc = _document(before, speakers)
        except ValueError as exc:
            raise OSError(str(exc)) from exc
        if doc:
            moves.append((src_json, dst_json))
            digest = _srt_hash(src_srt)
            if digest is not None and digest in (doc["srt_sha256"], doc.get("previous_srt_sha256")):
                moves.append((src_srt, dst_srt))
    from speaker_names import load_assignments, names_path, named_srt_path
    for source, target in ((before.base_txt, after.base_txt),
                           (before.speakers_txt, after.speakers_txt),
                           (before.prefix.with_name(before.prefix.name + ".plan.json"),
                            after.prefix.with_name(after.prefix.name + ".plan.json"))):
        if source.exists():
            if os.path.lexists(target):
                raise FileExistsError(WorkerMessage("Zieldatei existiert bereits: {file}", file=target.name))
            moves.append((source, target))
    source_names, target_names = names_path(before), names_path(after)
    source_named_srt, target_named_srt = named_srt_path(before), named_srt_path(after)
    if os.path.lexists(target_names) or os.path.lexists(target_named_srt):
        raise FileExistsError(WorkerMessage("Sprecherdatei am neuen Namen existiert bereits."))
    if source_names.exists():
        try:
            load_assignments(before)
        except ValueError as exc:
            raise OSError(str(exc)) from exc
        moves.append((source_names, target_names))
        if source_named_srt.exists():
            moves.append((source_named_srt, target_named_srt))
    return moves
