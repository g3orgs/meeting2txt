"""Download the token-free transcription models on first launch or from settings."""
import json
import os
from collections import deque
import time
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, QTimer
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout
from cyber_button import CyberButton as QPushButton


def storage_bytes(*directories):
    total = 0
    for directory in directories:
        if not directory:
            continue
        for root, _, files in os.walk(directory):
            for name in files:
                try:
                    total += (Path(root) / name).stat().st_size
                except OSError:
                    pass
    return total


class BaseModelSetupDialog(QDialog):
    worker = "prepare_models.py"
    title = "Basismodelle einrichten"
    description = (
        "Für die lokale Transkription fehlen noch Modelldateien. "
        "Das Sprachmodell benötigt etwa 486 MB, das deutsche Zeitstempelmodell "
        "etwa 378 MB; kleine Sprachdaten kommen hinzu. Vorhandene Dateien werden "
        "weiterverwendet. Nach dem Download arbeitet die Transkription offline. "
        "Das deutsche Zeitstempelmodell VoxPopuli ist unter CC BY-NC 4.0 "
        "für nicht kommerzielle Nutzung lizenziert. Details unter Einstellungen → Version → Lizenzen.")

    def __init__(self, python, parent=None, cache_dir=None):
        super().__init__(parent)
        self.python = python
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.process = None
        self.baseline = 0
        self.last_bytes = 0
        self.last_time = 0.0
        self.error = ""
        self.setWindowTitle(self.title)
        self.resize(570, 260)
        layout = QVBoxLayout(self)
        description = QLabel(self.description)
        description.setWordWrap(True)
        layout.addWidget(description)
        self.stage = QLabel("Jetzt herunterladen oder später unter Einstellungen → Modelle starten.")
        self.stage.setWordWrap(True)
        layout.addWidget(self.stage)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.transfer = QLabel("")
        layout.addWidget(self.transfer)
        actions = QHBoxLayout()
        self.download_button = QPushButton("Jetzt herunterladen")
        self.download_button.setObjectName("primary")
        self.download_button.clicked.connect(self.download)
        self.later_button = QPushButton("Später")
        self.later_button.clicked.connect(self.reject)
        actions.addWidget(self.download_button)
        actions.addWidget(self.later_button)
        actions.addStretch()
        layout.addLayout(actions)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.update_transfer)

    def cache_paths(self):
        cache_home = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        hub = self.cache_dir or Path(os.environ.get("HF_HUB_CACHE") or
                                     Path(os.environ.get("HF_HOME") or cache_home / "huggingface") / "hub")
        torch = Path(os.environ.get("TORCH_HOME") or cache_home / "torch")
        return hub, torch

    def download(self):
        self.error = ""
        self.baseline = self.last_bytes = storage_bytes(*self.cache_paths())
        self.last_time = time.monotonic()
        process = QProcess(self)
        self.process = process
        environment = QProcessEnvironment.systemEnvironment()
        if self.cache_dir:
            environment.insert("HF_HUB_CACHE", str(self.cache_dir))
        process.setProcessEnvironment(environment)
        process.readyReadStandardOutput.connect(self.read_output)
        process.readyReadStandardError.connect(self.read_error)
        process.finished.connect(self.finished_download)
        process.errorOccurred.connect(lambda error: self.finished_download(-1)
                                     if error == QProcess.ProcessError.FailedToStart else None)
        self.download_button.setEnabled(False)
        self.progress.show()
        self.stage.setText("Modelle werden geladen und danach lokal geprüft …")
        self.transfer.setText("0 MB geladen · 0 MB/s")
        self.timer.start()
        process.start(str(self.python), ["-u", str(Path(__file__).with_name(self.worker)), "--download"])

    def read_output(self):
        if not self.process:
            return
        output = bytes(self.process.readAllStandardOutput()).decode(errors="replace")
        for line in output.splitlines():
            if line.strip():
                self.stage.setText(line.strip())

    def read_error(self):
        if self.process:
            self.error = (self.error + bytes(self.process.readAllStandardError()).decode(errors="replace"))[-1000:]

    def update_transfer(self):
        now = time.monotonic()
        current = storage_bytes(*self.cache_paths())
        elapsed = max(0.1, now - self.last_time)
        speed = max(0, current - self.last_bytes) / elapsed / 1048576
        downloaded = max(0, current - self.baseline) / 1048576
        self.transfer.setText(f"{downloaded:.1f} MB geladen · {speed:.1f} MB/s")
        self.last_bytes, self.last_time = current, now

    def finished_download(self, code, *_):
        if not self.process:
            return
        self.read_output()
        self.read_error()
        self.timer.stop()
        self.update_transfer()
        self.process.deleteLater()
        self.process = None
        self.download_button.setEnabled(True)
        if code == 0:
            self.download_succeeded()
        else:
            self.progress.hide()
            self.stage.setText("Download oder Prüfung fehlgeschlagen. " +
                               (self.error.strip() or "Internetverbindung und Speicherplatz prüfen."))

    def download_succeeded(self):
        self.accept()

    def reject(self):
        self.timer.stop()
        if self.process:
            self.process.kill()
            self.process.waitForFinished(1500)
            self.process = None
        super().reject()


class RedactionModelSetupDialog(BaseModelSetupDialog):
    worker = "redact_worker.py"
    title = "Bereinigungsmodell herunterladen"
    description = ("Das optionale Modell Qwen2.5 1.5B Instruct benötigt etwa 3,1 GB. "
                   "Nach dem Download sucht es offline nach privaten Transkriptstellen.")


    def cache_paths(self):
        # The worker reports bytes from the active Qwen download directly.
        return ()

    def download(self):
        now = time.monotonic()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.samples = deque([(now, 0)])
        self.last_data = now
        self.download_progress = None
        super().download()
        self.stage.setText("Verbindung wird aufgebaut und Dateigrößen werden ermittelt …")
        self.transfer.setText("0,0 MB empfangen · 0,00 MB/s")
        self.later_button.setText("Abbrechen")

    def read_output(self):
        if not self.process:
            return
        while self.process.canReadLine():
            try:
                progress = json.loads(bytes(self.process.readLine()))
            except ValueError:
                continue
            if progress.get("stage") not in {"downloading", "checking"}:
                continue
            if progress["received"] > (self.download_progress or {}).get("received", 0):
                self.last_data = time.monotonic()
            self.download_progress = progress

    def update_transfer(self):
        now = time.monotonic()
        progress = self.download_progress
        received = progress["received"] if progress else 0
        self.samples.append((now, received))
        while len(self.samples) > 2 and now - self.samples[1][0] >= 4:
            self.samples.popleft()
        elapsed = max(0.1, now - self.samples[0][0])
        rate = (received - self.samples[0][1]) / elapsed / 1_000_000
        if progress:
            ready, total = progress["ready"], progress["total"]
            self.progress.setValue(min(99, 100 * ready // total))
            self.transfer.setText((f"{ready / 1_000_000:.1f} / {total / 1_000_000:.1f} MB"
                                   f" · {rate:.2f} MB/s").replace(".", ","))
        if progress and progress["stage"] == "checking":
            self.stage.setText("Empfangene Dateien werden geprüft …")
        elif progress and now - self.last_data < 3:
            self.stage.setText("Qwen-Modell wird heruntergeladen …")
        elif now - self.last_data >= 3:
            seconds = int(now - self.last_data)
            self.stage.setText(f"Warte auf Daten vom Server · seit {seconds} s …")

    def download_succeeded(self):
        self.progress.setValue(100)
        self.transfer.setText((f"{self.download_progress['total'] / 1_000_000:.1f} MB bereit"
                               " · 0,00 MB/s").replace(".", ","))
        self.stage.setText("Qwen-Modell vollständig heruntergeladen und geprüft.")
        self.download_button.setText("Fertig")
        self.download_button.clicked.disconnect(self.download)
        self.download_button.clicked.connect(self.accept)
        self.later_button.hide()
