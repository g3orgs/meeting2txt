"""Language switches must preserve transcript data, selected speakers, and playback controls."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Requires the recorder's Qt environment")
class TranscriptLanguageTest(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QApplication
        from i18n import get_language, set_language

        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            self.app = QApplication.instance() or QApplication([])
        self.addCleanup(set_language, get_language())
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def wait_for(self, condition):
        until = time.monotonic() + 5
        while not condition() and time.monotonic() < until:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(condition())

    def test_change_language_with_selected_transcript_and_assigned_name(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QFileDialog
        from i18n import set_language
        from speaker_names import load_assignments, save_names
        from transcription_ui import TranscriptDialog
        from transcripts import TranscriptFiles, save_result

        source = self.root / "Gespräch.wav"
        source.write_bytes(b"fixture for fingerprinting")
        files = TranscriptFiles.for_import(source)
        segments = [
            dict(start=0, end=1, speaker="Ich", text="Gespräch mit {E}.", track=0, words=[]),
            dict(start=1, end=2, speaker="Sprecher 1", text="Text unverändert.", track=0, words=[]),
        ]
        for speakers in (False, True):
            save_result(files, [source], segments, speakers=speakers)
        srt = files.speakers_srt.read_bytes()
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        settings.setValue("transcript/backend", "openai")
        save_names(settings, ["Gespräch"])
        set_language("de")
        dialog = TranscriptDialog(source, settings)
        self.addCleanup(dialog.close)
        self.wait_for(lambda: not dialog.file_tasks)
        self.assertEqual(dialog.variant.currentText(), "Mit Sprecherzuordnung")
        dialog.speaker_boxes["Sprecher 1"].setCurrentIndex(1)

        set_language("en")
        dialog.retranslate_ui()
        self.assertIs(dialog.variant.currentData(), True)
        self.assertEqual(dialog.variant.currentText(), "With speaker assignments")
        self.assertEqual(dialog.job_status.text(), "Saved transcript loaded.")
        self.assertEqual(dialog.playback.tracks[0].text(), "Audio file")
        box = dialog.speaker_boxes["Sprecher 1"]
        self.assertEqual(box.accessibleName(), "Name for Speaker 1")
        self.assertEqual(box.currentText(), "Gespräch")
        self.assertEqual(load_assignments(files), {"Sprecher 1": "Gespräch"})
        self.assertIn("Me: Gespräch mit {E}.", dialog.preview.toPlainText())
        self.assertIn("Gespräch: Text unverändert.", dialog.preview.toPlainText())

        # Exercise the localized file filter through the actual Export button.
        target = self.root / "review.vtt"
        def choose_file(_parent, caption, _suggested, filters, **_options):
            self.assertEqual(caption, "Export transcript")
            self.assertIn("WebVTT subtitles (*.vtt)", filters.split(";;"))
            return str(target), "WebVTT subtitles (*.vtt)"
        with patch.object(QFileDialog, "getSaveFileName", side_effect=choose_file):
            dialog.export_button.click()
            self.wait_for(lambda: not dialog.file_tasks)
        exported = target.read_text(encoding="utf-8")
        self.assertTrue(exported.startswith("WEBVTT\n"))
        self.assertIn("<v Me>Gespräch mit {E}.</v>", exported)
        self.assertIn("<v Gespräch>Text unverändert.</v>", exported)
        self.assertEqual(dialog.job_status.text(), f"Export saved: {target}")

        box.setCurrentIndex(0)
        self.assertIn("Speaker 1: Text unverändert.", dialog.preview.toPlainText())
        set_language("de")
        dialog.retranslate_ui()
        self.assertIn("Sprecher 1: Text unverändert.", dialog.preview.toPlainText())
        self.assertEqual(dialog.job_status.text(), f"Export gespeichert: {target}")
        self.assertEqual(files.speakers_srt.read_bytes(), srt)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffplay"), "Requires FFmpeg and ffplay")
    def test_captioned_playback_buttons_in_both_languages(self):
        from PySide6.QtWidgets import QDialog
        from i18n import set_language, tr
        from playback_dialog import PlaybackDialog
        from recording import Recording
        from transcripts import TranscriptFiles, save_result

        entry = Recording.create(self.root, "Beispiel", fmt="flac", quality="Standard")
        mic, system = entry.paths
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "anullsrc=r=8000:cl=mono", "-t", "4", str(mic)], check=True)
        shutil.copyfile(mic, system)
        save_result(TranscriptFiles.for_recording(entry), entry.paths, [
            dict(start=0, end=4, speaker="Ich", text="Eins", track=0, words=[]),
            dict(start=0, end=4, speaker="Gespräch", text="Zwei", track=1, words=[]),
        ])
        # Let the real player run without opening an audio device.
        with patch.dict(os.environ, {"SDL_AUDIODRIVER": "dummy"}):
            for language in ("de", "en"):
                with self.subTest(language=language):
                    set_language(language)
                    dialog = PlaybackDialog(entry)
                    try:
                        controls = dialog.controls
                        self.wait_for(lambda: bool(controls.segments) and controls.is_playing())
                        self.assertEqual(controls.toggle.text(), tr("Pause"))
                        controls.toggle.click()
                        self.assertFalse(controls.is_playing())
                        self.assertEqual(controls.toggle.text(), tr("Abspielen"))
                        self.assertIn(tr("Ich") + ": Eins", controls.subtitle.text())
                        self.assertIn(tr("Gespräch") + ": Zwei", controls.subtitle.text())
                        self.assertEqual([box.text() for box in controls.tracks],
                                         [tr("Mikrofon"), tr("Gesprächston")])
                        controls.tracks[0].click()
                        self.assertEqual(controls.subtitle.text(), tr("Gespräch") + ": Zwei")
                        controls.tracks[1].click()
                        self.assertFalse(controls.toggle.isEnabled())
                        self.assertEqual(controls.status.text(), tr("Wähle mindestens eine Tonspur."))
                        controls.tracks[0].click()
                        self.assertEqual(controls.subtitle.text(), tr("Ich") + ": Eins")
                        controls.slider.setValue(1000)
                        controls.toggle.click()
                        self.assertTrue(controls.is_playing())
                        self.assertEqual(controls.stop_button.text(), tr("Stopp"))
                        controls.stop_button.click()
                        self.assertFalse(controls.is_playing())
                        self.assertEqual(controls.position, 0)
                        self.assertEqual(controls.transcript_button.text(), tr("Transkript"))
                        controls.transcript_button.click()
                        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
                    finally:
                        dialog.close()
