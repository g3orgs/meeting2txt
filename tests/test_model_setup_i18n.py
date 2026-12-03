"""Exercise the model setup dialog actions with isolated, offline downloads."""
import importlib.util
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Requires the recorder's Qt environment")
class ModelSetupLanguageTest(unittest.TestCase):
    def test_setup_actions_in_both_languages(self):
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtWidgets import QApplication, QDialog, QPushButton
        from base_model_setup_dialog import BaseModelSetupDialog, RedactionModelSetupDialog
        from speaker_setup_dialog import REPOSITORY, SpeakerSetupDialog
        from i18n import get_language, set_language, tr

        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            app = QApplication.instance() or QApplication([])
        self.addCleanup(set_language, get_language())

        def finish(dialog):
            deadline = time.monotonic() + 5
            while dialog.process is not None and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.005)
            self.assertIsNone(dialog.process)

        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            # Stand in for the model environment and speak the real subprocess protocol.
            worker = cache / "fake-python"
            worker.write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                "if sys.argv[2].endswith('setup_speaker_model.py'):\n"
                "    assert sys.stdin.readline().strip() == 'example-token'\n"
                "if sys.argv[2].endswith('redact_worker.py'):\n"
                "    print(json.dumps(dict(stage='checking', received=2500000, ready=2500000, total=2500000)))\n"
                "else:\n"
                "    print(json.dumps(dict(percent=95, label='95 %', estimate_mb=0)))\n"
                "if 'alignment' in sys.argv:\n"
                "    sys.exit(1)\n",
                encoding="utf-8")
            worker.chmod(0o700)

            for language in ("de", "en"):
                with self.subTest(language=language):
                    set_language(language)
                    for dialog in (BaseModelSetupDialog(worker, cache_dir=cache, model="base"),
                                   SpeakerSetupDialog(worker, cache_dir=cache),
                                   RedactionModelSetupDialog(worker, cache_dir=cache)):
                        self.assertEqual(dialog.windowTitle(), tr(dialog.title))
                        self.assertEqual(dialog.later_button.text(), tr("Später"))
                        if isinstance(dialog, SpeakerSetupDialog):
                            dialog.download_button.click()
                            self.assertIsNone(dialog.process)
                            self.assertEqual(dialog.stage.text(), tr("Bitte zuerst einen Lesetoken eingeben."))
                            with patch.object(QDesktopServices, "openUrl") as open_url:
                                for title, url in (("Modellbedingungen öffnen", f"https://huggingface.co/{REPOSITORY}"),
                                                   ("Lesetoken erstellen", "https://huggingface.co/settings/tokens")):
                                    next(b for b in dialog.findChildren(QPushButton) if b.text() == tr(title)).click()
                                    self.assertEqual(open_url.call_args.args[0].toString(), url)
                            dialog.token.setText("example-token")
                        dialog.download_button.click()
                        finish(dialog)
                        self.assertEqual(dialog.progress.value(), 100, dialog.stage.text())
                        if isinstance(dialog, RedactionModelSetupDialog):
                            self.assertIn("2,5 MB" if language == "de" else "2.5 MB", dialog.transfer.text())
                        self.assertEqual(dialog.download_button.text(), "Fertig" if language == "de" else "Done")
                        dialog.download_button.click()
                        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
                        dialog.deleteLater()

                    failed = BaseModelSetupDialog(worker, cache_dir=cache, model="alignment")
                    failed.download_button.click()
                    finish(failed)
                    self.assertTrue(failed.download_button.isEnabled())
                    self.assertIn("fehlgeschlagen" if language == "de" else "failed", failed.stage.text())
                    failed.later_button.click()
                    self.assertEqual(failed.result(), QDialog.DialogCode.Rejected)
                    failed.deleteLater()
