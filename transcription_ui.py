"""Nonmodal transcript window. Only the worker interpreter needs the speech models."""
import importlib.util
import json
import os
import re
import signal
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
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QProgressBar, QSpinBox, QTextEdit, QVBoxLayout,
)
from cyber_button import CyberButton as QPushButton

from api_credentials import saved_api_key, saved_openai_key
from i18n import render_message, tr
from cpu_limits import max_transcription_threads
from power_inhibitor import SleepInhibitor
from playback_dialog import PlaybackControls
from recording import Recording
from result_status import subtitle_candidates
from remote_transcription import (DEFAULT_SERVER_MODEL, OPENAI_URL, endpoint, is_diarization_model,
                                  selected_openai_model, selected_speaker_model, validate_model)
from redaction_dialog import RedactionDialog
from settings_dialog import SettingsDialog
from text_processing_dialog import TextProcessingDialog
from model_cache import set_cache_environment
from speaker_names import (SPEAKER_LABEL, apply_names, display_speaker, load_assignments, named_srt_path,
                           names_path, refresh_speaker_exports, save_assignments, saved_names)
from transcribe_worker import EVENT_PREFIX, request_for, source_details
from transcripts import export_result, load_result, read_srt, render_result, source_fingerprint

EXPORT_FORMATS = {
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


class TranscriptPreview(QPlainTextEdit):
    timecode_clicked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.seeking_enabled = False
        self.mouse_pressed = False
        self.pressed_row = None
        self.pressed_position = None
        self.viewport().setMouseTracking(True)

    def timecode_at(self, position):
        if not self.seeking_enabled:
            return None
        cursor = self.cursorForPosition(position)
        match = re.match(r"\[\d{2,}:\d{2}:\d{2}\]", cursor.block().text())
        if match and cursor.positionInBlock() < match.end():
            return cursor.blockNumber()
        return None

    def mousePressEvent(self, event):
        self.mouse_pressed = event.button() == Qt.MouseButton.LeftButton
        self.pressed_position = event.position().toPoint()
        self.pressed_row = self.timecode_at(self.pressed_position) if self.mouse_pressed else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        pointer = not self.mouse_pressed and self.timecode_at(event.position().toPoint()) is not None
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if pointer else Qt.CursorShape.IBeamCursor)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        row, self.pressed_row = self.pressed_row, None
        self.mouse_pressed = False
        if (event.button() == Qt.MouseButton.LeftButton and row is not None
                and not self.textCursor().hasSelection()
                and (event.position().toPoint() - self.pressed_position).manhattanLength() < QApplication.startDragDistance()
                and self.timecode_at(event.position().toPoint()) == row):
            self.timecode_clicked.emit(row)

    def mouseDoubleClickEvent(self, event):
        self.pressed_row = None
        super().mouseDoubleClickEvent(event)


class TranscriptDialog(QDialog):
    busy_changed = Signal()
    progress_changed = Signal()
    job_started = Signal()
    job_completed = Signal(str)

    def __init__(self, source, settings, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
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
        self.missing_model = None
        self.cancelled = False
        self.requested_speakers = False
        self.automatic = False
        self.cancel_group_pid = 0
        self.processing_active = False
        self.pending_worker = None
        self.sleep_protection = SleepInhibitor(self)
        self.sleep_protection.ready.connect(self.launch_pending_worker)
        self.sleep_protection.failed.connect(self.sleep_protection_failed)
        self.sleep_protection.changed.connect(self.update_sleep_button)
        self.finished.connect(self.release_sleep_protection)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = (source.title or source.stamp) if isinstance(source, Recording) else source.name
        heading = text_label(title)
        heading.setObjectName("heading")
        layout.addWidget(heading)
        self.origin = text_label("")
        self.origin.setToolTip("\n".join(map(str, self.paths)))
        layout.addWidget(self.origin)

        options = QHBoxLayout()
        self.speakers = QCheckBox()
        self.speakers.toggled.connect(self.controls)
        options.addWidget(self.speakers)
        options.addStretch()
        self.speaker_setup_button = QPushButton()
        self.speaker_setup_button.clicked.connect(self.setup_speaker_model)
        options.addWidget(self.speaker_setup_button)
        self.backend_button = QPushButton()
        self.backend_button.clicked.connect(self.setup_transcription)
        options.addWidget(self.backend_button)
        layout.addLayout(options)
        self.model_status = QLabel()
        self.model_status.setWordWrap(True)
        self.model_status.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.model_status)
        self.model_check = None
        actions = QHBoxLayout()
        self.run_button = QPushButton()
        self.run_button.setObjectName("record")
        self.run_button.clicked.connect(self.run)
        self.cancel_button = QPushButton()
        self.cancel_button.clicked.connect(self.cancel)
        actions.addWidget(self.run_button)
        actions.addWidget(self.cancel_button)
        self.cpu_option = QLabel()
        self.cpu_threads = QSpinBox()
        maximum = max_transcription_threads()
        self.cpu_threads.setRange(1, maximum)
        self.cpu_threads.setValue(self.settings.value("transcript/threads", min(4, maximum), type=int))
        self.cpu_option.setBuddy(self.cpu_threads)
        actions.addWidget(self.cpu_option)
        actions.addWidget(self.cpu_threads)
        self.prevent_sleep = QPushButton()
        self.prevent_sleep.setCheckable(True)
        self.prevent_sleep.setChecked(self.settings.value("transcript/prevent_sleep", True, type=bool))
        self.prevent_sleep.toggled.connect(self.change_sleep_protection)
        actions.addWidget(self.prevent_sleep)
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
        self.progress_bar.valueChanged.connect(self.progress_changed)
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
        self.variant.currentIndexChanged.connect(self.show_variant)
        layout.addWidget(self.variant)
        self.speaker_panel = QVBoxLayout()
        layout.addLayout(self.speaker_panel)
        self.draft_label = text_label("")
        self.draft_label.hide()
        layout.addWidget(self.draft_label)
        self.timing_hint = text_label("")
        self.timing_hint.setWordWrap(True)
        self.timing_hint.hide()
        layout.addWidget(self.timing_hint)
        self.preview = TranscriptPreview()
        self.preview.timecode_clicked.connect(self.seek_transcript_row)
        layout.addWidget(self.preview, 1)
        bottom = QHBoxLayout()
        self.open_button = QPushButton()
        self.open_button.clicked.connect(self.open_srt)
        self.export_button = QPushButton()
        self.export_button.clicked.connect(self.export)
        self.redact_button = QPushButton()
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
        self._status = None
        self.progress_phase = ""
        self.draft_parts = []
        self.retranslate_ui()
        self.show_status("Gespeicherte Transkripte werden geprüft …")
        self.reload_results(prefer_speakers=True, finished=self.initial_results, verify_audio=True)

    def retranslate_ui(self):
        """Refresh the open window without resetting the job or the selected result."""
        self.setWindowTitle(tr("Transkript · meeting2txt"))
        self.speakers.setText(tr("Sprecher unterscheiden"))
        self.speaker_setup_button.setText(tr("Modell einrichten …"))
        self.backend_button.setText(tr("Transkription einstellen …"))
        self.cancel_button.setText(tr("Abbrechen"))
        self.cpu_option.setText(tr("CPU-Threads"))
        self.cpu_threads.setAccessibleName(tr("CPU-Threads für die Transkription"))
        self.update_sleep_button()
        self.progress_bar.setAccessibleName(tr("Fortschritt der aktuellen Phase"))
        self.variant.setAccessibleName(tr("Transkriptfassung"))
        self.draft_label.setText(tr("Vorläufiger Text"))
        self.preview.setAccessibleName(tr("Transkriptvorschau"))
        self.preview.setPlaceholderText(tr("Hier erscheint der Text mit Zeitstempeln."))
        self.preview.setToolTip(tr("Zeitcode anklicken: Audio an dieser Stelle abspielen. Text lässt sich weiterhin markieren und kopieren."))
        self.open_button.setText(tr("SRT öffnen"))
        self.export_button.setText(tr("Exportieren …"))
        self.redact_button.setText(tr("Nacharbeit per Prompt …"))
        self.speakers.setToolTip(tr(
            "Optional: Benötigt das lokal installierte pyannote-Sprechermodell. "
            "Für dessen Download sind ein Hugging-Face-Konto, die Annahme der Modellbedingungen "
            "und ein persönlicher Zugriffstoken erforderlich. Die normale Transkription benötigt keinen Token."))
        self.cpu_threads.setToolTip(tr(
            "Bei mehreren verfügbaren CPUs bleibt mindestens eine logische CPU "
            "außerhalb des Transkriptionsauftrags."))
        detail = tr("Importierte Audiodatei")
        if isinstance(self.source, Recording):
            names = self.playback.track_names
            detail = tr("Mikrofon und Gesprächston") if len(names) == 2 else tr(names[0])
        self.origin.setText(tr("{source} · Audiosprache: Deutsch", source=detail))
        for index in range(self.variant.count()):
            self.variant.setItemText(index, self.variant_name(self.variant.itemData(index)))
        self.playback.retranslate_ui()
        self.controls()
        if self.results:
            self.update_speaker_choices()
            self.render_preview()
        elif self.draft_parts:
            self.preview.setPlainText("\n".join(self.draft_line(part) for part in self.draft_parts))
        if self._status is not None:
            self.show_status(*self._status)
        if self.progress_bar.value() == 100:
            self.progress_bar.setFormat(tr("Abgeschlossen 100 %"))
        elif self.progress_phase:
            self.show_phase(self.progress_phase)
        self.check_models()

    def show_status(self, text, values=None, extra=()):
        """Remember the template so an open window can change language in place."""
        self._status = (text, values, extra)
        message = render_message({"source": text, "values": values or {}})
        self.job_status.setText(" ".join([message, *(tr(line) for line in extra)]))
        self.progress_changed.emit()

    def show_phase(self, phase):
        self.progress_phase = phase
        label = render_message(phase) if isinstance(phase, dict) else tr(phase)
        self.progress_bar.setFormat(label + " · %p %")
        self.progress_changed.emit()

    @staticmethod
    def draft_line(part):
        if isinstance(part, str):  # Already-rendered text from an earlier worker.
            return part
        return render_result(apply_names([part], {}, localize=True), "txt").rstrip()

    @staticmethod
    def variant_name(variant):
        if isinstance(variant, str):
            return f"SRT · {Path(variant).name}"
        return tr("Mit Sprecherzuordnung") if variant else tr("Basistranskript")

    def check_models(self):
        log.info(tr("Modellstatus wird geprüft"))
        python = python_for_whisperx(self.settings)
        if self.model_check:
            self.stop_model_check()
        if self.backend() != "local":
            self.model_status.setText(tr("Spracherkennung über OpenAI API") if self.backend() == "openai"
                                      else tr("Spracherkennung über eigenen Server"))
            if self.backend() == "openai":
                self.model_status.setText(self.model_status.text() + " · " + selected_openai_model(self.settings))
            self.model_status.setToolTip("")
            return
        if not python or not python.is_file():
            missing = tr("Umgebung fehlt")
            self.model_status.setText(" &nbsp;·&nbsp; ".join(
                f'<span style="color:#d8483a">●</span> {name}: {missing}'
                for name in (tr("Basismodell"), tr("Sprechermodell"))))
            self.model_status.setToolTip("")
            return
        self.model_status.setText(tr("Basismodell und Sprechermodell werden geprüft …"))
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
                availability = tr("vorhanden") if item["ready"] else tr("fehlt oder unvollständig")
                parts.append(f'<span style="color:{color}">●</span> {tr(name)}: {availability}')
            self.model_status.setText(" &nbsp;·&nbsp; ".join(parts))
            self.model_status.setToolTip("\n".join(data[key]["detail"] for key in ("base", "speaker")))
        except (ValueError, KeyError, TypeError):
            self.model_status.setText(tr("Modellstatus konnte nicht geprüft werden."))
        process.deleteLater()

    def initial_results(self, error):
        self.speakers.setChecked(True in self.results or self.cloud_speaker_model_selected())
        if not error:
            if isinstance(self.variant.currentData(), str):
                self.show_status("Vorhandene SRT angezeigt. Die Zuordnung zur Audioaufnahme ist nicht verifiziert.")
            else:
                self.show_status("Gespeichertes Transkript geladen." if self.results else "Bereit zur Transkription.")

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
        speaker_source = local or self.backend() == "openai"
        direct_speakers = self.cloud_speaker_model_selected()
        if direct_speakers and not self.speakers.isChecked():
            self.speakers.setChecked(True)
        wanted = speaker_source and self.speakers.isChecked()
        self.run_button.setText(tr("Sprecher zuordnen") if has_base and wanted else tr("Transkribieren"))
        self.run_button.setEnabled(not busy and not self.file_tasks and wanted not in self.results)
        self.cancel_button.setVisible(busy)
        self.cancel_button.setEnabled(busy and not self.cancelled)
        self.speakers.setEnabled(speaker_source and not direct_speakers and not busy and not self.file_tasks)
        self.speakers.setToolTip(tr("OpenAI erstellt eine eigene Sprecherfassung mit Zeitstempeln. "
                                   "Dafür wird die Gesprächsspur erneut übertragen und separat abgerechnet.")
                                if self.backend() == "openai" else tr(
            "Optional: Benötigt das lokal installierte pyannote-Sprechermodell. "
            "Für dessen Download sind ein Hugging-Face-Konto, die Annahme der Modellbedingungen "
            "und ein persönlicher Zugriffstoken erforderlich. Die normale Transkription benötigt keinen Token."))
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
                        log.warning(tr("Sprecherexport konnte nicht aktualisiert werden · Fehler=%s"), type(exc).__name__)
        except RESULT_ERRORS as exc:
            error = str(exc)
        if not results:
            for path in self.subtitle_candidates():
                try:
                    results[str(path)] = read_srt(path)
                except (OSError, ValueError):
                    continue
            if results:
                log.info(tr("Vorhandene SRT zur Vorschau geladen · Dateien=%d"), len(results))
                error = ""
        return results, error

    def subtitle_candidates(self):
        return subtitle_candidates(self.source, self.files)

    def reload_results(self, prefer_speakers=False, finished=None, verify_audio=False):
        def display(payload, error):
            self.results, issue = payload if payload is not None else ({}, error)
            self.variant.blockSignals(True)
            self.variant.clear()
            for variant in self.results:
                self.variant.addItem(self.variant_name(variant), variant)
            self.variant.setCurrentIndex(self.variant.findData(True) if prefer_speakers and True in self.results else 0)
            self.variant.blockSignals(False)
            self.variant.setVisible(bool(self.results))
            self.show_variant()
            if issue:
                self.show_status("Transkript konnte nicht geladen werden. {error}", {"error": issue})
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
        self.timing_hint.setText(tr("Ungefähre Abschnittszeiten: Dieses Modell liefert keine genauen Segment-Zeitstempel."))
        self.timing_hint.setVisible(any(part.get("timing") == "approximate" for part in segments))
        self.playback_segments = sorted(
            (segment for segment in segments if segment["text"].strip()),
            key=lambda segment: (segment["start"], segment["track"]),
        )
        self.playback_starts = [segment["start"] for segment in self.playback_segments]
        self.playback_ends = list(accumulate((segment["end"] for segment in self.playback_segments), max))
        self.playback_rows = None
        self.preview.seeking_enabled = bool(self.playback_segments)
        self.preview.setExtraSelections([])
        if enriched is None:
            self.preview.clear()
        else:
            self.preview.setPlainText(render_result(segments, "txt").rstrip() or tr("Keine Sprache erkannt."))
        if self.playback.duration:
            self.follow_playback(self.playback.position)

    def seek_transcript_row(self, row):
        if 0 <= row < len(self.playback_segments):
            self.playback.jump_to(round(self.playback_segments[row]["start"] * 1000))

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
        if not original_cursor.hasSelection() and not self.preview.mouse_pressed:
            self.preview.setTextCursor(QTextCursor(document.findBlockByNumber(anchor)))
            self.preview.ensureCursorVisible()

    def display_result(self, result):
        mapping = self.assignments if self.variant.currentData() is True else {}
        return apply_names(result, mapping, localize=True)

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
            visible_name = display_speaker(speaker)
            label = text_label(visible_name)
            label.setMinimumWidth(100)
            row.addWidget(label)
            combo = QComboBox()
            combo.addItem(visible_name, "")
            for name in options:
                combo.addItem(name, name)
            assigned = self.assignments.get(speaker, "")
            if assigned and assigned not in options:
                combo.addItem(assigned, assigned)
            combo.setCurrentIndex(max(0, combo.findData(assigned)))
            combo.currentIndexChanged.connect(
                lambda _, speaker=speaker, combo=combo: self.assign_name(speaker, combo.currentData()))
            combo.setAccessibleName(tr("Name für {speaker}", speaker=visible_name))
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
            self.show_status(str(error))
            self.update_speaker_choices()
            return
        self.assignments = updated
        self.render_preview()
        try:
            refresh_speaker_exports(self.files, self.results[True])
        except (OSError, ValueError) as error:
            self.show_status("Sprecherzuordnung gespeichert. Export konnte nicht aktualisiert werden. {error}", {"error": error})

    def show_elapsed(self):
        minutes, seconds = divmod(self.elapsed.elapsed() // 1000, 60)
        self.elapsed_label.setText(tr("Laufzeit {minutes}:{seconds:02d}", minutes=minutes, seconds=seconds))
        try:
            with open("/proc/stat", encoding="ascii") as stat:
                values = [int(value) for value in stat.readline().split()[1:]]
            total = sum(values)
            idle = values[3] + values[4]
            if self.cpu_sample:
                previous_total, previous_idle = self.cpu_sample
                delta = total - previous_total
                if delta > 0:
                    percent = round(100 * (1 - (idle - previous_idle) / delta))
                    self.cpu_label.setText(tr("CPU gesamt {percent} %", percent=percent))
            self.cpu_sample = total, idle
        except (OSError, ValueError, IndexError):
            self.cpu_label.setText("")

    def setup_speaker_model(self):
        dialog = SettingsDialog(self.settings, self, section="Modelle", update_window=self.parent())
        saved = dialog.exec()
        if saved:
            self.update_speaker_choices()
        if dialog.model_setup_done:
            self.show_status("Sprechermodell ist bereit. Sprecherzuordnung kann gestartet werden.")
        if dialog.model_setup_done or dialog.models_changed:
            self.check_models()

    def backend(self):
        return self.settings.value("transcript/backend", "local", type=str)

    def cloud_speaker_model_selected(self):
        return self.backend() == "openai" and is_diarization_model(selected_openai_model(self.settings))

    def update_sleep_button(self):
        checked = self.prevent_sleep.isChecked()
        if checked and self.processing_active and self.sleep_protection.error:
            text = tr("Standby-Schutz fehlt")
        elif checked and self.sleep_protection.active:
            text = tr("Standby-Schutz aktiv")
        elif checked and self.processing_active:
            text = tr("Standby-Schutz startet …")
        else:
            text = tr("Standby verhindern")
        self.prevent_sleep.setText(text)
        self.prevent_sleep.setAccessibleName(tr("Standby während der Transkription verhindern"))
        hint = tr("Verhindert automatischen Standby während Transkription und Sprechererkennung. "
                  "Nach Abschluss, Abbruch oder Schließen wird die Sperre aufgehoben. Die Auswahl wird gespeichert.")
        if checked and self.sleep_protection.error:
            hint += "\n" + self.sleep_protection.error
        self.prevent_sleep.setToolTip(hint)

    def change_sleep_protection(self, checked):
        self.settings.setValue("transcript/prevent_sleep", checked)
        self.settings.sync()
        if checked and self.processing_active:
            self.sleep_protection.start()
        elif not checked:
            self.sleep_protection.stop()
            self.launch_pending_worker()
        self.update_sleep_button()

    def launch_pending_worker(self):
        pending, self.pending_worker = self.pending_worker, None
        if pending is None:
            return
        process, python, args = pending
        if self.process is process and not self.cancelled:
            process.start(python, args)

    def sleep_protection_failed(self, message):
        log.warning(tr("Standby-Schutz fehlgeschlagen: %s"), message)
        self.update_sleep_button()
        if self.processing_active:
            self.show_status("Standby-Schutz nicht verfügbar. {detail}", {"detail": message})
        self.launch_pending_worker()

    def release_sleep_protection(self, *_):
        self.pending_worker = None
        self.processing_active = False
        self.sleep_protection.shutdown()

    def setup_transcription(self):
        dialog = SettingsDialog(self.settings, self, section="Transkription", update_window=self.parent())
        if dialog.exec():
            if self.cloud_speaker_model_selected():
                self.speakers.setChecked(True)
            self.update_speaker_choices()
            self.check_models()
            self.controls()

    def run(self, *, automatic=False):
        if self.process or self.file_tasks:
            return False
        backend = self.backend()
        log.info(tr("Auftrag angefordert · Anbieter=%s"), backend)
        remote = backend in ("openai", "server")
        wanted_speakers = backend in ("local", "openai") and self.speakers.isChecked()
        if backend == "openai" and is_diarization_model(selected_openai_model(self.settings)):
            wanted_speakers = True
        api_args = []
        key = ""
        if remote:
            url, model = OPENAI_URL, selected_openai_model(self.settings)
            if backend == "openai":
                try:
                    key = saved_openai_key(self.settings) or os.environ.get("OPENAI_API_KEY", "").strip()
                except (OSError, UnicodeError):
                    self.show_status("Der gespeicherte OpenAI API-Schlüssel konnte nicht gelesen werden.")
                    return
                if not key:
                    self.show_status("Bitte den OpenAI API-Schlüssel unter Einstellungen → Transkription hinterlegen.")
                    return
            else:
                url = self.settings.value("transcript/server_url", "", type=str)
                model = self.settings.value("transcript/server_model", DEFAULT_SERVER_MODEL, type=str)
                try:
                    key = saved_api_key(self.settings, "server") or os.environ.get("MEETING2TXT_SERVER_API_KEY", "").strip()
                except (OSError, UnicodeError):
                    self.show_status("Der gespeicherte API-Schlüssel konnte nicht gelesen werden.")
                    return
            try:
                endpoint(url)
                validate_model(model)
                if backend == "openai" and wanted_speakers:
                    validate_model(selected_speaker_model(self.settings))
                if key and not url.startswith("https://"):
                    raise ValueError(tr("Für einen API-Schlüssel ist eine HTTPS-Serveradresse erforderlich."))
            except ValueError as error:
                self.show_status(str(error))
                return
            if not automatic:
                confirmation = QMessageBox(self)
                confirmation.setWindowTitle(tr("Audio übertragen"))
                confirmation.setTextFormat(Qt.TextFormat.PlainText)
                confirmation.setText(tr("Die ausgewählten Audiospuren werden zur Transkription gesendet.\n\nZiel: {url}", url=url))
                if backend == "openai":
                    detail = tr("Transkriptionsmodell: {model}", model=model)
                    if wanted_speakers:
                        detail += "\n" + tr("Sprecherfassung: {model}", model=(
                            model if is_diarization_model(model) else selected_speaker_model(self.settings)))
                    confirmation.setInformativeText(detail)
                confirmation.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
                confirmation.setDefaultButton(QMessageBox.StandardButton.No)
                if confirmation.exec() != QMessageBox.StandardButton.Yes:
                    return False
            api_args = ["--api-url", url, "--api-model", model]
            if backend == "openai" and wanted_speakers:
                api_args.extend(["--api-speaker-model", (model if is_diarization_model(model)
                                                       else selected_speaker_model(self.settings))])
        python = Path(sys.executable) if remote else python_for_whisperx(self.settings)
        if not python or not python.is_file() or not os.access(python, os.X_OK):
            if os.environ.get("MEETING2TXT_WHISPERX_PYTHON"):
                self.show_status("MEETING2TXT_WHISPERX_PYTHON verweist auf keinen ausführbaren Python-Interpreter.")
                return
            self.show_status("WhisperX-Umgebung fehlt. Bitte die Installation erneut ausführen.")
            return
        owner = self.parent()
        if owner and hasattr(owner, "acquire_processing") and not owner.acquire_processing(self):
            self.show_status("Ein anderer Transkriptionsauftrag läuft bereits.")
            return False
        self.automatic = automatic
        self.processing_active = True
        self.cancel_group_pid = 0
        process = QProcess(self)
        self.process = process
        self.cancelled = False
        self.draft_parts.clear()
        self.requested_speakers = wanted_speakers
        self.diagnostic = self.worker_error = ""
        self.missing_model = None
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        env.remove("OPENAI_API_KEY")
        env.remove("MEETING2TXT_SERVER_API_KEY")
        env.remove("MEETING2TXT_TEXT_SERVER_API_KEY")
        env.insert("MEETING2TXT_WORKER_API_KEY", key)
        env.insert("MEETING2TXT_WORKER_SESSION", "1")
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
        self.show_status("API-Auftrag startet …" if remote else "Lokaler Auftrag startet …")
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.show_phase("Vorbereitung")
        self.progress_bar.show()
        self.cpu_sample = None
        self.elapsed.start()
        self.show_elapsed()
        self.elapsed_timer.start()
        self.job_started.emit()
        self.controls()
        self.busy_changed.emit()
        log.info(tr("Worker startet · Sprecherzuordnung=%s"), self.requested_speakers)
        self.update_sleep_button()
        if self.prevent_sleep.isChecked():
            self.pending_worker = (process, str(python), args)
            self.sleep_protection.start()
        else:
            process.start(str(python), args)
        return True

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
                    "Cloud-Sprechererkennung": (78, 99),
                    "API-Transkription": (5, base_end),
                }.get(phase, (0, base_end))
                overall = start + (end - start) * value // 100
                self.progress_bar.setValue(max(self.progress_bar.value(), overall))
                self.show_phase(phase)
                continue
            if event["event"] == "partial":
                if not self.cancelled and not self.results:
                    self.draft_label.show()
                    part = event.get("segment", event["text"])
                    self.draft_parts.append(part)
                    self.preview.appendPlainText(self.draft_line(part))
                continue
            message = event.get("message", {"source": "{message}", "values": {"message": event["text"]}})
            if event["event"] == "base":
                self.draft_parts.clear()
                log.info(tr("Basistranskript verfügbar"))
                self.progress_bar.setValue(max(self.progress_bar.value(), 76 if self.requested_speakers else 98))
                self.reload_results()
            elif event["event"] == "error":
                log.error(tr("Worker meldet einen Fehler · Typ=%s · HTTP=%s"),
                          event.get("error_type", tr("unbekannt")), event.get("http_status") or "–")
                self.worker_error = message
                self.missing_model = event.get("missing_model")
            elif event["event"] == "progress":
                log.info(tr("Phase · %s"), render_message(message))
                self.progress_bar.setValue(max(5, self.progress_bar.value()))
                self.show_phase(message)
            self.show_status(message["source"], message.get("values"))

    def read_errors(self):
        if self.process and self.process.isOpen():
            new = bytes(self.process.readAllStandardError()).decode("utf-8", errors="replace")
            self.diagnostic = (self.diagnostic + new)[-4000:]

    def process_error(self, error):
        log.warning(tr("Worker-Prozessfehler · %s"), error.name)
        if error == QProcess.ProcessError.FailedToStart:
            self.worker_error = {
                "source": "Der Transkriptionsprozess konnte nicht gestartet werden. Bitte die Python-Umgebung prüfen.",
                "values": {},
            }
            self.finished_job(-1)

    def finished_job(self, code, *_):
        if not self.process:
            return
        log.info(tr("Worker beendet · Exit=%d · Abgebrochen=%s"), code, self.cancelled)
        self.read_events()
        self.read_errors()
        self.draft_parts.clear()
        self.elapsed_timer.stop()
        self.elapsed_label.clear()
        self.cpu_label.clear()
        self.cpu_sample = None
        process, self.process = self.process, None
        if self.cancelled and self.cancel_group_pid > 0:
            try:
                os.killpg(self.cancel_group_pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        process.deleteLater()
        self.reload_results(prefer_speakers=self.requested_speakers,
                            finished=lambda issue: self.job_result(code, issue))
        self.busy_changed.emit()

    def job_result(self, code, issue):
        self.processing_active = False
        self.sleep_protection.stop()
        self.update_sleep_button()
        if not code and not self.cancelled and self.requested_speakers in self.results:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(100)
            self.progress_bar.setFormat(tr("Abgeschlossen 100 %"))
        else:
            self.progress_bar.hide()
        values, extra = {}, []
        if self.cancelled:
            message = "Auftrag abgebrochen."
        elif code or self.requested_speakers not in self.results:
            detail = self.worker_error or issue or self.diagnostic.strip()[-800:] or tr("Worker-Endecode {code}.", code=code)
            message, values = "Auftrag fehlgeschlagen. {detail}", {"detail": detail}
        elif self.results[self.variant.currentData()]:
            message, values = "SRT gespeichert: {file}", {"file": self.selected_srt().name}
        else:
            message = "Keine Sprache erkannt."
        if (self.cancelled or code) and False in self.results:
            extra.append("Das Basistranskript ist verfügbar.")
        if code and self.missing_model == "pyannote/speaker-diarization-community-1":
            extra.append("Über „Modell einrichten …“ gelangen Sie zur Einrichtung in den Einstellungen.")
        self.show_status(message, values, extra)
        state = ("cancelled" if self.cancelled else "error" if code or
                 self.requested_speakers not in self.results else "done")
        self.job_completed.emit(state)

    def cancel(self):
        if self.process:
            log.info(tr("Abbruch angefordert"))
            self.cancelled = True
            process = self.process
            if self.pending_worker is not None:
                self.pending_worker = None
                self.sleep_protection.stop()
                self.finished_job(-1)
                return
            pid = int(process.processId())
            self.cancel_group_pid = pid
            def stop(force=False):
                # The worker creates its own session so FFmpeg children stop as well.
                try:
                    if pid <= 0:
                        raise ProcessLookupError
                    os.killpg(pid, signal.SIGKILL if force else signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    if self.process is process:
                        process.kill() if force else process.terminate()
            stop()
            QTimer.singleShot(1800, self, lambda: stop(True))
            self.show_status("Auftrag wird beendet …")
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
            raise ValueError(tr("Die Aufnahme hat sich geändert. Bitte erneut transkribieren."))
        return result

    def open_srt(self):
        enriched, srt = self.variant.currentData(), self.selected_srt()
        def open_checked(_, error):
            if error:
                self.show_status(error)
                self.reload_results()
            elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(srt))):
                self.show_status("SRT konnte nicht geöffnet werden: {path}", {"path": srt})
        def prepare():
            result = self.current_result(enriched)
            if enriched is True and self.assignments:
                refresh_speaker_exports(self.files, result)
        self.queue_files(prepare, open_checked)

    def process_text(self):
        log.info(tr("Nacharbeit geöffnet"))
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
            self.paths[0].parent / (self.source.stem + ".txt"),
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
        formats = {tr(label): spec for label, spec in EXPORT_FORMATS.items()}
        choice, selected = QFileDialog.getSaveFileName(
            self, tr("Transkript exportieren"), str(self.paths[0].parent / self.suggested_name(redacted=bool(reviewed))),
            ";;".join(formats), options=QFileDialog.Option.DontConfirmOverwrite)
        if not choice:
            return
        fmt, suffix = formats.get(selected, ("txt", ".txt"))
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
                raise ValueError(tr("Dieser Dateiname gehört zur Aufnahme. Bitte einen anderen Exportnamen wählen."))
            exists = target.exists()
            if exists and QMessageBox.question(self, tr("Datei ersetzen?"), tr("{file} ersetzen?", file=target.name),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        except RESULT_ERRORS as error:
            self.show_status(str(error))
            return
        enriched = self.variant.currentData()
        mapping = dict(self.assignments) if enriched is True else {}
        def write():
            segments = apply_names(self.current_result(enriched), mapping, localize=True)
            if reviewed:
                original, marked = reviewed
                if original != segments:
                    raise ValueError(tr("Das Transkript hat sich geändert. Bitte die Stellen erneut prüfen."))
                segments = [{**part, "text": tr("[privat]")} if index in marked else part
                            for index, part in enumerate(segments)]
            export_result(target, segments, fmt, overwrite=exists)
        def written(_, error):
            log.info(tr("Export beendet · Format=%s · Erfolg=%s"), fmt, not error)
            if error:
                self.show_status(error)
                self.reload_results()
            else:
                self.show_status("Export gespeichert: {path}", {"path": target})
        self.queue_files(write, written)

    def suggested_name(self, *, redacted=False):
        variant = " – Sprecher" if self.variant.currentData() is True else " – Transkript"
        suffix = " – bereinigt" if redacted else ""
        if isinstance(self.source, Recording) and self.source.folder.name != self.source.stem:
            # Old recordings share a folder. Recording.delete recognizes these exact filenames.
            return self.source.stem + variant + suffix
        return self.source.stem + tr(variant) + tr(suffix)

    def reject(self):
        if self.process:
            decision = QMessageBox.question(self, tr("Laufenden Auftrag abbrechen?"),
                tr("Der Auftrag läuft noch. Abbrechen und das Transkriptfenster schließen?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if decision != QMessageBox.StandardButton.Yes:
                return
            process = self.process
            self.cancel()
            if not process.waitForFinished(1800):
                process.kill()
                process.waitForFinished(1500)
        super().reject()
