"""Exercise the Qt workflow with real audio files and an isolated worker subprocess."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


class TranscriptWorkflowTest(unittest.TestCase):
    def test_german_recording_import_retry_and_export(self):
        self.exercise_language("de", "hauptfenster.png")

    def test_english_recording_import_retry_and_export(self):
        self.exercise_language("en", "main-window-en.png")

    @unittest.skipUnless(importlib.util.find_spec("PySide6") and shutil.which("ffmpeg")
                         and shutil.which("ffprobe"),
                         "Requires the recorder's Qt environment and FFmpeg")
    def exercise_language(self, language, image_name):
        here = Path(__file__).resolve()
        with tempfile.TemporaryDirectory(prefix="meeting2txt-guitest-") as directory:
            root = Path(directory)
            code = root / "app"
            code.mkdir()
            for module in here.parents[1].glob("*.py"):
                shutil.copyfile(module, code / module.name)
            for asset in here.parents[1].glob("*.svg"):
                shutil.copyfile(asset, code / asset.name)
            for name in ("ANLEITUNG.md", "MANUAL.en.md", "LICENSE", "THIRD_PARTY_NOTICES.md"):
                shutil.copyfile(here.parents[1] / name, code / name)
            shutil.copytree(here.parents[1] / "locales", code / "locales")
            shutil.copyfile(here.with_name("workflow_speech.py"), code / "speech.py")
            env = {**os.environ, "M2T_QA_DIR": str(root), "M2T_TEST_LANGUAGE": language,
                   "MEETING2TXT_LANGUAGE": "de", "OPENAI_API_KEY": "", "MEETING2TXT_WHISPERX_PYTHON": sys.executable,
                   "XDG_CONFIG_HOME": str(root/"config"), "XDG_STATE_HOME": str(root/"state"),
                   "QT_QPA_PLATFORM": "offscreen", "HF_HUB_CACHE": str(root / "model-cache"),
                   "TORCH_HOME": str(root / "torch-cache"),
                   "PULSE_SERVER": "unix:" + str(root/"no-audio-server")}
            check = subprocess.run([sys.executable, str(here), "--exercise"], cwd=code, env=env,
                                   capture_output=True, text=True, timeout=120)
            self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
            self.assertNotIn("Traceback (most recent call last)", check.stderr)
            # Start another process with the opposite environment preference.
            # The saved desktop setting must still determine the window language.
            restart_env = {**env, "MEETING2TXT_LANGUAGE": "de" if language == "en" else "en"}
            restart = subprocess.run([sys.executable, str(here), "--check-restart"], cwd=code,
                                     env=restart_env, capture_output=True, text=True, timeout=15)
            self.assertEqual(restart.returncode, 0, restart.stdout + restart.stderr)
            logfile = root / "state" / "meeting2txt" / "latest.log"
            diagnostics = logfile.read_text()
            self.assertIn("[meeting2txt.transkription]", diagnostics)
            self.assertIn("[meeting2txt.nacharbeit]", diagnostics)
            if language == "de":
                self.assertIn("[meeting2txt.transkription] Worker startet", diagnostics)
                self.assertIn("[meeting2txt.transkription] Phase", diagnostics)
                self.assertIn("[meeting2txt.nacharbeit] Entwurf gespeichert", diagnostics)
            self.assertNotIn("Nur geprüfter Text", diagnostics)
            self.assertNotIn("Prüfung beginnt.", diagnostics)
            self.assertEqual(logfile.stat().st_mode & 0o777, 0o600)
            screenshot = here.parents[1] / "docs" / image_name
            screenshot.parent.mkdir(exist_ok=True)
            image = (root / "hauptfenster.png").read_bytes()
            if not screenshot.exists() or screenshot.read_bytes() != image:
                screenshot.write_bytes(image)


def media_files(directory):
    files = []
    for suffix, codec in [("wav", "pcm_s16le"), ("flac", "flac"),
                          ("ogg", "libvorbis"), ("opus", "libopus"),
                          ("mp3", "libmp3lame")]:
        path = directory / f"Plan Nr. 1 – Überblick.{suffix}"
        subprocess.run(["ffmpeg", "-v", "error", "-n", "-f", "lavfi", "-i", "sine=f=440:d=2",
                        "-c:a", codec, str(path)], check=True)
        files.append(path)
    return files


def exercise():
    # Run only in the isolated copy so production jobs keep their real speech module.
    sys.path.insert(0, str(Path.cwd()))
    from i18n import tr, get_language, set_language
    from workflow_controls import check_language_setting, check_settings_actions, check_audio_actions
    from meeting2txt import QApplication, QFileDialog, QInputDialog, Window
    from PySide6.QtCore import QSettings, Qt, QTimer
    from PySide6.QtWidgets import QLabel, QMessageBox, QPushButton
    from PySide6.QtGui import QDesktopServices
    from recording import Recording
    from recording_table import DURATION, SIZE
    from redaction_dialog import RedactionDialog
    from text_processing_dialog import REDACTION, TextJob, TextProcessingDialog
    from settings_dialog import SettingsDialog
    from speaker_names import VERSION, named_srt_path, save_names
    from session_log import start as start_log
    from app_theme import apply_theme
    from audio_formats import selected_format, selected_quality
    from transcripts import TranscriptFiles, load_result

    root = Path(os.environ["M2T_QA_DIR"])
    project = root / "Projekt mit Umlauten"
    project.mkdir()
    traces = root / "calls.jsonl"
    failure = root / "fail_diar"
    start_log(VERSION)
    app = QApplication([])
    QSettings("meeting2txt", "recorder").setValue("models/base_prompt_shown", True)
    QSettings("meeting2txt", "recorder").setValue("transcript/prevent_sleep", False)
    window = Window()
    window.show()
    assert any(label.text() == f"V {VERSION}" for label in window.findChildren(QLabel))
    lang = os.environ["M2T_TEST_LANGUAGE"]
    check_language_setting(window, lang)
    assert get_language() == lang
    check_settings_actions(window, root)
    help_dialog = SettingsDialog(window.settings, window, section="Hilfe")
    manual = help_dialog.pages.currentWidget().toPlainText()
    assert ("meeting2txt – Anleitung" if lang == "de" else "meeting2txt user guide") in manual
    assert len(manual) > 5000
    version_page = help_dialog.pages.widget(help_dialog.sections.count() - 2)
    assert any('href="https://github.com/g3orgs/meeting2txt"' in label.text()
               and label.openExternalLinks() for label in version_page.findChildren(QLabel))
    help_dialog.close()
    with patch.object(window, "check_for_update") as check_update, \
            patch.object(window, "offer_update") as offer_update:
        versions = SettingsDialog(window.settings, window, section="Version", update_window=window)
        versions.show()
        assert any(label.text() == f"Version {VERSION}" for label in versions.findChildren(QLabel))
        next(button for button in versions.findChildren(QPushButton) if button.text() == tr("Link kopieren")).click()
        assert app.clipboard().text() == "https://github.com/g3orgs/meeting2txt"
        versions.check_update_button.click()
        check_update.assert_called_once()
        update_process = Mock()
        update_process.readAllStandardOutput.return_value = b'{"version":"9.0.0","commit":"test"}'
        window.update_check = update_process
        window.update_checked(0)
        assert "9.0.0" in versions.update_result.text()
        assert versions.install_update_button.isVisible() and window.update_link.isVisible()
        versions.install_update_button.click()
        app.processEvents()
        offer_update.assert_called_once()
        assert not versions.isVisible()
    with patch("meeting2txt.shutil.which", return_value="/usr/bin/test-terminal"), \
            patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as confirm:
        window.update_link.click()
        confirm.assert_called_once()
        assert window.pending_update is None
    window.settings.setValue("models/base_prompt_shown", False)
    fake_check = Mock()
    fake_check.readAllStandardOutput.return_value = b'{"base":{"ready":false}}'
    window.startup_check = fake_check
    with patch("meeting2txt.BaseModelSetupDialog") as first_start:
        first_start.return_value.exec.return_value = 0
        window.first_start_models_checked(fake_check)
        first_start.assert_called_once()
    assert window.settings.value("models/base_prompt_shown", type=bool)
    settings = SettingsDialog(window.settings, window)
    settings.audio_format.setCurrentIndex(settings.audio_format.findData("flac"))
    settings.audio_quality.setCurrentIndex(settings.audio_quality.findData("Kompakt"))
    assert settings.audio_quality.currentText() == tr("Kompakt")
    settings.save()
    assert selected_quality(window.settings, "flac") == "Kompakt"
    settings = SettingsDialog(window.settings, window)
    settings.audio_format.setCurrentIndex(settings.audio_format.findData("mp3"))
    settings.audio_quality.setCurrentText("128 kbit/s")
    settings.save()
    assert selected_format(window.settings) == "mp3"
    assert selected_quality(window.settings, "mp3") == "128 kbit/s"
    settings = SettingsDialog(window.settings, window)
    assert settings.audio_format.currentData() == "mp3"
    assert settings.audio_quality.currentText() == "128 kbit/s"
    settings.close()
    settings = SettingsDialog(window.settings, window)
    settings.theme.setCurrentIndex(settings.theme.findData("dark"))
    settings.save()
    assert window.settings.value("appearance/theme") == "dark"
    assert "#151e2b" in app.styleSheet()
    settings = SettingsDialog(window.settings, window)
    assert settings.theme.currentData() == "dark"
    settings.theme.setCurrentIndex(settings.theme.findData("light"))
    settings.save()
    assert "#f5f7f8" in app.styleSheet()
    settings = SettingsDialog(window.settings, window)
    settings.theme.setCurrentIndex(settings.theme.findData("cyberpunk"))
    settings.save()
    assert window.settings.value("appearance/theme") == "cyberpunk"
    assert "#22d3ee" in app.styleSheet()

    def trace(stage):
        if not traces.exists():
            return []
        return [call for line in traces.read_text().splitlines()
                if (call := json.loads(line))["stage"] == stage]

    def wait_for(job, predicate):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            app.processEvents()
            if predicate():
                return
            time.sleep(.01)
        raise AssertionError(job.job_status.text())

    def run(job):
        wait_idle(job)
        assert job.run_button.isEnabled(), job.job_status.text()
        job.run_button.click()
        assert job.process is not None, job.job_status.text()
        wait_idle(job)

    def wait_idle(job):
        wait_for(job, lambda: job.process is None and not job.file_tasks)

    def import_audio(path, wait=True):
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")) as dialog:
            window.import_button.click()
            dialog.assert_called_once()
        app.processEvents()
        job = window.transcript_dialog
        assert job and job.isVisible()
        if wait:
            wait_idle(job)
        return job

    def export(job, fmt, destination):
        def select(*args, **kwargs):
            filters = args[3] if len(args) >= 4 else kwargs["filter"]
            for pattern in filters.split(";;"):
                name = pattern.casefold()
                matches = {"audacity": "audacity" in name, "srt": "*.srt" in name, "vtt": "*.vtt" in name,
                           "txt": "*.txt" in name and "audacity" not in name}
                if matches[fmt]:
                    return str(destination), pattern
            raise AssertionError(f"Missing {fmt} export in {filters}")
        assert job.export_button.isEnabled(), job.job_status.text()
        with patch.object(QFileDialog, "getSaveFileName", side_effect=select) as dialog:
            job.export_button.click()
            dialog.assert_called_once()
            wait_idle(job)
        value = destination.read_text(encoding="utf-8")
        assert "Prüfung beginnt." in value and "Übernahme am Freitag." in value, value
        return value

    def check_exports(job, base):
        srt = export(job, "srt", root/(base + ".srt"))
        assert "00:00:00,014 --> 00:00:00,511" in srt and "00:00:00,578 --> 00:00:01,220" in srt
        vtt = export(job, "vtt", root/(base + ".vtt"))
        assert vtt.startswith("WEBVTT") and "00:00:00.014 --> 00:00:00.511" in vtt
        export(job, "txt", root/(base + ".txt"))
        audacity = export(job, "audacity", root/(base + "-audacity.txt"))
        marks = [line.split("\t") for line in audacity.splitlines()]
        assert len(marks) == 2 and all(len(row) == 3 for row in marks), marks
        assert [(float(row[0]), float(row[1])) for row in marks] == [(0.014, 0.511), (0.578, 1.22)], marks
        return srt

    originals = media_files(root)
    check_audio_actions(window, project, originals[0])
    # Mimic a slow network volume. The old dialog can be closed and a different
    # file opened while its queued checkpoint read is still in progress.
    read_started, release_read, read_finished = (threading.Event() for _ in range(3))
    def slow_load(files, paths, **kwargs):
        if paths[0] == originals[0]:
            read_started.set()
            if not release_read.wait(6):
                raise AssertionError("Opening the dialog blocked the GUI on a file read")
            read_finished.set()
        return load_result(files, paths, **kwargs)

    with patch("transcription_ui.load_result", side_effect=slow_load):
        old = import_audio(originals[0], wait=False)
        try:
            wait_for(old, read_started.is_set)
            assert old.file_tasks
            old.close()
            next_job = import_audio(originals[1])
            assert next_job.run_button.isEnabled() and not read_finished.is_set()
        finally:
            release_read.set()
        wait_for(next_job, read_finished.is_set)
        next_job.close()
        app.processEvents()
    unrelated_subtitle = originals[0].with_suffix(".srt")
    unrelated_subtitle.write_text("Vorhandene Untertitel", encoding="utf-8")
    fingerprints = set()
    for path in originals:
        job = import_audio(path)
        files = TranscriptFiles.for_import(path)
        fingerprints.add(files.base_json)
        assert not job.speakers.isChecked()
        run(job)
        assert path.exists() and files.base_srt.exists() and files.base_txt.exists()
        assert "Prüfung beginnt." in files.base_txt.read_text(encoding="utf-8")
        result = load_result(files, [path])
        assert result and all(not row["speaker"] for row in result), result
        assert "Prüfung beginnt." in job.preview.toPlainText()
        assert all(label not in files.base_srt.read_text() for label in ("Ich", "Gespräch"))
        with patch.object(QDesktopServices, "openUrl", return_value=True) as opener:
            job.open_button.click()
            wait_idle(job)
            assert Path(opener.call_args.args[0].toLocalFile()) == files.base_srt
        check_exports(job, "Import-" + path.suffix[1:])
        job.close()
        app.processEvents()
    assert len(fingerprints) == len(originals)
    assert len(trace("asr")) == 5 and not trace("diar")
    assert unrelated_subtitle.read_text() == "Vorhandene Untertitel"

    job = import_audio(originals[0])
    original_srt = job.files.base_srt.read_bytes()
    redacted_srt = root / "Bereinigt.srt"

    def review(dialog):
        assert not dialog.export_button.isEnabled()
        dialog.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        assert dialog.export_button.isEnabled()
        dialog.export_button.click()
        return dialog.result()

    def choose_redaction(dialog):
        dialog.template.setCurrentText(tr(REDACTION))
        dialog.run_button.click()
        return dialog.result()

    with patch.object(TextProcessingDialog, "exec", choose_redaction), patch.object(
            RedactionDialog, "exec", review), patch.object(
            QFileDialog, "getSaveFileName", return_value=(str(redacted_srt), tr("SRT-Untertitel (*.srt)"))):
        assert job.redact_button.isEnabled()
        job.redact_button.click()
        wait_idle(job)
    assert redacted_srt.read_text() == original_srt.decode().replace("Prüfung beginnt.", tr("[privat]"))
    assert job.files.base_srt.read_bytes() == original_srt
    draft_path = root / "Nacharbeit.md"

    def finish_text_request(process):
        request = json.loads(process.payload)
        assert request["config"]["model"] == "demo-text"
        assert request["text"] == "Nur geprüfter Text"
        process.completed.emit({"text": "Testentwurf"})

    def review_prompt(dialog):
        dialog.options.provider.setCurrentIndex(dialog.options.provider.findData("server"))
        dialog.options.server.setText("http://demo:11434/v1")
        dialog.options.model_fields["server"].setEditText("demo-text")
        dialog.source.setPlainText("Nur geprüfter Text")
        with patch("text_processing_dialog.confirm_send", return_value=False), patch.object(TextJob, "launch") as launch:
            dialog.run_button.click()
            launch.assert_not_called()
        with patch("text_processing_dialog.confirm_send", return_value=True), patch.object(
                TextJob, "launch", finish_text_request):
            dialog.run_button.click()
        assert dialog.draft.toPlainText() == "Testentwurf"
        dialog.draft.setPlainText("Geprüfter Entwurf")
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(draft_path), "Markdown (*.md)")):
            dialog.save_button.click()
        return dialog.result()

    with patch.object(TextProcessingDialog, "exec", review_prompt):
        job.redact_button.click()
    assert draft_path.read_text() == "Geprüfter Entwurf\n"
    assert job.files.base_srt.read_bytes() == original_srt
    job.close()
    app.processEvents()

    entry = Recording.create(project, "Statusmeeting Thema")
    for path in entry.paths:
        shutil.copyfile(originals[3], path)
    with patch.object(QFileDialog, "getExistingDirectory", return_value=str(project)):
        window.choose.click()
    assert window.selected() == entry
    wait_for(window, lambda: "MB" in window.history.item(window.history.currentRow(), SIZE).text())
    size = f"{sum(path.stat().st_size for path in entry.paths) / 1_000_000:.2f}"
    details = f"{size} MB"
    assert window.history.item(window.history.currentRow(), DURATION).text() == "00:02"
    assert (details.replace(".", ",") if lang == "de" else details) == window.history.item(window.history.currentRow(), SIZE).text()
    window.transcribe_button.click()
    job = window.transcript_dialog
    wait_idle(job)
    with patch("transcription_ui.SettingsDialog") as settings_window:
        settings_window.return_value.exec.return_value = 0
        job.speaker_setup_button.click()
        assert settings_window.call_args.kwargs["section"] == "Modelle"
        job.backend_button.click()
        assert settings_window.call_args.kwargs["section"] == "Transkription"
    speaker_settings = SettingsDialog(window.settings, window, section="Modelle")
    assert speaker_settings.sections.currentItem().text() == tr("Modelle")
    deadline = time.monotonic() + 5
    while speaker_settings.model_scan and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)
    assert speaker_settings.model_scan is None
    with patch("settings_dialog.SpeakerSetupDialog") as setup:
        setup.return_value.exec.return_value = 1
        assert speaker_settings.download_buttons["speaker"].isEnabled()
        assert not speaker_settings.delete_buttons["speaker"].isEnabled()
        speaker_settings.download_buttons["speaker"].click()
        setup.assert_called_once()
    assert speaker_settings.model_setup_done
    deadline = time.monotonic() + 5
    while speaker_settings.model_scan and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)
    assert speaker_settings.model_scan is None
    with patch("settings_dialog.BaseModelSetupDialog") as base_setup:
        base_setup.return_value.exec.return_value = 1
        speaker_settings.download_buttons["base"].click()
        base_setup.assert_called_once()
        assert base_setup.call_args.kwargs["model"] == "base"
    for key, setup_class in (("alignment", "BaseModelSetupDialog"), ("redaction", "RedactionModelSetupDialog")):
        wait_for(job, lambda: speaker_settings.model_scan is None)
        with patch("settings_dialog." + setup_class) as setup:
            setup.return_value.exec.return_value = 0
            speaker_settings.download_buttons[key].click()
            setup.assert_called_once()
    speaker_settings.close()
    job.speakers.setChecked(True)
    failure.touch()
    files = TranscriptFiles.for_recording(entry)
    first, second = root / "pause_preview_0", root / "pause_preview_1"
    first.touch()
    second.touch()
    job.run_button.click()
    try:
        wait_for(job, lambda: f"{tr('Ich')}: Prüfung beginnt." in job.preview.toPlainText())
        assert job.draft_label.isVisible() and job.process is not None
        assert job.progress_bar.value() > 0
        assert tr("Spracherkennung") in job.progress_bar.format()
        assert "Übernahme" not in job.preview.toPlainText()
        # A running worker retains its startup locale. Its old and new cues
        # must follow the GUI language without modifying any recognized words.
        worker = job.process
        set_language("en" if lang == "de" else "de")
        window.retranslate_ui()
        assert job.process is worker and not job.cancel_button.isHidden()
        assert f"{tr('Ich')}: Prüfung beginnt." in job.preview.toPlainText()
        assert tr("Spracherkennung") in job.progress_bar.format()
        assert job.job_status.text() == tr("{track} · Sprache erkennen", track=tr("Mikrofon"))
        first.unlink()
        wait_for(job, lambda: f"{tr('Gespräch')}: Übernahme am Freitag." in job.preview.toPlainText())
        assert not files.base_srt.exists() and not job.export_button.isEnabled()
        assert job.job_status.text() == tr("{track} · Sprache erkennen", track=tr("Mikrofon"))
        wait_for(job, lambda: job.elapsed_label.text() and not job.elapsed_label.text().endswith(" 0:00"))
    finally:
        set_language(lang)
        window.retranslate_ui()
        first.unlink(missing_ok=True)
        second.unlink(missing_ok=True)
    wait_idle(job)
    assert not job.draft_label.isVisible()
    assert not job.progress_bar.isVisible()
    assert job.preview.toPlainText().count("Prüfung beginnt.") == 1
    base = files.base_srt.read_bytes()
    assert "Ich: Prüfung beginnt." in files.base_txt.read_text(encoding="utf-8")
    assert "Ich" in base.decode() and "Gespräch" in base.decode()
    assert load_result(files, entry.paths, speakers=True) is None
    assert len(trace("asr")) == 6 and len(trace("diar")) == 1
    assert trace("asr")[-1]["files"] == [str(path) for path in entry.paths]
    assert "Sprecherzuordnung unterbrochen" in job.job_status.text()
    check_exports(job, "Gesicherte-Basis")
    job.close()
    app.processEvents()

    failure.unlink()
    window.transcribe_button.click()
    job = window.transcript_dialog
    wait_idle(job)
    job.speakers.setChecked(True)
    pause = root / "pause_diar"
    pause.touch()
    job.run_button.click()
    wait_for(job, lambda: len(trace("diar")) == 2)
    wait_for(job, lambda: tr("Sprecher erkennen") in job.progress_bar.format() and job.progress_bar.value() == 87)
    assert job.job_status.text() == tr("Basistranskript gespeichert. Sprecherzuordnung läuft …")
    job.cancel_button.click()
    wait_idle(job)
    pause.unlink()
    assert ("abgebrochen" if lang == "de" else "cancel") in job.job_status.text().lower()
    assert files.base_srt.read_bytes() == base
    run(job)
    assert job.progress_bar.value() == 100
    assert job.progress_bar.format() == tr("Abgeschlossen 100 %")
    assert files.base_srt.read_bytes() == base
    assert len(trace("asr")) == 6 and len(trace("diar")) == 3
    assert "Sprecher 1" in files.speakers_srt.read_text()
    assert "Sprecher 1" in files.speakers_txt.read_text(encoding="utf-8")
    enriched_export = check_exports(job, "Mit-Sprechern")
    assert tr("Ich") in enriched_export and ("Sprecher 1" if lang == "de" else "Speaker 1") in enriched_export
    save_names(window.settings, ["Mara"])
    job.update_speaker_choices()
    combo = job.speaker_boxes["Sprecher 1"]
    combo.setCurrentIndex(combo.findData("Mara"))
    assert "Mara:" in files.speakers_txt.read_text(encoding="utf-8")
    assert "Mara:" in named_srt_path(files).read_text(encoding="utf-8")
    assert "Mara:" in check_exports(job, "Mit-Namen")
    combo.setCurrentIndex(0)
    assert "Sprecher 1:" in files.speakers_txt.read_text(encoding="utf-8")
    assert "Sprecher 1:" in named_srt_path(files).read_text(encoding="utf-8")
    combo.setCurrentIndex(combo.findData("Mara"))
    job.variant.setCurrentIndex(job.variant.findData(False))
    assert tr("Gespräch") in job.preview.toPlainText() and ("Sprecher 1" if lang == "de" else "Speaker 1") not in job.preview.toPlainText()
    job.close()
    app.processEvents()

    with patch.object(QInputDialog, "getText", return_value=("Planung – Berlin", True)):
        window.rename.click()
    new_entry = window.selected()
    moved = TranscriptFiles.for_recording(new_entry)
    assert new_entry.title == "Planung – Berlin"
    assert moved.base_srt.read_bytes() == base
    assert not files.base_srt.exists()
    assert moved.base_txt.exists() and moved.speakers_txt.exists()
    assert "Mara:" in moved.speakers_txt.read_text(encoding="utf-8")
    assert not files.base_txt.exists() and not files.speakers_txt.exists()
    assert load_result(moved, new_entry.paths) and load_result(moved, new_entry.paths, speakers=True)
    # A new input at the same path makes both previously derived results stale.
    with new_entry.paths[0].open("ab") as replaced:
        replaced.write(b"changed audio")
    assert load_result(moved, new_entry.paths) is None
    assert load_result(moved, new_entry.paths, speakers=True) is None
    saved_srt = named_srt_path(moved).read_bytes()
    window.transcribe_button.click()
    job = window.transcript_dialog
    wait_idle(job)
    assert "Mara:" in job.preview.toPlainText()
    assert job.selected_srt() == named_srt_path(moved)
    assert ("nicht verifiziert" if lang == "de" else "verified") in job.job_status.text()
    assert "Mara:" in check_exports(job, "Aus-SRT")
    assert named_srt_path(moved).read_bytes() == saved_srt
    job.close()
    app.processEvents()
    # Cancelling ASR before a checkpoint must discard the live draft.
    fresh = root / "Abbruch.wav"
    shutil.copyfile(originals[0], fresh)
    job = import_audio(fresh)
    first.touch()
    try:
        job.run_button.click()
        wait_for(job, job.draft_label.isVisible)
        job.cancel_button.click()
        wait_idle(job)
        assert not job.draft_label.isVisible() and not job.preview.toPlainText()
        assert not job.files.base_json.exists() and not job.export_button.isEnabled()
    finally:
        first.unlink(missing_ok=True)

    # A single microphone or conversation track must be discoverable and
    # transcribable, including the correct label and optional diarization.
    for fmt, tracks, original, label in (("flac", ("Mikro",), originals[1], "Ich"),
                                         ("mp3", ("Gespräch",), root / "Gespräch.mp3", "Gespräch")):
        if fmt == "mp3":
            subprocess.run(["ffmpeg", "-v", "error", "-n", "-i", str(originals[0]),
                            "-c:a", "libmp3lame", str(original)], check=True)
        solo = Recording.create(project, "Einzelspur " + fmt, fmt=fmt,
                                quality="Standard" if fmt == "flac" else "96 kbit/s", tracks=tracks)
        shutil.copyfile(original, solo.paths[0])
        window.reload_history(solo)
        assert window.selected() == solo
        window.transcribe_button.click()
        job = window.transcript_dialog
        wait_idle(job)
        job.speakers.setChecked(True)
        before_diar = len(trace("diar"))
        run(job)
        solo_files = TranscriptFiles.for_recording(solo)
        assert label + ": Prüfung beginnt." in solo_files.base_txt.read_text(encoding="utf-8")
        assert solo_files.speakers_txt.exists()
        assert len(trace("diar")) == before_diar + (tracks == ("Gespräch",))
        job.close()
        app.processEvents()

    window.reload_history(new_entry)
    assert window.selected() == new_entry
    extra_export = new_entry.folder / "Individueller Export.txt"
    extra_export.write_text("Test")
    def answer_delete(confirm):
        popup = QApplication.activeModalWidget()
        assert isinstance(popup, QMessageBox)
        assert new_entry.stem in popup.text()
        if confirm:
            next(button for button in popup.buttons()
                 if popup.buttonRole(button) == QMessageBox.ButtonRole.DestructiveRole).click()
        else:
            popup.button(QMessageBox.StandardButton.Cancel).click()

    QTimer.singleShot(0, lambda: answer_delete(False))
    window.delete_button.click()
    assert extra_export.exists() and new_entry.paths[0].exists()
    QTimer.singleShot(0, lambda: answer_delete(True))
    window.delete_button.click()
    assert not new_entry.folder.exists()
    assert window.selected() != new_entry
    assert solo.folder.exists()

    legacy = Recording(solo.folder.parent, "00-00-01", "Altaufnahme")
    sibling = Recording(legacy.folder, "00-00-02", "Andere Aufnahme")
    for path in (*legacy.paths, *sibling.paths):
        path.write_bytes(b"audio")
    legacy_text = TranscriptFiles.for_recording(legacy).base_txt
    legacy_text.write_text("Test")
    legacy.delete(project)
    assert not any(path.exists() for path in (*legacy.paths, legacy_text))
    assert all(path.exists() for path in sibling.paths)
    assert solo.folder.exists()

    # Render a stable demo with synthetic labels and levels after the workflow checks.
    window.settings.setValue("appearance/theme", "dark")
    app.setStyle("Fusion")
    apply_theme(window.settings)
    window.resize(1000, 980)
    window.folder.setText("~/Meetings")
    window.title.setText("Projektabstimmung" if lang == "de" else "Project planning")
    window.mic.populate({"demo-mic": "USB-Headset"}, "demo-mic")
    window.output.populate({"demo-output": "Headset-Ausgabe" if lang == "de" else "Headset output"}, "demo-output")
    names = ("Projektabstimmung", "Teamrunde", "Technik-Workshop", "Neue Aufnahme") if lang == "de" else (
        "Project planning", "Team meeting", "Technical workshop", "New recording")
    window.plan_timer.stop()
    window.history.clear_recordings()
    for day, stamp, title, mode, state, seconds, size, transcript_ready, speakers_ready in (
            ("2026-12-03", "09-00-00", names[0], "immediate", "running", 1934, 14_600_000, True, False),
            ("2026-12-02", "14-30-00", names[1], "scheduled", "pending", 1448, 11_200_000, True, False),
            ("2026-12-01", "10-15-00", names[2], "manual", "done", 2912, 22_400_000, True, True),
            ("2026-12-01", "08-45-00", names[3], "manual", "idle", 360, 3_300_000, False, False)):
        demo = Recording(Path("/demo") / day / (stamp + " " + title), stamp, title)
        plan = {"mode": mode, "state": state}
        window.plan_states[demo] = plan
        window.history.add_recording(demo, plan)
        window.history.update_details(demo, {"seconds": seconds, "bytes": size,
                                            "results": {"transcript": transcript_ready, "speakers": speakers_ready}})
    window.history.selectRow(0)
    window.audio.ready = True
    window.controls()
    for action in (window.transcribe_button, window.rename, window.delete_button):
        action.setEnabled(True)
    window.update_link.hide()
    window.status.setText("Bereit zur Aufnahme." if lang == "de" else "Ready to record.")
    app.processEvents()
    for source, level in ((window.mic, -16), (window.output, -23)):
        source.appearance = "dark"
        source.display(level)
    window.history.update_progress(window.history.recording_at(0), 42, tr("Spracherkennung"))
    window.processing_status.setText(names[0] + " · " + tr("Spracherkennung"))
    window.processing_progress.setValue(42)
    window.processing_progress.setFormat(tr("Spracherkennung") + " · %p %")
    window.processing_progress.show()
    window.processing_cancel.show()
    window.processing_cancel.setEnabled(True)
    app.processEvents()
    assert window.grab().save(str(root / "hauptfenster.png"), "PNG")
    window.close()
    app.processEvents()


if __name__ == "__main__":
    if sys.argv[1:] == ["--exercise"]:
        exercise()
    elif sys.argv[1:] == ["--check-restart"]:
        sys.path.insert(0, str(Path.cwd()))
        from meeting2txt import QApplication, Window
        from i18n import get_language
        app = QApplication([])
        window = Window()
        language = os.environ["M2T_TEST_LANGUAGE"]
        assert get_language() == language
        assert window.record.text() == ("Aufnahme starten" if language == "de" else "Start recording")
        window.close()
    else:
        unittest.main()
