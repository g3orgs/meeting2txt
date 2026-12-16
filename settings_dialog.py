"""Recorder settings with an ordered list of reusable speaker names."""
import os
import json
import sys
from shlex import quote
from pathlib import Path
from PySide6.QtCore import QProcess, Qt, QTime, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QTextDocument
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QMessageBox, QScrollArea, QStackedWidget, QTableWidget, QTableWidgetItem,
    QCheckBox, QPlainTextEdit, QRadioButton, QTabWidget, QTextBrowser, QTimeEdit, QVBoxLayout, QWidget,
)
from cyber_button import CyberButton as QPushButton

import session_log
from i18n import available_languages, format_number, get_language, set_language, tr
from speaker_names import VERSION, save_names, saved_names
from api_credentials import save_api_key, saved_api_key
from audio_formats import FORMATS, selected_format, selected_quality
from app_theme import apply_theme, theme_name
from speaker_setup_dialog import SpeakerSetupDialog
from base_model_setup_dialog import BaseModelSetupDialog, RedactionModelSetupDialog
from model_cache import configured_cache, default_cache, delete_model
from app_update import REPO_URL
from text_processing_dialog import TextOptions
from prompt_profiles_dialog import ProfileManagerDialog
from remote_transcription import (DEFAULT_SERVER_MODEL, OPENAI_MODELS, OPENAI_SPEAKER_MODEL, endpoint,
                                  is_diarization_model, selected_openai_model, selected_speaker_model, validate_model)
from processing_plan import MODES, WEEKDAYS, default_mode, schedule
from performance_settings import PerformanceSettings
log = session_log.component("modelle.cache")

MODEL_LABELS = {"base": "Sprachmodell", "alignment": "Zeitstempelmodell (Deutsch)",
                "speaker": "Sprechermodell", "redaction": "Bereinigungsmodell (Qwen)"}


def storage_label(used):
    divisor, unit = (1_000_000_000, "GB") if used >= 1_000_000_000 else (1_000_000, "MB")
    return format_number(used / divisor, 2) + f" {unit}"


class SettingsDialog(QDialog):
    def __init__(self, settings, parent=None, section="Aufnahme", *, update_window=None):
        super().__init__(parent)
        self.settings = settings
        self.update_window = update_window
        self.model_setup_done = False
        self.models_changed = False
        self.model_scan = None
        self.setWindowTitle(tr("Einstellungen · meeting2txt"))
        self.resize(720, 630)
        root = QVBoxLayout(self)
        content = QHBoxLayout()
        root.addLayout(content, 1)

        self.sections = QListWidget()
        self.sections.setFixedWidth(150)
        content.addWidget(self.sections)
        self.pages = QStackedWidget()
        content.addWidget(self.pages, 1)
        sections = (
            ("Aufnahme", self.audio_page), ("Sprecher", self.speaker_page),
            ("Modelle", self.models_page), ("Transkription", self.transcription_page),
            ("Leistung", self.performance_page),
            ("Zeitplan", self.plan_page),
            ("Nacharbeit", self.text_page), ("Darstellung", self.appearance_page),
            ("Sprache", self.language_page), ("Debug", self.debug_page),
            ("Version", self.version_page), ("Hilfe", self.help_page),
        )
        initial_row = 0
        for row, (key, make_page) in enumerate(sections):
            self.sections.addItem(tr(key))
            self.pages.addWidget(make_page())
            if key == section:
                initial_row = row
        self.sections.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.sections.setCurrentRow(initial_row)

        buttons = QDialogButtonBox()
        self.save_button = QPushButton(tr("Speichern"))
        self.save_button.setObjectName("primary")
        buttons.addButton(self.save_button, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QPushButton(tr("Abbrechen")), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.finished.connect(self.stop_model_scan)
        self.finished.connect(self.text_options.stop)
        self.finished.connect(self.performance_options.stop_benchmark)
        self.scan_cache()

    def performance_page(self):
        def can_benchmark():
            for owner in (self.parent(), self.update_window):
                if owner is not None and (getattr(owner, "session", None) or getattr(owner, "lock_owner", None)
                                          or getattr(owner, "processing_active", False)):
                    return False
            return True
        self.performance_options = PerformanceSettings(self.settings, self, can_benchmark=can_benchmark)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.performance_options)
        return scroll

    def speaker_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel(tr("Sprechernamen")))
        hint = QLabel(tr("Diese Namen stehen bei der Zuordnung im Transkript zur Auswahl."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.table = QTableWidget(0, 1)
        self.table.setHorizontalHeaderLabels([tr("Name")])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked |
                                   QAbstractItemView.EditTrigger.EditKeyPressed |
                                   QAbstractItemView.EditTrigger.SelectedClicked)
        layout.addWidget(self.table, 1)
        for name in saved_names(self.settings):
            self.insert_name(name)
        row = QHBoxLayout()
        self.add_button = QPushButton(tr("+ Hinzufügen"))
        self.remove_button = QPushButton(tr("− Entfernen"))
        self.up_button = QPushButton("↑")
        self.down_button = QPushButton("↓")
        self.up_button.setToolTip(tr("Nach oben verschieben"))
        self.down_button.setToolTip(tr("Nach unten verschieben"))
        self.add_button.clicked.connect(lambda: self.insert_name(""))
        self.remove_button.clicked.connect(self.remove_name)
        self.up_button.clicked.connect(lambda: self.move_name(-1))
        self.down_button.clicked.connect(lambda: self.move_name(1))
        self.table.itemSelectionChanged.connect(self.update_buttons)
        for widget in (self.add_button, self.remove_button, self.up_button, self.down_button):
            row.addWidget(widget)
        row.addStretch()
        layout.addLayout(row)
        self.update_buttons()
        return page

    def models_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel(tr("Lokale Modelle")))
        self.cache_folder = QLineEdit(str(configured_cache(self.settings) or default_cache()))
        self.cache_folder.setReadOnly(True)
        self.cache_folder.setAccessibleName(tr("Hugging-Face-Modellcache"))
        layout.addWidget(self.cache_folder)
        cache_actions = QHBoxLayout()
        self.choose_cache_button = QPushButton(tr("Ordner wählen …"))
        self.choose_cache_button.clicked.connect(self.choose_cache)
        self.scan_cache_button = QPushButton(tr("Scannen"))
        self.scan_cache_button.clicked.connect(self.scan_cache)
        cache_actions.addWidget(self.choose_cache_button)
        cache_actions.addWidget(self.scan_cache_button)
        cache_actions.addStretch()
        layout.addLayout(cache_actions)
        self.model_labels = {}
        self.download_buttons = {}
        self.delete_buttons = {}
        self.model_files = {}
        rows = QGridLayout()
        rows.setColumnStretch(1, 1)
        for row, (key, name) in enumerate(MODEL_LABELS.items()):
            name = tr(name)
            title = QLabel(name)
            title.setWordWrap(True)
            rows.addWidget(title, row, 0)
            status = QLabel(tr("Wird geprüft …"))
            status.setWordWrap(True)
            status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.model_labels[key] = status
            rows.addWidget(status, row, 1)
            download = QPushButton(tr("Download …"))
            download.setAccessibleName(tr("{name} herunterladen", name=name))
            download.clicked.connect(lambda _, key=key: self.setup_model(key))
            self.download_buttons[key] = download
            rows.addWidget(download, row, 2)
            remove = QPushButton(tr("Löschen …"))
            remove.setAccessibleName(tr("{name} löschen", name=name))
            remove.clicked.connect(lambda _, key=key: self.remove_model(key))
            self.delete_buttons[key] = remove
            rows.addWidget(remove, row, 3)
        layout.addLayout(rows)
        self.model_storage = QLabel(tr("Modellcache: wird geprüft …"))
        self.model_storage.setWordWrap(True)
        layout.addWidget(self.model_storage)
        self.model_message = QLabel("")
        self.model_message.setWordWrap(True)
        layout.addWidget(self.model_message)
        layout.addStretch()
        return page

    def choose_cache(self):
        chosen = QFileDialog.getExistingDirectory(self, tr("Modellcache suchen"), self.cache_folder.text())
        if chosen:
            self.cache_folder.setText(chosen)
            self.scan_cache()

    def scan_cache(self):
        log.info(tr("Modellscan gestartet"))
        self.stop_model_scan()
        self.save_button.setEnabled(False)
        self.model_files = {}
        for key, label in self.model_labels.items():
            label.setText(tr("Wird geprüft …"))
            self.download_buttons[key].setEnabled(False)
            self.delete_buttons[key].setEnabled(False)
        self.model_storage.setText(tr("Modellcache: wird geprüft …"))
        process = QProcess(self)
        self.model_scan = process
        process.finished.connect(lambda *_: self.cache_scanned(process))
        process.errorOccurred.connect(lambda *_: self.cache_scanned(process))
        process.start(sys.executable, [str(Path(__file__).with_name("model_cache.py")),
                                       self.cache_folder.text()])

    def stop_model_scan(self, *_):
        process = self.model_scan
        self.model_scan = None
        if process:
            process.finished.disconnect()
            process.errorOccurred.disconnect()
            if process.state() != QProcess.ProcessState.NotRunning:
                process.kill()
                process.waitForFinished(1500)
            process.deleteLater()

    def cache_scanned(self, process):
        if process is not self.model_scan:
            return
        self.model_scan = None
        process.finished.disconnect()
        process.errorOccurred.disconnect()
        self.save_button.setEnabled(True)
        try:
            result = json.loads(bytes(process.readAllStandardOutput()))
            self.cache_folder.setText(result["cache"])
            ready = {**result["models"], "alignment": result["alignment"], "redaction": result["redaction"]}
            self.model_files = result["model_storage"]
            for key, label in self.model_labels.items():
                entry = self.model_files[key]
                state = tr("Bereit") if ready[key] else tr("Unvollständig") if entry["present"] else tr("Nicht geladen")
                label.setText(tr("{state} · {size} belegt", state=state, size=storage_label(entry["bytes"])))
                label.setToolTip(entry["path"])
                self.download_buttons[key].setEnabled(not ready[key])
                self.delete_buttons[key].setEnabled(entry["present"])
                log.info(tr("Modell=%s · Status=%s · Belegt=%d Bytes"), key, state, entry["bytes"])
            self.model_storage.setText(tr("Modellcache gesamt: {size} belegt",
                                          size=storage_label(result["storage_bytes"])))
            self.model_storage.setToolTip(tr("Sprach-, Zeitstempel-, Sprecher- und Bereinigungsmodelle "
                                          "sowie lokale NLTK-Sprachdaten. Basierend auf belegten Dateiblöcken."))
        except (ValueError, KeyError, TypeError):
            log.error(tr("Modellscan fehlgeschlagen · Exit=%d"), process.exitCode())
            for label in self.model_labels.values():
                label.setText(tr("Status unbekannt"))
            detail = bytes(process.readAllStandardError()).decode(errors="replace").strip()
            self.model_storage.setText(tr("Modellscan fehlgeschlagen: {detail}", detail=detail or tr("Ordner prüfen.")))
        process.deleteLater()

    def remove_model(self, key):
        if key not in self.model_files:
            return
        owner = self.parent()
        transcript = getattr(owner, "transcript_dialog", None) or owner
        if getattr(transcript, "process", None):
            self.model_message.setText(tr("Beende zuerst den laufenden Transkriptionsauftrag."))
            return
        entry = self.model_files[key]
        answer = QMessageBox.question(
            self, tr("Modell löschen"),
            tr("{model} ({size}) aus dem lokalen Cache löschen?\n\n"
               "{path}\n\nDieser Cache kann auch von anderen Programmen genutzt werden.",
               model=tr(MODEL_LABELS[key]), size=storage_label(entry["bytes"]), path=entry["path"]),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            log.info(tr("Modell wird gelöscht · Modell=%s"), key)
            try:
                delete_model(self.cache_folder.text(), key)
            except (OSError, ValueError) as error:
                log.error(tr("Modell löschen fehlgeschlagen · Modell=%s · Fehler=%s"), key, type(error).__name__)
                self.model_message.setText(tr("Löschen fehlgeschlagen: {error}", error=error))
            else:
                self.models_changed = True
                log.info(tr("Modell gelöscht · Modell=%s"), key)
                self.model_message.setText(tr("{model} gelöscht.", model=tr(MODEL_LABELS[key])))
            self.scan_cache()

    def closeEvent(self, event):
        self.stop_model_scan()
        super().closeEvent(event)

    def setup_model(self, key):
        from transcription_ui import python_for_whisperx

        if not self.download_buttons[key].isEnabled():
            return
        log.info(tr("Download-Dialog angefordert · Modell=%s"), key)
        python = python_for_whisperx(self.settings)
        if not python or not python.is_file() or not os.access(python, os.X_OK):
            log.error(tr("Download gesperrt · Modell=%s · WhisperX-Umgebung fehlt"), key)
            self.model_message.setText(tr("WhisperX-Umgebung fehlt. Bitte die Installation erneut ausführen."))
            return
        cache = self.cache_folder.text()
        if key == "speaker":
            dialog = SpeakerSetupDialog(python, self, cache_dir=cache)
        elif key == "redaction":
            dialog = RedactionModelSetupDialog(python, self, cache_dir=cache)
        else:
            dialog = BaseModelSetupDialog(python, self, cache_dir=cache, model=key)
        try:
            if dialog.exec():
                if key == "speaker":
                    self.model_setup_done = True
                self.models_changed = True
                self.model_message.setText(tr("{model} ist bereit.", model=tr(MODEL_LABELS[key])))
                self.settings.setValue("models/hf_hub_cache", cache)
                self.settings.sync()
        finally:
            dialog.deleteLater()
        self.scan_cache()

    def transcription_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.transcription_backends = QButtonGroup(page)
        radios = {}
        selected = self.settings.value("transcript/backend", "local", type=str)

        def add_backend(key, title, description):
            radio = QRadioButton(title)
            self.transcription_backends.addButton(radio)
            radio.setProperty("backend", key)
            radios[key] = radio
            layout.addWidget(radio)
            hint = QLabel(description)
            hint.setWordWrap(True)
            layout.addWidget(hint)

        add_backend("local", tr("Lokal · WhisperX"),
                    tr("Audio und Spracherkennung bleiben auf diesem Rechner."))
        add_backend("openai", tr("OpenAI API · Cloud"),
                    tr("Audio wird nach Bestätigung an OpenAI gesendet. Die API rechnet separat ab."))
        self.openai_model = QComboBox()
        self.openai_model.setEditable(True)
        self.openai_model.addItems(OPENAI_MODELS)
        self.openai_model.setCurrentText(selected_openai_model(self.settings))
        caption = QLabel(tr("OpenAI-Modell für Transkription"))
        caption.setBuddy(self.openai_model)
        layout.addWidget(caption)
        layout.addWidget(self.openai_model)
        self.openai_model_hint = QLabel()
        self.openai_model_hint.setWordWrap(True)
        layout.addWidget(self.openai_model_hint)
        self.openai_speaker_model = QComboBox()
        self.openai_speaker_model.setEditable(True)
        self.openai_speaker_model.addItem(OPENAI_SPEAKER_MODEL)
        self.openai_speaker_model.setCurrentText(selected_speaker_model(self.settings))
        caption = QLabel(tr("OpenAI-Modell für Sprechererkennung"))
        caption.setBuddy(self.openai_speaker_model)
        layout.addWidget(caption)
        layout.addWidget(self.openai_speaker_model)
        hint = QLabel(tr("Bei aktivierter Sprechererkennung entsteht eine eigene Cloud-Sprecherfassung. "
                         "Sie kann vom Basistranskript abweichen und verursacht zusätzliche API-Kosten. "
                         "Das bisherige Sprechermodell und Whisper werden am 26.02.2027 abgeschaltet."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.openai_model.currentTextChanged.connect(self.update_openai_hint)
        self.update_openai_hint()
        self.openai_key = QLineEdit()
        self.openai_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.openai_key.setPlaceholderText(tr("Optional über OPENAI_API_KEY"))
        key_label = QLabel(tr("OpenAI API-Schlüssel"))
        key_label.setBuddy(self.openai_key)
        layout.addWidget(key_label)
        layout.addWidget(self.openai_key)
        try:
            self.openai_key.setText(saved_api_key(self.settings, "openai"))
        except (OSError, UnicodeError):
            self.openai_key.setEnabled(False)
            layout.addWidget(QLabel(tr("Der gespeicherte API-Schlüssel konnte nicht gelesen werden.")))
        key_hint = QLabel(tr("Zum Entfernen das Feld leeren und speichern."))
        layout.addWidget(key_hint)
        add_backend("server", tr("Eigener Server · OpenAI-kompatibel"),
                    tr("Der Server muss Segment-Zeitstempel liefern. Ein optionaler API-Schlüssel erfordert HTTPS."))
        radios.get(selected, radios["local"]).setChecked(True)

        self.server_url = QLineEdit(self.settings.value("transcript/server_url", "", type=str))
        self.server_url.setPlaceholderText("http://spark:8000/v1")
        self.server_model = QLineEdit(self.settings.value("transcript/server_model", DEFAULT_SERVER_MODEL, type=str))
        url_label = QLabel(tr("API-Basisadresse"))
        url_label.setBuddy(self.server_url)
        model_label = QLabel(tr("Modell-ID"))
        model_label.setBuddy(self.server_model)
        for widget in (url_label, self.server_url, model_label, self.server_model):
            layout.addWidget(widget)
        self.server_key = QLineEdit()
        self.server_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.server_key.setPlaceholderText(tr("Optional über MEETING2TXT_SERVER_API_KEY"))
        server_key_label = QLabel(tr("Server-API-Schlüssel (optional)"))
        server_key_label.setBuddy(self.server_key)
        layout.addWidget(server_key_label)
        layout.addWidget(self.server_key)
        try:
            self.server_key.setText(saved_api_key(self.settings, "server"))
        except (OSError, UnicodeError):
            self.server_key.setEnabled(False)
            layout.addWidget(QLabel(tr("Der gespeicherte API-Schlüssel konnte nicht gelesen werden.")))
        layout.addWidget(QLabel(tr("Zum Entfernen das Feld leeren und speichern.")))
        layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        return scroll

    def update_openai_hint(self):
        model = self.openai_model.currentText().strip()
        if is_diarization_model(model):
            text = tr("Dieses Modell erstellt Transkript und Sprecherfassung zusammen mit Segment-Zeitstempeln.")
        elif model == "whisper-1":
            text = tr("Whisper liefert Segment-Zeitstempel. Das Modell wird am 26.02.2027 abgeschaltet.")
        else:
            text = tr("Dieses Modell liefert Text ohne genaue Segmentzeiten. Die App verwendet ungefähre 30-Sekunden-Abschnitte.")
        self.openai_model_hint.setText(text)

    def plan_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel(tr("Verarbeitung nach der Aufnahme")))
        self.plan_default = QComboBox()
        for key, title in MODES.items():
            self.plan_default.addItem(tr(title), key)
        self.plan_default.setCurrentIndex(self.plan_default.findData(default_mode(self.settings)))
        layout.addWidget(self.plan_default)
        hint = QLabel(tr("Vorgabe für neue Aufnahmen. Die Auswahl kann vor der Aufnahme und später in der Aufnahmeliste geändert werden."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.plan_enabled = QCheckBox(tr("Zeitplan aktiv"))
        self.plan_enabled.setChecked(self.settings.value("plan/enabled", True, type=bool))
        layout.addWidget(self.plan_enabled)
        start, end, days = schedule(self.settings)
        row = QHBoxLayout()
        self.plan_start = QTimeEdit(QTime(start.hour, start.minute))
        self.plan_end = QTimeEdit(QTime(end.hour, end.minute))
        for title, field in (("Von", self.plan_start), ("Bis", self.plan_end)):
            caption = QLabel(tr(title))
            caption.setBuddy(field)
            field.setDisplayFormat("HH:mm")
            row.addWidget(caption)
            row.addWidget(field)
        layout.addLayout(row)
        self.plan_days = []
        for index, name in enumerate(WEEKDAYS):
            field = QCheckBox(tr(name))
            field.setChecked(index in days)
            self.plan_days.append(field)
            layout.addWidget(field)
        self.plan_speakers = QCheckBox(tr("Bei automatischen Aufträgen Sprecher unterscheiden"))
        self.plan_speakers.setChecked(self.settings.value("plan/speakers", False, type=bool))
        layout.addWidget(self.plan_speakers)
        hint = QLabel(tr("Wochentage gelten für den Beginn des Zeitfensters. Laufende Aufträge werden nach dem Zeitfenster abgeschlossen. App und Rechner müssen laufen."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        hint = QLabel(tr("Automatische Aufträge verwenden die Quelle aus Transkription. Bei einer API-Quelle wird Audio automatisch an die dort eingestellte Adresse gesendet. Sprecherzuordnung ist lokal und mit der OpenAI-Cloud möglich."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch()
        return page

    def text_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.text_options = TextOptions(self.settings, page, editing=True,
                                        openai_key=lambda: self.openai_key.text().strip())
        layout.addWidget(self.text_options)
        self.manage_profiles_button = QPushButton(tr("Profile verwalten …"))
        self.manage_profiles_button.clicked.connect(self.manage_text_profiles)
        layout.addWidget(self.manage_profiles_button)
        hint = QLabel(tr("Lokales Qwen-Modell unter Modelle herunterladen. OpenAI verwendet den API-Schlüssel "
                      "aus Transkription. Server-Schlüssel erfordern HTTPS."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch()
        return page

    def manage_text_profiles(self):
        try:
            dialog = ProfileManagerDialog(self.settings, self)
            dialog.exec()
            dialog.deleteLater()
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, tr("Nacharbeitsprofile"), str(error))

    def audio_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel(tr("Aufnahmeformat")))
        self.audio_format = QComboBox()
        for fmt, description in (("opus", "Opus"), ("flac", "FLAC"),
                                 ("mp3", "MP3"), ("ogg", "Ogg Vorbis")):
            self.audio_format.addItem(description, fmt)
        self.audio_format.setCurrentIndex(self.audio_format.findData(selected_format(self.settings)))
        layout.addWidget(self.audio_format)
        layout.addWidget(QLabel(tr("Qualität")))
        self.audio_quality = QComboBox()
        layout.addWidget(self.audio_quality)
        self.audio_format.currentIndexChanged.connect(self.update_quality)
        self.update_quality()
        layout.addStretch()
        return page

    def appearance_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel(tr("Farbschema")))
        self.theme = QComboBox()
        self.theme.addItem(tr("Hell"), "light")
        self.theme.addItem(tr("Dunkel"), "dark")
        self.theme.addItem(tr("Cyberpunk HUD"), "cyberpunk")
        self.theme.setCurrentIndex(self.theme.findData(theme_name(self.settings)))
        layout.addWidget(self.theme)
        hint = QLabel(tr("Gilt für alle Fenster und wird beim nächsten Start beibehalten."))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch()
        return page

    def language_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.language = QComboBox()
        label = QLabel(tr("Sprache der Benutzeroberfläche"))
        label.setBuddy(self.language)
        layout.addWidget(label)
        for code, name in available_languages().items():
            self.language.addItem(name, code)
        self.language.setCurrentIndex(self.language.findData(get_language()))
        layout.addWidget(self.language)
        layout.addStretch()
        return page

    def update_quality(self):
        fmt = self.audio_format.currentData()
        self.audio_quality.clear()
        for quality in FORMATS[fmt]:
            self.audio_quality.addItem(tr(quality), quality)
        self.audio_quality.setCurrentIndex(self.audio_quality.findData(selected_quality(self.settings, fmt)))

    def debug_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        path = session_log.session_path
        label = QLabel(str(path) if path else tr("Für diese Sitzung ist kein Log verfügbar."))
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(label)
        self.debug_log = QPlainTextEdit()
        self.debug_log.setReadOnly(True)
        self.debug_log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.debug_log.setPlaceholderText(tr("Hier erscheinen Meldungen der laufenden Sitzung."))
        layout.addWidget(self.debug_log, 1)
        if not path:
            return page

        actions = QHBoxLayout()
        copy_log = QPushButton(tr("Angezeigtes Log kopieren"))
        copy_log.clicked.connect(lambda: QApplication.clipboard().setText(self.debug_log.toPlainText()))
        copy_tail = QPushButton(tr("Live-Log-Befehl kopieren"))
        copy_tail.clicked.connect(lambda: QApplication.clipboard().setText(f"tail -F -- {quote(str(path))}"))
        actions.addWidget(copy_log)
        actions.addWidget(copy_tail)
        actions.addStretch()
        layout.addLayout(actions)

        timer = QTimer(page)
        timer.setInterval(1000)
        timer.timeout.connect(self.refresh_debug_log)

        def sync_page(index):
            if self.pages.widget(index) is page:
                self.refresh_debug_log()
                timer.start()
            else:
                timer.stop()

        self.pages.currentChanged.connect(sync_page)
        self.finished.connect(timer.stop)
        return page

    def refresh_debug_log(self):
        path = session_log.session_path
        if not path:
            return
        try:
            with path.open("rb") as stream:
                size = stream.seek(0, os.SEEK_END)
                stream.seek(max(0, size - 128 * 1024))
                if size > 128 * 1024:
                    stream.readline()
                content = stream.read().decode("utf-8", errors="replace")
        except OSError:
            content = tr("Sitzungslog konnte nicht gelesen werden.")
        if self.debug_log.toPlainText() == content:
            return
        scroll = self.debug_log.verticalScrollBar()
        follow = scroll.value() == scroll.maximum()
        previous = scroll.value()
        self.debug_log.setPlainText(content)
        scroll.setValue(scroll.maximum() if follow else previous)

    def version_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        title = QLabel("meeting2txt")
        title.setStyleSheet("font-size: 20px; font-weight: 700;")
        layout.addWidget(title)
        layout.addWidget(QLabel(tr("Version {version}", version=VERSION)))
        layout.addWidget(QLabel(tr("Lokale Aufnahme und Transkription")))
        repository = QLabel(f'<a href="{REPO_URL}">{REPO_URL}</a>')
        repository.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        repository.setOpenExternalLinks(True)
        repository.setWordWrap(True)
        layout.addWidget(repository)
        copy_link = QPushButton(tr("Link kopieren"))
        copy_link.clicked.connect(lambda: QApplication.clipboard().setText(REPO_URL))
        layout.addWidget(copy_link, alignment=Qt.AlignmentFlag.AlignLeft)
        licenses = QPushButton(tr("Lizenzen …"))
        licenses.clicked.connect(self.show_licenses)
        layout.addWidget(licenses, alignment=Qt.AlignmentFlag.AlignLeft)
        if self.update_window:
            row = QHBoxLayout()
            self.check_update_button = QPushButton(tr("Nach Updates suchen"))
            self.check_update_button.clicked.connect(self.update_window.check_for_update)
            self.install_update_button = QPushButton(tr("Update installieren …"))
            self.install_update_button.clicked.connect(self.install_update)
            row.addWidget(self.check_update_button)
            row.addWidget(self.install_update_button)
            row.addStretch()
            layout.addLayout(row)
            self.update_result = QLabel()
            self.update_result.setWordWrap(True)
            layout.addWidget(self.update_result)
            self.update_window.update_state_changed.connect(self.show_update_state)
            self.finished.connect(lambda _: self.update_window.update_state_changed.disconnect(self.show_update_state))
            self.show_update_state()
        layout.addStretch()
        return page

    def show_licenses(self, *, third_party=False):
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("Lizenzen · meeting2txt"))
        dialog.resize(720, 560)
        layout = QVBoxLayout(dialog)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        for title, name in (("meeting2txt · Apache 2.0", "LICENSE"),
                            (tr("Drittkomponenten"), "THIRD_PARTY_NOTICES.md")):
            try:
                content = Path(__file__).with_name(name).read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                content = tr("[{name} auf GitHub ansehen]({url})", name=name, url=f"{REPO_URL}/blob/main/{name}")
                widget = QTextBrowser()
                widget.setOpenExternalLinks(True)
                widget.setMarkdown(content)
            else:
                if name.endswith(".md"):
                    widget = QTextBrowser()
                    widget.setOpenExternalLinks(True)
                    english, marker, german = content.partition("\n## Deutsch\n")
                    if marker:
                        content = german if get_language() == "de" else english.split("\n## English\n", 1)[-1]
                    widget.setMarkdown(content.replace("(LICENSE)", f"({REPO_URL}/blob/main/LICENSE)"))
                else:
                    widget = QPlainTextEdit(content)
                    widget.setReadOnly(True)
            tabs.addTab(widget, title)
        if third_party:
            tabs.setCurrentIndex(1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def show_update_state(self):
        checking = self.update_window.update_check is not None
        self.check_update_button.setEnabled(not checking)
        self.install_update_button.setVisible(bool(self.update_window.available_update))
        self.install_update_button.setEnabled(not checking)
        self.update_result.setText(self.update_window.update_status)

    def install_update(self):
        self.reject()
        QTimer.singleShot(0, self.update_window, self.update_window.offer_update)

    def help_page(self):
        guide = QTextBrowser()
        guide.setAccessibleName(tr("meeting2txt-Anleitung"))
        guide.setOpenLinks(False)

        def open_reference(url):
            if url.scheme() in ("https", "http"):
                QDesktopServices.openUrl(url)
            elif url.fileName() == "THIRD_PARTY_NOTICES.md":
                self.show_licenses(third_party=True)
            else:
                guide.setSource(url)

        guide.anchorClicked.connect(open_reference)
        language = get_language()
        manual = Path(__file__).with_name("ANLEITUNG.md" if language == "de" else f"MANUAL.{language}.md")
        if language != "de" and not manual.is_file():
            manual = manual.with_name("MANUAL.en.md")
        if manual.is_file() and os.access(manual, os.R_OK):
            guide.setSource(QUrl.fromLocalFile(str(manual)), QTextDocument.ResourceType.MarkdownResource)
        if guide.document().isEmpty():
            guide.setMarkdown(tr("Die lokale Anleitung konnte nicht geöffnet werden.\n\n"
                                 "[Anleitung auf GitHub lesen]({url})", url=f"{REPO_URL}/blob/main/{manual.name}"))
        return guide

    def insert_name(self, name):
        index = self.table.rowCount()
        self.table.insertRow(index)
        self.table.setItem(index, 0, QTableWidgetItem(name))
        self.table.selectRow(index)
        if not name:
            self.table.editItem(self.table.item(index, 0))

    def remove_name(self):
        row = self.table.currentRow()
        if row >= 0:
            self.table.removeRow(row)
            if self.table.rowCount():
                self.table.selectRow(min(row, self.table.rowCount() - 1))
        self.update_buttons()

    def move_name(self, offset):
        row = self.table.currentRow()
        target = row + offset
        if row < 0 or not 0 <= target < self.table.rowCount():
            return
        current = self.table.item(row, 0).text()
        other = self.table.item(target, 0).text()
        self.table.item(row, 0).setText(other)
        self.table.item(target, 0).setText(current)
        self.table.selectRow(target)

    def update_buttons(self):
        row = self.table.currentRow()
        self.remove_button.setEnabled(row >= 0)
        self.up_button.setEnabled(row > 0)
        self.down_button.setEnabled(0 <= row < self.table.rowCount() - 1)

    def save(self):
        if self.plan_enabled.isChecked() and (self.plan_start.time() == self.plan_end.time()
                                              or not any(field.isChecked() for field in self.plan_days)):
            QMessageBox.warning(self, tr("Zeitplan"), tr("Bitte unterschiedliche Start- und Endzeiten sowie mindestens einen Wochentag wählen."))
            return
        backend = self.transcription_backends.checkedButton().property("backend")
        try:
            validate_model(self.openai_model.currentText().strip())
            validate_model(self.openai_speaker_model.currentText().strip())
        except ValueError as error:
            QMessageBox.warning(self, tr("Transkription"), str(error))
            return
        if backend == "server":
            try:
                endpoint(self.server_url.text().strip())
                if not self.server_model.text().strip():
                    raise ValueError(tr("Bitte die Modell-ID des Servers angeben."))
            except ValueError as error:
                QMessageBox.warning(self, tr("Transkription"), str(error))
                return
        for field, provider in ((self.openai_key, "openai"), (self.server_key, "server")):
            if field.isEnabled() and field.isModified():
                try:
                    save_api_key(self.settings, provider, field.text().strip())
                except OSError:
                    QMessageBox.warning(self, tr("Transkription"), tr("Der API-Schlüssel konnte nicht gespeichert werden."))
                    return
        try:
            self.text_options.save()
        except OSError:
            QMessageBox.warning(self, tr("Nacharbeit"), tr("Der API-Schlüssel konnte nicht gespeichert werden."))
            return
        self.settings.setValue("transcript/backend", backend)
        self.settings.setValue("transcript/openai_model", self.openai_model.currentText().strip())
        self.settings.setValue("transcript/openai_speaker_model", self.openai_speaker_model.currentText().strip())
        self.settings.setValue("transcript/server_url", self.server_url.text().strip())
        self.settings.setValue("transcript/server_model", self.server_model.text().strip())
        self.performance_options.save()
        self.settings.setValue("plan/default", self.plan_default.currentData())
        self.settings.setValue("plan/enabled", self.plan_enabled.isChecked())
        self.settings.setValue("plan/start", self.plan_start.time().toString("HH:mm"))
        self.settings.setValue("plan/end", self.plan_end.time().toString("HH:mm"))
        self.settings.setValue("plan/days", ",".join(str(index) for index, field in enumerate(self.plan_days) if field.isChecked()))
        self.settings.setValue("plan/speakers", self.plan_speakers.isChecked())
        names = [self.table.item(row, 0).text().strip()
                 for row in range(self.table.rowCount())]
        save_names(self.settings, names)
        fmt = self.audio_format.currentData()
        self.settings.setValue("audio/format", fmt)
        self.settings.setValue("audio/quality/" + fmt, self.audio_quality.currentData())
        self.settings.setValue("appearance/theme", self.theme.currentData())
        self.settings.setValue("models/hf_hub_cache", self.cache_folder.text())
        code = self.language.currentData()
        self.settings.setValue("language", code)
        self.settings.sync()
        if code != get_language():
            set_language(code)
            if self.update_window:
                self.update_window.retranslate_ui()
        apply_theme(self.settings)
        self.accept()
