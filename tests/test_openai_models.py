"""OpenAI model settings, cloud controls and worker arguments without API calls."""
import importlib.util
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from remote_transcription import OPENAI_MODEL, OPENAI_SPEAKER_MODEL


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Qt required")
class OpenAIModelsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PySide6.QtCore import QSettings
        from i18n import get_language, set_language
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.settings.setValue("transcript/backend", "openai")
        self.settings.setValue("models/hf_hub_cache", str(self.root / "cache"))
        self.addCleanup(set_language, get_language())
        set_language("de")

    def settings_dialog(self):
        from settings_dialog import SettingsDialog
        with patch.object(SettingsDialog, "scan_cache"):
            dialog = SettingsDialog(self.settings, section="Transkription")
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog

    def test_models_persist_independently_and_cancel_keeps_saved_choices_in_both_languages(self):
        from i18n import set_language
        for language in ("de", "en"):
            set_language(language)
            dialog = self.settings_dialog()
            dialog.openai_model.setCurrentText("gpt-4o-mini-transcribe")
            dialog.openai_speaker_model.setCurrentText("future-speaker-model")
            dialog.save_button.click()
            self.assertEqual(self.settings.value("transcript/openai_model"), "gpt-4o-mini-transcribe")
            self.assertEqual(self.settings.value("transcript/openai_speaker_model"), "future-speaker-model")
            reopened = self.settings_dialog()
            self.assertEqual(reopened.openai_model.currentText(), "gpt-4o-mini-transcribe")
            self.assertEqual(reopened.openai_speaker_model.currentText(), "future-speaker-model")
            reopened.openai_model.setCurrentText(OPENAI_MODEL)
            self.assertIn("30", reopened.openai_model_hint.text())
            reopened.reject()
            self.assertEqual(self.settings.value("transcript/openai_model"), "gpt-4o-mini-transcribe")

    def test_invalid_model_is_rejected_before_settings_are_changed(self):
        from PySide6.QtWidgets import QMessageBox
        dialog = self.settings_dialog()
        dialog.openai_model.setCurrentText("invalid model")
        with patch.object(QMessageBox, "warning") as warning:
            dialog.save_button.click()
        warning.assert_called_once()
        self.assertIsNone(self.settings.value("transcript/openai_model"))

    def test_cloud_model_and_speaker_options_reach_the_worker_without_exposing_the_key(self):
        from PySide6.QtWidgets import QMessageBox
        from transcription_ui import TranscriptDialog
        self.settings.setValue("transcript/openai_model", "gpt-transcribe")
        self.settings.setValue("transcript/openai_speaker_model", "future-speaker-model")
        runner = Mock(settings=self.settings, process=None, file_tasks=[])
        runner.backend.return_value = "openai"
        runner.parent.return_value = None
        runner.speakers.isChecked.return_value = True
        self.settings.setValue("transcript/threads", 1)
        runner.prevent_sleep.isChecked.return_value = False
        with (patch.dict(os.environ, {"OPENAI_API_KEY": "demo-api-key"}),
              patch("transcription_ui.saved_openai_key", return_value=""),
              patch("transcription_ui.QMessageBox") as confirmation,
              patch("transcription_ui.QProcess") as process,
              patch("transcription_ui.request_for", return_value="source-request")):
            confirmation.StandardButton = QMessageBox.StandardButton
            confirmation.return_value.exec.return_value = QMessageBox.StandardButton.Yes
            self.assertTrue(TranscriptDialog.run(runner))
        args = process.return_value.start.call_args.args[1]
        self.assertEqual(args[args.index("--api-model") + 1], "gpt-transcribe")
        self.assertEqual(args[args.index("--api-speaker-model") + 1], "future-speaker-model")
        self.assertIn("--speakers", args)
        self.assertNotIn("demo-api-key", args)
        self.assertEqual(process.return_value.setProcessEnvironment.call_args.args[0].value(
                         "MEETING2TXT_WORKER_API_KEY"), "demo-api-key")

    def test_approximate_timing_hint_and_cloud_speaker_controls_in_both_languages(self):
        from i18n import set_language
        from transcription_ui import TranscriptDialog
        from transcripts import TranscriptFiles, save_result
        source = self.root / "meeting.wav"
        source.write_bytes(b"audio fixture")
        files = TranscriptFiles.for_import(source)
        parts = [{"start": 0, "end": 30, "text": "Cloud demo", "track": 0,
                  "speaker": "", "words": [], "timing": "approximate"}]
        save_result(files, [source], parts)
        for language in ("de", "en"):
            set_language(language)
            dialog = TranscriptDialog(source, self.settings)
            self.addCleanup(dialog.deleteLater)
            self.addCleanup(dialog.close)
            deadline = time.monotonic() + 5
            while dialog.file_tasks and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.01)
            self.assertFalse(dialog.file_tasks)
            self.assertTrue(dialog.speakers.isEnabled())
            self.assertFalse(dialog.timing_hint.isHidden())
            self.assertIn("Ungefähre" if language == "de" else "Approximate", dialog.timing_hint.text())
            dialog.speakers.setChecked(True)
            self.assertTrue(dialog.run_button.isEnabled())
            self.settings.setValue("transcript/openai_model", OPENAI_SPEAKER_MODEL)
            dialog.controls()
            self.assertTrue(dialog.speakers.isChecked())
            self.assertFalse(dialog.speakers.isEnabled())
            self.settings.setValue("transcript/openai_model", OPENAI_MODEL)
            dialog.close()

    def test_scheduler_requests_cloud_speakers_and_keeps_custom_servers_unchanged(self):
        from meeting2txt import Window
        runner = Mock(settings=self.settings)
        self.settings.setValue("plan/speakers", True)
        self.assertTrue(Window.wants_speakers(runner))
        self.settings.setValue("transcript/backend", "server")
        self.assertFalse(Window.wants_speakers(runner))
        self.settings.setValue("transcript/backend", "openai")
        self.settings.setValue("plan/speakers", False)
        self.settings.setValue("transcript/openai_model", OPENAI_SPEAKER_MODEL)
        self.assertTrue(Window.wants_speakers(runner))
