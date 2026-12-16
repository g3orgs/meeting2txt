"""Additional button and language checks run inside the isolated Qt workflow."""
import shutil
import sys
import time
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox, QTabWidget,
)

from i18n import get_language, tr
from settings_dialog import SettingsDialog
from text_processing_dialog import TextJob


def wait_until(predicate):
    deadline = time.monotonic() + 8
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError("Timed out waiting for GUI state")
        QApplication.processEvents()
        time.sleep(.01)


def button(dialog, source):
    return next(widget for widget in dialog.findChildren(QAbstractButton)
                if widget.text() == tr(source))


def settings_and_dialog_buttons(window):
    """Read the actual button captions, including controls on inactive pages."""
    from base_model_setup_dialog import BaseModelSetupDialog, RedactionModelSetupDialog
    from redaction_dialog import RedactionDialog
    from speaker_setup_dialog import SpeakerSetupDialog
    from text_processing_dialog import TextProcessingDialog

    python = Path(sys.executable)
    dialogs = [
        SettingsDialog(window.settings, window, update_window=window),
        BaseModelSetupDialog(python), SpeakerSetupDialog(python), RedactionModelSetupDialog(python),
        TextProcessingDialog("Example", window.settings, python, Path("draft.md"), [], None),
        RedactionDialog([], python, window.settings),
    ]
    try:
        return {type(dialog).__name__: [widget.text() for widget in dialog.findChildren(QAbstractButton)
                                        if widget.text()] for dialog in dialogs}
    finally:
        for dialog in dialogs:
            dialog.reject()
            dialog.deleteLater()


def check_language_setting(window, target):
    """Use the settings button, including cancel, save and a fresh settings read."""
    marker = "Übergabe {Project}"
    window.title.setText(marker)

    def choose(language, save):
        def interact(dialog):
            dialog.show()
            wait_until(dialog.save_button.isEnabled)
            assert {dialog.language.itemData(i): dialog.language.itemText(i)
                    for i in range(dialog.language.count())}.items() >= {"de": "Deutsch", "en": "English"}.items()
            dialog.language.setCurrentIndex(dialog.language.findData(language))
            (dialog.save_button if save else button(dialog, "Abbrechen")).click()
            return dialog.result()

        with patch.object(SettingsDialog, "exec", interact):
            window.settings_button.click()

    assert get_language() == "de"
    choose("en", False)
    assert get_language() == "de" and window.record.text() == "Aufnahme starten"
    # Check every labelled button on the existing main window. Qt internal
    # children and the settings gear can be icon-only.
    texts = [(control, control.text()) for control in window.centralWidget().findChildren(QAbstractButton)
             if control.text()]
    german_buttons = settings_and_dialog_buttons(window)
    choose("en", True)
    english_buttons = settings_and_dialog_buttons(window)
    for dialog, captions in german_buttons.items():
        for caption in captions:
            if caption.isalnum() or any(char.isalpha() for char in caption):
                assert tr(caption) != caption or caption in {"Download …", "OpenAI API · Whisper"}, (dialog, caption)
        assert english_buttons[dialog] == [tr(caption) for caption in captions], dialog
    assert get_language() == "en" and window.record.text() == "Start recording"
    for control, source in texts:
        assert control.text() == tr(source), (source, control.text())
    assert window.title.text() == marker and window.settings_button.accessibleName() == "Settings"
    fresh = SettingsDialog(QSettings("meeting2txt", "recorder"), window, section="Sprache")
    assert fresh.language.currentData() == "en" and fresh.sections.currentItem().text() == "Language"
    fresh.reject()
    choose("de", True)
    assert get_language() == "de" and window.title.text() == marker
    for control, source in texts:
        assert control.text() == source, (control.text(), source)
    if target == "en":
        choose("en", True)
    assert QSettings("meeting2txt", "recorder").value("language") == target
    assert window.title.text() == marker


def check_settings_actions(window, root):
    dialog = SettingsDialog(window.settings, window, update_window=window)
    dialog.show()
    wait_until(dialog.save_button.isEnabled)
    for row in range(dialog.sections.count()):
        dialog.sections.setCurrentRow(row)
        assert dialog.pages.currentIndex() == row
    if get_language() == "en":
        assert {"Recording", "Language", "Debug", "Version", "Help"} <= {
            dialog.sections.item(i).text() for i in range(dialog.sections.count())}
    dialog.add_button.click()
    dialog.table.currentItem().setText("Alice")
    dialog.add_button.click()
    dialog.table.currentItem().setText("Bob")
    dialog.up_button.click()
    assert dialog.table.item(0, 0).text() == "Bob"
    dialog.down_button.click()
    assert dialog.table.item(1, 0).text() == "Bob"
    dialog.remove_button.click()
    assert dialog.table.rowCount() == 1

    cache = root / "empty-model-cache"
    cache.mkdir()
    with patch.object(QFileDialog, "getExistingDirectory", return_value=str(cache)):
        dialog.choose_cache_button.click()
    wait_until(dialog.save_button.isEnabled)
    assert Path(dialog.cache_folder.text()) == cache
    dialog.scan_cache_button.click()
    wait_until(dialog.save_button.isEnabled)
    for key in dialog.download_buttons:
        assert dialog.download_buttons[key].isEnabled() and not dialog.delete_buttons[key].isEnabled()
    # Create partial models exclusively in the test cache, then exercise every
    # row's confirmation and removal without downloading large models.
    for key in dialog.delete_buttons:
        path = Path(dialog.model_files[key]["path"])
        assert path.is_relative_to(root)
        if key == "alignment":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
        else:
            path.mkdir(parents=True)
            (path / "partial").write_bytes(b"partial")
        dialog.scan_cache_button.click()
        wait_until(dialog.save_button.isEnabled)
        for answer in (QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes):
            with patch.object(QMessageBox, "question", return_value=answer) as confirm:
                dialog.delete_buttons[key].click()
                confirm.assert_called_once()
            wait_until(dialog.save_button.isEnabled)
            assert path.exists() == (answer == QMessageBox.StandardButton.No)
        assert not dialog.delete_buttons[key].isEnabled()

    radios = {radio.property("backend"): radio for radio in dialog.transcription_backends.buttons()}
    for key in ("openai", "server", "local"):
        radios[key].click()
        assert dialog.transcription_backends.checkedButton() == radios[key]
    options = dialog.text_options
    options.provider.setCurrentIndex(options.provider.findData("server"))
    options.server.setText("http://demo:11434/v1")
    def discover(job):
        job.completed.emit({"models": ["demo-1", "demo-2"]})
    with patch.object(TextJob, "launch", discover):
        options.load.click()
    assert options.model_fields["server"].findText("demo-2") >= 0
    options.provider.setCurrentIndex(options.provider.findData("local"))
    assert not options.load.isEnabled()

    def inspect_licenses(licenses):
        tabs = licenses.findChild(QTabWidget)
        assert tabs.count() == 2 and "Apache" in tabs.widget(0).toPlainText()
        return QDialog.DialogCode.Rejected

    with patch.object(QDialog, "exec", inspect_licenses):
        button(dialog, "Lizenzen …").click()
    dialog.refresh_debug_log()
    button(dialog, "Angezeigtes Log kopieren").click()
    assert QApplication.clipboard().text() == dialog.debug_log.toPlainText()
    button(dialog, "Live-Log-Befehl kopieren").click()
    assert QApplication.clipboard().text().startswith("tail -F -- ")
    button(dialog, "Abbrechen").click()


def check_audio_actions(window, project, audio_file):
    with patch.object(QFileDialog, "getExistingDirectory", return_value=str(project)):
        window.choose.click()
    with patch("meeting2txt.sources", return_value=({"mic": "Mic"}, {"out": "Output"}, "mic", "out")), \
            patch.object(window.audio, "start_preview") as preview:
        window.refresh.click()
        preview.assert_called()
    window.audio.ready = True
    window.controls()
    window.mute_mic.click()
    window.mute_output.click()
    assert window.record.isEnabled()
    window.mute_mic.click()
    window.mute_output.click()
    assert window.record.isEnabled()

    def capture(paths, *args, muted=(False, False)):
        window.audio.set_muted(*muted)
        window.audio.writing = True
        for path in paths:
            shutil.copyfile(audio_file, path)

    with patch.object(window.audio, "start", capture), patch.object(window.audio, "stop") as stop:
        window.probe.click()
        assert window.testing
        assert not window.mute_mic.isEnabled() and not window.mute_output.isEnabled()
        assert window.audio.muted == (False, False)
        window.record.click()
        stop.assert_called_once()
        window.audio.writing = False
        window.finished(True, "")
        with patch.object(window, "play") as play:
            for index, listen in enumerate(window.listen):
                listen.click()
                play.assert_called_with(window.probe_paths[index])
        window.mute_mic.setChecked(True)
        window.record.click()
        assert window.session and not window.testing
        assert window.session.tracks == ("Mikro", "Gespräch")
        assert window.audio.muted == (True, False)
        assert window.mute_mic.isEnabled() and window.mute_output.isEnabled()
        window.mute_output.click()
        assert window.audio.muted == (True, True) and window.audio.writing
        assert window.record.isEnabled()
        window.mute_mic.click()
        assert window.audio.muted == (False, True)
        window.record.click()
        window.audio.writing = False
        window.finished(True, "")
        assert window.selected()
    window.mute_mic.setChecked(False)
    window.mute_output.setChecked(False)
    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(audio_file), "")), \
            patch.object(QInputDialog, "getText", return_value=("Demo import", True)):
        window.import_project_button.click()
    assert window.selected().title == "Demo import"
