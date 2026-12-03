"""Recorder settings with an ordered list of reusable speaker names."""
import os
import json
import sys
from shlex import quote
from pathlib import Path
from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QMessageBox, QStackedWidget, QTableWidget, QTableWidgetItem,
    QPlainTextEdit, QRadioButton, QTabWidget, QTextBrowser, QVBoxLayout, QWidget,
)
from cyber_button import CyberButton as QPushButton

import session_log
from speaker_names import VERSION, save_names, saved_names
from api_credentials import save_openai_key, saved_openai_key
from audio_formats import FORMATS, selected_format, selected_quality
from app_theme import apply_theme, theme_name
from speaker_setup_dialog import SpeakerSetupDialog
from base_model_setup_dialog import BaseModelSetupDialog, RedactionModelSetupDialog
from model_cache import configured_cache, default_cache, delete_model
from app_update import REPO_URL
from text_processing_dialog import TextOptions
from remote_transcription import DEFAULT_SERVER_MODEL, endpoint
log = session_log.component("modelle.cache")

MODEL_LABELS = {"base": "Sprachmodell", "alignment": "Zeitstempelmodell (Deutsch)",
                "speaker": "Sprechermodell", "redaction": "Bereinigungsmodell (Qwen)"}


def storage_label(used):
    divisor, unit = (1_000_000_000, "GB") if used >= 1_000_000_000 else (1_000_000, "MB")
    return f"{used / divisor:.2f}".replace(".", ",") + f" {unit}"


class SettingsDialog(QDialog):
    def __init__(self, settings, parent=None, section="Aufnahme", *, update_window=None):
        super().__init__(parent)
        self.settings = settings
        self.update_window = update_window
        self.model_setup_done = False
        self.models_changed = False
        self.model_scan = None
        self.setWindowTitle("Einstellungen · meeting2txt")
        self.resize(720, 630)
        root = QVBoxLayout(self)
        content = QHBoxLayout()
        root.addLayout(content, 1)

        self.sections = QListWidget()
        self.sections.addItems(["Aufnahme", "Sprecher", "Modelle", "Transkription", "Nacharbeit", "Darstellung", "Debug", "Version", "Hilfe"])
        self.sections.setFixedWidth(150)
        content.addWidget(self.sections)
        self.pages = QStackedWidget()
        content.addWidget(self.pages, 1)
        self.pages.addWidget(self.audio_page())
        self.pages.addWidget(self.speaker_page())
        self.pages.addWidget(self.models_page())
        self.pages.addWidget(self.transcription_page())
        self.pages.addWidget(self.text_page())
        self.pages.addWidget(self.appearance_page())
        self.pages.addWidget(self.debug_page())
        self.pages.addWidget(self.version_page())
        self.pages.addWidget(self.help_page())
        self.sections.currentRowChanged.connect(self.pages.setCurrentIndex)
        items = self.sections.findItems(section, Qt.MatchFlag.MatchExactly)
        self.sections.setCurrentRow(self.sections.row(items[0]) if items else 0)

        buttons = QDialogButtonBox()
        self.save_button = QPushButton("Speichern")
        self.save_button.setObjectName("primary")
        buttons.addButton(self.save_button, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QPushButton("Abbrechen"), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.finished.connect(self.stop_model_scan)
        self.finished.connect(self.text_options.stop)
        self.scan_cache()

    def speaker_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Sprechernamen"))
        hint = QLabel("Diese Namen stehen bei der Zuordnung im Transkript zur Auswahl.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.table = QTableWidget(0, 1)
        self.table.setHorizontalHeaderLabels(["Name"])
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
        self.add_button = QPushButton("+ Hinzufügen")
        self.remove_button = QPushButton("− Entfernen")
        self.up_button = QPushButton("↑")
        self.down_button = QPushButton("↓")
        self.up_button.setToolTip("Nach oben verschieben")
        self.down_button.setToolTip("Nach unten verschieben")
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
        layout.addWidget(QLabel("Lokale Modelle"))
        self.cache_folder = QLineEdit(str(configured_cache(self.settings) or default_cache()))
        self.cache_folder.setReadOnly(True)
        self.cache_folder.setAccessibleName("Hugging-Face-Modellcache")
        layout.addWidget(self.cache_folder)
        cache_actions = QHBoxLayout()
        self.choose_cache_button = QPushButton("Ordner wählen …")
        self.choose_cache_button.clicked.connect(self.choose_cache)
        self.scan_cache_button = QPushButton("Scannen")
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
            title = QLabel(name)
            title.setWordWrap(True)
            rows.addWidget(title, row, 0)
            status = QLabel("Wird geprüft …")
            status.setWordWrap(True)
            status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.model_labels[key] = status
            rows.addWidget(status, row, 1)
            download = QPushButton("Download …")
            download.setAccessibleName(f"{name} herunterladen")
            download.clicked.connect(lambda _, key=key: self.setup_model(key))
            self.download_buttons[key] = download
            rows.addWidget(download, row, 2)
            remove = QPushButton("Löschen …")
            remove.setAccessibleName(f"{name} löschen")
            remove.clicked.connect(lambda _, key=key: self.remove_model(key))
            self.delete_buttons[key] = remove
            rows.addWidget(remove, row, 3)
        layout.addLayout(rows)
        self.model_storage = QLabel("Modellcache: wird geprüft …")
        self.model_storage.setWordWrap(True)
        layout.addWidget(self.model_storage)
        self.model_message = QLabel("")
        self.model_message.setWordWrap(True)
        layout.addWidget(self.model_message)
        layout.addStretch()
        return page

    def choose_cache(self):
        chosen = QFileDialog.getExistingDirectory(self, "Modellcache suchen", self.cache_folder.text())
        if chosen:
            self.cache_folder.setText(chosen)
            self.scan_cache()

    def scan_cache(self):
        log.info("Modellscan gestartet")
        self.stop_model_scan()
        self.save_button.setEnabled(False)
        self.model_files = {}
        for key, label in self.model_labels.items():
            label.setText("Wird geprüft …")
            self.download_buttons[key].setEnabled(False)
            self.delete_buttons[key].setEnabled(False)
        self.model_storage.setText("Modellcache: wird geprüft …")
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
                state = "bereit" if ready[key] else "unvollständig" if entry["present"] else "nicht geladen"
                label.setText(f"{state.capitalize()} · {storage_label(entry['bytes'])} belegt")
                label.setToolTip(entry["path"])
                self.download_buttons[key].setEnabled(not ready[key])
                self.delete_buttons[key].setEnabled(entry["present"])
                log.info("Modell=%s · Status=%s · Belegt=%d Bytes", key, state, entry["bytes"])
            self.model_storage.setText(f"Modellcache gesamt: {storage_label(result['storage_bytes'])} belegt")
            self.model_storage.setToolTip("Sprach-, Zeitstempel-, Sprecher- und Bereinigungsmodelle "
                                          "sowie lokale NLTK-Sprachdaten. Basierend auf belegten Dateiblöcken.")
        except (ValueError, KeyError, TypeError):
            log.error("Modellscan fehlgeschlagen · Exit=%d", process.exitCode())
            for label in self.model_labels.values():
                label.setText("Status unbekannt")
            detail = bytes(process.readAllStandardError()).decode(errors="replace").strip()
            self.model_storage.setText("Modellscan fehlgeschlagen: " + (detail or "Ordner prüfen."))
        process.deleteLater()

    def remove_model(self, key):
        if key not in self.model_files:
            return
        owner = self.parent()
        transcript = getattr(owner, "transcript_dialog", None) or owner
        if getattr(transcript, "process", None):
            self.model_message.setText("Beende zuerst den laufenden Transkriptionsauftrag.")
            return
        entry = self.model_files[key]
        answer = QMessageBox.question(
            self, "Modell löschen",
            f"{MODEL_LABELS[key]} ({storage_label(entry['bytes'])}) aus dem lokalen Cache löschen?\n\n"
            f"{entry['path']}\n\nDieser Cache kann auch von anderen Programmen genutzt werden.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            log.info("Modell wird gelöscht · Modell=%s", key)
            try:
                delete_model(self.cache_folder.text(), key)
            except (OSError, ValueError) as error:
                log.error("Modell löschen fehlgeschlagen · Modell=%s · Fehler=%s", key, type(error).__name__)
                self.model_message.setText(f"Löschen fehlgeschlagen: {error}")
            else:
                self.models_changed = True
                log.info("Modell gelöscht · Modell=%s", key)
                self.model_message.setText(f"{MODEL_LABELS[key]} gelöscht.")
            self.scan_cache()

    def closeEvent(self, event):
        self.stop_model_scan()
        super().closeEvent(event)

    def setup_model(self, key):
        from transcription_ui import python_for_whisperx

        if not self.download_buttons[key].isEnabled():
            return
        log.info("Download-Dialog angefordert · Modell=%s", key)
        python = python_for_whisperx(self.settings)
        if not python or not python.is_file() or not os.access(python, os.X_OK):
            log.error("Download gesperrt · Modell=%s · WhisperX-Umgebung fehlt", key)
            self.model_message.setText("WhisperX-Umgebung fehlt. Bitte die Installation erneut ausführen.")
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
                self.model_message.setText(f"{MODEL_LABELS[key]} ist bereit.")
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

        add_backend("local", "Lokal · WhisperX",
                    "Audio und Spracherkennung bleiben auf diesem Rechner.")
        add_backend("openai", "OpenAI API · Whisper",
                    "Audio wird nach Bestätigung an OpenAI gesendet. Die API rechnet separat ab.")
        self.openai_key = QLineEdit()
        self.openai_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.openai_key.setPlaceholderText("Optional über OPENAI_API_KEY")
        key_label = QLabel("OpenAI API-Schlüssel")
        key_label.setBuddy(self.openai_key)
        layout.addWidget(key_label)
        layout.addWidget(self.openai_key)
        try:
            self.openai_key.setText(saved_openai_key(self.settings))
        except (OSError, UnicodeError):
            self.openai_key.setEnabled(False)
            layout.addWidget(QLabel("Der gespeicherte API-Schlüssel konnte nicht gelesen werden."))
        key_hint = QLabel("Zum Entfernen das Feld leeren und speichern.")
        layout.addWidget(key_hint)
        add_backend("server", "Eigener Server · OpenAI-kompatibel",
                    "Der Server muss Segment-Zeitstempel liefern. Bei Bedarf "
                    "MEETING2TXT_SERVER_API_KEY setzen und HTTPS verwenden.")
        radios.get(selected, radios["local"]).setChecked(True)

        self.server_url = QLineEdit(self.settings.value("transcript/server_url", "", type=str))
        self.server_url.setPlaceholderText("http://spark:8000/v1")
        self.server_model = QLineEdit(self.settings.value("transcript/server_model", DEFAULT_SERVER_MODEL, type=str))
        url_label = QLabel("API-Basisadresse")
        url_label.setBuddy(self.server_url)
        model_label = QLabel("Modell-ID")
        model_label.setBuddy(self.server_model)
        for widget in (url_label, self.server_url, model_label, self.server_model):
            layout.addWidget(widget)
        layout.addStretch()
        return page

    def text_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.text_options = TextOptions(self.settings, page, editing=True,
                                        openai_key=lambda: self.openai_key.text().strip())
        layout.addWidget(self.text_options)
        hint = QLabel("Lokales Qwen-Modell unter Modelle herunterladen. OpenAI verwendet den API-Schlüssel "
                      "aus Transkription. Für einen eigenen Server ist bei Bedarf "
                      "MEETING2TXT_TEXT_SERVER_API_KEY über HTTPS verfügbar.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch()
        return page

    def audio_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Aufnahmeformat"))
        self.audio_format = QComboBox()
        for fmt, description in (("opus", "Opus"), ("flac", "FLAC"),
                                 ("mp3", "MP3"), ("ogg", "Ogg Vorbis")):
            self.audio_format.addItem(description, fmt)
        self.audio_format.setCurrentIndex(self.audio_format.findData(selected_format(self.settings)))
        layout.addWidget(self.audio_format)
        layout.addWidget(QLabel("Qualität"))
        self.audio_quality = QComboBox()
        layout.addWidget(self.audio_quality)
        self.audio_format.currentIndexChanged.connect(self.update_quality)
        self.update_quality()
        layout.addStretch()
        return page

    def appearance_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Farbschema"))
        self.theme = QComboBox()
        self.theme.addItem("Hell", "light")
        self.theme.addItem("Dunkel", "dark")
        self.theme.addItem("Cyberpunk HUD", "cyberpunk")
        self.theme.setCurrentIndex(self.theme.findData(theme_name(self.settings)))
        layout.addWidget(self.theme)
        hint = QLabel("Gilt für alle Fenster und wird beim nächsten Start beibehalten.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch()
        return page

    def update_quality(self):
        fmt = self.audio_format.currentData()
        self.audio_quality.clear()
        self.audio_quality.addItems(FORMATS[fmt])
        self.audio_quality.setCurrentText(selected_quality(self.settings, fmt))

    def debug_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        path = session_log.session_path
        label = QLabel(str(path) if path else "Für diese Sitzung ist kein Log verfügbar.")
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(label)
        self.debug_log = QPlainTextEdit()
        self.debug_log.setReadOnly(True)
        self.debug_log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.debug_log.setPlaceholderText("Hier erscheinen Meldungen der laufenden Sitzung.")
        layout.addWidget(self.debug_log, 1)
        if not path:
            return page

        actions = QHBoxLayout()
        copy_log = QPushButton("Angezeigtes Log kopieren")
        copy_log.clicked.connect(lambda: QApplication.clipboard().setText(self.debug_log.toPlainText()))
        copy_tail = QPushButton("Live-Log-Befehl kopieren")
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
            content = "Sitzungslog konnte nicht gelesen werden."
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
        layout.addWidget(QLabel(f"Version {VERSION}"))
        layout.addWidget(QLabel("Lokale Aufnahme und Transkription"))
        repository = QLabel(f'<a href="{REPO_URL}">{REPO_URL}</a>')
        repository.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        repository.setOpenExternalLinks(True)
        repository.setWordWrap(True)
        layout.addWidget(repository)
        copy_link = QPushButton("Link kopieren")
        copy_link.clicked.connect(lambda: QApplication.clipboard().setText(REPO_URL))
        layout.addWidget(copy_link, alignment=Qt.AlignmentFlag.AlignLeft)
        licenses = QPushButton("Lizenzen …")
        licenses.clicked.connect(self.show_licenses)
        layout.addWidget(licenses, alignment=Qt.AlignmentFlag.AlignLeft)
        if self.update_window:
            row = QHBoxLayout()
            self.check_update_button = QPushButton("Nach Updates suchen")
            self.check_update_button.clicked.connect(self.update_window.check_for_update)
            self.install_update_button = QPushButton("Update installieren …")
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

    def show_licenses(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Lizenzen · meeting2txt")
        dialog.resize(720, 560)
        layout = QVBoxLayout(dialog)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        for title, name in (("meeting2txt · Apache 2.0", "LICENSE"),
                            ("Drittkomponenten", "THIRD_PARTY_NOTICES.md")):
            try:
                content = Path(__file__).with_name(name).read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                content = f"[{name} auf GitHub ansehen]({REPO_URL}/blob/main/{name})"
                widget = QTextBrowser()
                widget.setOpenExternalLinks(True)
                widget.setMarkdown(content)
            else:
                if name.endswith(".md"):
                    widget = QTextBrowser()
                    widget.setOpenExternalLinks(True)
                    widget.setMarkdown(content.replace("(LICENSE)", f"({REPO_URL}/blob/main/LICENSE)"))
                else:
                    widget = QPlainTextEdit(content)
                    widget.setReadOnly(True)
            tabs.addTab(widget, title)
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
        guide.setAccessibleName("meeting2txt-Anleitung")
        guide.setOpenExternalLinks(True)
        try:
            markdown = Path(__file__).with_name("ANLEITUNG.md").read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            markdown = ("Die lokale Anleitung konnte nicht geöffnet werden.\n\n"
                        f"[Anleitung auf GitHub lesen]({REPO_URL}/blob/main/ANLEITUNG.md)")
        guide.setMarkdown(markdown)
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
        backend = self.transcription_backends.checkedButton().property("backend")
        if backend == "server":
            try:
                endpoint(self.server_url.text().strip())
                if not self.server_model.text().strip():
                    raise ValueError("Bitte die Modell-ID des Servers angeben.")
            except ValueError as error:
                QMessageBox.warning(self, "Transkription", str(error))
                return
        if self.openai_key.isEnabled() and self.openai_key.isModified():
            try:
                save_openai_key(self.settings, self.openai_key.text().strip())
            except OSError:
                QMessageBox.warning(self, "Transkription", "Der API-Schlüssel konnte nicht gespeichert werden.")
                return
        self.text_options.save()
        self.settings.setValue("transcript/backend", backend)
        self.settings.setValue("transcript/server_url", self.server_url.text().strip())
        self.settings.setValue("transcript/server_model", self.server_model.text().strip())
        names = [self.table.item(row, 0).text().strip()
                 for row in range(self.table.rowCount())]
        save_names(self.settings, names)
        fmt = self.audio_format.currentData()
        self.settings.setValue("audio/format", fmt)
        self.settings.setValue("audio/quality/" + fmt, self.audio_quality.currentText())
        self.settings.setValue("appearance/theme", self.theme.currentData())
        self.settings.setValue("models/hf_hub_cache", self.cache_folder.text())
        self.settings.sync()
        apply_theme(self.settings)
        self.accept()
