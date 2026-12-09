"""Profile persistence, language handling, staged management and real job prompts."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from i18n import get_language, set_language, tr
from prompt_profiles import (PROFILES_KEY, REDACTION, default_profiles, edited_profile,
                             load_profiles, new_profile, profile_name, profile_prompt, save_profiles)


class MemorySettings:
    def __init__(self):
        self.values = {}
        self.error = 0

    def value(self, key, fallback=None):
        return self.values.get(key, fallback)

    def setValue(self, key, value):
        self.values[key] = value

    def remove(self, key):
        self.values.pop(key, None)

    def sync(self):
        pass

    def status(self):
        return self.error


class ProfileStorageTest(unittest.TestCase):
    def setUp(self):
        self.settings = MemorySettings()
        self.addCleanup(set_language, get_language())
        set_language("de")

    def test_defaults_follow_language_after_saving_and_custom_edits_stay_literal(self):
        profiles = load_profiles(self.settings)
        original = deepcopy(profiles)
        profiles[0] = edited_profile(profiles[0], "Lokal", "Do exactly this {literal}.")
        profiles.append(new_profile("Anbieter", "Eigener Text"))
        save_profiles(self.settings, profiles, expected=original)
        set_language("en")
        loaded = load_profiles(self.settings)
        self.assertEqual(profile_name(loaded[0]), "Lokal")
        self.assertEqual(profile_prompt(loaded[0]), "Do exactly this {literal}.")
        self.assertEqual(profile_name(loaded[1]), "Action items and decisions")
        self.assertEqual(profile_name(loaded[-1]), "Anbieter")

    def test_deleted_defaults_and_an_empty_profile_list_stay_deleted(self):
        profiles = default_profiles()
        profiles.pop(0)
        save_profiles(self.settings, profiles)
        self.assertEqual(load_profiles(self.settings), profiles)
        save_profiles(self.settings, [], expected=profiles)
        self.assertEqual(load_profiles(self.settings), [])

    def test_invalid_or_damaged_profiles_do_not_overwrite_existing_data(self):
        original = default_profiles()
        save_profiles(self.settings, original)
        before = self.settings.value(PROFILES_KEY)
        with self.assertRaises(ValueError):
            save_profiles(self.settings, [original[0], original[0]])
        self.assertEqual(self.settings.value(PROFILES_KEY), before)
        self.settings.setValue(PROFILES_KEY, "broken JSON")
        with self.assertRaises(ValueError):
            load_profiles(self.settings)
        self.assertEqual(self.settings.value(PROFILES_KEY), "broken JSON")

    def test_failed_write_restores_previous_settings_value(self):
        original = default_profiles()
        save_profiles(self.settings, original)
        before = self.settings.value(PROFILES_KEY)
        self.settings.error = 1
        with self.assertRaises(OSError):
            save_profiles(self.settings, [new_profile("New", "Prompt")], expected=original)
        self.assertEqual(self.settings.value(PROFILES_KEY), before)

    def test_stale_editor_cannot_overwrite_another_saved_profile_change(self):
        original = default_profiles()
        changed = [*original, new_profile("Another profile", "Another prompt")]
        save_profiles(self.settings, changed)
        with self.assertRaises(ValueError):
            save_profiles(self.settings, [], expected=original)
        self.assertEqual(load_profiles(self.settings), changed)

    def test_reopening_reads_profile_changes_from_another_settings_writer(self):
        save_profiles(self.settings, default_profiles())
        updated = MemorySettings()
        save_profiles(updated, [])
        def refresh():
            self.settings.setValue(PROFILES_KEY, updated.value(PROFILES_KEY))
        with patch.object(self.settings, "sync", side_effect=refresh):
            self.assertEqual(load_profiles(self.settings), [])


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "Qt required")
class ProfileManagementTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PySide6.QtCore import QSettings
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.addCleanup(set_language, get_language())
        set_language("de")

    def keep(self, widget):
        self.addCleanup(widget.deleteLater)
        self.addCleanup(widget.close)
        return widget

    def manager(self, **kwargs):
        from prompt_profiles_dialog import ProfileManagerDialog
        return self.keep(ProfileManagerDialog(self.settings, **kwargs))

    def processing(self):
        from text_processing_dialog import TextProcessingDialog
        return self.keep(TextProcessingDialog("Source transcript", self.settings, sys.executable,
                          self.root / "draft.md", [], lambda config: None))

    def test_edit_create_duplicate_delete_and_restart_in_both_languages(self):
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QMessageBox
        for language in ("de", "en"):
            self.settings.remove(PROFILES_KEY)
            set_language(language)
            manager = self.manager()
            first = manager.profiles[0]["id"]
            manager.name.setText("My meeting minutes")
            manager.prompt.setPlainText("My own instructions")
            manager.new_button.click()
            manager.name.setText("Weekly report")
            custom_prompt = "Extract the status report.\n\n- Preserve {literal} braces.\n- Grüße & quotes: \"demo\"."
            manager.prompt.setPlainText(custom_prompt)
            created = manager.profiles[-1]["id"]
            manager.copy_button.click()
            self.assertNotEqual(manager.profiles[-1]["id"], created)
            self.assertEqual(profile_prompt(manager.profiles[-1]), custom_prompt)
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
                manager.delete_button.click()
            self.assertEqual(len(manager.profiles), 5)
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                manager.delete_button.click()
            manager.save_button.click()
            fresh = QSettings(self.settings.fileName(), QSettings.Format.IniFormat)
            stored = load_profiles(fresh)
            self.assertEqual(len(stored), 4)
            self.assertEqual(stored[0]["id"], first)
            self.assertEqual(profile_name(stored[0]), "My meeting minutes")
            self.assertEqual(profile_prompt(stored[0]), "My own instructions")
            self.assertEqual(stored[-1]["id"], created)
            self.assertEqual(profile_prompt(stored[-1]), custom_prompt)
            manager.close()

    def test_cancel_does_not_save_profile_edits(self):
        manager = self.manager()
        manager.name.setText("Discarded edit")
        manager.new_button.click()
        manager.cancel_button.click()
        self.assertFalse(self.settings.contains(PROFILES_KEY))
        self.assertEqual(load_profiles(self.settings), default_profiles())

    def test_empty_and_duplicate_names_are_rejected_without_losing_edits(self):
        from PySide6.QtWidgets import QMessageBox
        manager = self.manager()
        manager.name.clear()
        with patch.object(QMessageBox, "warning") as warning:
            manager.save_button.click()
        warning.assert_called_once()
        self.assertFalse(self.settings.contains(PROFILES_KEY))
        manager.name.setText(profile_name(manager.profiles[1]))
        with patch.object(QMessageBox, "warning") as warning:
            manager.save_button.click()
        warning.assert_called_once()
        self.assertEqual(manager.name.text(), profile_name(manager.profiles[1]))

    def test_inline_save_retains_edits_and_selected_profile_after_reopening(self):
        dialog = self.processing()
        identifier = dialog.template.currentData()
        dialog.prompt.setPlainText("A customized meeting protocol.")
        dialog.template.setCurrentIndex(dialog.template.findData("Aufgaben und Beschlüsse"))
        dialog.template.setCurrentIndex(dialog.template.findData(identifier))
        self.assertEqual(dialog.prompt.toPlainText(), "A customized meeting protocol.")
        self.assertTrue(dialog.profile_save_button.isEnabled())
        dialog.profile_save_button.click()
        self.assertFalse(dialog.profile_save_button.isEnabled())
        reopened = self.processing()
        self.assertEqual(reopened.template.currentData(), identifier)
        self.assertEqual(reopened.prompt.toPlainText(), "A customized meeting protocol.")

    def test_manager_changes_refresh_the_processing_prompt_and_preserve_unmodified_drafts(self):
        from prompt_profiles_dialog import ProfileManagerDialog
        dialog = self.processing()
        dialog.prompt.setPlainText("One-off draft")
        def rename(manager):
            manager.name.setText("Renamed minutes")
            manager.save_button.click()
            return manager.result()
        with patch.object(ProfileManagerDialog, "exec", rename):
            dialog.manage_profiles_button.click()
        self.assertEqual(dialog.template.currentText(), "Renamed minutes")
        self.assertEqual(dialog.prompt.toPlainText(), "One-off draft")
        def change(manager):
            manager.prompt.setPlainText("Persistent new prompt")
            manager.save_button.click()
            return manager.result()
        with patch.object(ProfileManagerDialog, "exec", change):
            dialog.manage_profiles_button.click()
        self.assertEqual(dialog.prompt.toPlainText(), "Persistent new prompt")

    def test_deleting_all_profiles_keeps_redaction_and_allows_creating_a_new_profile(self):
        from PySide6.QtWidgets import QMessageBox
        from prompt_profiles_dialog import ProfileManagerDialog
        manager = self.manager()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            while manager.profiles:
                manager.delete_button.click()
        manager.save_button.click()
        dialog = self.processing()
        self.assertFalse(dialog.run_button.isEnabled())
        self.assertGreaterEqual(dialog.template.findData(REDACTION), 0)
        def create(editor):
            editor.new_button.click()
            editor.name.setText("New reusable prompt")
            editor.prompt.setPlainText("Summarize faithfully.")
            editor.save_button.click()
            return editor.result()
        with patch.object(ProfileManagerDialog, "exec", create):
            dialog.manage_profiles_button.click()
        self.assertEqual(dialog.template.currentText(), "New reusable prompt")
        self.assertTrue(dialog.run_button.isEnabled())

    def test_processing_uses_custom_prompt_and_locks_profile_management_until_finished(self):
        from text_processing_dialog import TextJob
        dialog = self.processing()
        dialog.prompt.setPlainText("Keep all action items.")
        with patch.object(TextJob, "launch"):
            dialog.run_button.click()
            self.assertEqual(json.loads(dialog.job.payload)["prompt"], "Keep all action items.")
            self.assertFalse(dialog.manage_profiles_button.isEnabled())
            self.assertFalse(dialog.profile_save_button.isEnabled())
            dialog.job.completed.emit({"text": "Processed draft"})
        self.assertTrue(dialog.manage_profiles_button.isEnabled())
        self.assertEqual(dialog.draft.toPlainText(), "Processed draft")

    def test_damaged_saved_profiles_allow_work_without_overwriting_them(self):
        self.settings.setValue(PROFILES_KEY, "broken JSON")
        dialog = self.processing()
        self.assertFalse(dialog.manage_profiles_button.isEnabled())
        self.assertIn("beschädigt", dialog.status.text())
        dialog.prompt.setPlainText("One-off prompt remains usable.")
        self.assertTrue(dialog.run_button.isEnabled())
        self.assertFalse(dialog.profile_save_button.isEnabled())
        self.assertEqual(self.settings.value(PROFILES_KEY), "broken JSON")

    def test_profile_management_is_available_from_text_processing_settings(self):
        from settings_dialog import SettingsDialog
        from prompt_profiles_dialog import ProfileManagerDialog
        with patch.object(SettingsDialog, "scan_cache"):
            settings = self.keep(SettingsDialog(self.settings, section="Nacharbeit"))
        def change(manager):
            manager.prompt.setPlainText("Saved through settings.")
            manager.save_button.click()
            return manager.result()
        with patch.object(ProfileManagerDialog, "exec", change):
            settings.manage_profiles_button.click()
        reopened = self.processing()
        self.assertEqual(reopened.prompt.toPlainText(), "Saved through settings.")
