"""Guided one-time download of the gated local speaker model."""
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit,
                               QProgressBar, QVBoxLayout)
from cyber_button import CyberButton as QPushButton


class SpeakerSetupDialog(QDialog):
    def __init__(self, python, parent=None, cache_dir=None):
        super().__init__(parent)
        self.python = python
        self.cache_dir = cache_dir
        self.process = None
        self.error = ""
        self.setWindowTitle("Sprechermodell einrichten")
        self.resize(540, 270)
        layout = QVBoxLayout(self)
        instructions = QLabel(
            "1. Bei Hugging Face anmelden und die Bedingungen für "
            "pyannote/speaker-diarization-community-1 annehmen.\n"
            "2. Einen persönlichen Lesetoken erstellen.\n"
            "3. Token unten eingeben; das Modell wird einmalig heruntergeladen. "
            "Danach läuft die Sprechererkennung lokal.")
        instructions.setWordWrap(True)
        layout.addWidget(instructions)
        links = QHBoxLayout()
        for title, url in (("Modellbedingungen öffnen", "https://huggingface.co/pyannote/speaker-diarization-community-1"),
                           ("Lesetoken erstellen", "https://huggingface.co/settings/tokens")):
            button = QPushButton(title)
            button.clicked.connect(lambda _, link=url: QDesktopServices.openUrl(QUrl(link)))
            links.addWidget(button)
        layout.addLayout(links)
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token.setPlaceholderText("Hugging-Face-Lesetoken")
        layout.addWidget(self.token)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.status = QLabel("Der Token wird nur für diesen Download verwendet und nicht gespeichert.")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        actions = QHBoxLayout()
        self.download_button = QPushButton("Modell herunterladen")
        self.download_button.setObjectName("primary")
        self.download_button.clicked.connect(self.download)
        close_button = QPushButton("Schließen")
        close_button.clicked.connect(self.reject)
        actions.addWidget(self.download_button)
        actions.addWidget(close_button)
        layout.addLayout(actions)

    def download(self):
        token = self.token.text().strip()
        if not token:
            self.status.setText("Bitte zuerst einen Lesetoken eingeben.")
            return
        self.token.clear()
        self.error = ""
        process = QProcess(self)
        if self.cache_dir:
            environment = QProcessEnvironment.systemEnvironment()
            environment.insert("HF_HUB_CACHE", str(self.cache_dir))
            process.setProcessEnvironment(environment)
        self.process = process
        process.readyReadStandardError.connect(self.read_error)
        process.finished.connect(self.finished_download)
        self.download_button.setEnabled(False)
        self.progress.show()
        self.status.setText("Sprechermodell wird geladen und geprüft …")
        process.start(str(self.python), ["-u", str(Path(__file__).with_name("setup_speaker_model.py")), "--download"])
        if process.waitForStarted(3000):
            process.write((token + "\n").encode("utf-8"))
            process.closeWriteChannel()
        else:
            self.finished_download(-1)

    def read_error(self):
        if self.process:
            self.error = (self.error + bytes(self.process.readAllStandardError()).decode(errors="replace"))[-1000:]

    def finished_download(self, code, *_):
        if not self.process:
            return
        self.read_error()
        self.process.deleteLater()
        self.process = None
        self.progress.hide()
        self.download_button.setEnabled(True)
        if code == 0:
            self.accept()
        else:
            self.status.setText(self.error.strip() or "Download fehlgeschlagen. Token und Modellzugang prüfen.")

    def reject(self):
        if self.process:
            self.process.kill()
            self.process.waitForFinished(1500)
            self.process = None
        super().reject()
