"""Download the token-free transcription models on first launch or from settings."""
import json
import os
from collections import deque
import time
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, QTimer
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout
from cyber_button import CyberButton as QPushButton
from i18n import format_number, tr
from model_cache import MODELS
from session_log import component

log = component("modelle.download")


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
    description_values = {}
    title = "Basismodelle einrichten"
    description = (
        "Für die lokale Transkription fehlen noch Modelldateien. "
        "Das Sprachmodell benötigt etwa 486 MB, das deutsche Zeitstempelmodell "
        "etwa 378 MB; kleine Sprachdaten kommen hinzu. Vorhandene Dateien werden "
        "weiterverwendet. Nach dem Download arbeitet die Transkription offline. "
        "Das deutsche Zeitstempelmodell VoxPopuli ist unter CC BY-NC 4.0 "
        "für nicht kommerzielle Nutzung lizenziert. Details unter Einstellungen → Version → Lizenzen.")

    def __init__(self, python, parent=None, cache_dir=None, *, model=None):
        super().__init__(parent)
        self.python = python
        self.model = model
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.process = None
        self.baseline = 0
        self.last_bytes = 0
        self.last_time = 0.0
        self.error = ""
        self.setWindowTitle(tr(self.title))
        self.resize(570, 260)
        layout = QVBoxLayout(self)
        descriptions = {
            "base": "Das Sprachmodell benötigt etwa 486 MB und wird lokal gespeichert.",
            "alignment": "Das deutsche Zeitstempelmodell benötigt etwa 378 MB. "
                         "Die Daten für deutsche Satzgrenzen werden mitgeladen.",
        }
        description = QLabel(tr(descriptions.get(model, self.description), **self.description_values))
        description.setWordWrap(True)
        layout.addWidget(description)
        self.stage = QLabel(tr("Jetzt herunterladen oder später unter Einstellungen → Modelle starten."))
        self.stage.setWordWrap(True)
        layout.addWidget(self.stage)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.transfer = QLabel("")
        layout.addWidget(self.transfer)
        actions = QHBoxLayout()
        self.download_button = QPushButton(tr("Jetzt herunterladen"))
        self.download_button.setObjectName("primary")
        self.download_button.clicked.connect(self.download)
        self.later_button = QPushButton(tr("Später"))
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
        repository = MODELS["base"][0]
        return hub / ("models--" + repository.replace("/", "--")), torch / "hub" / "checkpoints"

    def download(self, *, payload=None):
        log.info(tr("Download angefordert · Worker=%s · Modell=%s"), self.worker, self.model or "Standard")
        self.error = ""
        self.failure = {}
        self.active_stage = None
        self.stage_bytes = 0
        self.progress.setValue(0)
        self.baseline = self.last_bytes = storage_bytes(*self.cache_paths())
        self.last_time = time.monotonic()
        process = QProcess(self)
        self.process = process
        environment = QProcessEnvironment.systemEnvironment()
        if self.cache_dir:
            environment.insert("HF_HUB_CACHE", str(self.cache_dir))
        process.setProcessEnvironment(environment)
        if payload is not None:
            def send():
                process.write(payload)
                process.closeWriteChannel()

            process.started.connect(send)
        process.readyReadStandardOutput.connect(self.read_output)
        process.readyReadStandardError.connect(self.read_error)
        process.finished.connect(self.finished_download)
        process.errorOccurred.connect(lambda error: self.finished_download(-1)
                                     if error == QProcess.ProcessError.FailedToStart else None)
        self.download_button.setEnabled(False)
        self.progress.show()
        self.stage.setText(tr("Modelle werden geladen und danach lokal geprüft …"))
        self.transfer.setText(tr("0 MB geladen · 0 MB/s"))
        self.timer.start()
        args = ["-u", str(Path(__file__).with_name(self.worker)), "--download"]
        if self.model:
            args.extend(["--model", self.model])
        process.start(str(self.python), args)

    def read_output(self):
        if not self.process:
            return
        while self.process.canReadLine():
            try:
                progress = json.loads(bytes(self.process.readLine()))
            except ValueError:
                continue
            if not isinstance(progress, dict):
                continue
            if "error_type" in progress:
                self.failure = progress
            if "percent" not in progress:
                continue
            self.active_stage = progress
            self.stage.setText(progress["label"])
            self.progress.setValue(progress["percent"])
            log.info(tr("Worker=%s · %d %% · %s"), self.worker, progress["percent"], progress["label"])
            self.stage_bytes = storage_bytes(*self.cache_paths())

    def read_error(self):
        if self.process:
            self.error = (self.error + bytes(self.process.readAllStandardError()).decode(errors="replace"))[-1000:]

    def update_transfer(self):
        now = time.monotonic()
        current = storage_bytes(*self.cache_paths())
        elapsed = max(0.1, now - self.last_time)
        speed = max(0, current - self.last_bytes) / elapsed / 1048576
        downloaded = max(0, current - self.baseline) / 1048576
        self.transfer.setText(tr("{size} MB geladen · {speed} MB/s",
                                 size=format_number(downloaded, 1), speed=format_number(speed, 1)))
        self.last_bytes, self.last_time = current, now
        stage = self.active_stage
        if stage and stage["estimate_mb"]:
            fraction = max(0, current - self.stage_bytes) / (stage["estimate_mb"] * 1_000_000)
            portion = int(fraction * (stage["limit"] - stage["percent"]))
            percent = min(stage["limit"] - 1, stage["percent"] + portion)
            self.progress.setValue(max(self.progress.value(), percent))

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
            log.info(tr("Download und Prüfung erfolgreich · Worker=%s"), self.worker)
            self.download_succeeded()
        else:
            log.error(tr("Download oder Prüfung fehlgeschlagen · Worker=%s · Exit=%d · Fortschritt=%d %% · Fehler=%s · HTTP=%s"),
                      self.worker, code, self.progress.value(), self.failure.get("error_type", tr("unbekannt")),
                      self.failure.get("http_status") or "–")
            self.stage.setText(tr("Download oder Prüfung fehlgeschlagen. {detail}",
                                  detail=self.error.strip() or tr("Internetverbindung und Speicherplatz prüfen.")))

    def download_succeeded(self):
        self.progress.setValue(100)
        self.stage.setText(tr("Download abgeschlossen. Die Modelldateien sind geprüft."))
        self.download_button.setText(tr("Fertig"))
        self.download_button.clicked.disconnect(self.download)
        self.download_button.clicked.connect(self.accept)
        self.later_button.hide()

    def reject(self):
        self.timer.stop()
        if self.process:
            log.info(tr("Download abgebrochen · Worker=%s · Fortschritt=%d %%"), self.worker, self.progress.value())
            process, self.process = self.process, None
            process.kill()
            process.waitForFinished(1500)
            process.deleteLater()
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
        self.stage.setText(tr("Verbindung wird aufgebaut und Dateigrößen werden ermittelt …"))
        self.transfer.setText(tr("0,0 MB empfangen · 0,00 MB/s"))
        self.later_button.setText(tr("Abbrechen"))

    def read_output(self):
        if not self.process:
            return
        while self.process.canReadLine():
            try:
                progress = json.loads(bytes(self.process.readLine()))
            except ValueError:
                continue
            if not isinstance(progress, dict):
                continue
            if "error_type" in progress:
                self.failure = progress
            if progress.get("stage") not in {"downloading", "checking"}:
                continue
            previous = self.download_progress
            if (not previous or previous["stage"] != progress["stage"]
                    or progress["ready"] * 10 // progress["total"] != previous["ready"] * 10 // previous["total"]):
                log.info(tr("Qwen · Phase=%s · %.1f / %.1f MB"), progress["stage"],
                         progress["ready"] / 1_000_000, progress["total"] / 1_000_000)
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
            self.transfer.setText(tr("{ready} / {total} MB · {rate} MB/s",
                                     ready=format_number(ready / 1_000_000, 1),
                                     total=format_number(total / 1_000_000, 1),
                                     rate=format_number(rate, 2)))
        if progress and progress["stage"] == "checking":
            self.stage.setText(tr("Empfangene Dateien werden geprüft …"))
        elif progress and now - self.last_data < 3:
            self.stage.setText(tr("Qwen-Modell wird heruntergeladen …"))
        elif now - self.last_data >= 3:
            seconds = int(now - self.last_data)
            self.stage.setText(tr("Warte auf Daten vom Server · seit {seconds} s …", seconds=seconds))

    def download_succeeded(self):
        self.progress.setValue(100)
        self.transfer.setText(tr("{size} MB bereit · {rate} MB/s",
                                 size=format_number(self.download_progress["total"] / 1_000_000, 1),
                                 rate=format_number(0, 2)))
        self.stage.setText(tr("Qwen-Modell vollständig heruntergeladen und geprüft."))
        self.download_button.setText(tr("Fertig"))
        self.download_button.clicked.disconnect(self.download)
        self.download_button.clicked.connect(self.accept)
        self.later_button.hide()
