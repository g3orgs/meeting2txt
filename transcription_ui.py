"""Nonmodal transcript window. Only the worker interpreter needs the speech models."""
import importlib.util
import json
import os
import shutil
import sys
from session_log import component
from bisect import bisect_right
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from itertools import accumulate
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QProcess, QProcessEnvironment, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPalette, QTextCursor, QTextFormat
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QProgressBar, QSpinBox, QTextEdit, QVBoxLayout,
)
from cyber_button import CyberButton as QPushButton

from api_credentials import saved_openai_key
from cpu_limits import max_transcription_threads
from playback_dialog import PlaybackControls
from recording import Recording
from remote_transcription import DEFAULT_SERVER_MODEL, OPENAI_MODEL, OPENAI_URL, endpoint
from redaction_dialog import RedactionDialog
from settings_dialog import SettingsDialog
from text_processing_dialog import TextProcessingDialog
from model_cache import set_cache_environment
from speaker_names import (SPEAKER_LABEL, apply_names, load_assignments, named_srt_path,
                           names_path, refresh_speaker_exports, save_assignments, saved_names)
from transcribe_worker import EVENT_PREFIX, request_for, source_details
from transcripts import export_result, load_result, read_srt, render_result, source_fingerprint

FORMATS = {
    "Lesbarer Text (*.txt)": ("txt", ".txt"),
    "SRT-Untertitel (*.srt)": ("srt", ".srt"),
    "WebVTT-Untertitel (*.vtt)": ("vtt", ".vtt"),
    "Audacity-Textmarken (*.txt)": ("audacity", ".txt"),
}
RESULT_ERRORS = (ValueError, OSError, RuntimeError)


log = component("transkription")


def python_for_whisperx(settings):
    configured = os.environ.get("MEETING2TXT_WHISPERX_PYTHON")
    if configured:
        return Path(configured).expanduser()
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    local = data_home / "meeting2txt" / "whisperx-env" / "bin" / "python"
    if local.is_file():
        return local
    command = shutil.which("whisperx")
    if command:
        python = Path(command).resolve().with_name("python")
        if python.is_file():
            return python
    if importlib.util.find_spec("whisperx"):
        return Path(sys.executable)
    return None


def text_label(text):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


class TranscriptDialog(QDialog):
    busy_changed = Signal()

    def __init__(self, source, settings, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Transkript · meeting2txt")
        self.resize(720, 565)
        self.source, self.settings = source, settings
        self.paths, self.files = source_details(source)
        self.process = None
        self.results = {}
        self.assignments = load_assignments(self.files)
        self.speaker_boxes = {}
        self.file_tasks = deque()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="transcript-files")
        self.file_timer = QTimer(self)
        self.file_timer.setInterval(40)
        self.file_timer.timeout.connect(self.collect_files)
        self.finished.connect(self.stop_file_tasks)
        self.finished.connect(self.stop_model_check)
        self.diagnostic = ""
        self.worker_error = ""
        self.cancelled = False
        self.requested_speakers = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = (source.title or source.stamp) if isinstance(source, Recording) else source.name
        heading = text_label(title)
        heading.setObjectName("heading")
        layout.addWidget(heading)
        detail = ("Mikrofon und Gesprächston" if isinstance(source, Recording) else "Importierte Audiodatei")
        origin = text_label(f"{detail} · Deutsch · lokale Verarbeitung")
        origin.setToolTip("\n".join(map(str, self.paths)))
        layout.addWidget(origin)

        options = QHBoxLayout()
        self.speakers = QCheckBox("Sprecher unterscheiden")
        self.speakers.setToolTip(
            "Optional: Benötigt das lokal installierte pyannote-Sprechermodell. "
            "Für dessen Download sind ein Hugging-Face-Konto, die Annahme der Modellbedingungen "
            "und ein persönlicher Zugriffstoken erforderlich. Die normale Transkription benötigt keinen Token.")
        self.speakers.toggled.connect(self.controls)
        options.addWidget(self.speakers)
        options.addStretch()
        self.speaker_setup_button = QPushButton("Modell einrichten …")
        self.speaker_setup_button.clicked.connect(self.setup_speaker_model)
        options.addWidget(self.speaker_setup_button)
        self.backend_button = QPushButton("Transkription einstellen …")
        self.backend_button.clicked.connect(self.setup_transcription)
        options.addWidget(self.backend_button)
        layout.addLayout(options)
        self.model_status = QLabel("Modelle werden geprüft …")
        self.model_status.setWordWrap(True)
        self.model_status.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.model_status)
        self.model_check = None
        actions = QHBoxLayout()
        self.run_button = QPushButton("Transkribieren")
        self.run_button.setObjectName("record")
        self.run_button.clicked.connect(self.run)
        self.cancel_button = QPushButton("Abbrechen")
        self.cancel_button.clicked.connect(self.cancel)
        actions.addWidget(self.run_button)
        actions.addWidget(self.cancel_button)
        cpu_option = QLabel("CPU-Threads")
        self.cpu_threads = QSpinBox()
        self.cpu_threads.setAccessibleName("CPU-Threads für die Transkription")
        maximum = max_transcription_threads()
        self.cpu_threads.setRange(1, maximum)
        self.cpu_threads.setValue(self.settings.value("transcript/threads", min(4, maximum), type=int))
        self.cpu_threads.setToolTip("Bei mehreren verfügbaren CPUs bleibt mindestens eine logische CPU "
                                    "außerhalb des Transkriptionsauftrags.")
        cpu_option.setBuddy(self.cpu_threads)
        actions.addWidget(cpu_option)
        actions.addWidget(self.cpu_threads)
        actions.addStretch()
        self.elapsed = QElapsedTimer()
        self.elapsed_label = text_label("")
        self.elapsed_timer = QTimer(self)
        self.elapsed_timer.setInterval(1000)
        self.elapsed_timer.timeout.connect(self.show_elapsed)
        actions.addWidget(self.elapsed_label)
        layout.addLayout(actions)
        progress_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setAccessibleName("Fortschritt der aktuellen Phase")
        self.progress_bar.hide()
        progress_row.addWidget(self.progress_bar, 1)
        self.cpu_label = text_label("")
        progress_row.addWidget(self.cpu_label)
        layout.addLayout(progress_row)
        self.cpu_sample = None
        self.job_status = text_label("")
        layout.addWidget(self.job_status)

        self.variant = QComboBox()
        self.variant.setMinimumHeight(32)
        self.variant.setAccessibleName("Transkriptfassung")
        self.variant.currentIndexChanged.connect(self.show_variant)
        layout.addWidget(self.variant)
        self.speaker_panel = QVBoxLayout()
        layout.addLayout(self.speaker_panel)
        self.draft_label = text_label("Vorläufiger Text")
        self.draft_label.hide()
        layout.addWidget(self.draft_label)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName("Transkriptvorschau")
        self.preview.setPlaceholderText("Hier erscheint der Text mit Zeitstempeln.")
        layout.addWidget(self.preview, 1)
        bottom = QHBoxLayout()
        self.open_button = QPushButton("SRT öffnen")
        self.open_button.clicked.connect(self.open_srt)
        self.export_button = QPushButton("Exportieren …")
        self.export_button.clicked.connect(self.export)
        self.redact_button = QPushButton("Nacharbeit per Prompt …")
        self.redact_button.clicked.connect(self.process_text)
        bottom.addWidget(self.open_button)
        bottom.addWidget(self.export_button)
        bottom.addWidget(self.redact_button)
        bottom.addStretch()
        layout.addLayout(bottom)
        track_names = (["Mikrofon" if track == "Mikro" else "Gesprächston" for track in source.tracks]
                       if isinstance(source, Recording) else ["Audiodatei"])
        self.playback = PlaybackControls(self.paths, track_names, self)
        self.playback.position_changed.connect(self.follow_playback)
        self.finished.connect(self.playback.cleanup)
        layout.addWidget(self.playback)
        self.playback_segments = []
        self.playback_starts = []
        self.playback_ends = []
        self.playback_rows = None
        self.job_status.setText("Gespeicherte Transkripte werden geprüft …")
        self.reload_results(prefer_speakers=True, finished=self.initial_results, verify_audio=True)
        self.check_models()

    def check_models(self):
        log.info("Modellstatus wird geprüft")
        python = python_for_whisperx(self.settings)
        if self.model_check:
            self.stop_model_check()
        if self.backend() != "local":
            self.model_status.setText("Spracherkennung über OpenAI API" if self.backend() == "openai"
                                      else "Spracherkennung über eigenen Server")
            self.model_status.setToolTip("")
            return
        if not python or not python.is_file():
            self.model_status.setText(
                '<span style="color:#d8483a">●</span> Basismodell: Umgebung fehlt'
                ' &nbsp;·&nbsp; <span style="color:#d8483a">●</span> Sprechermodell: Umgebung fehlt')
            return
        self.model_status.setText("Basismodell und Sprechermodell werden geprüft …")
        process = QProcess(self)
        self.model_check = process
        check_env = QProcessEnvironment.systemEnvironment()
        set_cache_environment(self.settings, check_env)
        process.setProcessEnvironment(check_env)
        process.finished.connect(lambda *_: self.models_checked(process))
        process.start(str(python), [str(Path(__file__).with_name("model_status.py"))])

    def stop_model_check(self, *_):
        process = self.model_check
        self.model_check = None
        if process:
            process.finished.disconnect()
            if process.state() != QProcess.ProcessState.NotRunning:
                process.kill()
                process.waitForFinished(1500)
            process.deleteLater()

    def models_checked(self, process):
        if process is not self.model_check:
            return
        self.model_check = None
        try:
            data = json.loads(bytes(process.readAllStandardOutput()))
            parts = []
            for key, name in (("base", "Basismodell"), ("speaker", "Sprechermodell")):
                item = data[key]
                color = "#2ea65a" if item["ready"] else "#d8483a"
                parts.append(f'<span style="color:{color}">●</span> {name}: '
                             f"{'vorhanden' if item['ready'] else 'fehlt oder unvollständig'}")
            self.model_status.setText(" &nbsp;·&nbsp; ".join(parts))
            self.model_status.setToolTip("\n".join(f"{key}: {data[key]['detail']}" for key in ("base", "speaker")))
        except (ValueError, KeyError, TypeError):
            self.model_status.setText("Modellstatus konnte nicht geprüft werden.")
        process.deleteLater()

    def initial_results(self, error):
        self.speakers.setChecked(True in self.results)
        if not error:
            if isinstance(self.variant.currentData(), str):
                self.job_status.setText("Vorhandene SRT angezeigt. Die Zuordnung zur Audioaufnahme ist nicht verifiziert.")
            else:
                self.job_status.setText("Gespeichertes Transkript geladen." if self.results else "Bereit zur Transkription.")

    def queue_files(self, action, finished):
        # Fingerprinting a large import on a network drive must not stall the recorder.
        self.file_tasks.append((self.executor.submit(action), finished))
        self.file_timer.start()
        self.controls()

    def collect_files(self):
        while self.file_tasks and self.file_tasks[0][0].done():
            future, finished = self.file_tasks.popleft()
            try:
                result = future.result()
            except Exception as error:
                finished(None, str(error) or type(error).__name__)
            else:
                finished(result, "")
        if not self.file_tasks:
            self.file_timer.stop()
        self.controls()

    def stop_file_tasks(self, *_):
        self.file_timer.stop()
        self.file_tasks.clear()
        self.executor.shutdown(wait=False)

    def controls(self, *_):
        busy = self.process is not None
        has_base = False in self.results
        local = self.backend() == "local"
        wanted = local and self.speakers.isChecked()
        self.run_button.setText("Sprecher zuordnen" if has_base and wanted else "Transkribieren")
        self.run_button.setEnabled(not busy and not self.file_tasks and wanted not in self.results)
        self.cancel_button.setVisible(busy)
        self.cancel_button.setEnabled(busy and not self.cancelled)
        self.speakers.setEnabled(local and not busy and not self.file_tasks)
        self.cpu_threads.setEnabled(local and not busy)
        self.speaker_setup_button.setEnabled(local and not busy and not self.file_tasks)
        self.backend_button.setEnabled(not busy and not self.file_tasks)
        self.open_button.setEnabled(bool(self.results) and not self.file_tasks)
        self.export_button.setEnabled(bool(self.results) and not self.file_tasks)
        self.redact_button.setEnabled(not busy and not self.file_tasks
                                      and bool(self.results.get(self.variant.currentData())))

    def read_results(self, verify_audio=False):
        results = {}
        error = ""
        try:
            fingerprint = None
            if verify_audio and self.files.base_json.is_file():
                fingerprint = source_fingerprint(self.paths, refresh=True)
            base = load_result(self.files, self.paths, verified_sources=fingerprint)
            if base is not None:
                results[False] = base
                enriched = load_result(self.files, self.paths, speakers=True, verified_sources=fingerprint)
                if enriched is not None:
                    results[True] = enriched
                    try:
                        refresh_speaker_exports(self.files, enriched)
                    except (OSError, ValueError) as exc:
                        log.warning("Sprecherexport konnte nicht aktualisiert werden · Fehler=%s", type(exc).__name__)
        except RESULT_ERRORS as exc:
            error = str(exc)
        if not results:
            for path in self.subtitle_candidates():
                try:
                    results[str(path)] = read_srt(path)
                except (OSError, ValueError):
                    continue
            if results:
                log.info("Vorhandene SRT zur Vorschau geladen · Dateien=%d", len(results))
                error = ""
        return results, error

    def subtitle_candidates(self):
        ordered = [named_srt_path(self.files), self.files.speakers_srt, self.files.base_srt]
        if isinstance(self.source, Recording):
            folder = self.source.folder
            stem = self.source.stem
            dedicated = folder.name == stem
            if folder.is_dir():
                ordered.extend(path for path in sorted(folder.iterdir())
                               if path.suffix.lower() == ".srt" and (
                                   dedicated or path.stem == stem or path.name.startswith(stem + " – ")))
        else:
            ordered.append(self.source.with_suffix(".srt"))
        return dict.fromkeys(ordered)

    def reload_results(self, prefer_speakers=False, finished=None, verify_audio=False):
        def display(payload, error):
            self.results, issue = payload if payload is not None else ({}, error)
            self.variant.blockSignals(True)
            self.variant.clear()
            for variant in self.results:
                if isinstance(variant, str):
                    label = f"SRT · {Path(variant).name}"
                else:
                    label = "Mit Sprecherzuordnung" if variant else "Basistranskript"
                self.variant.addItem(label, variant)
            self.variant.setCurrentIndex(self.variant.findData(True) if prefer_speakers and True in self.results else 0)
            self.variant.blockSignals(False)
            self.variant.setVisible(bool(self.results))
            self.show_variant()
            if issue:
                self.job_status.setText(f"Transkript konnte nicht geladen werden. {issue}")
            if finished:
                finished(issue)
        self.queue_files(lambda: self.read_results(verify_audio), display)

    def show_variant(self, *_):
        self.draft_label.hide()
        self.update_speaker_choices()
        self.render_preview()
        self.controls()

    def render_preview(self):
        enriched = self.variant.currentData()
        segments = self.display_result(self.results[enriched]) if enriched is not None else []
        self.playback_segments = sorted(
            (segment for segment in segments if segment["text"].strip()),
            key=lambda segment: (segment["start"], segment["track"]),
        )
        self.playback_starts = [segment["start"] for segment in self.playback_segments]
        self.playback_ends = list(accumulate((segment["end"] for segment in self.playback_segments), max))
        self.playback_rows = None
        self.preview.setExtraSelections([])
        if enriched is None:
            self.preview.clear()
        else:
            self.preview.setPlainText(render_result(segments, "txt").rstrip() or "Keine Sprache erkannt.")
        if self.playback.duration:
            self.follow_playback(self.playback.position)

    def follow_playback(self, milliseconds):
        if not self.playback_segments:
            return
        seconds = milliseconds / 1000
        end = bisect_right(self.playback_starts, seconds)
        first = bisect_right(self.playback_ends, seconds, hi=end)
        rows = tuple(index for index, segment in enumerate(self.playback_segments[first:end], first)
                     if seconds < segment["end"] and self.playback.tracks[segment["track"]].isChecked())
        anchor = rows[0] if rows else max(0, end - 1)
        if self.playback_rows == (rows, anchor):
            return
        self.playback_rows = rows, anchor
        document = self.preview.document()
        palette = self.preview.palette()
        highlights = []
        for index in rows:
            highlight = QTextEdit.ExtraSelection()
            highlight.cursor = QTextCursor(document.findBlockByNumber(index))
            highlight.cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
            highlight.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            highlight.format.setBackground(palette.brush(QPalette.ColorRole.Highlight))
            highlight.format.setForeground(palette.brush(QPalette.ColorRole.HighlightedText))
            highlights.append(highlight)
        self.preview.setExtraSelections(highlights)
        original_cursor = self.preview.textCursor()
        if not original_cursor.hasSelection():
            self.preview.setTextCursor(QTextCursor(document.findBlockByNumber(anchor)))
            self.preview.ensureCursorVisible()

    def display_result(self, result):
        return apply_names(result, self.assignments) if self.variant.currentData() is True else result

    def update_speaker_choices(self):
        while self.speaker_panel.count():
            item = self.speaker_panel.takeAt(0)
            row = item.layout()
            if row:
                while row.count():
                    child = row.takeAt(0)
                    if child.widget():
                        child.widget().deleteLater()
        self.speaker_boxes.clear()
        if self.variant.currentData() is not True or True not in self.results:
            return
        speakers = sorted({part["speaker"] for part in self.results[True]
                           if SPEAKER_LABEL.fullmatch(part["speaker"])},
                          key=lambda name: int(name.split()[1]))
        options = saved_names(self.settings)
        for speaker in speakers:
            row = QHBoxLayout()
            label = text_label(speaker)
            label.setMinimumWidth(100)
            row.addWidget(label)
            combo = QComboBox()
            combo.addItem(speaker, "")
            for name in options:
                combo.addItem(name, name)
            assigned = self.assignments.get(speaker, "")
            if assigned and assigned not in options:
                combo.addItem(assigned, assigned)
            combo.setCurrentIndex(max(0, combo.findData(assigned)))
            combo.currentIndexChanged.connect(
                lambda _, speaker=speaker, combo=combo: self.assign_name(speaker, combo.currentData()))
            combo.setAccessibleName(f"Name für {speaker}")
            row.addWidget(combo, 1)
            self.speaker_panel.addLayout(row)
            self.speaker_boxes[speaker] = combo

    def assign_name(self, speaker, name):
        updated = dict(self.assignments)
        if name:
            updated[speaker] = name
        else:
            updated.pop(speaker, None)
        try:
            save_assignments(self.files, updated)
        except OSError as error:
            self.job_status.setText(str(error))
            self.update_speaker_choices()
            return
        self.assignments = updated
        self.render_preview()
        try:
            refresh_speaker_exports(self.files, self.results[True])
        except (OSError, ValueError) as error:
            self.job_status.setText(f"Sprecherzuordnung gespeichert. Export konnte nicht aktualisiert werden. {error}")

    def show_elapsed(self):
        minutes, seconds = divmod(self.elapsed.elapsed() // 1000, 60)
        self.elapsed_label.setText(f"Laufzeit {minutes}:{seconds:02d}")
        try:
            with open("/proc/stat", encoding="ascii") as stat:
                values = [int(value) for value in stat.readline().split()[1:]]
            total = sum(values)
            idle = values[3] + values[4]
            if self.cpu_sample:
                previous_total, previous_idle = self.cpu_sample
                delta = total - previous_total
                if delta > 0:
                    self.cpu_label.setText(f"CPU gesamt {round(100 * (1 - (idle - previous_idle) / delta))} %")
            self.cpu_sample = total, idle
        except (OSError, ValueError, IndexError):
            self.cpu_label.setText("")

    def setup_speaker_model(self):
        dialog = SettingsDialog(self.settings, self, section="Modelle", update_window=self.parent())
        saved = dialog.exec()
        if saved:
            self.update_speaker_choices()
        if dialog.model_setup_done:
            self.job_status.setText("Sprechermodell ist bereit. Sprecherzuordnung kann gestartet werden.")
        if dialog.model_setup_done or dialog.models_changed:
            self.check_models()

    def backend(self):
        return self.settings.value("transcript/backend", "local", type=str)

    def setup_transcription(self):
        dialog = SettingsDialog(self.settings, self, section="Transkription", update_window=self.parent())
        if dialog.exec():
            self.update_speaker_choices()
            self.check_models()
            self.controls()

    def run(self):
        if self.process or self.file_tasks:
            return
        backend = self.backend()
        log.info("Auftrag angefordert · Anbieter=%s", backend)
        remote = backend in ("openai", "server")
        api_args = []
        key = ""
        if remote:
            url, model = OPENAI_URL, OPENAI_MODEL
            if backend == "openai":
                try:
                    key = saved_openai_key(self.settings) or os.environ.get("OPENAI_API_KEY", "").strip()
                except (OSError, UnicodeError):
                    self.job_status.setText("Der gespeicherte OpenAI API-Schlüssel konnte nicht gelesen werden.")
                    return
                if not key:
                    self.job_status.setText("Bitte den OpenAI API-Schlüssel unter Einstellungen → Transkription hinterlegen.")
                    return
            else:
                url = self.settings.value("transcript/server_url", "", type=str)
                model = self.settings.value("transcript/server_model", DEFAULT_SERVER_MODEL, type=str)
                key = os.environ.get("MEETING2TXT_SERVER_API_KEY", "").strip()
            try:
                endpoint(url)
                if key and not url.startswith("https://"):
                    raise ValueError("Für einen API-Schlüssel ist eine HTTPS-Serveradresse erforderlich.")
            except ValueError as error:
                self.job_status.setText(str(error))
                return
            confirmation = QMessageBox(self)
            confirmation.setWindowTitle("Audio übertragen")
            confirmation.setTextFormat(Qt.TextFormat.PlainText)
            confirmation.setText(f"Die ausgewählten Audiospuren werden zur Transkription gesendet.\n\nZiel: {url}")
            confirmation.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            confirmation.setDefaultButton(QMessageBox.StandardButton.No)
            if confirmation.exec() != QMessageBox.StandardButton.Yes:
                return
            api_args = ["--api-url", url, "--api-model", model]
        python = Path(sys.executable) if remote else python_for_whisperx(self.settings)
        if not python or not python.is_file() or not os.access(python, os.X_OK):
            if os.environ.get("MEETING2TXT_WHISPERX_PYTHON"):
                self.job_status.setText("MEETING2TXT_WHISPERX_PYTHON verweist auf keinen ausführbaren Python-Interpreter.")
                return
            self.job_status.setText("WhisperX-Umgebung fehlt. Bitte die Installation erneut ausführen.")
            return
        process = QProcess(self)
        self.process = process
        self.cancelled = False
        self.requested_speakers = not remote and self.speakers.isChecked()
        self.diagnostic = self.worker_error = ""
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        env.remove("OPENAI_API_KEY")
        env.remove("MEETING2TXT_SERVER_API_KEY")
        env.insert("MEETING2TXT_WORKER_API_KEY", key)
        set_cache_environment(self.settings, env)
        process.setProcessEnvironment(env)
        process.readyReadStandardOutput.connect(self.read_events)
        process.readyReadStandardError.connect(self.read_errors)
        process.finished.connect(self.finished_job)
        process.errorOccurred.connect(self.process_error)
        threads = self.cpu_threads.value()
        self.settings.setValue("transcript/threads", threads)
        args = ["-u", str(Path(__file__).with_name("transcribe_worker.py").absolute()),
                "--threads", str(threads)]
        if self.requested_speakers:
            args.append("--speakers")
        args.extend(api_args)
        args.append(request_for(self.source))
        self.job_status.setText("API-Auftrag startet …" if remote else "Lokaler Auftrag startet …")
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("Vorbereitung · %p %")
        self.progress_bar.show()
        self.cpu_sample = None
        self.elapsed.start()
        self.show_elapsed()
        self.elapsed_timer.start()
        self.controls()
        self.busy_changed.emit()
        log.info("Worker startet · Sprecherzuordnung=%s", self.requested_speakers)
        process.start(str(python), args)

    def read_events(self):
        while self.process and self.process.canReadLine():
            line = bytes(self.process.readLine()).decode("utf-8", errors="replace").strip()
            if not line.startswith(EVENT_PREFIX):
                continue
            event = json.loads(line.removeprefix(EVENT_PREFIX))
            if event["event"] == "percentage":
                phase = event["text"]["phase"]
                value = max(0, min(100, int(event["text"]["value"])))
                base_end = 76 if self.requested_speakers else 98
                recognition_end = base_end * 3 // 4
                start, end = {
                    "Spracherkennung": (5, recognition_end),
                    "Zeitstempel": (recognition_end, base_end),
                    "Sprecher erkennen": (78, 99),
                    "API-Transkription": (5, base_end),
                }.get(phase, (0, base_end))
                overall = start + (end - start) * value // 100
                self.progress_bar.setValue(max(self.progress_bar.value(), overall))
                self.progress_bar.setFormat(f"{phase} · %p %")
                continue
            if event["event"] == "partial":
                if not self.cancelled and not self.results:
                    self.draft_label.show()
                    self.preview.appendPlainText(event["text"])
                continue
            if event["event"] == "base":
                log.info("Basistranskript verfügbar")
                self.progress_bar.setValue(max(self.progress_bar.value(), 76 if self.requested_speakers else 98))
                self.reload_results()
            elif event["event"] == "error":
                log.error("Worker meldet einen Fehler · Typ=%s · HTTP=%s",
                          event.get("error_type", "unbekannt"), event.get("http_status") or "–")
                self.worker_error = event["text"]
            elif event["event"] == "progress":
                log.info("Phase · %s", event["text"])
                self.progress_bar.setValue(max(5, self.progress_bar.value()))
                self.progress_bar.setFormat(event["text"] + " · %p %")
            self.job_status.setText(event["text"])

    def read_errors(self):
        if self.process:
            new = bytes(self.process.readAllStandardError()).decode("utf-8", errors="replace")
            self.diagnostic = (self.diagnostic + new)[-4000:]

    def process_error(self, error):
        log.warning("Worker-Prozessfehler · %s", error.name)
        if error == QProcess.ProcessError.FailedToStart:
            self.worker_error = "Der Transkriptionsprozess konnte nicht gestartet werden. Bitte die Python-Umgebung prüfen."
            self.finished_job(-1)

    def finished_job(self, code, *_):
        if not self.process:
            return
        log.info("Worker beendet · Exit=%d · Abgebrochen=%s", code, self.cancelled)
        self.read_events()
        self.read_errors()
        self.elapsed_timer.stop()
        self.elapsed_label.clear()
        self.cpu_label.clear()
        self.cpu_sample = None
        process, self.process = self.process, None
        process.deleteLater()
        self.reload_results(prefer_speakers=self.requested_speakers,
                            finished=lambda issue: self.job_result(code, issue))
        self.busy_changed.emit()

    def job_result(self, code, issue):
        if not code and not self.cancelled and self.requested_speakers in self.results:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(100)
            self.progress_bar.setFormat("Abgeschlossen 100 %")
        else:
            self.progress_bar.hide()
        if self.cancelled:
            message = "Auftrag abgebrochen."
        elif code or self.requested_speakers not in self.results:
            detail = self.worker_error or issue or self.diagnostic.strip()[-800:] or f"Worker-Endecode {code}."
            message = f"Auftrag fehlgeschlagen. {detail}"
        else:
            path = self.selected_srt()
            message = f"SRT gespeichert: {path.name}" if self.results[self.variant.currentData()] else "Keine Sprache erkannt."
        if (self.cancelled or code) and False in self.results:
            message += " Das Basistranskript ist verfügbar."
        if "speaker-diarization-community-1 fehlt im lokalen Modellcache" in message:
            message += " Über „Modell einrichten …“ gelangen Sie zur Einrichtung in den Einstellungen."
        self.job_status.setText(message)

    def cancel(self):
        if self.process:
            log.info("Abbruch angefordert")
            self.cancelled = True
            process = self.process
            process.terminate()
            QTimer.singleShot(1800, self, lambda: process.kill() if self.process is process else None)
            self.job_status.setText("Auftrag wird beendet …")
            self.controls()

    def selected_srt(self):
        variant = self.variant.currentData()
        if isinstance(variant, str):
            return Path(variant)
        if variant is True and self.assignments:
            return named_srt_path(self.files)
        return self.files.speakers_srt if variant is True else self.files.base_srt

    def current_result(self, enriched):
        if isinstance(enriched, str):
            return read_srt(enriched)
        # An external editor or another recorder may have replaced a source since opening.
        fingerprint = source_fingerprint(self.paths, refresh=True)
        result = load_result(self.files, self.paths, speakers=enriched, verified_sources=fingerprint)
        if result is None:
            raise ValueError("Die Aufnahme hat sich geändert. Bitte erneut transkribieren.")
        return result

    def open_srt(self):
        enriched, srt = self.variant.currentData(), self.selected_srt()
        def open_checked(_, error):
            if error:
                self.job_status.setText(error)
                self.reload_results()
            elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(srt))):
                self.job_status.setText(f"SRT konnte nicht geöffnet werden: {srt}")
        def prepare():
            result = self.current_result(enriched)
            if enriched is True and self.assignments:
                refresh_speaker_exports(self.files, result)
        self.queue_files(prepare, open_checked)

    def process_text(self):
        log.info("Nacharbeit geöffnet")
        segments = self.display_result(self.results[self.variant.currentData()])
        python = python_for_whisperx(self.settings)
        protected = [*self.paths, *self.files.pair(False), *self.files.pair(True),
                     self.files.base_txt, self.files.speakers_txt, names_path(self.files),
                     named_srt_path(self.files)]
        protected.extend(Path(variant) for variant in self.results if isinstance(variant, str))
        if isinstance(self.source, Recording):
            protected.append(self.source.folder / "aufnahme.json")
        dialog = TextProcessingDialog(
            render_result(segments, "txt"), self.settings, python,
            self.paths[0].parent / (self.suggested_name() + " – Nacharbeit.md"),
            {path.resolve() for path in protected},
            lambda config: self.redact(segments, config), self)
        try:
            dialog.exec()
        finally:
            dialog.deleteLater()

    def redact(self, segments, config):
        dialog = RedactionDialog(segments, python_for_whisperx(self.settings), self.settings, self,
                                 remote=config if config["backend"] != "local" else None)
        try:
            if dialog.exec():
                self.export(reviewed=(segments, dialog.selected))
        finally:
            dialog.deleteLater()

    def export(self, *, reviewed=None):
        suffix_hint = " – bereinigt" if reviewed else ""
        choice, selected = QFileDialog.getSaveFileName(
            self, "Transkript exportieren", str(self.paths[0].parent / (self.suggested_name() + suffix_hint)),
            ";;".join(FORMATS), options=QFileDialog.Option.DontConfirmOverwrite)
        if not choice:
            return
        fmt, suffix = FORMATS.get(selected, FORMATS["Lesbarer Text (*.txt)"])
        target = Path(choice)
        if target.suffix.lower() != suffix:
            target = target.with_name(target.name + suffix)
        try:
            protected = [*self.paths, self.files.base_json, self.files.speakers_json,
                         self.files.base_srt, self.files.speakers_srt,
                         self.files.base_txt, self.files.speakers_txt, names_path(self.files),
                         named_srt_path(self.files)]
            protected.extend(Path(variant) for variant in self.results if isinstance(variant, str))
            if target.resolve() in (p.resolve() for p in protected):
                raise ValueError("Dieser Dateiname gehört zur Aufnahme. Bitte einen anderen Exportnamen wählen.")
            exists = target.exists()
            if exists and QMessageBox.question(self, "Datei ersetzen?", f"{target.name} ersetzen?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        except RESULT_ERRORS as error:
            self.job_status.setText(str(error))
            return
        enriched = self.variant.currentData()
        mapping = dict(self.assignments) if enriched is True else {}
        def write():
            segments = apply_names(self.current_result(enriched), mapping)
            if reviewed:
                original, marked = reviewed
                if original != segments:
                    raise ValueError("Das Transkript hat sich geändert. Bitte die Stellen erneut prüfen.")
                segments = [{**part, "text": "[privat]"} if index in marked else part
                            for index, part in enumerate(segments)]
            export_result(target, segments, fmt, overwrite=exists)
        def written(_, error):
            log.info("Export beendet · Format=%s · Erfolg=%s", fmt, not error)
            self.job_status.setText(error or f"Export gespeichert: {target}")
            if error:
                self.reload_results()
        self.queue_files(write, written)

    def suggested_name(self):
        if isinstance(self.source, Recording):
            name = self.source.stem
        else:
            name = self.source.stem
        return name + (" – Sprecher" if self.variant.currentData() is True else " – Transkript")

    def reject(self):
        if self.process:
            decision = QMessageBox.question(self, "Laufenden Auftrag abbrechen?",
                "Der Auftrag läuft noch. Abbrechen und das Transkriptfenster schließen?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if decision != QMessageBox.StandardButton.Yes:
                return
            process = self.process
            self.cancel()
            if not process.waitForFinished(1800):
                process.kill()
                process.waitForFinished(1500)
        super().reject()
