"""Exercise custom server credentials from settings through worker requests."""
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from api_credentials import key_path, save_api_key, saved_api_key


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "PySide6 required")
class ServerApiKeyTest(unittest.TestCase):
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
        self.settings = QSettings(str(Path(temporary.name) / "recorder.ini"), QSettings.Format.IniFormat)
        self.settings.setValue("models/hf_hub_cache", temporary.name)
        self.settings.setValue("text/backend", "server")
        self.settings.setValue("text/server_url", "https://server.example/v1")
        self.settings.setValue("text/model/server", "custom-model")
        self.settings.setValue("transcript/server_url", "https://speech.example/v1")
        self.addCleanup(set_language, get_language())
        set_language("de")
        environment = patch.dict(os.environ, {
            "OPENAI_API_KEY": "unrelated-openai-key", "MEETING2TXT_SERVER_API_KEY": "",
            "MEETING2TXT_TEXT_SERVER_API_KEY": "",
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.widgets = []
        self.addCleanup(self.close_widgets)

    def close_widgets(self):
        for widget in self.widgets:
            widget.close()
            widget.deleteLater()
        self.app.processEvents()

    def options(self, **kwargs):
        from text_processing_dialog import TextOptions
        options = TextOptions(self.settings, **kwargs)
        self.widgets.append(options)
        return options

    def dialog(self):
        from settings_dialog import SettingsDialog
        with patch.object(SettingsDialog, "scan_cache"):
            dialog = SettingsDialog(self.settings)
        self.widgets.append(dialog)
        return dialog

    def test_settings_save_reopen_cancel_and_remove_separate_masked_keys(self):
        from PySide6.QtWidgets import QDialog, QLineEdit

        save_api_key(self.settings, "openai", "openai-secret")
        dialog = self.dialog()
        for field in (dialog.server_key, dialog.text_options.server_key):
            self.assertEqual(field.echoMode(), QLineEdit.EchoMode.Password)
            self.assertEqual(field.text(), "")
        dialog.server_key.insert("speech-secret")
        dialog.text_options.server_key.insert("text-secret")
        dialog.save_button.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(saved_api_key(self.settings, "server"), "speech-secret")
        self.assertEqual(saved_api_key(self.settings, "text-server"), "text-secret")
        self.assertEqual(saved_api_key(self.settings, "openai"), "openai-secret")
        config_text = Path(self.settings.fileName()).read_text()
        self.assertNotIn("speech-secret", config_text)
        self.assertNotIn("text-secret", config_text)

        reopened = self.dialog()
        self.assertEqual(reopened.server_key.text(), "speech-secret")
        self.assertEqual(reopened.text_options.server_key.text(), "text-secret")
        reopened.text_options.server_key.selectAll()
        reopened.text_options.server_key.insert("cancelled-change")
        reopened.reject()
        self.assertEqual(saved_api_key(self.settings, "text-server"), "text-secret")

        removed = self.dialog()
        for field in (removed.server_key, removed.text_options.server_key):
            field.selectAll()
            field.backspace()
        removed.save_button.click()
        self.assertFalse(key_path(self.settings, "server").exists())
        self.assertFalse(key_path(self.settings, "text-server").exists())
        self.assertEqual(saved_api_key(self.settings, "openai"), "openai-secret")

    def test_model_discovery_uses_unsaved_key_without_persisting_on_cancel(self):
        from i18n import set_language
        from text_processing_dialog import TextJob

        save_api_key(self.settings, "text-server", "old-key")
        for language, label in (("de", "Server-API-Schlüssel (optional)"), ("en", "Server API key (optional)")):
            with self.subTest(language=language):
                set_language(language)
                options = self.options(editing=True)
                options.show()
                self.assertEqual(options.form.labelForField(options.server_key).text(), label)
                self.assertTrue(options.server_key.isVisible())
                options.server_key.selectAll()
                options.server_key.insert("new-key")
                with patch.object(TextJob, "launch") as launch:
                    options.load.click()
                    launch.assert_called_once()
                    payload = json.loads(options.job.payload)
                    self.assertEqual(payload["config"]["key"], "new-key")
                    self.assertEqual(payload["operation"], "models")
                    options.job.completed.emit({"models": ["custom-model"]})
                self.assertEqual(saved_api_key(self.settings, "text-server"), "old-key")
                options.provider.setCurrentIndex(options.provider.findData("local"))
                self.assertFalse(options.server_key.isVisible())
                options.close()

    def test_processing_uses_saved_key_then_environment_then_no_key(self):
        options = self.options()
        self.assertEqual(options.config()["key"], "")
        with patch.dict(os.environ, {"MEETING2TXT_TEXT_SERVER_API_KEY": "environment-key"}):
            self.assertEqual(options.config()["key"], "environment-key")
            save_api_key(self.settings, "text-server", "saved-key")
            self.assertEqual(options.config()["key"], "saved-key")
        key_path(self.settings, "text-server").write_bytes(b"\xff")
        with self.assertRaisesRegex(ValueError, "nicht gelesen"):
            options.config()

    def test_failed_save_stays_open_and_unreadable_key_is_not_overwritten(self):
        from PySide6.QtWidgets import QDialog, QMessageBox

        dialog = self.dialog()
        dialog.text_options.server_key.insert("new-key")
        with (patch("text_processing_dialog.save_api_key", side_effect=OSError("Cannot save")),
              patch.object(QMessageBox, "warning") as warning):
            dialog.save_button.click()
            warning.assert_called_once()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertFalse(key_path(self.settings, "text-server").exists())
        dialog.reject()

        key_path(self.settings, "text-server").write_bytes(b"\xff")
        reopened = self.dialog()
        self.assertFalse(reopened.text_options.server_key.isEnabled())
        reopened.save_button.click()
        self.assertEqual(key_path(self.settings, "text-server").read_bytes(), b"\xff")

    def test_transcription_passes_saved_or_environment_key_to_worker_without_command_line_key(self):
        from PySide6.QtWidgets import QMessageBox
        from transcription_ui import TranscriptDialog

        self.settings.setValue("transcript/backend", "server")
        for stored, environment, expected in (("saved", "environment", "saved"),
                                               ("", "environment", "environment"), ("", "", "")):
            with self.subTest(stored=stored, environment=environment):
                save_api_key(self.settings, "server", stored)
                runner = Mock(settings=self.settings, process=None, file_tasks=[])
                runner.backend.return_value = "server"
                self.settings.setValue("transcript/threads", 1)
                runner.prevent_sleep.isChecked.return_value = False
                with (patch.dict(os.environ, {"MEETING2TXT_SERVER_API_KEY": environment}),
                      patch("transcription_ui.QMessageBox") as confirmation,
                      patch("transcription_ui.QProcess") as process,
                      patch("transcription_ui.request_for", return_value="source-request")):
                    confirmation.StandardButton = QMessageBox.StandardButton
                    confirmation.return_value.exec.return_value = QMessageBox.StandardButton.Yes
                    TranscriptDialog.run(runner)
                    worker_env = process.return_value.setProcessEnvironment.call_args.args[0]
                    self.assertEqual(worker_env.value("MEETING2TXT_WORKER_API_KEY"), expected)
                    arguments = process.return_value.start.call_args.args[1]
                    self.assertNotIn("--api-key", arguments)
                    if expected:
                        self.assertNotIn(expected, arguments)
