"""Run the scheduling UI with real audio and isolated deterministic workers."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("PySide6") and shutil.which("ffmpeg"), "Qt and FFmpeg required")
class ProcessingPlanGuiTest(unittest.TestCase):
    def test_schedule_recording_cancel_retry_and_restart_in_both_languages(self):
        source = Path(__file__).resolve().parents[1]
        for language in ("de", "en"):
            with self.subTest(language=language), tempfile.TemporaryDirectory(prefix="meeting2txt-plan-qa-") as folder:
                root = Path(folder)
                code = root / "app"
                code.mkdir()
                for pattern in ("*.py", "*.svg", "*.md"):
                    for path in source.glob(pattern):
                        shutil.copyfile(path, code / path.name)
                shutil.copytree(source / "locales", code / "locales")
                shutil.copyfile(source / "tests/workflow_speech.py", code / "speech.py")
                env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "M2T_QA_DIR": folder,
                       "M2T_TEST_LANGUAGE": language, "MEETING2TXT_WHISPERX_PYTHON": sys.executable,
                       "XDG_CONFIG_HOME": str(root / "config"), "XDG_STATE_HOME": str(root / "state"),
                       "PULSE_SERVER": "unix:" + str(root / "no-audio")}
                result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--exercise"],
                                        cwd=code, env=env, capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertNotIn("Traceback", result.stderr)


def exercise():
    import time
    sys.path.insert(0, str(Path.cwd()))
    from PySide6.QtCore import QSettings, QTime
    from PySide6.QtWidgets import QApplication, QMessageBox
    from PySide6.QtWidgets import QHeaderView
    from i18n import tr
    from meeting2txt import Window
    from processing_plan import choose_mode, plan_path, read_plan, update_plan
    from recording import Recording
    from recording_table import NAME
    from settings_dialog import SettingsDialog
    from transcripts import TranscriptFiles, save_result

    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    settings = QSettings("meeting2txt", "recorder")
    settings.setValue("language", os.environ["M2T_TEST_LANGUAGE"])
    settings.setValue("models/base_prompt_shown", True)
    settings.setValue("transcript/prevent_sleep", False)
    settings.setValue("audio/format", "flac")
    settings.setValue("plan/enabled", False)
    window = Window()
    window.plan_timer.stop()
    window.show()
    root = Path(os.environ["M2T_QA_DIR"])
    project = root / "Demo"
    project.mkdir()
    window.folder.setText(str(project))
    window.settings.setValue("project", str(project))
    window.reload_history()
    audio = root / "sample.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=1.5", str(audio)], check=True)
    inside, outside = datetime(2026, 12, 8, 23).astimezone(), datetime(2026, 12, 8, 12).astimezone()

    def wait(predicate, *, tick=None):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            app.processEvents()
            if tick:
                tick()
            if predicate():
                return
            time.sleep(.01)
        raise AssertionError(window.processing_status.text() + " / " + window.status.text())

    # All columns, including Name, remain resizable. Overflow scrolls the complete window.
    header = window.history.horizontalHeader()
    assert all(header.sectionResizeMode(i) == QHeaderView.ResizeMode.Interactive for i in range(6))
    header.resizeSection(NAME, 450)
    window.resize(500, 500)
    wait(lambda: window.content_scroll.horizontalScrollBar().maximum() > 0)
    scrollbar = window.content_scroll.horizontalScrollBar()
    scrollbar.setValue(scrollbar.maximum())
    assert window.content_scroll.widget().x() < 0
    window.resize(1100, 900)

    # Save the default through the actual settings menu, including invalid input.
    def configure(dialog):
        wait(dialog.save_button.isEnabled)
        dialog.plan_default.setCurrentIndex(dialog.plan_default.findData("scheduled"))
        dialog.plan_start.setTime(QTime(22, 0))
        dialog.plan_end.setTime(QTime(22, 0))
        dialog.plan_enabled.setChecked(True)
        with patch.object(QMessageBox, "warning") as warning:
            dialog.save_button.click()
            warning.assert_called_once()
        dialog.plan_end.setTime(QTime(6, 0))
        dialog.plan_enabled.setChecked(False)
        dialog.plan_speakers.setChecked(True)
        dialog.save_button.click()
        return dialog.result()

    with patch.object(SettingsDialog, "exec", configure):
        window.settings_button.click()
    assert window.record_mode.currentData() == "scheduled"
    assert window.record_mode.currentText() == tr("Zeitplan")

    # Finalize a real recording with the inherited choice; no model starts yet.
    def capture(paths, *args, **kwargs):
        for path in paths:
            shutil.copyfile(audio, path)
        window.audio.writing = True

    window.title.setText("Scheduled demo")
    with patch.object(window.audio, "start", capture):
        window.begin(False)
    first = window.session
    window.audio.writing = False
    window.finished(True, "")
    app.processEvents()
    assert read_plan(first) == {"mode": "scheduled", "state": "pending"}
    assert window.lock_owner is None
    assert tr("Für Zeitplan vorgesehen") in window.history.mode_for(first).toolTip()
    mode = window.history.mode_for(first)
    mode.setCurrentIndex(mode.findData("manual"))
    assert read_plan(first)["mode"] == "manual"
    mode.setCurrentIndex(mode.findData("scheduled"))
    window.settings.setValue("plan/enabled", True)
    window.schedule_tick(outside)
    assert window.lock_owner is None

    # Pause the worker during ASR and cancel it from the main window.
    pause = root / "pause_preview_0"
    pause.touch()
    window.schedule_tick(inside)
    wait(lambda: window.transcript_dialog and window.transcript_dialog.process is not None,
         tick=lambda: window.schedule_tick(inside))
    assert window.active_plan == first
    wait(lambda: bool(window.transcript_dialog.draft_parts))
    assert window.processing_progress.isVisible() and window.processing_cancel.isVisible()
    ring = window.history.progress_for(first)
    assert ring.value == window.transcript_dialog.progress_bar.value() and ring.phase
    assert "Scheduled demo" in window.processing_status.text()
    assert window.start_now.isEnabled() is False
    window.processing_cancel.click()
    wait(lambda: window.lock_owner is None)
    assert read_plan(first) == {"mode": "manual", "state": "cancelled"}
    assert window.history.progress_for(first).value is None
    assert window.history.mode_for(first).currentData() == "manual"
    assert all(path.stat().st_size for path in first.paths)
    assert not TranscriptFiles.for_recording(first).base_json.exists()
    pause.unlink()
    window.schedule_tick(inside)
    assert window.lock_owner is None
    app.processEvents()

    # Retrying with a schedule finishes ASR and speaker identification once.
    window.reload_history(first)
    mode = window.history.mode_for(first)
    mode.setCurrentIndex(mode.findData("scheduled"))
    wait(lambda: read_plan(first)["state"] == "done", tick=lambda: window.schedule_tick(inside))
    files = TranscriptFiles.for_recording(first)
    assert files.base_json.is_file() and files.speakers_json.is_file()
    wait(lambda: window.history.progress_for(first).speakers.ready is True)
    assert window.history.progress_for(first).transcript.ready is True
    before = len((root / "calls.jsonl").read_text().splitlines())
    for _ in range(3):
        window.schedule_tick(inside)
        app.processEvents()
    assert len((root / "calls.jsonl").read_text().splitlines()) == before
    with patch.object(window, "open_transcript", wraps=window.open_transcript) as opened:
        window.reload_history(first)
        window.start_selected_now()
        wait(lambda: read_plan(first)["state"] == "done", tick=lambda: window.schedule_tick(inside))
        opened.assert_not_called()
    assert len((root / "calls.jsonl").read_text().splitlines()) == before

    # Immediate processing ignores a paused schedule. Cancelling during speaker
    # identification must preserve the already-published base transcript.
    pause = root / "pause_diar"
    pause.touch()
    window.settings.setValue("plan/enabled", False)
    window.record_mode.setCurrentIndex(window.record_mode.findData("immediate"))
    window.title.setText("Immediate demo")
    with patch.object(window.audio, "start", capture):
        window.begin(False)
    second = window.session
    window.audio.writing = False
    window.finished(True, "")
    wait(lambda: TranscriptFiles.for_recording(second).base_json.is_file(), tick=window.schedule_tick)
    window.processing_cancel.click()
    wait(lambda: window.lock_owner is None)
    assert read_plan(second)["state"] == "cancelled"
    assert TranscriptFiles.for_recording(second).base_srt.is_file()
    pause.unlink()
    app.processEvents()

    # Persist a previously running job, then recover it in a fresh window.
    update_plan(second, mode="scheduled", state="running")
    window.settings.setValue("plan/enabled", True)
    window.settings.sync()
    restarted = Window()
    restarted.plan_timer.stop()
    restarted.show()
    assert restarted.history.columnWidth(NAME) == 450
    assert restarted.record_mode.currentData() == "scheduled"
    assert window.acquire_processing(None)
    restarted.schedule_tick(inside)
    assert restarted.lock_owner is None  # The other instance owns the application lock.
    window.processing_lock.unlock()
    asr_before = sum(json.loads(line)["stage"] == "asr" for line in (root / "calls.jsonl").read_text().splitlines())
    wait(lambda: read_plan(second)["state"] == "done", tick=lambda: restarted.schedule_tick(inside))
    assert TranscriptFiles.for_recording(second).speakers_json.is_file()
    assert sum(json.loads(line)["stage"] == "asr" for line in (root / "calls.jsonl").read_text().splitlines()) == asr_before
    assert plan_path(second).is_file()
    restarted.close()
    app.processEvents()

    # A missing interpreter records an error instead of retrying every timer tick.
    third = Recording.create(project, "Failure demo", "flac", "Standard", ("Gespräch",))
    shutil.copyfile(audio, third.paths[0])
    choose_mode(third, "immediate")
    window.plan_rescan_at = 0
    with patch.dict(os.environ, {"MEETING2TXT_WHISPERX_PYTHON": str(root / "missing-python")}):
        wait(lambda: read_plan(third)["state"] == "error", tick=window.schedule_tick)
    window.schedule_tick(inside)
    assert window.lock_owner is None
    assert tr("Fehler") in window.processing_status.text()

    # Cancel while FFmpeg is actively preparing audio, including its process group.
    (Path.cwd() / "speech.py").write_text(
        "import os, subprocess\nfrom pathlib import Path\n"
        "def transcribe(paths, progress, **kwargs):\n"
        "    child = subprocess.Popen(['ffmpeg', '-v', 'error', '-nostdin', '-re', '-f', 'lavfi', "
        "'-i', 'anullsrc', '-f', 'null', '-'])\n"
        "    Path(os.environ['M2T_QA_DIR'], 'ffmpeg.pid').write_text(str(child.pid))\n"
        "    child.wait()\n    return []\n")
    fourth = Recording.create(project, "Audio preparation", "flac", "Standard", ("Gespräch",))
    shutil.copyfile(audio, fourth.paths[0])
    choose_mode(fourth, "immediate")
    window.plan_rescan_at = 0
    wait(lambda: (root / "ffmpeg.pid").exists(), tick=window.schedule_tick)
    child_pid = int((root / "ffmpeg.pid").read_text())
    worker_pid = window.lock_owner.process.processId()
    assert os.getpgid(child_pid) == os.getsid(child_pid) == worker_pid
    window.processing_cancel.click()
    wait(lambda: window.lock_owner is None)
    def child_stopped():
        try:
            return Path(f"/proc/{child_pid}/stat").read_text().split(") ", 1)[1].startswith("Z")
        except FileNotFoundError:
            return True
    wait(child_stopped)
    assert read_plan(fourth) == {"mode": "manual", "state": "cancelled"}
    assert fourth.paths[0].stat().st_size

    # Legacy SRT exports with named speakers must also skip all model work.
    legacy = Recording.create(project, "Legacy demo", "flac", "Standard", ("Gespräch",))
    shutil.copyfile(audio, legacy.paths[0])
    legacy_files = TranscriptFiles.for_recording(legacy)
    legacy_files.base_srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nDemo text\n")
    legacy_files.speakers_srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nMara: Demo text\n")
    original = legacy_files.speakers_srt.read_bytes()
    choose_mode(legacy, "immediate")
    window.plan_rescan_at = 0
    with patch.object(window, "open_transcript", wraps=window.open_transcript) as opened:
        with patch.dict(os.environ, {"MEETING2TXT_WHISPERX_PYTHON": str(root / "missing-python")}):
            wait(lambda: read_plan(legacy)["state"] == "done", tick=window.schedule_tick)
        opened.assert_not_called()
    window.reload_history(legacy)
    wait(lambda: window.history.progress_for(legacy).speakers.ready is True)
    assert window.history.progress_for(legacy).transcript.ready is True
    assert legacy_files.speakers_srt.read_bytes() == original
    assert not legacy_files.base_json.exists()

    # A mixed overview must show all readable results, including copied old
    # checkpoints whose file attributes no longer establish the audio association.
    parts = [{"start": 0, "end": 1, "text": "Demo text", "speaker": "Sprecher 1", "track": 0, "words": []}]
    older = Recording.create(project, "Copied old demo", "flac", "Standard", ("Gespräch",))
    shutil.copyfile(audio, older.paths[0])
    older_files = TranscriptFiles.for_recording(older)
    save_result(older_files, older.paths, parts)
    save_result(older_files, older.paths, parts, speakers=True)
    for path in (older_files.base_json, older_files.speakers_json):
        document = json.loads(path.read_text())
        for source in document["sources"]:
            source[1], source[2], source[3] = 0, 0, None
        path.write_text(json.dumps(document))
    older_originals = {path: path.read_bytes() for path in older.folder.iterdir()}
    base_only = Recording.create(project, "Transcript only demo", "flac", "Standard", ("Gespräch",))
    shutil.copyfile(audio, base_only.paths[0])
    save_result(TranscriptFiles.for_recording(base_only), base_only.paths, [{**parts[0], "speaker": "Gespräch"}])
    missing = Recording.create(project, "Unprocessed demo", "flac", "Standard", ("Gespräch",))
    shutil.copyfile(audio, missing.paths[0])
    window.reload_history(older)
    wait(lambda: window.history_probe is None)
    older_status = window.history.progress_for(older)
    assert older_status.transcript.ready and older_status.speakers.ready
    assert not older_status.transcript.verified and not older_status.speakers.verified
    assert window.history.progress_for(base_only).transcript.ready is True
    assert window.history.progress_for(base_only).speakers.ready is False
    assert window.history.progress_for(missing).transcript.ready is False
    assert window.history.progress_for(missing).speakers.ready is False
    dialog = window.open_transcript(older)
    wait(lambda: not dialog.file_tasks)
    assert any(isinstance(key, str) for key in dialog.results)
    assert dialog.preview.toPlainText()
    assert {path: path.read_bytes() for path in older.folder.iterdir()} == older_originals
    dialog.close()

    # Exercise automatic OpenAI base + speaker jobs through a real worker.
    # All HTTP responses are local fixtures; no model package or live API is used.
    remote_module = Path.cwd() / "remote_transcription.py"
    with remote_module.open("a") as stream:
        stream.write('''
import os
class _FixtureOpener:
    def open(self, request, **kwargs):
        from pathlib import Path
        with Path(os.environ["M2T_QA_DIR"], "cloud.requests").open("a") as log:
            log.write("speakers\\n" if b"diarized_json" in request.data else "base\\n")
        if b"diarized_json" in request.data:
            return io.BytesIO(b'{"segments":[{"start":0,"end":0.6,"text":"First voice","speaker":"A"},{"start":0.7,"end":1.4,"text":"Second voice","speaker":"B"}]}')
        return io.BytesIO(b'{"text":"Base cloud demo"}')
build_opener = lambda *args: _FixtureOpener()
''')
    from api_credentials import save_api_key
    from transcripts import load_result
    save_api_key(window.settings, "openai", "demo-key")
    window.settings.setValue("transcript/backend", "openai")
    window.settings.setValue("transcript/openai_model", "gpt-transcribe")
    window.settings.setValue("plan/speakers", True)
    cloud = Recording.create(project, "Cloud demo", "flac", "Standard")
    for path in cloud.paths:
        shutil.copyfile(audio, path)
    choose_mode(cloud, "immediate")
    window.plan_rescan_at = 0
    wait(lambda: read_plan(cloud)["state"] == "done", tick=window.schedule_tick)
    cloud_files = TranscriptFiles.for_recording(cloud)
    assert load_result(cloud_files, cloud.paths)[0]["timing"] == "approximate"
    enriched = load_result(cloud_files, cloud.paths, speakers=True)
    assert {part["speaker"] for part in enriched} == {"Ich", "Sprecher 1", "Sprecher 2"}
    assert (root / "cloud.requests").read_text().splitlines() == ["base", "base", "speakers"]
    window.close()
    app.processEvents()


if __name__ == "__main__":
    if sys.argv[1:] == ["--exercise"]:
        exercise()
    else:
        unittest.main()
