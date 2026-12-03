"""Review optional local suggestions and select segments for a separate export."""
import json
import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, Qt
from PySide6.QtWidgets import (
    QDialog, QHeaderView, QHBoxLayout, QLabel, QLineEdit, QProgressBar,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from base_model_setup_dialog import RedactionModelSetupDialog
from cyber_button import CyberButton as QPushButton
from model_cache import configured_cache, default_cache
from redact_worker import model_path
from text_processing_dialog import confirm_send
from transcripts import _milliseconds, _stamp
from session_log import component

log = component("bereinigung")


class RedactionDialog(QDialog):
    def __init__(self, segments, python, settings, parent=None, *, remote=None):
        super().__init__(parent)
        self.setWindowTitle("Private Stellen bereinigen · meeting2txt")
        self.resize(820, 600)
        self.segments = segments
        self.python = python
        self.remote = remote
        self.settings = settings
        self.cache = configured_cache(settings) or default_cache()
        self.process = None
        self.selected = set()

        layout = QVBoxLayout(self)
        description = QLabel("Markierte Abschnitte werden im Export durch [privat] ersetzt. "
                             "Prüfe auch unmarkierte Abschnitte und die Sprechernamen.")
        description.setWordWrap(True)
        layout.addWidget(description)
        self.rule = QLineEdit("Private Nebengespräche, private Adressen und Telefonnummern")
        self.rule.setMaxLength(2000)
        self.rule.setAccessibleName("Regel für private Inhalte")
        layout.addWidget(self.rule)
        actions = QHBoxLayout()
        self.download_button = QPushButton("Modell herunterladen (3,1 GB) …")
        self.download_button.clicked.connect(self.setup_model)
        actions.addWidget(self.download_button)
        self.suggest_button = QPushButton("Vorschläge suchen" if remote else "Lokal Vorschläge suchen")
        self.suggest_button.clicked.connect(self.start)
        actions.addWidget(self.suggest_button)
        actions.addStretch()
        layout.addLayout(actions)
        self.status = QLabel(
            "Du kannst Abschnitte direkt in der Liste auswählen."
            if self.python or self.remote else
            "Die WhisperX-Umgebung fehlt. Du kannst Abschnitte von Hand auswählen.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.hide()
        layout.addWidget(self.progress)
        self.table = QTableWidget(len(segments), 3)
        self.table.setHorizontalHeaderLabels(["Privat", "Zeit · Sprecher", "Originaltext"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        for row, segment in enumerate(segments):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable |
                           Qt.ItemFlag.ItemIsUserCheckable)
            check.setCheckState(Qt.CheckState.Unchecked)
            self.table.setItem(row, 0, check)
            stamp = _stamp(_milliseconds(segment["start"])).split(",")[0]
            for column, value in ((1, f"{stamp} · {segment['speaker']}"), (2, segment["text"])):
                item = QTableWidgetItem(value)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.table.setItem(row, column, item)
        self.table.resizeRowsToContents()
        self.table.itemChanged.connect(self.controls)
        layout.addWidget(self.table, 1)
        bottom = QHBoxLayout()
        self.export_button = QPushButton("Bereinigte Kopie exportieren …")
        self.export_button.clicked.connect(self.accept_selection)
        bottom.addWidget(self.export_button)
        self.cancel_button = QPushButton("Schließen")
        self.cancel_button.clicked.connect(self.cancel_or_close)
        bottom.addWidget(self.cancel_button)
        bottom.addStretch()
        layout.addLayout(bottom)
        self.rule.textChanged.connect(self.controls)
        self.finished.connect(self.stop)
        self.controls()

    def marked(self):
        return {row for row in range(self.table.rowCount())
                if self.table.item(row, 0).checkState() == Qt.CheckState.Checked}

    def controls(self, *_):
        idle = self.process is None
        installed = model_path(self.cache) is not None
        self.download_button.setVisible(not self.remote and not installed)
        self.download_button.setEnabled(idle and self.python is not None)
        self.suggest_button.setEnabled(idle and bool(self.remote or (installed and self.python is not None))
                                       and bool(self.rule.text().strip()))
        self.export_button.setEnabled(idle and bool(self.marked()))
        self.cancel_button.setText("Vorgang abbrechen" if not idle else "Schließen")

    def accept_selection(self):
        self.selected = self.marked()
        if self.selected:
            self.accept()

    def setup_model(self):
        dialog = RedactionModelSetupDialog(self.python, self, cache_dir=self.cache)
        try:
            if dialog.exec():
                self.status.setText("Modell bereit. Die Suche läuft offline.")
        finally:
            dialog.deleteLater()
        self.controls()

    def start(self):
        if self.remote and not confirm_send(self, self.remote):
            return
        log.info("Bereinigung startet · Anbieter=%s", self.remote["backend"] if self.remote else "local")
        process = QProcess(self)
        self.process = process
        self.ids = None
        self.skipped = 0
        self.error = ""
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONIOENCODING", "utf-8")
        environment.insert("HF_HUB_CACHE", str(self.cache))
        environment.insert("HF_HUB_DISABLE_PROGRESS_BARS", "1")
        for key in ("OPENAI_API_KEY", "MEETING2TXT_SERVER_API_KEY", "MEETING2TXT_TEXT_SERVER_API_KEY"):
            environment.remove(key)
        process.setProcessEnvironment(environment)
        process.setStandardErrorFile(QProcess.nullDevice())
        process.readyReadStandardOutput.connect(self.read_events)
        process.finished.connect(self.completed)
        process.errorOccurred.connect(lambda error: (
            self.completed(-1) if error == QProcess.ProcessError.FailedToStart else None))
        worker = "text_worker.py" if self.remote else "redact_worker.py"
        args = [str(Path(__file__).with_name(worker))]
        data = {"rule": self.rule.text().strip(),
                "texts": [segment["text"] for segment in self.segments]}
        if self.remote:
            data.update(config=self.remote, operation="redact")

        def send_request():
            process.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))
            process.closeWriteChannel()

        process.started.connect(send_request)
        self.status.setText("Text wird geprüft …")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.show()
        self.controls()
        process.start(sys.executable if self.remote else str(self.python), args)

    def read_events(self):
        if not self.process:
            return
        while self.process.canReadLine():
            try:
                data = json.loads(bytes(self.process.readLine()))
            except ValueError:
                continue
            if "progress" in data:
                log.info("Textblock wird geprüft · %d/%d", data["progress"], data["total"])
                self.progress.setValue(99 * (data["progress"] - 1) // data["total"])
                self.status.setText(f"Prüfe Textblock {data['progress']} von {data['total']} …")
            elif "ids" in data:
                self.ids = data["ids"]
                self.skipped = data["skipped"]
            elif "error" in data:
                log.error("Bereinigung meldet einen Fehler · Typ=%s · HTTP=%s",
                          data.get("error_type", "unbekannt"), data.get("http_status") or "–")
                self.error = data["error"]

    def completed(self, code, *_):
        if not self.process:
            return
        log.info("Bereinigung beendet · Exit=%d", code)
        self.read_events()
        self.process.deleteLater()
        self.process = None
        if code:
            self.status.setText(self.error or "Vorgang fehlgeschlagen. Prüfe Modellumgebung und Speicher.")
        elif self.ids is not None:
            self.progress.setValue(100)
            self.table.blockSignals(True)
            for index in self.ids:
                self.table.item(index - 1, 0).setCheckState(Qt.CheckState.Checked)
            self.table.blockSignals(False)
            message = f"{len(self.ids)} Vorschläge. Bitte prüfe die Abschnitte vor dem Export."
            if self.skipped:
                message += f" Für {self.skipped} Textblöcke fehlen auswertbare Vorschläge."
            self.status.setText(message)
        else:
            self.status.setText("Die Suche hat kein auswertbares Ergebnis geliefert.")
        self.controls()

    def stop(self, *_):
        if self.process:
            process, self.process = self.process, None
            process.kill()
            process.waitForFinished(1500)
            process.deleteLater()
            self.progress.hide()

    def cancel_or_close(self):
        if self.process:
            self.stop()
            self.status.setText("Vorgang abgebrochen.")
            self.controls()
        else:
            self.reject()
