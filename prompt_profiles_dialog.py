"""Edit a staged set of prompt profiles and publish only on explicit save."""
from copy import deepcopy

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QMessageBox, QPlainTextEdit, QVBoxLayout,
)

from cyber_button import CyberButton as QPushButton
from i18n import tr
from prompt_profiles import (edited_profile, load_profiles, new_profile, profile_name,
                             profile_prompt, save_profiles)


class ProfileManagerDialog(QDialog):
    def __init__(self, settings, parent=None, *, selected=None):
        super().__init__(parent)
        self.settings = settings
        self.original = load_profiles(settings)
        self.profiles = deepcopy(self.original)
        self.loading = False
        self.setWindowTitle(tr("Nacharbeitsprofile verwalten"))
        self.resize(800, 570)
        root = QVBoxLayout(self)
        body = QHBoxLayout()
        root.addLayout(body, 1)
        left = QVBoxLayout()
        self.list = QListWidget()
        self.list.setAccessibleName(tr("Nacharbeitsprofile"))
        left.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.new_button = QPushButton(tr("Neu"))
        self.copy_button = QPushButton(tr("Duplizieren"))
        self.delete_button = QPushButton(tr("Löschen"))
        for button, action in ((self.new_button, self.add_profile),
                               (self.copy_button, self.copy_profile),
                               (self.delete_button, self.delete_profile)):
            row.addWidget(button)
            button.clicked.connect(action)
        left.addLayout(row)
        body.addLayout(left, 1)
        editor = QVBoxLayout()
        self.name = QLineEdit()
        self.name.setMaxLength(120)
        self.name.setAccessibleName(tr("Profilname"))
        caption = QLabel(tr("Profilname"))
        caption.setBuddy(self.name)
        editor.addWidget(caption)
        editor.addWidget(self.name)
        self.prompt = QPlainTextEdit()
        self.prompt.setAccessibleName(tr("Arbeitsauftrag"))
        caption = QLabel(tr("Arbeitsauftrag"))
        caption.setBuddy(self.prompt)
        editor.addWidget(caption)
        editor.addWidget(self.prompt, 1)
        body.addLayout(editor, 2)
        hint = QLabel(tr("Profile gelten für alle Aufnahmen. Speichern übernimmt die Änderungen; Abbrechen verwirft sie."))
        hint.setWordWrap(True)
        root.addWidget(hint)
        buttons = QDialogButtonBox()
        self.save_button = QPushButton(tr("Speichern"))
        self.cancel_button = QPushButton(tr("Abbrechen"))
        buttons.addButton(self.save_button, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(self.cancel_button, QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self.list.currentRowChanged.connect(self.show_profile)
        self.name.textChanged.connect(self.profile_edited)
        self.prompt.textChanged.connect(self.profile_edited)
        self.refresh(selected)

    def refresh(self, selected=None):
        self.list.blockSignals(True)
        self.list.clear()
        for profile in self.profiles:
            self.list.addItem(profile_name(profile) or tr("Ohne Namen"))
        row = next((i for i, profile in enumerate(self.profiles) if profile["id"] == selected), 0)
        self.list.setCurrentRow(row if self.profiles else -1)
        self.list.blockSignals(False)
        self.show_profile()

    def show_profile(self, *_):
        self.loading = True
        row = self.list.currentRow()
        profile = self.profiles[row] if row >= 0 else None
        self.name.setText(profile_name(profile) if profile else "")
        self.prompt.setPlainText(profile_prompt(profile) if profile else "")
        for widget in (self.name, self.prompt, self.copy_button, self.delete_button):
            widget.setEnabled(profile is not None)
        self.loading = False

    def profile_edited(self):
        row = self.list.currentRow()
        if self.loading or row < 0:
            return
        self.profiles[row] = edited_profile(self.profiles[row], self.name.text(), self.prompt.toPlainText())
        self.list.item(row).setText(self.name.text().strip() or tr("Ohne Namen"))

    def unique_name(self, candidate):
        names = {profile_name(profile).casefold() for profile in self.profiles}
        name, number = candidate, 2
        while name.casefold() in names:
            name = tr("{name} {number}", name=candidate, number=number)
            number += 1
        return name

    def add_profile(self):
        profile = new_profile(self.unique_name(tr("Neues Profil")))
        self.profiles.append(profile)
        self.refresh(profile["id"])
        self.name.setFocus()
        self.name.selectAll()

    def copy_profile(self):
        row = self.list.currentRow()
        if row < 0:
            return
        source = self.profiles[row]
        name = self.unique_name(tr("{name} (Kopie)", name=profile_name(source)))
        profile = new_profile(name, profile_prompt(source))
        self.profiles.append(profile)
        self.refresh(profile["id"])

    def delete_profile(self):
        row = self.list.currentRow()
        if row < 0:
            return
        answer = QMessageBox.question(self, tr("Profil löschen"), tr("Profil „{name}“ löschen?", name=profile_name(self.profiles[row])),
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            del self.profiles[row]
            selected = self.profiles[min(row, len(self.profiles) - 1)]["id"] if self.profiles else None
            self.refresh(selected)

    def save(self):
        names = [profile_name(profile).strip().casefold() for profile in self.profiles]
        if len(set(names)) != len(names):
            QMessageBox.warning(self, tr("Nacharbeitsprofile"), tr("Bitte für jedes Profil einen eigenen Namen verwenden."))
            return
        try:
            save_profiles(self.settings, self.profiles, expected=self.original)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, tr("Nacharbeitsprofile"), str(error))
            return
        self.accept()
