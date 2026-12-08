"""Local meeting files with one or two independently encoded audio tracks."""
import os
import json
import math
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from i18n import format_number, tr
from transcripts import TranscriptFiles, directory_lock, sidecars_to_move
from project_file import ensure_project
from audio_formats import FORMATS, DEFAULT_QUALITY

TRACKS = ("Mikro", "Gespräch")


def clean_title(title):
    # Keep filenames portable and leave room for the timestamp and track suffix.
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', " ", title)
    return " ".join(title.split()).encode()[:160].decode(errors="ignore").strip(" .")


@dataclass(frozen=True)
class Recording:
    folder: Path
    stamp: str
    title: str

    @property
    def stem(self):
        return " ".join(filter(None, (self.stamp, self.title)))

    @property
    def paths(self):
        return tuple(self.folder / f"{self.stem} – {track}.{self.format}" for track in self.tracks)

    @property
    def metadata(self):
        path = self.folder / "aufnahme.json"
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(tr("Ungültige Aufnahmedatei: {path}", path=path))
            fmt, tracks = data.get("format"), data.get("tracks")
            if (not isinstance(fmt, str) or fmt not in FORMATS or
                    not isinstance(tracks, list) or not 1 <= len(tracks) <= 2 or
                    any(not isinstance(track, str) or track not in TRACKS for track in tracks) or
                    len(set(tracks)) != len(tracks) or
                    data.get("quality") not in FORMATS[fmt]):
                raise ValueError(tr("Ungültige Aufnahmedatei: {path}", path=path))
            return data
        return {"format": "opus", "tracks": list(TRACKS), "quality": "32 kbit/s"}

    @property
    def tracks(self):
        return tuple(self.metadata["tracks"])

    @property
    def format(self):
        return self.metadata["format"]

    def audio_stats(self):
        size = 0
        duration = None
        for path in self.paths:
            try:
                size += path.stat().st_size
                result = subprocess.run(
                    ["ffprobe", "-v", "error", "-show_entries", "format=duration",
                     "-of", "default=noprint_wrappers=1:nokey=1", str(path.resolve())],
                    capture_output=True, text=True, timeout=5, check=True,
                )
                seconds = float(result.stdout)
                if math.isfinite(seconds) and seconds >= 0:
                    duration = max(duration or 0, seconds)
            except (OSError, ValueError, subprocess.SubprocessError):
                continue
        return {"seconds": duration, "bytes": size}

    def audio_details(self):
        stats = self.audio_stats()
        minutes = tr("Dauer unbekannt") if stats["seconds"] is None else _display_amount(stats["seconds"] / 60, "min")
        return f"{minutes} · {_display_amount(stats['bytes'] / 1_000_000, 'MB')}"

    def reserve(self):
        with directory_lock(self.folder):
            files = TranscriptFiles.for_recording(self)
            for path in (*files.pair(False), *files.pair(True)):
                if os.path.lexists(path):
                    raise FileExistsError(tr("Ergebnisdatei existiert bereits: {path}", path=path))
            _reserve(self.paths)

    @classmethod
    def create(cls, project, title, fmt="opus", quality="32 kbit/s", tracks=TRACKS):
        if fmt not in FORMATS or quality not in FORMATS[fmt]:
            raise ValueError(tr("Unbekanntes Aufnahmeformat oder Qualitätsstufe."))
        tracks = tuple(tracks)
        if not 1 <= len(tracks) <= 2 or len(set(tracks)) != len(tracks) or any(track not in TRACKS for track in tracks):
            raise ValueError(tr("Mindestens eine Aufnahmespur wird benötigt."))
        ensure_project(project)
        now = datetime.now()
        day = project / now.strftime("%Y-%m-%d")
        day.mkdir(exist_ok=True)
        stamp = now.strftime("%H-%M-%S")
        number = 1
        while True:
            key = stamp if number == 1 else f"{stamp}_{number}"
            name = clean_title(title)
            folder = day / " ".join(filter(None, (key, name)))
            try:
                folder.mkdir()
            except FileExistsError:
                number += 1
                continue
            recording = cls(folder, key, name)
            try:
                (folder / "aufnahme.json").write_text(json.dumps(
                    {"format": fmt, "quality": quality, "tracks": list(tracks)}, ensure_ascii=False) + "\n",
                    encoding="utf-8")
                recording.reserve()
            except OSError:
                (folder / "aufnahme.json").unlink(missing_ok=True)
                folder.rmdir()
                raise
            return recording

    @classmethod
    def import_file(cls, project, source, title):
        source = Path(source)
        if not source.is_file() or source.stat().st_size == 0:
            raise ValueError(tr("Die Audiodatei fehlt oder ist leer."))
        fmt = source.suffix.lower().lstrip(".")
        if fmt not in FORMATS and fmt != "wav":
            raise ValueError(tr("Dieses Audioformat kann nicht importiert werden."))
        stored_format = "flac" if fmt == "wav" else fmt
        entry = cls.create(Path(project), title, stored_format,
                           DEFAULT_QUALITY[stored_format], ("Gespräch",))
        destination = entry.paths[0]
        try:
            if fmt == "wav":
                subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
                                "-y", "-i", str(source), "-c:a", "flac", str(destination)],
                               check=True)
            else:
                shutil.copyfile(source, destination)
            if destination.stat().st_size == 0:
                raise ValueError(tr("Die importierte Audiodatei ist leer."))
        except (OSError, ValueError, subprocess.CalledProcessError):
            destination.unlink(missing_ok=True)
            (entry.folder / "aufnahme.json").unlink(missing_ok=True)
            entry.folder.rmdir()
            raise
        return entry

    def delete(self, project):
        from speaker_names import named_srt_path, names_path
        from processing_plan import plan_path

        folder = self.folder
        dedicated = folder.name == self.stem
        day = folder.parent if dedicated else folder
        if (day.parent.resolve() != Path(project).resolve()
                or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day.name)
                or day.is_symlink() or folder.is_symlink()):
            raise ValueError(tr("Der Aufnahmeordner liegt außerhalb der erwarteten Projektstruktur."))
        with directory_lock(day):
            if dedicated:
                with directory_lock(folder):
                    shutil.rmtree(folder)
                return

            # Older recordings share their date folder with other meetings.
            files = TranscriptFiles.for_recording(self)
            paths = [*self.paths, *files.pair(False), *files.pair(True),
                     files.base_txt, files.speakers_txt, names_path(files), named_srt_path(files), plan_path(self)]
            for variant in ("Transkript", "Sprecher"):
                for suffix in ("", " – bereinigt"):
                    for extension in (".txt", ".srt", ".vtt"):
                        paths.append(folder / f"{self.stem} – {variant}{suffix}{extension}")
            for path in paths:
                path.unlink(missing_ok=True)

    def renamed(self, title):
        name = clean_title(title)
        new = Recording(self.folder, self.stamp, name)
        if new == self:
            return self
        day = self.folder.parent if self.folder.name == self.stem else self.folder
        destination = day / new.stem
        with directory_lock(day):
            if os.path.lexists(destination):
                raise FileExistsError(tr("Aufnahmeordner existiert bereits: {destination}", destination=destination))
            if self.folder == day:
                destination.mkdir()
                moved = []
                try:
                    before = TranscriptFiles.for_recording(self)
                    placed = Recording(destination, self.stamp, self.title)
                    pairs = list(zip(self.paths, placed.paths))
                    pairs.extend(sidecars_to_move(before, TranscriptFiles.for_recording(placed)))
                    for source, target in pairs:
                        os.replace(source, target)
                        moved.append((source, target))
                    return placed._rename_files(name)
                except OSError:
                    for source, target in reversed(moved):
                        os.replace(target, source)
                    destination.rmdir()
                    raise
            os.rename(self.folder, destination)
            moved = Recording(destination, self.stamp, self.title)
            try:
                return moved._rename_files(name)
            except OSError:
                os.rename(destination, self.folder)
                raise

    def _rename_files(self, name):
        new = Recording(self.folder, self.stamp, name)
        with directory_lock(self.folder):
            pairs = list(zip(self.paths, new.paths))
            pairs.extend(sidecars_to_move(TranscriptFiles.for_recording(self),
                                          TranscriptFiles.for_recording(new)))
            _reserve(target for _, target in pairs)
            moved = []
            try:
                for source, target in pairs:
                    os.replace(source, target)
                    moved.append((source, target))
            except OSError:
                for source, target in reversed(moved):
                    os.replace(target, source)
                for _, target in pairs[len(moved):]:
                    target.unlink(missing_ok=True)
                raise
        return new


def _reserve(paths):
    created = []
    try:
        for path in paths:
            with path.open("xb"):
                created.append(path)
    except OSError:
        for path in created:
            path.unlink()
        raise


def recordings(project):
    suffix = " – Mikro.opus"
    paths = list(project.glob("????-??-??/*" + suffix))
    paths.extend(project.glob("????-??-??/*/*" + suffix))
    found = set()
    for path in sorted(paths, reverse=True):
        stamp, _, title = path.name.removesuffix(suffix).partition(" ")
        if not re.fullmatch(r"\d{2}-\d{2}-\d{2}(?:_\d+)?", stamp):
            continue
        try:
            recording = Recording(path.parent, stamp, title)
            if all(p.is_file() and p.stat().st_size for p in recording.paths):
                found.add((recording.folder, recording.stamp))
                yield recording
        except (OSError, ValueError, KeyError, TypeError):
            continue
    for manifest in sorted(project.glob("????-??-??/*/aufnahme.json"), reverse=True):
        folder = manifest.parent
        stamp, _, title = folder.name.partition(" ")
        if not re.fullmatch(r"\d{2}-\d{2}-\d{2}(?:_\d+)?", stamp):
            continue
        if (folder, stamp) in found:
            continue
        try:
            recording = Recording(folder, stamp, title)
            if all(p.is_file() and p.stat().st_size for p in recording.paths):
                yield recording
        except (OSError, ValueError, KeyError):
            continue


def _display_amount(amount, unit):
    if 0 < amount < 0.01:
        return f"< {format_number(0.01, 2)} {unit}"
    return f"{format_number(amount, 2)} {unit}"


if __name__ == "__main__":
    from result_status import inspect_results
    from recording import recordings as project_recordings
    for entry in project_recordings(Path(sys.argv[1])):
        try:
            details = entry.audio_stats()
            details["results"] = inspect_results(entry)
        except (OSError, ValueError):
            continue
        print(json.dumps([str(entry.folder), entry.stamp, details]), flush=True)
