"""Guided one-time download of the gated local speaker model."""
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLineEdit

from base_model_setup_dialog import BaseModelSetupDialog
from cyber_button import CyberButton as QPushButton
from i18n import tr
from model_cache import MODELS, default_cache, model_locations
from session_log import component

log = component("modelle.sprecher")
REPOSITORY = MODELS["speaker"][0]


class SpeakerSetupDialog(BaseModelSetupDialog):
    worker = "setup_speaker_model.py"
    title = "Sprechermodell einrichten"
    description_values = {"repository": REPOSITORY}
    description = (
        "Bei Hugging Face anmelden und die Bedingungen für {repository} annehmen. "
        "Danach einen persönlichen Lesetoken eingeben. Er wird nur für diesen Download verwendet."
    )

    def __init__(self, python, parent=None, cache_dir=None):
        super().__init__(python, parent, cache_dir)
        links = QHBoxLayout()
        for title, url in ((tr("Modellbedingungen öffnen"), f"https://huggingface.co/{REPOSITORY}"),
                           (tr("Lesetoken erstellen"), "https://huggingface.co/settings/tokens")):
            button = QPushButton(title)
            button.clicked.connect(lambda _, link=url: QDesktopServices.openUrl(QUrl(link)))
            links.addWidget(button)
        self.layout().insertLayout(1, links)
        self.token = QLineEdit()
        self.token.setEchoMode(QLineEdit.EchoMode.Password)
        self.token.setPlaceholderText(tr("Hugging-Face-Lesetoken"))
        self.layout().insertWidget(2, self.token)
        self.stage.setText(tr("Der Token wird nicht gespeichert."))
        self.download_button.setText(tr("Modell herunterladen"))

    def cache_paths(self):
        cache = Path(self.cache_dir) if self.cache_dir else default_cache()
        return (model_locations(cache)["speaker"],)

    def download(self):
        token = self.token.text().strip()
        if not token:
            self.stage.setText(tr("Bitte zuerst einen Lesetoken eingeben."))
            log.info(tr("Download nicht gestartet · Lesetoken fehlt"))
            return
        self.token.clear()
        super().download(payload=(token + "\n").encode("utf-8"))
        self.later_button.setText(tr("Abbrechen"))
