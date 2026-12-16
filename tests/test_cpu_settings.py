"""Global CPU settings, explicit full-CPU override and benchmark lifecycle."""
import copy
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cpu_benchmark import candidates, recommend, valid_result
from cpu_limits import configured_threads, limit_transcription, max_transcription_threads, suggested_threads


class CPULimitsTest(unittest.TestCase):
    def test_suggestion_reserves_cpus_and_manual_maximum_includes_every_allowed_cpu(self):
        for total, expected in ((1, 1), (2, 1), (4, 3), (8, 6), (12, 9), (16, 12)):
            self.assertEqual(suggested_threads(total), expected)
        with patch("cpu_limits.available_cpus", return_value=[2, 4, 7, 9]):
            self.assertEqual(max_transcription_threads(), 4)
            settings = Mock()
            settings.value.return_value = 4
            self.assertEqual(configured_threads(settings), 4)
            settings.value.return_value = 99
            self.assertEqual(configured_threads(settings), 4)
            settings.value.return_value = -2
            self.assertEqual(configured_threads(settings), 1)
            settings.value.side_effect = ValueError("bad saved value")
            self.assertEqual(configured_threads(settings), 3)

    def test_worker_respects_full_selection_and_restricts_partial_selection_to_sparse_cpu_ids(self):
        with (patch("cpu_limits.available_cpus", return_value=[2, 4, 7, 9]),
              patch("cpu_limits.os.nice") as nice, patch("cpu_limits.os.sched_setaffinity", create=True) as affinity,
              patch.dict(os.environ, {}, clear=True)):
            limit_transcription(4)
            affinity.assert_not_called()
            self.assertEqual(os.environ["MEETING2TXT_WORKER_THREADS"], "4")
            limit_transcription(2)
            affinity.assert_called_once_with(0, [2, 4])
            self.assertEqual(os.environ["OMP_NUM_THREADS"], "2")
            self.assertEqual(os.environ["OPENBLAS_NUM_THREADS"], "2")
            nice.assert_called_with(10)

    def test_benchmark_selects_the_smallest_count_near_peak_and_rejects_stale_results(self):
        rows = [{"threads": 1, "score": 100}, {"threads": 2, "score": 190},
                {"threads": 4, "score": 200}, {"threads": 6, "score": 180}]
        self.assertEqual(recommend(rows, 6), 2)
        self.assertTrue(all(1 <= n <= 6 for n in candidates(6)))
        self.assertEqual(candidates(1), [1])
        identity = {"cpus": list(range(8)), "model": "Demo CPU"}
        result = {"identity": identity, "budget": 6, "rows": rows, "recommended": 2}
        self.assertTrue(valid_result(result, identity))
        self.assertFalse(valid_result(result, {**identity, "model": "Another CPU"}))
        for changes in ({"recommended": 8}, {"recommended": True}, {"rows": None},
                        {"rows": [{"threads": 2, "score": float("nan")}]}, {"identity": {}}):
            self.assertFalse(valid_result({**result, **changes}, identity))


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Qt required")
class CPUSettingsTest(unittest.TestCase):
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
        self.settings.setValue("transcript/prevent_sleep", False)
        self.addCleanup(set_language, get_language())
        set_language("de")

    def dialog(self, parent=None):
        from settings_dialog import SettingsDialog
        with patch.object(SettingsDialog, "scan_cache"):
            dialog = SettingsDialog(self.settings, parent, section="Leistung")
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        self.addCleanup(dialog.performance_options.stop_benchmark)
        return dialog

    def wait(self, predicate, timeout=12):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(.005)
        self.fail("Timed out waiting for CPU settings/benchmark")

    def test_slider_full_range_save_reopen_and_cancel_in_both_languages(self):
        from i18n import set_language, tr
        for language in ("de", "en"):
            set_language(language)
            dialog = self.dialog()
            panel = dialog.performance_options
            self.assertEqual(dialog.sections.currentItem().text(), tr("Leistung"))
            self.assertEqual(panel.threads_slider.minimum(), 1)
            self.assertEqual(panel.threads_slider.maximum(), panel.total)
            panel.threads_slider.setValue(panel.total)
            self.assertEqual(panel.threads_value.value(), panel.total)
            self.assertIn(str(panel.total), panel.reserve.text())
            dialog.save_button.click()
            self.assertEqual(self.settings.value("transcript/threads", type=int), panel.total)
            reopened = self.dialog()
            self.assertEqual(reopened.performance_options.threads_slider.value(), panel.total)
            reopened.performance_options.threads_value.setValue(1)
            reopened.reject()
            self.assertEqual(self.settings.value("transcript/threads", type=int), panel.total)

    def test_real_benchmark_preserves_selection_and_saves_result_only_on_save(self):
        from cpu_benchmark import cpu_identity
        dialog = self.dialog()
        panel = dialog.performance_options
        panel.threads_value.setValue(panel.total)
        before = cpu_identity()
        panel.benchmark_button.click()
        self.assertIsNotNone(panel.benchmark_process)
        self.assertFalse(panel.use_recommendation.isEnabled())
        self.wait(lambda: panel.benchmark_process is None)
        self.assertEqual(panel.progress.value(), 100, panel.status.text())
        self.assertTrue(valid_result(panel.result, before), panel.status.text())
        self.assertEqual(cpu_identity(), before)  # Only the child changes CPU affinity.
        self.assertEqual(panel.threads_value.value(), panel.total)
        self.assertIsNone(self.settings.value("performance/benchmark"))
        panel.use_recommendation.click()
        self.assertEqual(panel.threads_value.value(), panel.result["recommended"])
        dialog.save_button.click()
        self.assertTrue(valid_result(json.loads(self.settings.value("performance/benchmark")), before))
        reopened = self.dialog()
        self.assertEqual(reopened.performance_options.result, panel.result)
        self.assertEqual(reopened.performance_options.threads_value.value(), panel.result["recommended"])
        old = copy.deepcopy(panel.result)
        reopened.performance_options.result = None
        reopened.reject()
        self.assertEqual(json.loads(self.settings.value("performance/benchmark")), old)

    def test_cancel_close_and_timeout_kill_the_benchmark_without_changing_settings(self):
        from PySide6.QtCore import QProcess
        for action in ("cancel", "close", "timeout"):
            dialog = self.dialog()
            panel = dialog.performance_options
            initial = panel.threads_value.value()
            start = QProcess.start
            def wait_for_cancel(process, _program, _args):
                return start(process, sys.executable, ["-I", "-c", "import sys;sys.stdin.buffer.read()"])
            with patch.object(QProcess, "start", wait_for_cancel):
                if action == "timeout":
                    panel.timeout.setInterval(100)
                panel.benchmark_button.click()
                process = panel.benchmark_process
                self.wait(lambda: process.state() != QProcess.ProcessState.Starting)
                if action == "cancel":
                    panel.benchmark_button.click()
                elif action == "close":
                    dialog.reject()
                self.wait(lambda: panel.benchmark_process is None)
                self.assertEqual(process.state(), QProcess.ProcessState.NotRunning)
            self.assertEqual(panel.threads_value.value(), initial)
            self.assertIsNone(self.settings.value("performance/benchmark"))
            self.assertIsNone(self.settings.value("transcript/threads"))

    def test_failed_or_blocked_benchmark_preserves_selection_and_old_suggestion(self):
        from PySide6.QtCore import QProcess
        from PySide6.QtWidgets import QWidget
        owner = QWidget()
        self.addCleanup(owner.deleteLater)
        owner.session = object()
        dialog = self.dialog(owner)
        panel = dialog.performance_options
        panel.benchmark_button.click()
        self.assertIsNone(panel.benchmark_process)
        owner.session = None
        start = QProcess.start
        with patch.object(QProcess, "start", lambda process, *_: start(process, sys.executable, ["-I", "-c", "raise SystemExit(1)"])):
            before = panel.threads_value.value()
            suggested = panel.recommendation()
            panel.benchmark_button.click()
            self.wait(lambda: panel.benchmark_process is None)
        self.assertIn("fehlgeschlagen", panel.status.text())
        self.assertEqual(panel.recommendation(), suggested)
        self.assertEqual(panel.threads_value.value(), before)

    def test_existing_transcript_dialog_reads_global_threads_for_each_new_job(self):
        from PySide6.QtCore import QProcess
        from PySide6.QtWidgets import QMessageBox
        from transcription_ui import TranscriptDialog
        source = self.root / "demo.wav"
        source.write_bytes(b"audio fixture")
        dialog = TranscriptDialog(source, self.settings)
        self.addCleanup(dialog.reject)
        self.wait(lambda: not dialog.file_tasks)
        self.assertFalse(hasattr(dialog, "cpu_threads"))
        self.assertFalse(hasattr(dialog, "cpu_option"))
        for automatic, selected in ((False, max_transcription_threads()), (True, 1)):
            self.settings.setValue("transcript/threads", selected)
            with (patch.dict(os.environ, {"OPENAI_API_KEY": "demo-key"}),
                  patch("transcription_ui.saved_openai_key", return_value=""),
                  patch.object(QProcess, "start") as start,
                  patch("transcription_ui.QMessageBox") as confirmation):
                confirmation.StandardButton = QMessageBox.StandardButton
                confirmation.return_value.exec.return_value = QMessageBox.StandardButton.Yes
                self.assertTrue(dialog.run(automatic=automatic))
                args = start.call_args.args[1]
                self.assertEqual(args[args.index("--threads") + 1], str(selected))
                dialog.process_error(QProcess.ProcessError.FailedToStart)
                self.wait(lambda: not dialog.file_tasks)
