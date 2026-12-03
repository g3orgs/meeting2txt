import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from i18n import WorkerMessage, get_language, render_message, set_language


class WorkerLanguageTest(unittest.TestCase):
    def test_worker_validation_follows_language_and_preserves_event_format(self):
        worker = Path(__file__).resolve().parents[1] / "transcribe_worker.py"
        request = json.dumps({"file": "invalid.txt"})
        for language, expected in (("de", "Bitte eine FLAC-"), ("en", "Select a FLAC,")):
            with self.subTest(language=language):
                result = subprocess.run(
                    [sys.executable, str(worker), request], env={**os.environ, "MEETING2TXT_LANGUAGE": language},
                    capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 1)
                event = json.loads(result.stdout.removeprefix("meeting2txt-event "))
                self.assertEqual(event["event"], "error")
                self.assertEqual(event["error_type"], "ValueError")
                self.assertTrue(event["text"].startswith(expected), event)
                self.assertEqual(event["message"]["source"], "Bitte eine FLAC-, WAV-, OGG-, MP3- oder Opus-Datei auswählen.")

    def test_worker_progress_and_literal_error_details_survive_a_language_switch(self):
        self.addCleanup(set_language, get_language())
        set_language("de")
        phase = WorkerMessage("{track} · Sprache erkennen", track=WorkerMessage("Mikrofon"))
        issue = WorkerMessage("{name} konnte nicht geladen werden. {error}", name="Beispiel {1}", error="Lokal")
        set_language("en")
        self.assertEqual(render_message(json.loads(json.dumps(phase.payload))), "Microphone · Recognizing speech")
        self.assertEqual(render_message(issue.payload), "Could not load Beispiel {1}. Lokal")


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "PySide6 required")
class TextOptionsLanguageTest(unittest.TestCase):
    def test_redaction_download_suggest_cancel_and_close_in_both_languages(self):
        from PySide6.QtCore import QProcess, QSettings
        from PySide6.QtWidgets import QApplication
        from redaction_dialog import RedactionDialog

        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}), tempfile.TemporaryDirectory() as folder:
            app = QApplication.instance() or QApplication([])
            self.addCleanup(set_language, get_language())
            settings = QSettings(str(Path(folder) / "app.ini"), QSettings.Format.IniFormat)
            settings.setValue("models/hf_hub_cache", folder)
            segment = {"start": 0.1, "end": 1.0, "speaker": "Mara", "text": "Privat"}
            for language, header, suggest, stop, close in (
                    ("en", "Private", "Find suggestions locally", "Cancel operation", "Close"),
                    ("de", "Privat", "Lokal Vorschläge suchen", "Vorgang abbrechen", "Schließen")):
                with self.subTest(language=language), patch("redaction_dialog.model_path", return_value=None) as model:
                    set_language(language)
                    dialog = RedactionDialog([segment], sys.executable, settings)
                    dialog.show()
                    self.assertEqual(dialog.table.horizontalHeaderItem(0).text(), header)
                    self.assertEqual(dialog.table.item(0, 2).text(), "Privat")  # verbatim transcript content
                    self.assertEqual(dialog.suggest_button.text(), suggest)
                    self.assertFalse(dialog.suggest_button.isEnabled())
                    with patch("redaction_dialog.RedactionModelSetupDialog") as setup:
                        model.return_value = Path(folder)
                        dialog.download_button.click()
                        setup.return_value.exec.assert_called_once()
                    self.assertTrue(dialog.suggest_button.isEnabled())
                    self.assertFalse(dialog.download_button.isVisible())
                    with patch.object(QProcess, "start") as launch:
                        dialog.suggest_button.click()
                        launch.assert_called_once()
                        self.assertEqual(dialog.cancel_button.text(), stop)
                        dialog.cancel_button.click()
                        self.assertIsNone(dialog.process)
                    self.assertEqual(dialog.cancel_button.text(), close)
                    dialog.cancel_button.click()
                    self.assertFalse(dialog.isVisible())
                    dialog.deleteLater()
                    app.processEvents()

    def test_discovery_uses_stable_provider_and_model_ids_in_both_languages(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        from text_processing_dialog import TextJob, TextOptions

        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}), tempfile.TemporaryDirectory() as folder:
            app = QApplication.instance() or QApplication([])
            self.addCleanup(set_language, get_language())
            settings = QSettings(str(Path(folder) / "app.ini"), QSettings.Format.IniFormat)
            for language, label, button in (("en", "Custom server", "Load models"),
                                            ("de", "Eigener Server", "Modelle laden")):
                with self.subTest(language=language):
                    set_language(language)
                    options = TextOptions(settings, editing=True)
                    options.show()
                    options.provider.setCurrentIndex(options.provider.findData("local"))
                    self.assertFalse(options.load.isEnabled())
                    self.assertFalse(options.server.isVisible())
                    options.provider.setCurrentIndex(options.provider.findText(label))
                    self.assertTrue(options.server.isVisible())
                    options.server.setText("http://example.test/v1")
                    self.assertEqual(options.load.text(), button)
                    with patch.object(TextJob, "launch") as launch:
                        options.load.click()
                        launch.assert_called_once()
                        self.assertFalse(options.load.isEnabled())
                        request = json.loads(options.job.payload)
                        self.assertEqual(request["operation"], "models")
                        self.assertEqual(request["config"]["backend"], "server")
                        self.assertEqual(options.job.processEnvironment().value("MEETING2TXT_LANGUAGE"), language)
                        options.job.completed.emit({"models": ["custom-model-123"]})
                    self.assertTrue(options.load.isEnabled())
                    options.save()
                    self.assertEqual(settings.value("text/backend"), "server")
                    self.assertEqual(settings.value("text/model/server"), "custom-model-123")
                    options.close()
                    options.deleteLater()
                    app.processEvents()
