import errno
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import transcripts
from recording import Recording, recordings
from project_file import PROJECT_FILE, ensure_project, is_project
from transcripts import (
    TranscriptFiles, export_result, load_result, render_result, save_result,
    source_fingerprint,
)


def part(start, end, text, speaker="", track=0):
    return dict(start=start, end=end, text=text, speaker=speaker, track=track, words=[])


class TranscriptFileTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.audio = self.root / "Überblick Nr. 1.wav"
        self.audio.write_bytes(b"recording")
        self.files = TranscriptFiles.for_import(self.audio)
        self.paths = [self.audio]
        self.lines = [part(59.9995, 61.25, "Guten\tTag.\nWeiter.")]

    def test_unicode_overlap_rounding_and_empty_exports(self):
        lines = [*self.lines, part(59.0005, 60.1005, "Grüße", "Ich")]
        srt = render_result(lines, "srt")
        self.assertEqual(srt, "1\n00:00:59,001 --> 00:01:00,101\nIch: Grüße\n\n"
                             "2\n00:01:00,000 --> 00:01:01,250\nGuten Tag. Weiter.\n\n")
        self.assertEqual(render_result(lines, "audacity").splitlines(),
                         ["59.001\t60.101\tIch: Grüße", "60.000\t61.250\tGuten Tag. Weiter."])
        self.assertEqual(render_result(lines, "txt").splitlines()[0], "[00:00:59] Ich: Grüße")
        self.assertNotIn("Sprecher", srt)
        vtt = render_result([part(1.25, 2.5, 'A < B & C', 'Jürgen & Team')], "vtt")
        self.assertEqual(vtt, "WEBVTT\n\n00:00:01.250 --> 00:00:02.500\n"
                              "<v Jürgen &amp; Team>A &lt; B &amp; C</v>\n\n")
        self.assertEqual(render_result([], "vtt"), "WEBVTT\n\n")
        for fmt in ("srt", "vtt", "audacity", "txt"):
            export = self.root / f"Export – {fmt}"
            export_result(export, [], fmt)
            self.assertEqual(export.read_bytes(), b"WEBVTT\n\n" if fmt == "vtt" else b"")
            with self.assertRaises(FileExistsError):
                export_result(export, lines, fmt)
            export_result(export, lines, fmt, overwrite=True)
            self.assertIn("Grüße", export.read_text(encoding="utf-8"))

    def test_input_and_base_revision_checks(self):
        before = source_fingerprint(self.paths)
        save_result(self.files, self.paths, self.lines, expected_sources=before)
        _, rev = load_result(self.files, self.paths, with_revision=True)
        save_result(self.files, self.paths, self.lines, speakers=True, expected_base_revision=rev)
        self.assertEqual(load_result(self.files, self.paths, speakers=True), self.lines)
        save_result(self.files, self.paths, [])
        self.assertEqual(load_result(self.files, self.paths), [])
        self.assertIsNone(load_result(self.files, self.paths, speakers=True))
        with self.assertRaises(RuntimeError):
            save_result(self.files, self.paths, self.lines, speakers=True, expected_base_revision=rev)
        self.audio.write_bytes(b"other audio")
        with self.assertRaises(RuntimeError):
            save_result(self.files, self.paths, self.lines, expected_sources=before)
        self.assertIsNone(load_result(self.files, self.paths))

    def test_copied_audio_reuses_transcript_and_speaker_revision(self):
        save_result(self.files, self.paths, self.lines)
        _, revision = load_result(self.files, self.paths, with_revision=True)
        save_result(self.files, self.paths, self.lines, speakers=True, expected_base_revision=revision)
        copied = self.audio.with_name("copy" + self.audio.suffix)
        copied.write_bytes(self.audio.read_bytes())
        self.assertNotEqual(copied.stat().st_ino, self.audio.stat().st_ino)
        self.assertEqual(load_result(self.files, [copied], with_revision=True), (self.lines, revision))
        self.assertEqual(load_result(self.files, [copied], speakers=True), self.lines)
        copied.write_bytes(b"X" * copied.stat().st_size)
        self.assertIsNone(load_result(self.files, [copied]))

    def test_interrupted_srt_publish_repairs_on_load(self):
        save_result(self.files, self.paths, self.lines)
        older = self.files.base_srt.read_bytes()
        additional = [*self.lines, part(62, 63.5, "Wieder da.")]
        publish = transcripts._atomic_write

        def fail_srt(path, *args, **kwargs):
            if path == self.files.base_srt:
                raise OSError(errno.ENOSPC, "disk full")
            return publish(path, *args, **kwargs)

        with patch("transcripts._atomic_write", side_effect=fail_srt), self.assertRaises(OSError):
            save_result(self.files, self.paths, additional)
        self.assertEqual(self.files.base_srt.read_bytes(), older)
        self.assertEqual(load_result(self.files, self.paths), additional)
        self.assertIn("Wieder da.", self.files.base_srt.read_text())
        self.files.base_srt.write_bytes(older)
        self.assertEqual(load_result(self.files, self.paths), additional)
        self.assertEqual(self.files.base_srt.read_bytes(), older)

    def test_later_base_job_reuses_first_jobs_diarization(self):
        signature = source_fingerprint(self.paths)
        save_result(self.files, self.paths, self.lines, reuse_current=True)
        base, revision = load_result(self.files, self.paths, with_revision=True)
        save_result(self.files, self.paths, base, speakers=True, expected_base_revision=revision)
        save_result(self.files, self.paths, [], expected_sources=signature, reuse_current=True)
        self.assertEqual(load_result(self.files, self.paths, with_revision=True), (base, revision))
        self.assertEqual(load_result(self.files, self.paths, speakers=True), self.lines)

    def test_smb_verification_detects_rewrite_while_server_reports_old_metadata(self):
        self.audio.write_bytes(bytes(2 * 1024 * 1024))
        original_stat = Path.stat
        frozen = self.audio.stat()

        def cached_attributes(path, **kwargs):
            return frozen if path == self.audio else original_stat(path, **kwargs)

        with patch("transcripts._cifs", return_value=True), patch.object(Path, "stat", cached_attributes):
            expected = source_fingerprint(self.paths, refresh=True)
            save_result(self.files, self.paths, self.lines, expected_sources=expected)
            base = self.files.base_json.read_bytes()
            with self.audio.open("r+b") as data:
                data.seek(1_500_000)
                data.write(b"X")
            current = source_fingerprint(self.paths, refresh=True)
            self.assertIsNone(load_result(self.files, self.paths, verified_sources=current))
            with self.assertRaisesRegex(RuntimeError, "Audioquelle"):
                save_result(self.files, self.paths, [], expected_sources=expected)
            self.assertEqual(self.files.base_json.read_bytes(), base)

    def test_conflicts_and_corruption_preserve_files(self):
        self.files.base_srt.write_text("Eigene Untertitel")
        with self.assertRaises(FileExistsError):
            save_result(self.files, self.paths, self.lines)
        self.assertFalse(self.files.base_json.exists())
        self.assertEqual(self.files.base_srt.read_text(), "Eigene Untertitel")
        self.files.base_srt.unlink()
        save_result(self.files, self.paths, self.lines)
        original = self.files.base_json.read_bytes()
        self.files.base_srt.write_text("Eigene Fassung")
        self.assertEqual(load_result(self.files, self.paths), self.lines)
        with self.assertRaises(FileExistsError):
            save_result(self.files, self.paths, [])
        self.assertEqual(self.files.base_json.read_bytes(), original)
        self.assertEqual(self.files.base_srt.read_text(), "Eigene Fassung")
        doc = json.loads(original)
        doc["segments"][0]["start"] = "kaputt"
        self.files.base_json.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError, "Segmentzeiten"):
            load_result(self.files, self.paths)

    def test_rename_with_modified_subtitles_and_existing_target(self):
        entry = Recording.create(self.root, "Planung")
        for path in entry.paths:
            path.write_bytes(b"recording")
        files = TranscriptFiles.for_recording(entry)
        save_result(files, entry.paths, self.lines)
        save_result(files, entry.paths, self.lines, speakers=True)
        files.speakers_srt.write_text("Manuelle Bearbeitung")
        target = Recording(entry.folder.with_name(f"{entry.stamp} Fertig"), entry.stamp, "Fertig")
        new_files = TranscriptFiles.for_recording(target)
        target.folder.mkdir()
        new_files.base_srt.write_text("Fremde Datei")
        with self.assertRaises(FileExistsError):
            entry.renamed("Fertig")
        self.assertTrue(all(p.exists() for p in entry.paths))
        self.assertEqual(new_files.base_srt.read_text(), "Fremde Datei")
        new_files.base_srt.unlink()
        target.folder.rmdir()
        self.assertEqual(entry.renamed("Fertig"), target)
        self.assertEqual((target.folder / files.speakers_srt.name).read_text(), "Manuelle Bearbeitung")
        self.assertFalse(files.base_json.exists())
        self.assertTrue(new_files.base_srt.exists())
        self.assertEqual(load_result(new_files, target.paths), self.lines)
        self.assertEqual(load_result(new_files, target.paths, speakers=True), self.lines)
        self.assertNotEqual(new_files.speakers_srt.read_text(), "Manuelle Bearbeitung")

    def test_meeting_folders_and_legacy_recording_rename(self):
        first = Recording.create(self.root, "Statusmeeting Thema")
        second = Recording.create(self.root, "Statusmeeting Thema")
        self.assertNotEqual(first.folder, second.folder)
        self.assertEqual(first.folder.name, first.stem)
        for path in (*first.paths, *second.paths):
            path.write_bytes(b"recording")
        renamed = first.renamed("Planung")
        self.assertEqual(renamed.folder.name, renamed.stem)
        self.assertTrue(all(path.exists() for path in second.paths))

        day = self.root / "2025-01-01"
        day.mkdir()
        legacy = Recording(day, "09-00-00", "Alt")
        for path in legacy.paths:
            path.write_bytes(b"recording")
        old_files = TranscriptFiles.for_recording(legacy)
        save_result(old_files, legacy.paths, self.lines)
        migrated = legacy.renamed("Neu")
        self.assertEqual(migrated.folder, day / "09-00-00 Neu")
        self.assertEqual(load_result(TranscriptFiles.for_recording(migrated), migrated.paths), self.lines)
        self.assertFalse(any(path.exists() for path in legacy.paths))
        from recording import recordings
        self.assertIn(migrated, list(recordings(self.root)))
        self.assertIn(renamed, list(recordings(self.root)))
        self.assertIn(second, list(recordings(self.root)))

    def test_project_marker_and_single_track_manifests(self):
        self.assertFalse(is_project(self.root))
        for fmt, quality, track in (("flac", "Standard", "Mikro"),
                                    ("mp3", "96 kbit/s", "Gespräch"),
                                    ("ogg", "64 kbit/s", "Mikro")):
            entry = Recording.create(self.root, "Einzelspur " + fmt, fmt, quality, (track,))
            self.assertTrue(is_project(self.root))
            self.assertEqual(ensure_project(self.root).name, PROJECT_FILE)
            self.assertEqual(entry.tracks, (track,))
            self.assertEqual(entry.paths[0].suffix, "." + fmt)
            entry.paths[0].write_bytes(b"audio")
            self.assertIn(entry, list(recordings(self.root)))
            files = TranscriptFiles.for_recording(entry)
            save_result(files, entry.paths, [part(0, 1, "Text", track=0)])
            files.base_txt.write_text("[00:00:00] Text\n", encoding="utf-8")
            moved = entry.renamed("Neuer Titel " + fmt)
            self.assertEqual(moved.tracks, (track,))
            self.assertEqual(moved.format, fmt)
            self.assertIn(moved, list(recordings(self.root)))
            self.assertEqual(TranscriptFiles.for_recording(moved).base_txt.read_text(),
                             "[00:00:00] Text\n")
            self.assertFalse(files.base_txt.exists())

    def test_external_audio_can_be_imported_into_project(self):
        source = self.root / "Externes Meeting.ogg"
        source.write_bytes(b"external audio")
        project = self.root / "Neues Projekt"
        project.mkdir()
        entry = Recording.import_file(project, source, "Besprechung")
        self.assertEqual(entry.tracks, ("Gespräch",))
        self.assertEqual(entry.format, "ogg")
        self.assertEqual(entry.paths[0].read_bytes(), source.read_bytes())
        self.assertIn(entry, list(recordings(project)))
        self.assertTrue(is_project(project))

    def test_invalid_project_marker_is_rejected(self):
        marker = self.root / PROJECT_FILE
        marker.write_text('{"application":"other","version":1}', encoding="utf-8")
        self.assertFalse(is_project(self.root))
        with self.assertRaisesRegex(ValueError, "Projektdatei"):
            ensure_project(self.root)
        with self.assertRaisesRegex(ValueError, "Projektdatei"):
            Recording.create(self.root, "Nicht erstellen")


if __name__ == "__main__":
    unittest.main()
