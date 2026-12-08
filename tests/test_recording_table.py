"""Recording table interaction, raw audio metadata and theme-aware progress."""
import contextlib
import importlib.util
import io
import math
import os
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from recording import Recording


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Qt required")
class RecordingTableTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from i18n import get_language, set_language
        from recording_table import RecordingTable
        self.addCleanup(set_language, get_language())
        set_language("de")
        self.table = RecordingTable()
        self.addCleanup(self.table.deleteLater)
        self.addCleanup(self.table.close)
        self.first = Recording(Path("/demo/2026-12-08/10-30-00 Demo"), "10-30-00", "Demo")
        self.second = Recording(Path("/demo/2026-12-07/09-00-00 Other"), "09-00-00", "Other")
        self.table.add_recording(self.first, {"mode": "manual", "state": "idle"})
        self.table.add_recording(self.second, {"mode": "scheduled", "state": "pending"})

    def test_row_dropdown_changes_and_selects_only_its_recording(self):
        changes = []
        self.table.mode_changed.connect(lambda source, mode: changes.append((source, mode)))
        self.table.select_recording(self.first)
        choice = self.table.mode_for(self.second)
        choice.setCurrentIndex(choice.findData("immediate"))
        self.assertEqual(changes, [(self.second, "immediate")])
        self.assertEqual(self.table.selected_recording(), self.second)
        self.assertEqual(self.table.mode_for(self.first).currentData(), "manual")
        self.table.update_plan(self.second, {"mode": "manual", "state": "cancelled"})
        self.assertEqual(len(changes), 1)
        self.assertEqual(choice.toolTip(), "Abgebrochen")

    def test_column_order_localization_and_long_durations(self):
        from i18n import set_language
        from recording_table import DATE, DURATION, SIZE, RecordingTable, duration_label

        self.table.update_details(self.first, {"seconds": 7325.6, "bytes": 14_600_000})
        self.assertEqual(self.table.item(0, DATE).text(), "08.12.2026 10:30")
        self.assertEqual(self.table.item(0, DURATION).text(), "122:06")
        self.assertEqual(self.table.item(0, SIZE).text(), "14,60 MB")
        for value in (None, math.nan, math.inf, -1):
            self.assertEqual(duration_label(value), "—")
        set_language("en")
        english = RecordingTable()
        self.addCleanup(english.deleteLater)
        english.add_recording(self.first, {"mode": "immediate", "state": "pending"})
        english.update_details(self.first, {"seconds": 1934, "bytes": 14_600_000})
        self.assertEqual([english.horizontalHeaderItem(i).text() for i in range(6)],
                         ["Transcode", "Progress", "Date", "Duration", "Size", "Name"])
        self.assertEqual(english.item(0, DATE).text(), "2026-12-08 10:30")
        self.assertEqual(english.item(0, DURATION).text(), "32:14")
        self.assertEqual(english.item(0, SIZE).text(), "14.60 MB")
        self.assertEqual(english.mode_for(self.first).currentText(), "Immediately")

    def test_independent_dots_and_active_percentage_render_in_all_themes(self):
        from PySide6.QtCore import QSettings
        from app_theme import apply_theme

        self.table.update_results(self.first, {"transcript": True, "speakers": False})
        indicator = self.table.progress_for(self.first)
        self.assertEqual(indicator.transcript.toolTip(), "Transkript: vorhanden")
        self.assertEqual(indicator.speakers.toolTip(), "Sprechererkennung: fehlt")
        self.assertIs(indicator.transcript.ready, True)
        self.assertIs(indicator.speakers.ready, False)
        self.table.update_progress(self.first, 42, "Spracherkennung")
        self.assertEqual(self.table.progress_for(self.first).value, 42)
        self.assertTrue(indicator.transcript.isHidden() and indicator.speakers.isHidden())
        self.assertEqual(indicator.percent.text(), "42 %")
        self.assertIsNone(self.table.progress_for(self.second).value)
        self.table.update_progress(self.second, 88, "Zeitstempel")
        self.assertIsNone(self.table.progress_for(self.first).value)
        self.assertFalse(indicator.transcript.isHidden() or indicator.speakers.isHidden())
        self.assertEqual(self.table.progress_for(self.second).value, 88)
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "theme.ini"), QSettings.Format.IniFormat)
            self.table.resize(900, 200)
            self.table.show()
            for theme in ("light", "dark", "cyberpunk"):
                settings.setValue("appearance/theme", theme)
                apply_theme(settings)
                errors = io.StringIO()
                with contextlib.redirect_stderr(errors):
                    self.app.processEvents()
                    self.assertFalse(self.table.grab().isNull())
                self.assertNotIn("Traceback", errors.getvalue())
        self.table.update_progress(Path("/another-project.wav"), 50, "Transkription")
        self.assertIsNone(self.table.progress_for(self.second).value)
        self.table.clear_recordings()
        self.assertEqual(self.table.rowCount(), 0)
        self.table.update_details(self.first, {"seconds": 1, "bytes": 100})

    def test_all_column_widths_are_interactive_and_persist(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QHeaderView
        from recording_table import NAME, RecordingTable
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(str(Path(folder) / "settings.ini"), QSettings.Format.IniFormat)
            table = RecordingTable(settings=settings)
            self.addCleanup(table.deleteLater)
            for column in range(6):
                self.assertEqual(table.horizontalHeader().sectionResizeMode(column), QHeaderView.ResizeMode.Interactive)
            minimum = table.minimumWidth()
            table.horizontalHeader().resizeSection(NAME, 620)
            self.assertGreater(table.minimumWidth(), minimum)
            settings.sync()
            restored = RecordingTable(settings=settings)
            self.addCleanup(restored.deleteLater)
            self.assertEqual(restored.columnWidth(NAME), 620)

    def test_readable_unverified_results_have_a_separate_status_in_both_languages(self):
        from i18n import set_language

        status = {"transcript": False, "speakers": False, "base_native": False,
                  "speaker_native": False, "legacy_base": "/demo/base.srt",
                  "legacy_speakers": "/demo/speakers.srt"}
        for language in ("de", "en"):
            set_language(language)
            self.table.update_results(self.first, status)
            indicator = self.table.progress_for(self.first)
            for dot in (indicator.transcript, indicator.speakers):
                self.assertIs(dot.ready, True)
                self.assertIs(dot.verified, False)
                self.assertIn("SRT", dot.toolTip())
                self.assertIn("nicht bestätigt" if language == "de" else "unverified", dot.toolTip())
            self.table.update_results(self.first, {**status, "transcript": True, "base_native": True})
            self.assertTrue(indicator.transcript.ready and indicator.transcript.verified)
            self.assertTrue(indicator.speakers.ready and not indicator.speakers.verified)
            self.table.update_results(self.first, {"transcript": False, "speakers": False})
            self.assertFalse(indicator.transcript.ready or indicator.speakers.ready)


@unittest.skipUnless(shutil.which("ffprobe"), "FFprobe required")
class RecordingAudioStatsTest(unittest.TestCase):
    def test_parallel_tracks_use_longest_duration_and_combined_size(self):
        with tempfile.TemporaryDirectory() as folder:
            entry = Recording.create(Path(folder), "Demo", "flac", "Standard")
            for path, seconds in zip(entry.paths, (2, 3)):
                with wave.open(str(path), "wb") as stream:
                    stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                    stream.writeframes(b"\0\0" * 16000 * seconds)
            stats = entry.audio_stats()
            self.assertEqual(stats["seconds"], 3)
            self.assertEqual(stats["bytes"], sum(path.stat().st_size for path in entry.paths))
