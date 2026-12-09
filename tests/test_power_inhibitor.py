"""Temporary sleep inhibitors and transcription lifecycle without real power changes."""
import importlib.util
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Qt required")
class PowerInhibitorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from i18n import get_language, set_language
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.addCleanup(set_language, get_language())
        set_language("de")
        self.fake = self.root / "systemd-inhibit"
        self.fake.write_text("#!" + sys.executable + "\n" + '''
import os,subprocess,sys,time
from pathlib import Path
Path(__file__).with_suffix('.args').write_text(repr(sys.argv[1:]))
mode=Path(__file__).with_suffix('.mode')
mode=mode.read_text() if mode.exists() else 'success'
if mode == 'fail':
    print('Fixture permission denied', file=sys.stderr)
    raise SystemExit(1)
if mode == 'hang':
    time.sleep(20)
time.sleep(.12)
command=sys.argv[sys.argv.index('--')+1:]
child=subprocess.Popen(command)
Path(__file__).with_suffix('.child').write_text(str(child.pid))
raise SystemExit(child.wait())
''')
        self.fake.chmod(0o755)
        self.resolver = patch("power_inhibitor.shutil.which", return_value=str(self.fake))
        self.resolver.start()
        self.addCleanup(self.resolver.stop)
        self.widgets = []
        self.guards = []
        self.dialog_count = 0
        self.addCleanup(self.cleanup)

    def cleanup(self):
        from shiboken6 import isValid
        for widget in self.widgets:
            if not isValid(widget):
                continue
            if widget.process is not None:
                widget.cancelled = True
                widget.finished_job(-1)
            self.wait(lambda: not widget.file_tasks)
            widget.sleep_protection.shutdown()
            widget.close()
            widget.deleteLater()
        for guard in self.guards:
            guard.shutdown()
            guard.deleteLater()
        self.app.processEvents()

    def wait(self, predicate, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(.005)
        self.fail("Timed out waiting for power protection lifecycle")

    def guard(self):
        from power_inhibitor import SleepInhibitor
        guard = SleepInhibitor()
        self.guards.append(guard)
        return guard

    def dialog(self):
        from PySide6.QtCore import QSettings
        from transcription_ui import TranscriptDialog
        settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        settings.setValue("transcript/backend", "openai")
        self.dialog_count += 1
        source = self.root / f"meeting-{self.dialog_count}.wav"
        source.write_bytes(b"audio fixture")
        widget = TranscriptDialog(source, settings)
        self.widgets.append(widget)
        self.wait(lambda: not widget.file_tasks)
        return widget

    def test_acquires_before_ready_and_releases_the_helper_and_child_on_stop(self):
        import ast
        guard = self.guard()
        guard.start()
        self.assertFalse(guard.active)
        self.wait(lambda: guard.active and self.fake.with_suffix('.child').exists())
        arguments = ast.literal_eval(self.fake.with_suffix('.args').read_text())
        self.assertIn("--what=sleep:idle", arguments)
        self.assertIn("--mode=block", arguments)
        child = int(self.fake.with_suffix('.child').read_text())
        guard.stop()
        self.wait(lambda: guard.process is None)
        self.assertFalse(guard.active)
        with self.assertRaises(ProcessLookupError):
            os.kill(child, 0)

    def test_missing_command_and_permission_failure_never_report_active_protection(self):
        for command in (None, str(self.root / "missing-program"), str(self.fake)):
            guard = self.guard()
            messages = []
            guard.failed.connect(messages.append)
            self.fake.with_suffix('.mode').write_text('fail')
            with patch("power_inhibitor.shutil.which", return_value=command):
                guard.start()
                self.wait(lambda: bool(messages))
            self.assertFalse(guard.active)
            self.assertIsNone(guard.process)
            self.assertTrue(guard.error)

    def test_startup_timeout_and_rapid_toggle_do_not_leave_an_inhibitor_running(self):
        guard = self.guard()
        self.fake.with_suffix('.mode').write_text('hang')
        guard.startup_timer.setInterval(80)
        guard.start()
        self.wait(lambda: bool(guard.error))
        self.wait(lambda: guard.process is None)
        self.fake.with_suffix('.mode').write_text('success')
        guard.startup_timer.setInterval(3000)
        guard.start()
        guard.stop()
        guard.start()
        self.wait(lambda: guard.active)
        guard.shutdown()
        self.assertIsNone(guard.process)

    def test_unexpected_guard_exit_is_reported_as_unprotected(self):
        guard = self.guard()
        messages = []
        guard.failed.connect(messages.append)
        guard.start()
        self.wait(lambda: guard.active)
        guard.process.closeWriteChannel()
        self.wait(lambda: bool(messages))
        self.assertFalse(guard.active)
        self.assertIsNone(guard.process)

    def test_button_is_enabled_by_default_and_preference_survives_reopening_in_both_languages(self):
        from PySide6.QtCore import QSettings
        from i18n import set_language, tr
        for language in ("de", "en"):
            set_language(language)
            settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
            settings.remove("transcript/prevent_sleep")
            settings.sync()
            dialog = self.dialog()
            self.assertTrue(dialog.prevent_sleep.isChecked())
            self.assertIsNone(dialog.sleep_protection.process)
            self.assertEqual(dialog.prevent_sleep.text(), tr("Standby verhindern"))
            dialog.prevent_sleep.click()
            self.assertFalse(dialog.settings.value("transcript/prevent_sleep", True, type=bool))
            reopened = self.dialog()
            self.assertFalse(reopened.prevent_sleep.isChecked())
            self.assertIsNone(reopened.sleep_protection.process)

    def test_worker_starts_after_protection_and_releases_after_result_loading(self):
        from PySide6.QtCore import QProcess
        from transcripts import save_result
        for automatic in (False, True):
            dialog = self.dialog()
            started = []
            start = QProcess.start
            def start_process(process, program, arguments):
                if program == str(self.fake):
                    return start(process, program, arguments)
                started.append(dialog.sleep_protection.active)
            with (patch.dict(os.environ, {"OPENAI_API_KEY": "demo-key"}),
                  patch("transcription_ui.saved_openai_key", return_value=""),
                  patch.object(QProcess, "start", start_process)):
                if automatic:
                    self.assertTrue(dialog.run(automatic=True))
                else:
                    from PySide6.QtWidgets import QMessageBox
                    with patch("transcription_ui.QMessageBox") as confirmation:
                        confirmation.StandardButton = QMessageBox.StandardButton
                        confirmation.return_value.exec.return_value = QMessageBox.StandardButton.Yes
                        self.assertTrue(dialog.run())
                self.assertEqual(started, [])
                self.wait(lambda: bool(started))
            self.assertEqual(started, [True])
            save_result(dialog.files, dialog.paths, [{"start": 0, "end": 1, "text": "Demo",
                        "speaker": "", "track": 0, "words": []}])
            dialog.finished_job(0)
            self.assertTrue(dialog.sleep_protection.active)
            self.wait(lambda: not dialog.processing_active and dialog.sleep_protection.process is None)
            self.assertFalse(dialog.sleep_protection.active)

    def test_toggling_during_processing_releases_and_reacquires_without_restarting_worker(self):
        from PySide6.QtCore import QProcess
        dialog = self.dialog()
        started = []
        start = QProcess.start
        def start_process(process, program, arguments):
            if program == str(self.fake):
                return start(process, program, arguments)
            started.append(dialog.sleep_protection.active)
        with (patch.dict(os.environ, {"OPENAI_API_KEY": "demo-key"}),
              patch("transcription_ui.saved_openai_key", return_value=""),
              patch.object(QProcess, "start", start_process)):
            dialog.run(automatic=True)
            self.wait(lambda: bool(started))
            dialog.prevent_sleep.click()
            self.wait(lambda: dialog.sleep_protection.process is None)
            self.assertFalse(dialog.sleep_protection.active)
            dialog.prevent_sleep.click()
            self.wait(lambda: dialog.sleep_protection.active)
            self.assertEqual(started, [True])
            dialog.finished_job(-1)
            self.wait(lambda: not dialog.processing_active and dialog.sleep_protection.process is None)

    def test_cancel_during_inhibitor_start_does_not_launch_a_worker(self):
        from PySide6.QtCore import QProcess
        dialog = self.dialog()
        self.fake.with_suffix('.mode').write_text('hang')
        started = []
        start = QProcess.start
        def start_process(process, program, arguments):
            if program == str(self.fake):
                return start(process, program, arguments)
            started.append(program)
        with (patch.dict(os.environ, {"OPENAI_API_KEY": "demo-key"}),
              patch("transcription_ui.saved_openai_key", return_value=""),
              patch.object(QProcess, "start", start_process)):
            dialog.run(automatic=True)
            self.assertIsNotNone(dialog.pending_worker)
            dialog.cancel()
            self.wait(lambda: not dialog.processing_active and dialog.sleep_protection.process is None)
        self.assertEqual(started, [])
        self.assertTrue(dialog.cancelled)

    def test_closing_a_running_job_stops_worker_and_releases_protection(self):
        from PySide6.QtCore import QProcess
        from PySide6.QtWidgets import QMessageBox
        dialog = self.dialog()
        dialog.show()
        self.wait(dialog.isVisible)
        pid_file = self.root / "worker.pid"
        start = QProcess.start
        def start_process(process, program, arguments):
            if program == str(self.fake):
                return start(process, program, arguments)
            # Use a real isolated worker so cancellation exercises the actual PID path.
            code = ("import os,time; from pathlib import Path; os.setsid(); "
                    f"Path({str(pid_file)!r}).write_text(str(os.getpid())); time.sleep(20)")
            return start(process, sys.executable, ["-I", "-u", "-c", code])
        with (patch.dict(os.environ, {"OPENAI_API_KEY": "demo-key"}),
              patch("transcription_ui.saved_openai_key", return_value=""),
              patch.object(QProcess, "start", start_process),
              patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes)):
            dialog.run(automatic=True)
            self.wait(lambda: pid_file.exists())
            self.assertTrue(dialog.sleep_protection.active)
            pid = int(pid_file.read_text())
            guard = dialog.sleep_protection
            dialog.close()
            self.assertIsNone(guard.process)
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)
            self.widgets.remove(dialog)

    def test_worker_failure_releases_protection_and_guard_failure_still_allows_processing(self):
        from PySide6.QtCore import QProcess
        for guard_fails in (False, True):
            dialog = self.dialog()
            self.fake.with_suffix('.mode').write_text('fail' if guard_fails else 'success')
            started = []
            start = QProcess.start
            def start_process(process, program, arguments):
                if program == str(self.fake):
                    return start(process, program, arguments)
                started.append(dialog.sleep_protection.active)
            with (patch.dict(os.environ, {"OPENAI_API_KEY": "demo-key"}),
                  patch("transcription_ui.saved_openai_key", return_value=""),
                  patch.object(QProcess, "start", start_process)):
                dialog.run(automatic=True)
                self.wait(lambda: bool(started))
            self.assertEqual(started, [not guard_fails])
            if guard_fails:
                self.assertIn("fehlt", dialog.prevent_sleep.text())
            dialog.process_error(QProcess.ProcessError.FailedToStart)
            self.wait(lambda: not dialog.processing_active and dialog.sleep_protection.process is None)
