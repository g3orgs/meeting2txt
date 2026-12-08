"""Readiness comes from current files, with no redundant inference or overwritten legacy SRT."""
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from recording import Recording
from result_status import complete, inspect_results
from speaker_names import named_srt_path, save_assignments
from transcripts import TranscriptFiles, load_result, save_result
from transcribe_worker import run


class ResultStatusTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = Recording.create(self.root, "Demo", "flac", "Standard", ("Gespräch",))
        self.source.paths[0].write_bytes(b"audio fixture")
        self.files = TranscriptFiles.for_recording(self.source)
        self.parts = [{"start": 0, "end": 1, "text": "Demo text", "speaker": "Gespräch", "track": 0, "words": []}]

    def test_native_results_are_independent_and_stale_audio_never_stays_green(self):
        status = inspect_results(self.source)
        self.assertFalse(status["transcript"] or status["speakers"])
        save_result(self.files, self.source.paths, self.parts)
        save_assignments(self.files, {"Sprecher 1": "Mara"})
        status = inspect_results(self.source)
        self.assertTrue(complete(status))
        self.assertFalse(complete(status, speakers=True))
        save_result(self.files, self.source.paths, [{**self.parts[0], "speaker": "Sprecher 1"}], speakers=True)
        self.assertTrue(complete(inspect_results(self.source), speakers=True))
        self.source.paths[0].write_bytes(b"a different recording")
        stale = inspect_results(self.source)
        self.assertFalse(stale["transcript"] or stale["speakers"])

    def test_changed_base_revision_invalidates_previous_speaker_result(self):
        save_result(self.files, self.source.paths, self.parts)
        save_result(self.files, self.source.paths, self.parts, speakers=True)
        save_result(self.files, self.source.paths, [{**self.parts[0], "text": "New base"}])
        status = inspect_results(self.source)
        self.assertTrue(status["transcript"])
        self.assertFalse(status["speakers"])

    def test_named_legacy_srt_is_recognized_without_creating_checkpoints(self):
        self.files.base_srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nDemo text\n")
        status = inspect_results(self.source)
        self.assertTrue(status["transcript"])
        self.assertFalse(status["speakers"])
        target = named_srt_path(self.files)
        target.write_text("1\n00:00:00,000 --> 00:00:01,000\nMara: Demo text\n")
        original = target.read_bytes()
        status = inspect_results(self.source)
        self.assertTrue(complete(status, speakers=True))
        self.assertFalse(status["base_native"] or status["speaker_native"])
        self.assertEqual(target.read_bytes(), original)
        self.assertFalse(self.files.base_json.exists() or self.files.speakers_json.exists())
        self.files.speakers_json.write_text("old orphaned checkpoint")
        self.assertTrue(complete(inspect_results(self.source), speakers=True))

    def test_legacy_base_can_run_only_diarization_preserving_original_subtitles(self):
        original = b"7\r\n00:00:00,000 --> 00:00:01,000\r\nDemo text\r\n"
        self.files.base_srt.write_bytes(original)
        with (patch("speech.transcribe", side_effect=AssertionError("ASR must not run")) as asr,
              patch("speech.diarize", return_value=[{**self.parts[0], "speaker": "Sprecher 1"}]) as diarize,
              contextlib.redirect_stdout(io.StringIO())):
            run(self.source, True)
        asr.assert_not_called()
        diarize.assert_called_once()
        self.assertEqual(self.files.base_srt.read_bytes(), original)
        self.assertIsNotNone(load_result(self.files, self.source.paths, speakers=True))
        self.assertTrue(complete(inspect_results(self.source), speakers=True))

    def test_move_reuses_both_results_and_corruption_does_not_fall_back_to_stale_srt(self):
        save_result(self.files, self.source.paths, self.parts)
        save_result(self.files, self.source.paths, self.parts, speakers=True)
        destination = self.root / "moved"
        shutil.move(self.source.folder, destination)
        moved = Recording(destination, self.source.stamp, self.source.title)
        self.assertTrue(complete(inspect_results(moved), speakers=True))
        TranscriptFiles.for_recording(moved).base_json.write_text("broken")
        self.assertFalse(inspect_results(moved)["transcript"])

    def test_copied_old_checkpoints_keep_readable_results_visible_without_verifying_audio(self):
        save_result(self.files, self.source.paths, self.parts)
        save_result(self.files, self.source.paths, [{**self.parts[0], "speaker": "Sprecher 1"}], speakers=True)
        for path in (self.files.base_json, self.files.speakers_json):
            document = json.loads(path.read_text())
            for source in document["sources"]:
                source[3] = None  # Older versions recorded file attributes without a content hash.
            path.write_text(json.dumps(document))
        destination = self.root / "copied" / self.source.folder.name
        shutil.copytree(self.source.folder, destination)
        copied = Recording(destination, self.source.stamp, self.source.title)
        files = TranscriptFiles.for_recording(copied)
        original = {path: path.read_bytes() for path in destination.iterdir()}

        status = inspect_results(copied)

        self.assertFalse(complete(status))
        self.assertFalse(status["speakers"] or status["base_native"] or status["speaker_native"])
        self.assertIsNotNone(status["legacy_base"])
        self.assertEqual(status["legacy_speakers"], str(files.speakers_srt))
        self.assertEqual({path: path.read_bytes() for path in destination.iterdir()}, original)

    def test_rejected_speaker_revision_still_exposes_its_readable_srt(self):
        save_result(self.files, self.source.paths, self.parts)
        save_result(self.files, self.source.paths, [{**self.parts[0], "speaker": "Sprecher 1"}], speakers=True)
        save_result(self.files, self.source.paths, [{**self.parts[0], "text": "Revised base"}])
        status = inspect_results(self.source)
        self.assertTrue(complete(status))
        self.assertFalse(complete(status, speakers=True))
        self.assertEqual(status["legacy_speakers"], str(self.files.speakers_srt))

    def test_uppercase_srt_matches_preview_and_shared_day_does_not_use_other_recordings(self):
        exported = self.source.folder / "Export.SRT"
        exported.write_text("1\n00:00:00,000 --> 00:00:01,000\nSpeaker 1: Demo text\n")
        self.assertTrue(complete(inspect_results(self.source), speakers=True))
        shared_day = Recording(self.source.folder.parent, "00-00-01", "Older")
        for path in shared_day.paths:
            path.write_bytes(b"audio fixture")
        sibling = shared_day.folder / "00-00-02 Other – Sprecher.SRT"
        sibling.write_bytes(exported.read_bytes())
        self.assertFalse(complete(inspect_results(shared_day)))
