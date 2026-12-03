"""meeting2txt desktop recorder. Start with bash start.sh."""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, QSettings, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QIcon
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel,
    QLayout, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QProgressBar, QScrollArea, QToolButton, QVBoxLayout, QWidget,
)
from cyber_button import CyberButton as QPushButton

from i18n import set_language, tr
import session_log
from audio import Audio, RATE, sources
from app_update import REPO_URL
from recording import Recording, recordings
from project_file import ensure_project
from audio_formats import selected_format, selected_quality
from transcribe_worker import AUDIO_EXTENSIONS
from transcription_ui import TranscriptDialog
from transcription_ui import python_for_whisperx
from settings_dialog import SettingsDialog
from speaker_names import VERSION
from app_theme import apply_theme, COLORS, theme_name
from base_model_setup_dialog import BaseModelSetupDialog
from model_cache import configured_cache, default_cache, set_cache_environment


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
        self.resize(740, min(760, max(600, available.height() - 80)) if available else 760)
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
        self.audio = Audio(self)
        self.player = QProcess(self)
        self.player.setStandardOutputFile(QProcess.nullDevice())
        self.player.finished.connect(self.playback_finished)
        self.player.errorOccurred.connect(lambda _: self.set_status("Abspielen fehlgeschlagen."))
        body = QWidget()
        body.setObjectName("recorderWindow")
        self.setCentralWidget(body)
        layout = QVBoxLayout(body)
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
            widget.toggled.connect(self.controls)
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
        action_row.addStretch()
        layout.addLayout(action_row)
        self.status = label("", "subtle")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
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
        self.history = QListWidget()
        self.history.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.history.setMinimumHeight(75)
        self.history.currentItemChanged.connect(self.controls)
        layout.addWidget(self.history, 1)
        history_row = QHBoxLayout()
        self.transcribe_button = button("", self.open_selected_transcript)
        self.rename = button("", self.rename_recording)
        self.delete_button = button("", self.delete_recording)
        for widget in (self.transcribe_button, self.rename, self.delete_button):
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
        if self.history.count():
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
        if self.history_probe:
            process = self.history_probe
            self.history_probe = None
            process.kill()
        self.history.clear()
        items = {}
        if self.folder.text():
            try:
                ensure_project(self.folder.text())
                for entry in recordings(Path(self.folder.text())):
                    day = entry.folder.parent.name if entry.folder.name == entry.stem else entry.folder.name
                    item = QListWidgetItem(f"{day}   {entry.stamp[:8].replace('-', ':')}    "
                                           + (entry.title or tr("Ohne Titel")))
                    item.setData(Qt.ItemDataRole.UserRole, entry)
                    item.setToolTip(str(entry.paths[0].parent))
                    self.history.addItem(item)
                    items[(str(entry.folder), entry.stamp)] = item
                    if entry == selected:
                        self.history.setCurrentItem(item)
            except (OSError, ValueError) as error:
                self.set_status("{error}", error=error)
        if self.history.currentRow() < 0:
            self.history.setCurrentRow(0)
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
            if item := items.get((folder, stamp)):
                item.setText(f"{item.text()}    ·    {details}")
                item.setToolTip(f"{item.text()}\n{folder}")

    def finish_history_details(self, process, items):
        if process is self.history_probe:
            self.read_history_details(process, items)
            self.history_probe = None
        process.deleteLater()

    def selected(self):
        item = self.history.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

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
        except (OSError, ValueError, subprocess.CalledProcessError) as error:
            self.set_status("Import fehlgeschlagen: {error}", error=error)
            return
        self.reload_history(entry)
        self.set_status("Importiert: {name}", name=entry.folder.name)

    def open_selected_transcript(self):
        if self.transcript_dialog and self.transcript_dialog.process:
            self.open_transcript(self.transcript_dialog.source)
        elif recording := self.selected():
            self.open_transcript(recording)

    def open_transcript(self, source):
        log.info(tr("Transkriptfenster angefordert · Projektaufnahme=%s"), isinstance(source, Recording))
        active = self.transcript_dialog
        if active and (active.source == source or active.process):
            active.showNormal()
            active.raise_()
            active.activateWindow()
            return
        if active:
            active.close()
        dialog = TranscriptDialog(source, self.settings, self)
        self.transcript_dialog = dialog
        dialog.busy_changed.connect(self.controls)
        dialog.finished.connect(lambda _: self.transcript_closed(dialog))
        dialog.show()
        self.controls()

    def transcript_closed(self, dialog):
        if dialog is self.transcript_dialog:
            self.transcript_dialog = None
            self.controls()

    def show_settings_menu(self):
        log.info(tr("Einstellungen geöffnet"))
        dialog = SettingsDialog(self.settings, self, update_window=self)
        if dialog.exec():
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

    def controls(self, *_):
        busy = self.session is not None
        for widget in (self.choose, self.title, self.refresh, self.mic.combo, self.output.combo,
                       self.mute_mic, self.mute_output):
            widget.setEnabled(not busy)
        self.record.setText(tr("Stopp") if busy else tr("Aufnahme starten"))
        role = "recordActive" if busy else "record"
        if self.record.objectName() != role:
            self.record.setObjectName(role)
            self.record.style().unpolish(self.record)
            self.record.style().polish(self.record)
            self.record.update()
        self.record.setEnabled(self.audio.writing if busy else self.audio.ready and bool(self.folder.text())
                               and not (self.mute_mic.isChecked() and self.mute_output.isChecked()))
        self.probe.setEnabled(not busy and self.audio.ready)
        for widget in self.listen:
            widget.setEnabled(not busy and bool(self.probe_paths))
        dialog = self.transcript_dialog
        working = dialog is not None and dialog.process is not None
        selected = self.selected()
        editable = not busy and selected is not None and not (working and dialog.source == selected)
        self.rename.setEnabled(editable)
        self.delete_button.setEnabled(editable)
        self.transcribe_button.setText(tr("Laufenden Auftrag anzeigen") if working else tr("Anhören / Transkribieren …"))
        self.transcribe_button.setEnabled(working or bool(self.selected()))
        self.import_button.setEnabled(not working)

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
                tracks = tuple(track for track, muted in (
                    ("Mikro", self.mute_mic.isChecked()), ("Gespräch", self.mute_output.isChecked()))
                    if not muted)
                entry = Recording.create(Path(self.folder.text()), self.title.text(),
                                         fmt, selected_quality(self.settings, fmt), tracks)
            self.audio.start(entry.paths, entry.tracks, entry.format, entry.metadata["quality"])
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
        else:
            message, values = "Aufnahme unvollständig. {detail}", {"detail": detail or entry.folder}
        if not self.testing:
            self.reload_history(entry)
        self.set_status(message, prefix=self.capture_error, **values)
        self.controls()
        if self.closing:
            self.close()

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
        if self.startup_check:
            process = self.startup_check
            self.startup_check = None
            process.finished.disconnect()
            process.kill()
            process.waitForFinished(1500)
            process.deleteLater()
        if self.transcript_dialog and not self.transcript_dialog.close():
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
