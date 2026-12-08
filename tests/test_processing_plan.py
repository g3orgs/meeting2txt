"""Schedule boundaries and portable processing choices without model downloads."""
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from processing_plan import (choose_mode, current_window, due, next_window, plan_path,
                             read_plan, update_plan)
from recording import Recording


class Settings:
    def __init__(self, **values):
        self.values = values

    def value(self, key, default=None, type=None):
        return self.values.get(key, default)


class ScheduleTest(unittest.TestCase):
    def test_overnight_uses_start_weekday_and_exclusive_end(self):
        settings = Settings(**{"plan/days": "0", "plan/start": "22:00", "plan/end": "06:00"})
        for date, expected in (("2026-12-07T21:59", False), ("2026-12-07T22:00", True),
                               ("2026-12-08T05:59", True), ("2026-12-08T06:00", False),
                               ("2026-12-08T23:00", False)):
            with self.subTest(date=date):
                self.assertEqual(current_window(settings, datetime.fromisoformat(date)) is not None, expected)
        start, end = next_window(settings, datetime(2026, 12, 8, 6))
        self.assertEqual(start, datetime(2026, 12, 14, 22))
        self.assertEqual(end, datetime(2026, 12, 15, 6))

    def test_daytime_disabled_and_immediate_jobs(self):
        settings = Settings(**{"plan/start": "09:00", "plan/end": "12:00"})
        job = {"mode": "scheduled", "state": "pending"}
        self.assertTrue(due(job, settings, datetime(2026, 12, 8, 10)))
        self.assertFalse(due(job, settings, datetime(2026, 12, 8, 12)))
        settings.values["plan/enabled"] = False
        self.assertFalse(due(job, settings, datetime(2026, 12, 8, 10)))
        self.assertIsNone(next_window(settings, datetime(2026, 12, 8, 10)))
        job["mode"] = "immediate"
        self.assertTrue(due(job, settings, datetime(2026, 12, 8, 10)))
        for state in ("done", "cancelled", "error", "idle"):
            job["state"] = state
            self.assertFalse(due(job, settings))

    def test_invalid_or_empty_windows_never_start(self):
        for values in ({"plan/start": "22:00", "plan/end": "22:00"}, {"plan/days": ""}):
            self.assertIsNone(current_window(Settings(**values), datetime(2026, 12, 8, 23)))


class RecordingPlanTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name) / "project"
        self.project.mkdir()
        self.source = Recording.create(self.project, "Demo")
        for path in self.source.paths:
            path.write_bytes(b"audio")

    def test_restart_done_cancel_and_explicit_retry(self):
        self.assertEqual(read_plan(self.source), {"mode": "manual", "state": "idle"})
        choose_mode(self.source, "scheduled")
        update_plan(self.source, state="running")
        reopened = Recording(self.source.folder, self.source.stamp, self.source.title)
        self.assertTrue(due(read_plan(reopened), Settings(), datetime(2026, 12, 8, 23)))
        update_plan(reopened, mode="manual", state="cancelled")
        self.assertFalse(due(read_plan(reopened), Settings(), datetime(2026, 12, 8, 23)))
        self.assertEqual(choose_mode(reopened, "immediate")["state"], "pending")
        update_plan(reopened, state="done")
        self.assertEqual(choose_mode(reopened, "scheduled")["state"], "pending")

    def test_choice_survives_rename_and_project_move(self):
        choose_mode(self.source, "scheduled")
        renamed = self.source.renamed("New title")
        self.assertEqual(read_plan(renamed)["mode"], "scheduled")
        self.assertFalse(plan_path(self.source).exists())
        moved = self.project.with_name("moved")
        relative = renamed.folder.relative_to(self.project)
        shutil.move(self.project, moved)
        reopened = Recording(moved / relative, renamed.stamp, renamed.title)
        self.assertEqual(read_plan(reopened)["state"], "pending")

    def test_legacy_delete_removes_only_its_own_plan(self):
        source = Recording(self.source.folder.parent, "00-00-01", "Legacy")
        sibling = Recording(source.folder, "00-00-02", "Sibling")
        for entry in (source, sibling):
            for path in entry.paths:
                path.write_bytes(b"audio")
            choose_mode(entry, "scheduled")
        source.delete(self.project)
        self.assertFalse(plan_path(source).exists())
        self.assertEqual(read_plan(sibling)["mode"], "scheduled")
