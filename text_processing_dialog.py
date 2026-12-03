"""Configure text models and review prompt-based transcript processing."""
import json
import os
import sys
from session_log import component
from pathlib import Path

from PySide6.QtCore import QIODevice, QProcess, QProcessEnvironment, QSaveFile, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QSizePolicy, QSplitter, QStackedWidget, QVBoxLayout, QWidget,
)

from api_credentials import saved_openai_key
from cyber_button import CyberButton as QPushButton
from model_cache import set_cache_environment
from remote_transcription import OPENAI_URL, endpoint
from text_worker import DEFAULT_OPENAI_MODEL, LOCAL_MODEL

log = component("nacharbeit")

PROVIDERS = {"local": "Lokal", "openai": "OpenAI", "server": "Eigener Server"}
TEMPLATES = {
    "Kurzes Meetingprotokoll": "Erstelle ein kurzes deutsches Meetingprotokoll mit Themen, Beschlüssen, Aufgaben und offenen Punkten.",
    "Aufgaben und Beschlüsse": "Liste Aufgaben und Beschlüsse auf. Nenne Verantwortliche und Fristen nur, wenn sie im Transkript ausdrücklich genannt werden.",
    "Eigener Prompt": "",
    "Private Stellen bereinigen": "",
}
REDACTION = "Private Stellen bereinigen"


class TextJob(QProcess):
    completed = Signal(dict)

    def __init__(self, parent, python, settings, request):
        super().__init__(parent)
        self.python = python
        self.operation = request["operation"]
        self.backend = request["config"]["backend"]
        self.payload = json.dumps(request, ensure_ascii=False).encode("utf-8")
        env = QProcessEnvironment.systemEnvironment()
        set_cache_environment(settings, env)
        for key in ("OPENAI_API_KEY", "MEETING2TXT_SERVER_API_KEY", "MEETING2TXT_TEXT_SERVER_API_KEY"):
            env.remove(key)
        env.insert("PYTHONIOENCODING", "utf-8")
        self.setProcessEnvironment(env)
        self.setStandardErrorFile(QProcess.nullDevice())
        self.started.connect(self.send)
        self.finished.connect(self.read_result)
        self.errorOccurred.connect(self.failed_start)

    def launch(self):
        log.info("Textworker startet · Vorgang=%s · Anbieter=%s", self.operation, self.backend)
        self.start(str(self.python), ["-u", str(Path(__file__).with_name("text_worker.py"))])

    def send(self):
        self.write(self.payload)
        self.closeWriteChannel()
        self.payload = b""

    def read_result(self, code, _status):
        log.info("Textworker beendet · Vorgang=%s · Exit=%d · Status=%s", self.operation, code, _status.name)
        for line in reversed(bytes(self.readAllStandardOutput()).splitlines()):
            try:
                result = json.loads(line)
            except ValueError:
                continue
            if isinstance(result, dict) and ("error" in result or (not code and ("models" in result or "text" in result))):
                if "error" in result:
                    log.error("Textworker meldet einen Fehler · Typ=%s · HTTP=%s",
                              result.get("error_type", "unbekannt"), result.get("http_status") or "–")
                self.completed.emit(result)
                return
        self.completed.emit({"error": "Der Textauftrag hat kein Ergebnis geliefert."})

    def failed_start(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            log.error("Textworker konnte nicht gestartet werden")
            self.completed.emit({"error": "Der Textprozess konnte nicht gestartet werden."})


class TextOptions(QWidget):
    def __init__(self, settings, parent=None, *, editing=False, openai_key=None):
        super().__init__(parent)
        self.settings = settings
        self.openai_key = openai_key
        self.editing = editing
        self.job = None
        self.form = form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.provider = QComboBox()
        for key, label in PROVIDERS.items():
            self.provider.addItem(label, key)
        form.addRow("Anbieter", self.provider)
        self.server = QLineEdit(settings.value("text/server_url", "", type=str), self)
        self.server.setPlaceholderText("http://localhost:11434/v1")
        if editing:
            form.addRow("Serveradresse", self.server)
        else:
            self.server.hide()
        self.models = QStackedWidget()
        self.models.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.model_fields = {}
        for backend, default in (("local", LOCAL_MODEL), ("openai", DEFAULT_OPENAI_MODEL), ("server", "")):
            field = QComboBox()
            field.setEditable(backend != "local")
            field.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            current = default if backend == "local" else settings.value(f"text/model/{backend}", default, type=str)
            field.addItem(current)
            self.model_fields[backend] = field
            self.models.addWidget(field)
        row = QHBoxLayout()
        row.addWidget(self.models, 1)
        self.load = QPushButton("Modelle laden")
        self.load.clicked.connect(self.discover)
        row.addWidget(self.load)
        form.addRow("Modell", row)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        form.addRow(self.status)
        self.provider.currentIndexChanged.connect(self.update_provider)
        self.provider.setCurrentIndex(max(0, self.provider.findData(settings.value("text/backend", "local"))))
        self.update_provider()

    def update_provider(self):
        backend = self.provider.currentData()
        self.models.setCurrentIndex(self.provider.currentIndex())
        if self.editing:
            self.form.setRowVisible(self.server, backend == "server")
        self.load.setEnabled(self.job is None and backend != "local")

    def config(self, *, discovery=False):
        backend = self.provider.currentData()
        model = self.model_fields[backend].currentText().strip()
        config = {"backend": backend, "model": model}
        if backend == "local":
            return config
        if not discovery and not model:
            raise ValueError("Bitte eine Modell-ID auswählen oder eingeben.")
        if backend == "openai":
            candidate = self.openai_key() if self.openai_key else saved_openai_key(self.settings)
            key = candidate or os.environ.get("OPENAI_API_KEY", "").strip()
            if not key:
                raise ValueError("Bitte den OpenAI API-Schlüssel unter Einstellungen → Transkription hinterlegen.")
            config.update(url=OPENAI_URL, key=key)
        else:
            url = self.server.text().strip()
            endpoint(url)
            key = os.environ.get("MEETING2TXT_TEXT_SERVER_API_KEY", "").strip()
            config.update(url=url, key=key)
        return config

    def discover(self):
        if self.job:
            return
        try:
            config = self.config(discovery=True)
        except (ValueError, OSError) as error:
            self.status.setText(str(error))
            return
        field = self.model_fields[config["backend"]]
        self.status.setText("Modellliste wird geladen …")
        self.job = TextJob(self, sys.executable, self.settings, {"operation": "models", "config": config})
        self.job.completed.connect(lambda result: self.discovered(field, result))
        self.update_provider()
        self.job.launch()

    def discovered(self, field, result):
        self.job.deleteLater()
        self.job = None
        if ids := result.get("models"):
            selected = field.currentText()
            field.clear()
            field.addItems(ids)
            field.setEditText(selected or ids[0])
            self.status.setText(f"{len(ids)} Modelle gefunden. Eine Modell-ID lässt sich auch direkt eingeben.")
        else:
            self.status.setText(result.get("error", "Keine passenden Modelle gefunden. Modell-ID direkt eingeben."))
        self.update_provider()

    def stop(self):
        if self.job:
            job, self.job = self.job, None
            job.completed.disconnect()
            job.kill()
            job.waitForFinished(1500)
            job.deleteLater()

    def save(self):
        self.settings.setValue("text/backend", self.provider.currentData())
        self.settings.setValue("text/server_url", self.server.text().strip())
        for backend in ("openai", "server"):
            self.settings.setValue(f"text/model/{backend}", self.model_fields[backend].currentText().strip())


class TextProcessingDialog(QDialog):
    def __init__(self, text, settings, python, output_path, protected, redact, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Nacharbeit per Prompt · meeting2txt")
        self.resize(900, 690)
        self.settings, self.python = settings, python
        self.output_path, self.protected = output_path, protected
        self.redact = redact
        self.job = None
        layout = QVBoxLayout(self)
        self.options = TextOptions(settings, self)
        layout.addWidget(self.options)
        self.template = QComboBox()
        self.template.addItems(TEMPLATES)
        self.template.setAccessibleName("Vorlage")
        layout.addWidget(self.template)
        self.prompt = QPlainTextEdit()
        self.prompt.setAccessibleName("Arbeitsauftrag")
        self.prompt.setMaximumHeight(95)
        layout.addWidget(self.prompt)
        splitter = QSplitter()
        layout.addWidget(splitter, 1)
        self.source = QPlainTextEdit(text)
        self.source.setAccessibleName("Text für die Nacharbeit")
        self.draft = QPlainTextEdit()
        self.draft.setAccessibleName("Bearbeitbarer Entwurf")
        for heading, editor in (("Text für die Nacharbeit", self.source), ("Bearbeitbarer Entwurf", self.draft)):
            panel = QWidget()
            column = QVBoxLayout(panel)
            column.setContentsMargins(0, 0, 0, 0)
            column.addWidget(QLabel(heading))
            column.addWidget(editor)
            splitter.addWidget(panel)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        self.run_button = QPushButton("Nacharbeit starten")
        self.run_button.clicked.connect(self.run)
        self.save_button = QPushButton("Entwurf speichern …")
        self.save_button.clicked.connect(self.save)
        self.save_button.setEnabled(False)
        close = QPushButton("Schließen")
        close.clicked.connect(self.reject)
        for widget in (self.run_button, self.save_button, close):
            actions.addWidget(widget)
        layout.addLayout(actions)
        self.template.currentTextChanged.connect(self.update_template)
        self.draft.textChanged.connect(lambda: self.save_button.setEnabled(bool(self.draft.toPlainText().strip())))
        self.finished.connect(self.stop)
        self.update_template(self.template.currentText())

    def update_template(self, name):
        self.prompt.setVisible(name != REDACTION)
        self.source.setReadOnly(name == REDACTION)
        self.run_button.setText("Abschnitte prüfen …" if name == REDACTION else "Nacharbeit starten")
        self.prompt.setPlainText(TEMPLATES[name])

    def run(self):
        if self.job:
            return
        redaction = self.template.currentText() == REDACTION
        try:
            config = self.options.config()
        except (ValueError, OSError) as error:
            self.status.setText(str(error))
            return
        if redaction:
            self.redact(config)
            return
        text, prompt = self.source.toPlainText().strip(), self.prompt.toPlainText().strip()
        if not text or not prompt:
            self.status.setText("Bitte einen Text und einen Arbeitsauftrag eingeben.")
            return
        python = self.python if config["backend"] == "local" else sys.executable
        if not python:
            self.status.setText("Die lokale Modellumgebung fehlt.")
            return
        if config["backend"] != "local" and not confirm_send(self, config):
            return
        self.job = TextJob(self, python, self.settings, {
            "operation": "generate", "config": config, "text": text, "prompt": prompt,
        })
        self.job.completed.connect(self.completed)
        self.run_button.setEnabled(False)
        self.template.setEnabled(False)
        self.options.setEnabled(False)
        self.source.setReadOnly(True)
        self.prompt.setReadOnly(True)
        self.status.setText("Text wird bearbeitet …")
        self.job.launch()

    def completed(self, result):
        self.job.deleteLater()
        self.job = None
        self.run_button.setEnabled(True)
        self.template.setEnabled(True)
        self.options.setEnabled(True)
        self.source.setReadOnly(False)
        self.prompt.setReadOnly(False)
        if "text" in result:
            self.draft.setPlainText(result["text"])
            self.status.setText("Entwurf erstellt. Bitte vor dem Speichern prüfen.")
        else:
            self.status.setText(result["error"])

    def stop(self, *_):
        self.options.stop()
        if self.job:
            job, self.job = self.job, None
            job.completed.disconnect()
            job.kill()
            job.waitForFinished(1500)
            job.deleteLater()

    def save(self):
        filename, file_format = QFileDialog.getSaveFileName(self, "Entwurf speichern", str(self.output_path),
                                                  "Markdown (*.md);;Text (*.txt)")
        if not filename:
            return
        target = Path(filename)
        if not target.suffix:
            target = target.with_suffix(".txt" if file_format == "Text (*.txt)" else ".md")
        if target.resolve() in self.protected:
            self.status.setText("Bitte einen anderen Dateinamen wählen. Diese Datei gehört zur Originalaufnahme.")
            return
        output = QSaveFile(str(target))
        data = (self.draft.toPlainText().rstrip() + "\n").encode("utf-8")
        if not output.open(QIODevice.OpenModeFlag.WriteOnly) or output.write(data) != len(data) or not output.commit():
            self.status.setText("Der Entwurf konnte nicht gespeichert werden.")
            return
        log.info("Entwurf gespeichert")
        self.status.setText(f"Entwurf gespeichert: {target.name}")



def confirm_send(parent, config):
    dialog = QMessageBox(parent)
    dialog.setWindowTitle("Text übertragen?")
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    dialog.setText(f"Der angezeigte Text und der Arbeitsauftrag werden gesendet.\n\n"
                   f"Ziel: {config['url']}\nModell: {config['model']}")
    dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    dialog.setDefaultButton(QMessageBox.StandardButton.No)
    return dialog.exec() == QMessageBox.StandardButton.Yes
