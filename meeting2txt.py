"""meeting2txt desktop recorder. Start with bash start.sh."""
import json
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QLockFile, QProcess, QProcessEnvironment, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QIcon
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel,
    QLayout, QLineEdit, QMainWindow, QMessageBox,
    QProgressBar, QScrollArea, QToolButton, QVBoxLayout, QWidget,
)
from cyber_button import CyberButton as QPushButton

from i18n import render_message, set_language, tr
import session_log
from audio import Audio, RATE, sources
from app_update import REPO_URL
from recording import Recording, recordings
from recording_table import RecordingTable
from remote_transcription import is_diarization_model, selected_openai_model
from project_file import ensure_project
from audio_formats import selected_format, selected_quality
from transcribe_worker import AUDIO_EXTENSIONS, request_for
from result_status import complete, result_stamp
from transcription_ui import TranscriptDialog
from transcription_ui import python_for_whisperx
from settings_dialog import SettingsDialog
from speaker_names import VERSION
from app_theme import apply_theme, COLORS, theme_name
from base_model_setup_dialog import BaseModelSetupDialog
from model_cache import configured_cache, default_cache, set_cache_environment
from processing_plan import (MODES, choose_mode, current_window, default_mode, due,
                             next_window, read_plan, update_plan)


log = session_log.component("app")

def label(text, name=""):
    widget = QLabel(text)
    widget.setObjectName(name)
    return widget


def button(text, action):
    widget = QPushButton(text)
    widget.clicked.connect(action)
    return widget


class Source(QWidget):
    def __init__(self, title):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.title_key = title
        self.heading = label("", "section")
        layout.addWidget(self.heading)
        self.combo = QComboBox()
        self.combo.setMinimumHeight(34)
        self.default = None
        self.default_name = ""
        layout.addWidget(self.combo)
        self.meter = QHBoxLayout()
        self.bar = QProgressBar()
        self.bar.setRange(0, 60)
        self.bar.setFixedHeight(9)
        self.bar.setTextVisible(False)
        self.meter.addWidget(self.bar)
        self.db = label("", "subtle")
        self.db.setFixedWidth(84)
        self.db.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.meter.addWidget(self.db)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.peak = -60
        self.bar_color = None
        self.appearance = theme_name(QSettings("meeting2txt", "recorder"))
        self.display(-60)

    def retranslate_ui(self):
        title = tr(self.title_key)
        self.heading.setText(title)
        self.combo.setAccessibleName(title)
        self.bar.setAccessibleName(tr("Spitzenpegel {device}", device=title))
        for i in range(self.combo.count()):
            if self.combo.itemData(i) == self.default:
                self.combo.setItemText(i, tr("{device} (System)", device=self.default_name))

    def display(self, db):
        self.bar.setValue(round(60 + db))
        color = "#db5b51" if db > -1 else "#d49b35" if db > -9 else "#2c9d8d"
        appearance = self.appearance
        key = color, appearance
        if key != self.bar_color:
            self.bar_color = key
            track = COLORS[appearance]["track"]
            self.bar.setStyleSheet(f"QProgressBar {{background:{track};border:0;border-radius:4px;}}"
                                   f"QProgressBar::chunk {{background:{color};border-radius:4px;}}")
        self.db.setText(f"{db:.0f} dBFS" if db > -60 else "≤ −60 dBFS")

    def populate(self, choices, default):
        previous = self.combo.currentData()
        self.combo.blockSignals(True)
        self.combo.clear()
        self.default = default
        self.default_name = choices.get(default, "")
        for key, description in choices.items():
            text = tr("{device} (System)", device=description) if key == default else description
            self.combo.addItem(text, key)
        self.combo.setCurrentIndex(max(0, self.combo.findData(previous if previous in choices else default)))
        self.combo.blockSignals(False)


class Window(QMainWindow):
    update_state_changed = Signal()
    def __init__(self):
        super().__init__()
        self.setWindowTitle("meeting2txt")
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen else None
        self.resize(min(980, max(420, available.width() - 80)) if available else 980,
                    min(760, max(420, available.height() - 80)) if available else 760)
        self.setMinimumSize(420, 360)
        self.settings = QSettings("meeting2txt", "recorder")
        set_language(self.settings.value("language", "de"))
        log.info(tr("Hauptfenster wird aufgebaut"))
        self.temp = tempfile.TemporaryDirectory(prefix="meeting2txt-")
        self.session = None
        self.transcript_dialog = None
        self.testing = False
        self.probe_paths = None
        self.closing = False
        self.capture_error = ""
        self.startup_check = None
        self.update_check = None
        self.available_update = None
        self.update_status = ""
        self.update_status_message = ("", {})
        self.status_message = ("", {})
        self.status_prefix = ""
        self.pending_update = None
        self.history_probe = None
        self.plan_states = {}
        self.result_states = {}
        self.plan_check = None
        self.plan_candidates = []
        self.plan_rescan_at = 0
        self.active_plan = None
        self.pending_automatic = None
        self.lock_owner = None
        self.last_processing = ""
        self.plan_failed_sources = set()
        self.processing_lock = QLockFile(str(Path(self.settings.fileName()).with_name("processing.lock")))
        self.audio = Audio(self)
        self.player = QProcess(self)
        self.player.setStandardOutputFile(QProcess.nullDevice())
        self.player.finished.connect(self.playback_finished)
        self.player.errorOccurred.connect(lambda _: self.set_status("Abspielen fehlgeschlagen."))
        body = QWidget()
        body.setObjectName("recorderWindow")
        self.content_scroll = QScrollArea()
        self.content_scroll.setWidgetResizable(True)
        self.content_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.content_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.content_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setCentralWidget(self.content_scroll)
        layout = QVBoxLayout(body)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.content_scroll.setWidget(body)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(9)
        top = QHBoxLayout()
        self.heading = label("", "heading")
        top.addWidget(self.heading)
        top.addStretch()
        self.settings_button = button("⚙", self.show_settings_menu)
        settings_icon = QIcon.fromTheme("configure")
        if not settings_icon.isNull():
            self.settings_button.setIcon(settings_icon)
            self.settings_button.setText("")
        settings_column = QVBoxLayout()
        settings_column.setSpacing(2)
        version = label(f"V {VERSION}", "subtle")
        version.setStyleSheet("font-size: 11px;")
        version_row = QHBoxLayout()
        version_row.addWidget(version)
        self.update_link = QToolButton()
        self.update_link.setObjectName("updateLink")
        self.update_link.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.update_link.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_link.clicked.connect(self.offer_update)
        self.update_link.hide()
        version_row.addWidget(self.update_link)
        settings_column.addLayout(version_row)
        settings_column.addWidget(self.settings_button, 0, Qt.AlignmentFlag.AlignRight)
        top.addLayout(settings_column)
        layout.addLayout(top)
        self.folder_label = label("")
        layout.addWidget(self.folder_label)
        folder_row = QHBoxLayout()
        self.folder = QLineEdit(self.settings.value("project", ""))
        self.folder.setReadOnly(True)
        folder_row.addWidget(self.folder)
        self.choose = button("", self.pick_folder)
        self.choose.setIcon(QIcon.fromTheme("document-open-folder"))
        folder_row.addWidget(self.choose)
        layout.addLayout(folder_row)
        self.title_label = label("")
        layout.addWidget(self.title_label)
        self.title = QLineEdit()
        layout.addWidget(self.title)
        source_row = QHBoxLayout()
        source_row.setSpacing(18)
        self.mic, self.output = Source("Mikrofon"), Source("Gesprächston")
        for source in (self.mic, self.output):
            source_row.addWidget(source, 1)
            source.combo.currentIndexChanged.connect(self.preview)
        layout.addLayout(source_row)
        self.level_heading = label("", "section")
        layout.addWidget(self.level_heading)
        meter_row = QHBoxLayout()
        meter_row.setSpacing(18)
        for source in (self.mic, self.output):
            meter_row.addLayout(source.meter, 1)
        layout.addLayout(meter_row)
        mute_row = QHBoxLayout()
        self.mute_mic = QCheckBox()
        self.mute_output = QCheckBox()
        for widget in (self.mute_mic, self.mute_output):
            mute_row.addWidget(widget)
            widget.toggled.connect(self.change_recording_mute)
        mute_row.addStretch()
        layout.addLayout(mute_row)
        test_row = QHBoxLayout()
        self.refresh = button("", self.load_sources)
        self.probe = button("", lambda: self.begin(True))
        self.listen = [button("", lambda: self.play_probe(0)),
                       button("", lambda: self.play_probe(1))]
        for widget in (self.refresh, self.probe, *self.listen):
            test_row.addWidget(widget)
        test_row.addStretch()
        layout.addLayout(test_row)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        layout.addWidget(line)
        action_row = QHBoxLayout()
        self.record = button("", self.toggle)
        self.record.setObjectName("record")
        action_row.addWidget(self.record)
        self.clock = label("00:00:00")
        action_row.addWidget(self.clock)
        self.record_mode_label = label("")
        action_row.addWidget(self.record_mode_label)
        self.record_mode = QComboBox()
        for key in MODES:
            self.record_mode.addItem("", key)
        self.record_mode.setCurrentIndex(self.record_mode.findData(default_mode(self.settings)))
        self.record_mode.currentIndexChanged.connect(self.change_record_mode)
        action_row.addWidget(self.record_mode)
        action_row.addStretch()
        layout.addLayout(action_row)
        self.status = label("", "subtle")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        processing_row = QHBoxLayout()
        self.processing_status = label("", "subtle")
        self.processing_status.setTextFormat(Qt.TextFormat.PlainText)
        self.processing_status.setWordWrap(True)
        processing_row.addWidget(self.processing_status, 1)
        self.processing_cancel = button("", self.cancel_processing)
        self.processing_cancel.hide()
        processing_row.addWidget(self.processing_cancel)
        layout.addLayout(processing_row)
        self.processing_progress = QProgressBar()
        self.processing_progress.setRange(0, 100)
        self.processing_progress.hide()
        layout.addWidget(self.processing_progress)
        history_heading = QHBoxLayout()
        self.history_heading = label("", "section")
        history_heading.addWidget(self.history_heading)
        history_heading.addStretch()
        self.import_button = button("", self.import_audio)
        self.import_button.setIcon(QIcon.fromTheme("document-open"))
        history_heading.addWidget(self.import_button)
        self.import_project_button = button("", self.import_into_project)
        history_heading.addWidget(self.import_project_button)
        layout.addLayout(history_heading)
        self.history = RecordingTable(settings=self.settings)
        self.history.currentItemChanged.connect(self.controls)
        self.history.mode_changed.connect(self.change_history_mode)
        layout.addWidget(self.history, 1)
        history_row = QHBoxLayout()
        self.start_now = button("", self.start_selected_now)
        self.transcribe_button = button("", self.open_selected_transcript)
        self.rename = button("", self.rename_recording)
        self.delete_button = button("", self.delete_recording)
        for widget in (self.start_now, self.transcribe_button, self.rename, self.delete_button):
            history_row.addWidget(widget)
        history_row.addStretch()
        layout.addLayout(history_row)
        self.audio.meter.connect(self.collect_levels)
        self.audio.saved.connect(self.finished)
        self.audio.available.connect(self.controls)
        self.audio.problem.connect(self.problem)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(100)
        self.devices = QProcess(self)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("LC_ALL", "C")
        self.devices.setProcessEnvironment(environment)
        self.devices.readyReadStandardOutput.connect(self.device_events)
        self.devices.start("pactl", ["subscribe"])
        self.retranslate_ui()
        self.reload_history()
        self.load_sources()
        self.plan_timer = QTimer(self)
        self.plan_timer.timeout.connect(self.schedule_tick)
        self.plan_timer.start(1000)
        QTimer.singleShot(0, self.check_first_start_models)

    def retranslate_ui(self):
        """Refresh labels in place so recording and playback keep their state."""
        self.heading.setText(tr("Meeting aufnehmen"))
        self.folder_label.setText(tr("Projektordner"))
        self.title_label.setText(tr("Meetingtitel"))
        self.level_heading.setText(tr("Pegelvorschau für die gewählten Quellen."))
        self.history_heading.setText(tr("Aufnahmen im Projekt"))
        self.choose.setText(tr("Ordner wählen …"))
        self.refresh.setText(tr("Quellen aktualisieren"))
        self.probe.setText(tr("5 s Tonprobe"))
        self.listen[0].setText(tr("Mikro hören"))
        self.listen[1].setText(tr("Gespräch hören"))
        self.import_button.setText(tr("Audiodatei öffnen …"))
        self.import_project_button.setText(tr("Ins Projekt importieren …"))
        self.rename.setText(tr("Titel ändern …"))
        self.delete_button.setText(tr("Aufnahme löschen"))
        self.mute_mic.setText(tr("Mikrofon nicht aufnehmen"))
        self.mute_output.setText(tr("Gesprächston nicht aufnehmen"))
        for widget in (self.mute_mic, self.mute_output):
            widget.setToolTip(tr("Auch während der Aufnahme umschaltbar: Die Spur zeichnet Stille auf und bleibt zeitlich synchron. Pegelvorschau und Tonprobe zeigen weiterhin das Originalsignal."))
        self.record_mode_label.setText(tr("Danach:"))
        self.record_mode.setAccessibleName(tr("Verarbeitung nach der Aufnahme"))
        self.history.retranslate_ui()
        self.start_now.setText(tr("Jetzt starten"))
        self.processing_cancel.setText(tr("Abbrechen"))
        self.processing_progress.setAccessibleName(tr("Verarbeitungsfortschritt"))
        for index in range(self.record_mode.count()):
            self.record_mode.setItemText(index, tr(MODES[self.record_mode.itemData(index)]))
        self.update_processing_display()
        self.settings_button.setToolTip(tr("Einstellungen"))
        self.settings_button.setAccessibleName(tr("Einstellungen"))
        self.update_link.setText(tr("Neue Version verfügbar"))
        self.folder.setPlaceholderText(tr("Projektordner auswählen …"))
        self.title.setPlaceholderText(tr("Optional, z. B. Statusmeeting"))
        self.output.setToolTip(tr("Nimmt alle Programme auf, die über diesen Audioausgang spielen."))
        for source in (self.mic, self.output):
            source.retranslate_ui()
        self.controls()
        if self.available_update:
            self.update_link.setToolTip(tr("meeting2txt {version} von GitHub", version=self.available_update["version"]))
        update, arguments = self.update_status_message
        self.set_update_status(update, **arguments)
        message, arguments = self.status_message
        self.set_status(message, prefix=self.status_prefix, **arguments)
        if self.history.rowCount():
            self.reload_history(self.selected())
        if self.transcript_dialog:
            self.transcript_dialog.retranslate_ui()

    def set_status(self, template, *, prefix="", **values):
        self.status_message = template, values
        self.status_prefix = prefix
        self.status.setText(" ".join(filter(None, (tr(prefix), tr(template, **values)))))

    def set_update_status(self, template, **values):
        self.update_status_message = template, values
        self.update_status = tr(template, **values)
        self.update_state_changed.emit()

    def check_for_update(self):
        if self.update_check:
            return
        process = QProcess(self)
        self.update_check = process
        log.info(tr("Updateprüfung gestartet"))
        self.set_update_status("Suche nach neuer Version …")
        process.finished.connect(lambda code, _: self.update_checked(code))
        process.errorOccurred.connect(lambda error: self.update_checked(-1)
                                     if error == QProcess.ProcessError.FailedToStart else None)
        process.start(sys.executable, [str(Path(__file__).with_name("app_update.py")), "check", VERSION])

    def update_checked(self, code):
        process, self.update_check = self.update_check, None
        if process is None:
            return
        try:
            if code != 0:
                raise ValueError("Update-Prüfung fehlgeschlagen")
            output = bytes(process.readAllStandardOutput()).strip()
            self.available_update = json.loads(output) if output else None
            if self.available_update:
                version = self.available_update["version"]
                self.update_link.setToolTip(tr("meeting2txt {version} von GitHub", version=version))
                template, values = "Version {version} ist verfügbar.", {"version": version}
            else:
                template, values = "Version {version} ist aktuell.", {"version": VERSION}
            self.update_link.setVisible(bool(self.available_update))
        except (ValueError, KeyError, TypeError):
            template, values = "GitHub konnte nicht auf eine neue Version geprüft werden.", {}
        finally:
            log.info(tr("Updateprüfung beendet · Exit=%d · Update gefunden=%s"), code, bool(self.available_update))
            process.deleteLater()
        self.set_update_status(template, **values)

    def offer_update(self):
        if not self.available_update:
            return
        if self.session or (self.transcript_dialog and
                            (self.transcript_dialog.process or self.transcript_dialog.file_tasks)):
            self.set_status("Bitte Aufnahme oder Transkriptionsauftrag vor dem Update beenden.")
            return
        terminal = next(((path, flag) for name, flag in (
            ("x-terminal-emulator", "-e"), ("gnome-terminal", "--"),
            ("konsole", "-e"), ("xterm", "-e")) if (path := shutil.which(name))), None)
        update = self.available_update
        if not terminal:
            self.set_status("Kein Terminal gefunden. Das Update lässt sich auf GitHub herunterladen.")
            QDesktopServices.openUrl(QUrl(f"{REPO_URL}/archive/{update['commit']}.tar.gz"))
            return
        answer = QMessageBox.question(
            self, tr("meeting2txt aktualisieren"),
            tr("Version {version} von GitHub installieren? "
               "meeting2txt wird geschlossen und nach erfolgreicher Installation automatisch neu gestartet.",
               version=update["version"]),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            program, flag = terminal
            self.pending_update = (program, [flag, sys.executable,
                                   str(Path(__file__).with_name("app_update.py").resolve()),
                                   "install", update["commit"], update["version"]])
            if not self.close():
                self.pending_update = None

    def check_first_start_models(self):
        if self.settings.value("transcript/backend", "local", type=str) != "local":
            return
        if self.settings.value("models/base_prompt_shown", False, type=bool):
            return
        python = python_for_whisperx(self.settings)
        if not python or not python.is_file():
            return
        process = QProcess(self)
        self.startup_check = process
        environment = QProcessEnvironment.systemEnvironment()
        set_cache_environment(self.settings, environment)
        process.setProcessEnvironment(environment)
        process.finished.connect(lambda *_: self.first_start_models_checked(process))
        process.start(str(python), [str(Path(__file__).with_name("model_status.py"))])

    def first_start_models_checked(self, process):
        if process is not self.startup_check:
            return
        self.startup_check = None
        try:
            ready = json.loads(bytes(process.readAllStandardOutput()))["base"]["ready"]
        except (ValueError, KeyError, TypeError):
            ready = True
        process.deleteLater()
        if ready or self.closing or self.settings.value("transcript/backend", "local", type=str) != "local":
            return
        self.settings.setValue("models/base_prompt_shown", True)
        self.settings.sync()
        python = python_for_whisperx(self.settings)
        cache = configured_cache(self.settings) or default_cache()
        if BaseModelSetupDialog(python, self, cache_dir=cache).exec():
            self.set_status("Basismodelle sind bereit. Die lokale Transkription kann starten.")

    def pick_folder(self):
        directory = QFileDialog.getExistingDirectory(self, tr("Projektordner wählen"), self.folder.text())
        if directory:
            try:
                ensure_project(directory)
            except (OSError, ValueError) as error:
                self.set_status("{error}", error=error)
                return
            self.folder.setText(directory)
            self.settings.setValue("project", directory)
            self.reload_history()
            self.controls()

    def reload_history(self, selected=None):
        self.plan_rescan_at = 0
        self.register_plan_project()
        if self.history_probe:
            process = self.history_probe
            self.history_probe = None
            process.kill()
        self.history.clear_recordings()
        items = {}
        if self.folder.text():
            try:
                ensure_project(self.folder.text())
                for entry in recordings(Path(self.folder.text())):
                    self.plan_states[entry] = self.safe_plan(entry)
                    self.history.add_recording(entry, self.plan_states[entry])
                    if status := self.cached_results(entry):
                        self.history.update_results(entry, status)
                    items[(str(entry.folder), entry.stamp)] = entry
                    if entry == selected:
                        self.history.select_recording(entry)
            except (OSError, ValueError) as error:
                self.set_status("{error}", error=error)
        if self.history.currentRow() < 0:
            self.history.selectRow(0)
        self.update_processing_display()
        if items:
            process = QProcess(self)
            self.history_probe = process
            process.readyReadStandardOutput.connect(lambda: self.read_history_details(process, items))
            process.finished.connect(lambda *_: self.finish_history_details(process, items))
            process.errorOccurred.connect(lambda error: (
                self.finish_history_details(process, items)
                if error == QProcess.ProcessError.FailedToStart else None))
            process.start(sys.executable, [str(Path(__file__).with_name("recording.py")),
                                           self.folder.text()])

    def read_history_details(self, process, items):
        if process is not self.history_probe:
            return
        while process.canReadLine():
            folder, stamp, details = json.loads(bytes(process.readLine()))
            if entry := items.get((folder, stamp)):
                if "results" in details and not self.remember_results(entry, details["results"]):
                    details.pop("results")
                self.history.update_details(entry, details)

    def finish_history_details(self, process, items):
        if process is self.history_probe:
            self.read_history_details(process, items)
            self.history_probe = None
        process.deleteLater()

    def selected(self):
        return self.history.selected_recording()

    def import_audio(self):
        filename, _ = QFileDialog.getOpenFileName(
            self, tr("Audiodatei öffnen"), self.settings.value("transcript/import_dir", self.folder.text()),
            tr("Audio (*.flac *.wav *.ogg *.opus *.mp3 *.FLAC *.WAV *.OGG *.OPUS *.MP3);;Alle Dateien (*)"))
        if not filename:
            return
        path = Path(filename)
        if not path.is_file() or path.suffix.lower() not in AUDIO_EXTENSIONS:
            self.set_status("Bitte eine vorhandene FLAC-, WAV-, OGG-, MP3- oder Opus-Datei wählen.")
            return
        self.settings.setValue("transcript/import_dir", str(path.parent))
        self.open_transcript(path)

    def import_into_project(self):
        log.info(tr("Projektimport angefordert"))
        if not self.folder.text():
            self.set_status("Bitte zuerst einen Projektordner wählen.")
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, tr("Audiodatei ins Projekt importieren"),
            self.settings.value("transcript/import_dir", self.folder.text()),
            "Audio (*.flac *.wav *.ogg *.opus *.mp3 *.FLAC *.WAV *.OGG *.OPUS *.MP3)")
        if not filename:
            return
        source = Path(filename)
        self.settings.setValue("transcript/import_dir", str(source.parent))
        title, accepted = QInputDialog.getText(self, tr("Meetingtitel"), tr("Titel für die importierte Aufnahme:"),
                                               text=source.stem)
        if not accepted:
            return
        try:
            entry = Recording.import_file(self.folder.text(), source, title)
            self.plan_states[entry] = choose_mode(entry, default_mode(self.settings))
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            self.set_status("Import fehlgeschlagen: {error}", error=error)
            return
        self.reload_history(entry)
        self.set_status("Importiert: {name}", name=entry.folder.name)
        QTimer.singleShot(0, self.schedule_tick)

    def open_selected_transcript(self):
        if self.transcript_dialog and self.transcript_dialog.process:
            self.open_transcript(self.transcript_dialog.source)
        elif recording := self.selected():
            self.open_transcript(recording)

    def open_transcript(self, source, *, show=True):
        log.info(tr("Transkriptfenster angefordert · Projektaufnahme=%s"), isinstance(source, Recording))
        active = self.transcript_dialog
        if active and (active.source == source or active.process):
            if show:
                active.showNormal()
                active.raise_()
                active.activateWindow()
            return active
        if active:
            active.close()
        dialog = TranscriptDialog(source, self.settings, self)
        self.transcript_dialog = dialog
        dialog.busy_changed.connect(self.controls)
        dialog.progress_changed.connect(self.update_processing_display)
        dialog.job_started.connect(lambda: self.processing_started(dialog))
        dialog.job_completed.connect(lambda state: self.processing_finished(dialog, state))
        dialog.finished.connect(lambda _: self.transcript_closed(dialog))
        if show:
            dialog.show()
        self.controls()
        return dialog

    def transcript_closed(self, dialog):
        if dialog is self.lock_owner:
            self.processing_finished(dialog, "cancelled")
        if dialog is self.transcript_dialog:
            self.transcript_dialog = None
            self.controls()

    def show_settings_menu(self):
        log.info(tr("Einstellungen geöffnet"))
        dialog = SettingsDialog(self.settings, self, update_window=self)
        if dialog.exec():
            if not self.session:
                self.record_mode.setCurrentIndex(self.record_mode.findData(default_mode(self.settings)))
            self.plan_rescan_at = 0
            self.update_processing_display()
            apply_theme(self.settings)
            for source in (self.mic, self.output):
                source.appearance = theme_name(self.settings)
                source.bar_color = None
                source.display(source.peak)
            if self.transcript_dialog:
                self.transcript_dialog.update_speaker_choices()
                self.transcript_dialog.controls()
        if self.transcript_dialog and (dialog.result() or dialog.model_setup_done or dialog.models_changed):
            self.transcript_dialog.check_models()

    def load_sources(self):
        log.info(tr("Audioquellen werden abgefragt"))
        try:
            mics, outputs, mic, monitor = sources()
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
            self.audio.close_capture()
            log.warning(tr("Audioquellen nicht verfügbar · %s"), type(error).__name__)
            self.set_status("Audioquellen nicht verfügbar. {error}", error=error)
            self.controls()
            return
        log.info(tr("Audioquellen gefunden · Mikrofone=%d · Ausgänge=%d"), len(mics), len(outputs))
        self.mic.populate(mics, mic)
        self.output.populate(outputs, monitor)
        self.preview()

    def device_events(self):
        removed = False
        while self.devices.canReadLine():
            event = bytes(self.devices.readLine())
            if b"'remove' on source #" in event or b"'remove' on sink #" in event:
                removed = True
        if not removed:
            return
        try:
            mics, outputs, _, _ = sources()
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
            mics, outputs = {}, {}
        if self.mic.combo.currentData() not in mics or self.output.combo.currentData() not in outputs:
            self.audio.close_capture()
            self.audio.stop()
            self.problem("Gewählte Audioquelle getrennt. Bitte Quellen aktualisieren.")

    def preview(self):
        self.probe_paths = None
        self.stop_playback()
        mic, monitor = self.mic.combo.currentData(), self.output.combo.currentData()
        if mic and monitor:
            self.audio.start_preview(mic, monitor)
        else:
            self.audio.close_capture()
            self.set_status("Mikrofon oder Audioausgang fehlt. Bitte Quellen aktualisieren.")
        self.controls()

    def collect_levels(self, mic, out):
        for source, peak in ((self.mic, mic), (self.output, out)):
            source.peak = max(source.peak, peak)

    def tick(self):
        for source in (self.mic, self.output):
            source.display(source.peak)
            source.peak = -60
        if self.audio.writing:
            seconds = self.audio.frames // RATE
            self.clock.setText(f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}")
            if self.testing and seconds >= 5:
                self.stop_recording()

    def change_recording_mute(self, *_):
        if self.session and not self.testing and self.audio.writing:
            self.audio.set_muted(self.mute_mic.isChecked(), self.mute_output.isChecked())
        self.controls()

    def controls(self, *_):
        busy = self.session is not None
        for widget in (self.choose, self.title, self.refresh, self.mic.combo, self.output.combo):
            widget.setEnabled(not busy)
        for widget in (self.mute_mic, self.mute_output):
            widget.setEnabled(not busy or (self.audio.writing and not self.testing))
        self.record.setText(tr("Stopp") if busy else tr("Aufnahme starten"))
        role = "recordActive" if busy else "record"
        if self.record.objectName() != role:
            self.record.setObjectName(role)
            self.record.style().unpolish(self.record)
            self.record.style().polish(self.record)
            self.record.update()
        self.record.setEnabled(self.audio.writing if busy else self.audio.ready and bool(self.folder.text()))
        self.probe.setEnabled(not busy and self.audio.ready)
        for widget in self.listen:
            widget.setEnabled(not busy and bool(self.probe_paths))
        dialog = self.transcript_dialog
        working = dialog is not None and (dialog.process is not None or dialog is self.lock_owner)
        selected = self.selected()
        editable = not busy and selected is not None and not (working and dialog.source == selected)
        self.rename.setEnabled(editable)
        self.delete_button.setEnabled(editable)
        self.transcribe_button.setText(tr("Laufenden Auftrag anzeigen") if working else tr("Anhören / Transkribieren …"))
        self.transcribe_button.setEnabled(working or bool(self.selected()))
        self.import_button.setEnabled(not working)
        self.record_mode.setEnabled(not self.testing or not busy)
        self.start_now.setEnabled(selected is not None and not working and not busy)

    def safe_plan(self, source):
        try:
            return read_plan(source)
        except (OSError, ValueError):
            return {"mode": "manual", "state": "error"}

    def cached_results(self, source):
        status = self.result_states.get(source)
        try:
            return status if status and status.get("stamp") == result_stamp(source) else None
        except (OSError, ValueError):
            return None

    def remember_results(self, source, status):
        try:
            if status.get("stamp") != result_stamp(source):
                return False
        except (OSError, ValueError):
            return False
        self.result_states[source] = status
        self.history.update_results(source, status)
        return True

    def check_results(self, source):
        if self.plan_check is not None:
            return
        process = QProcess(self)
        self.plan_check = process
        process.finished.connect(lambda code, *_: self.results_checked(process, source, code))
        process.errorOccurred.connect(lambda error: self.results_checked(process, source, -1)
                                      if error == QProcess.ProcessError.FailedToStart else None)
        process.start(sys.executable, [str(Path(__file__).with_name("result_status.py")), request_for(source)])

    def results_checked(self, process, source, code):
        if process is not self.plan_check:
            return
        self.plan_check = None
        try:
            if code:
                raise ValueError
            status = json.loads(bytes(process.readAllStandardOutput()))
            self.remember_results(source, status)
        except (ValueError, TypeError, OSError):
            self.plan_failed_sources.add(source)
            self.set_status("Vorhandene Ergebnisse konnten nicht geprüft werden.")
        process.deleteLater()
        self.plan_rescan_at = 0

    def wants_speakers(self):
        backend = self.settings.value("transcript/backend", "local", type=str)
        return (backend in ("local", "openai") and (
            self.settings.value("plan/speakers", False, type=bool) or
            backend == "openai" and is_diarization_model(selected_openai_model(self.settings))))

    def plan_due(self, value, now=None):
        # A saved 'done' flag does not prove that the currently requested results still exist.
        effective = {**value, "state": "pending"} if value["state"] == "done" else value
        return due(effective, self.settings, now)

    def refresh_plan_rows(self):
        for entry in self.history.rows:
            self.history.update_plan(entry, self.plan_states.get(entry, {"mode": "manual", "state": "idle"}))
        self.controls()

    def register_plan_project(self):
        if not self.folder.text():
            return
        roots = self.settings.value("plan/projects", [], type=list)
        current = str(Path(self.folder.text()).absolute())
        if current not in roots:
            self.settings.setValue("plan/projects", [*roots, current])
            self.settings.sync()

    def change_record_mode(self):
        if self.session and not self.testing:
            try:
                update_plan(self.session, mode=self.record_mode.currentData(), state="idle")
            except (OSError, ValueError):
                self.set_status("Der Verarbeitungsplan konnte nicht gespeichert werden.")

    def change_history_mode(self, source, mode):
        if source is not None:
            try:
                if source == self.active_plan:
                    value = update_plan(source, mode=mode)
                else:
                    value = choose_mode(source, mode)
                self.plan_states[source] = value
                self.plan_failed_sources.discard(source)
                self.plan_rescan_at = 0
                self.refresh_plan_rows()
                QTimer.singleShot(0, self.schedule_tick)
            except (OSError, ValueError):
                self.refresh_plan_rows()
                self.set_status("Der Verarbeitungsplan konnte nicht gespeichert werden.")

    def start_selected_now(self):
        if source := self.selected():
            try:
                self.plan_states[source] = update_plan(source, mode="immediate", state="pending")
                self.plan_failed_sources.discard(source)
                self.plan_rescan_at = 0
                self.refresh_plan_rows()
                self.schedule_tick()
            except (OSError, ValueError):
                self.set_status("Der Verarbeitungsplan konnte nicht gespeichert werden.")

    def acquire_processing(self, dialog):
        if self.processing_lock.isLocked():
            return self.lock_owner is dialog
        try:
            Path(self.settings.fileName()).parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        if not self.processing_lock.tryLock(0):
            return False
        self.lock_owner = dialog
        return True

    def processing_started(self, dialog):
        if isinstance(dialog.source, Recording):
            self.active_plan = dialog.source
            try:
                self.plan_states[dialog.source] = update_plan(dialog.source, state="running")
            except (OSError, ValueError):
                self.plan_failed_sources.add(dialog.source)
        self.refresh_plan_rows()
        self.update_processing_display()

    def processing_finished(self, dialog, state):
        if dialog is not self.lock_owner:
            return
        hidden = not dialog.isVisible()
        source = dialog.source
        if isinstance(source, Recording):
            self.result_states.pop(source, None)
            try:
                changes = {"state": state}
                if state == "cancelled":
                    changes["mode"] = "manual"
                self.plan_states[source] = update_plan(source, **changes)
            except (OSError, ValueError):
                self.plan_failed_sources.add(source)
                self.set_status("Der Verarbeitungsplan konnte nicht gespeichert werden.")
        self.last_processing = state
        self.active_plan = self.pending_automatic = self.lock_owner = None
        if hidden and self.transcript_dialog is dialog:
            self.transcript_dialog = None
        self.processing_lock.unlock()
        self.plan_rescan_at = 0
        self.reload_history(self.selected())
        self.refresh_plan_rows()
        self.update_processing_display()
        if hidden:
            QTimer.singleShot(0, dialog, dialog.close)

    def cancel_processing(self):
        dialog = self.lock_owner
        if dialog is None:
            return
        if dialog.process:
            dialog.cancel()
            self.update_processing_display()
        else:
            dialog.cancelled = True
            dialog.show_status("Auftrag abgebrochen.")
            self.processing_finished(dialog, "cancelled")

    def update_processing_display(self):
        dialog = self.lock_owner
        if dialog is not None:
            source = dialog.source
            title = (source.title or source.stamp) if isinstance(source, Recording) else source.name
            phase = dialog.progress_phase or "Vorbereitung"
            phase = render_message(phase) if isinstance(phase, dict) else tr(phase)
            value = max(0, dialog.progress_bar.value())
            if dialog.cancelled:
                phase = tr("Auftrag wird beendet …")
            self.history.update_progress(source, value, phase)
            self.processing_status.setText(tr("{title} · {phase}", title=title, phase=phase))
            self.processing_progress.setValue(value)
            self.processing_progress.setFormat(phase + " · %p %")
            self.processing_progress.show()
            self.processing_cancel.setVisible(True)
            self.processing_cancel.setEnabled(not dialog.cancelled)
            return
        self.history.update_progress()
        self.processing_progress.hide()
        self.processing_cancel.hide()
        now = datetime.now().astimezone()
        if window := current_window(self.settings, now):
            message = tr("Zeitplan aktiv bis {time}", time=window[1].strftime("%H:%M"))
        elif window := next_window(self.settings, now):
            message = tr("Nächster Start: {time}", time=window[0].strftime("%d.%m. %H:%M"))
        else:
            message = tr("Zeitplan pausiert")
        states = {"done": "Fertig", "cancelled": "Abgebrochen", "error": "Fehler"}
        if self.last_processing in states:
            message = tr(states[self.last_processing]) + " · " + message
        self.processing_status.setText(message)

    def schedule_tick(self, now=None):
        self.update_processing_display()
        if self.closing:
            return
        if dialog := self.pending_automatic:
            if dialog.file_tasks:
                return
            self.pending_automatic = None
            value = self.safe_plan(dialog.source)
            if not self.plan_due(value, now):
                self.processing_finished(dialog, "idle" if value["mode"] == "manual" else "pending")
                return
            speakers = self.wants_speakers()
            dialog.speakers.setChecked(speakers)
            if speakers in dialog.results:
                self.processing_finished(dialog, "done")
            elif not dialog.run(automatic=True):
                self.set_status("Automatischer Auftrag konnte nicht starten. {detail}", detail=dialog.job_status.text())
                self.processing_finished(dialog, "error")
            return
        dialog = self.transcript_dialog
        if (self.session or self.lock_owner is not None or QApplication.activeModalWidget()
                or dialog and (dialog.process or dialog.file_tasks)):
            return
        if self.plan_check is not None:
            return
        if time.monotonic() >= self.plan_rescan_at:
            self.plan_rescan_at = time.monotonic() + 15
            candidates = []
            roots = self.settings.value("plan/projects", [], type=list)
            seen = set()
            for root in roots:
                project = Path(root)
                try:
                    canonical = project.resolve()
                    if canonical in seen:
                        continue
                    seen.add(canonical)
                    for entry in recordings(project):
                        value = self.safe_plan(entry)
                        self.plan_states[entry] = value
                        if (entry not in self.plan_failed_sources and value["mode"] != "manual"
                                and value["state"] in {"pending", "running", "done"}):
                            status = self.cached_results(entry)
                            if value["state"] != "done" or status is None or not complete(status, speakers=self.wants_speakers()):
                                candidates.append(entry)
                except (OSError, ValueError):
                    continue
            self.plan_candidates = sorted(candidates, key=lambda source: (
                self.plan_states[source]["mode"] != "immediate", source.folder.parent.name, source.stamp))
            self.refresh_plan_rows()
        for entry in self.plan_candidates:
            if not self.plan_due(self.plan_states[entry], now):
                continue
            status = self.cached_results(entry)
            if status is None:
                self.check_results(entry)
                return
            if not self.acquire_processing(None):
                return
            try:
                # Re-read under the application lock; another instance may have finished it.
                value = read_plan(entry)
                if not self.plan_due(value, now):
                    self.processing_lock.unlock()
                    self.plan_rescan_at = 0
                    continue
                if complete(status, speakers=self.wants_speakers()):
                    self.plan_states[entry] = update_plan(entry, state="done")
                    self.processing_lock.unlock()
                    self.plan_rescan_at = 0
                    self.refresh_plan_rows()
                    continue
                self.plan_states[entry] = update_plan(entry, state="running")
                self.active_plan = entry
                job = self.open_transcript(entry, show=False)
                self.lock_owner = self.pending_automatic = job
                self.refresh_plan_rows()
                self.update_processing_display()
            except (OSError, ValueError, RuntimeError) as error:
                self.active_plan = self.pending_automatic = self.lock_owner = None
                self.processing_lock.unlock()
                self.plan_failed_sources.add(entry)
                try:
                    self.plan_states[entry] = update_plan(entry, state="error")
                except (OSError, ValueError):
                    pass
                self.set_status("Automatischer Auftrag konnte nicht starten. {detail}", detail=error)
            return

    def toggle(self):
        if self.session:
            self.stop_recording()
        else:
            self.begin(False)

    def begin(self, probe):
        log.info(tr("Aufnahme angefordert · Tonprobe=%s"), probe)
        self.stop_playback()
        entry = None
        try:
            if probe:
                self.probe_paths = None
                entry = Recording(Path(self.temp.name), "Probe", "")
            else:
                fmt = selected_format(self.settings)
                entry = Recording.create(Path(self.folder.text()), self.title.text(),
                                         fmt, selected_quality(self.settings, fmt))
                update_plan(entry, mode=self.record_mode.currentData(), state="idle")
            muted = (False, False) if probe else (self.mute_mic.isChecked(), self.mute_output.isChecked())
            self.audio.start(entry.paths, entry.tracks, entry.format, entry.metadata["quality"], muted=muted)
        except (OSError, RuntimeError, ValueError) as error:
            if entry and not probe:
                for path in entry.paths:
                    if path.exists() and not path.stat().st_size:
                        path.unlink()
            self.set_status("{error}", error=error)
            self.controls()
            return
        self.session, self.testing = entry, probe
        self.capture_error = ""
        self.clock.setText("00:00:00")
        if probe:
            self.set_status("Tonprobe läuft …")
        else:
            self.set_status("Aufnahme läuft in {folder}", folder=entry.folder)
        self.controls()

    def stop_recording(self):
        self.audio.stop()
        self.set_status("Audiodateien werden abgeschlossen …")
        self.controls()

    def problem(self, message):
        self.capture_error = message
        self.set_status(message)
        self.controls()

    def finished(self, ok, detail):
        log.log(20 if ok else 40, tr("Aufnahme abgeschlossen · Erfolg=%s"), ok)
        entry, self.session = self.session, None
        valid = ok and all(p.is_file() and p.stat().st_size for p in entry.paths)
        if valid and self.testing:
            self.probe_paths = entry.paths
            message, values = "Tonprobe bereit. Beide Spuren lassen sich einzeln anhören.", {}
        elif valid:
            message, values = "Gespeichert in {folder}", {"folder": entry.folder}
            try:
                self.plan_states[entry] = choose_mode(entry, read_plan(entry)["mode"])
            except (OSError, ValueError):
                message, values = "Aufnahme gespeichert. Der Verarbeitungsplan konnte nicht gespeichert werden.", {}
        else:
            message, values = "Aufnahme unvollständig. {detail}", {"detail": detail or entry.folder}
            if not self.testing:
                try:
                    update_plan(entry, mode="manual", state="error")
                except (OSError, ValueError):
                    pass
        if not self.testing:
            self.reload_history(entry)
            self.record_mode.setCurrentIndex(self.record_mode.findData(default_mode(self.settings)))
        self.set_status(message, prefix=self.capture_error, **values)
        self.controls()
        if self.closing:
            self.close()
        elif valid and not self.testing:
            QTimer.singleShot(0, self.schedule_tick)

    def stop_playback(self):
        if self.player.state() != QProcess.ProcessState.NotRunning:
            self.player.kill()
            self.player.waitForFinished(1000)

    def play_probe(self, index):
        if self.probe_paths:
            self.play(self.probe_paths[index])

    def play(self, path):
        self.stop_playback()
        self.player.start("ffplay", ["-loglevel", "error", "-nodisp", "-autoexit", str(path)])
        self.set_status("Wiedergabe · {name}", name=path.name)
        self.controls()

    def playback_finished(self, code, state):
        log.info(tr("Wiedergabe beendet · Exit=%d · Status=%s"), code, state.name)
        if code and state == QProcess.ExitStatus.NormalExit:
            self.set_status("{error}", error=bytes(self.player.readAllStandardError()).decode(errors="replace"))
        else:
            self.set_status("Wiedergabe beendet.")
        self.controls()

    def rename_recording(self):
        entry = self.selected()
        if entry:
            title, accepted = QInputDialog.getText(self, tr("Aufnahme umbenennen"), tr("Meetingtitel"), text=entry.title)
            if accepted:
                self.stop_playback()
                try:
                    renamed = entry.renamed(title)
                    if self.transcript_dialog and self.transcript_dialog.source == entry:
                        self.transcript_dialog.close()
                    self.reload_history(renamed)
                except OSError as error:
                    self.set_status("Umbenennen fehlgeschlagen. {error}", error=error)

    def delete_recording(self):
        entry = self.selected()
        if entry is None or self.session is not None:
            return
        project = Path(self.folder.text())
        dialog = self.transcript_dialog
        if dialog and dialog.source == entry and (dialog.process or dialog.file_tasks):
            self.set_status("Bitte warten, bis der Auftrag für diese Aufnahme beendet ist.")
            return

        confirmation = QMessageBox(self)
        confirmation.setWindowTitle(tr("Aufnahme endgültig löschen?"))
        confirmation.setTextFormat(Qt.TextFormat.PlainText)
        confirmation.setText(tr("„{name}“ endgültig löschen?", name=entry.stem))
        details = (tr("Der gesamte Aufnahmeordner mit Audiospuren, Transkripten und Exporten wird gelöscht.")
                   if entry.folder.name == entry.stem else
                   tr("Die Audiospuren und zugehörigen Transkriptdateien werden gelöscht."))
        confirmation.setInformativeText(details)
        delete = confirmation.addButton(tr("Endgültig löschen"), QMessageBox.ButtonRole.DestructiveRole)
        cancel = confirmation.addButton(QMessageBox.StandardButton.Cancel)
        confirmation.setDefaultButton(cancel)
        confirmation.setEscapeButton(cancel)
        confirmation.exec()
        if confirmation.clickedButton() != delete:
            return

        if self.transcript_dialog is dialog and dialog and dialog.source == entry and not dialog.close():
            return
        self.stop_playback()
        try:
            entry.delete(project)
        except (OSError, ValueError) as error:
            log.error(tr("Aufnahme löschen fehlgeschlagen · %s"), type(error).__name__)
            self.reload_history()
            self.set_status("Löschen fehlgeschlagen. {error}", error=error)
            return
        self.reload_history()
        log.info(tr("Aufnahme gelöscht"))
        self.set_status("Aufnahme gelöscht · {name}", name=entry.stem)

    def closeEvent(self, event):
        self.closing = True
        if self.plan_check is not None:
            process, self.plan_check = self.plan_check, None
            process.kill()
            process.waitForFinished(1000)
            process.deleteLater()
        if self.startup_check:
            process = self.startup_check
            self.startup_check = None
            process.finished.disconnect()
            process.kill()
            process.waitForFinished(1500)
            process.deleteLater()
        if self.transcript_dialog and not self.transcript_dialog.close():
            self.closing = False
            event.ignore()
            return
        if self.session:
            self.closing = True
            self.stop_recording()
            event.ignore()
            return
        if self.update_check:
            process, self.update_check = self.update_check, None
            process.finished.disconnect()
            process.kill()
            process.waitForFinished(1000)
            process.deleteLater()
        if self.history_probe:
            process = self.history_probe
            self.history_probe = None
            process.kill()
            process.waitForFinished(1000)
        self.stop_playback()
        self.plan_timer.stop()
        self.processing_lock.unlock()
        self.settings.sync()
        self.audio.close_capture()
        self.devices.kill()
        self.devices.waitForFinished(1000)
        self.temp.cleanup()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("meeting2txt")
    app.setDesktopFileName("io.github.g3orgs.meeting2txt")
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("meeting2txt.svg"))))
    app.setStyle("Fusion")
    app.setFont(QFont("Noto Sans", 10))
    settings = QSettings("meeting2txt", "recorder")
    set_language(settings.value("language", "de"))
    session_log.start(VERSION)
    apply_theme(settings, app)
    missing = [cmd for cmd in ("ffmpeg", "ffplay", "pactl") if not shutil.which(cmd)]
    if missing:
        log.error(tr("Start nicht möglich · fehlende Programme=%s"), ", ".join(missing))
        QMessageBox.critical(None, "meeting2txt", tr("Bitte installieren: {programs}", programs=", ".join(missing)))
        return 1
    window = Window()
    window.show()
    QTimer.singleShot(0, window.check_for_update)
    log.info(tr("Hauptfenster bereit · Ereignisschleife startet"))
    result = app.exec()
    log.info(tr("Ereignisschleife beendet · Exit=%d"), result)
    if window.pending_update:
        log.info(tr("Updateinstallation wird gestartet"))
        started, _ = QProcess.startDetached(*window.pending_update)
        if not started:
            QMessageBox.critical(None, tr("Update fehlgeschlagen"), tr("Das Terminal konnte nicht gestartet werden."))
            return 1
    return result


if __name__ == "__main__":
    sys.exit(main())
