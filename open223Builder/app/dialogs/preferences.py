"""Edit → Preferences… : application-wide settings (appearance, autosave).

Theme changes are previewed immediately; OK saves everything (QSettings), Cancel restores the previous state.
New sections go into `PreferencesDialog` as further group boxes.
"""

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QLabel, QSpinBox,
                               QVBoxLayout)

from open223Builder.app import autosave, theme


class PreferencesDialog(QDialog):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self._old_mode = theme.saved_mode()

        appearance = QGroupBox("Appearance")
        form = QFormLayout(appearance)
        self.theme_combo = QComboBox()
        for key, text in theme.MODES:
            self.theme_combo.addItem(text, key)
        self.theme_combo.setCurrentIndex(max(0, self.theme_combo.findData(self._old_mode)))
        self.theme_combo.currentIndexChanged.connect(lambda _: theme.apply_theme(self.mode()))
        form.addRow("Theme:", self.theme_combo)
        hint = QLabel("The drawing paper stays white in every theme.")
        hint.setStyleSheet("color: gray;")
        form.addRow("", hint)

        self.settings = QSettings("EONERC", "open223Builder")
        saving = QGroupBox("Autosave")
        saving_form = QFormLayout(saving)
        self.autosave_spin = QSpinBox()
        self.autosave_spin.setRange(0, 60)
        self.autosave_spin.setSuffix(" min")
        self.autosave_spin.setSpecialValueText("Off")
        self.autosave_spin.setValue(autosave.interval_minutes(self.settings))
        saving_form.addRow("Interval:", self.autosave_spin)
        note = QLabel("Unsaved changes are kept in a recovery file and offered after a crash.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")
        saving_form.addRow("", note)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(appearance)
        layout.addWidget(saving)
        layout.addStretch(1)
        layout.addWidget(buttons)
        self.setMinimumWidth(340)

    def mode(self) -> str:
        return self.theme_combo.currentData()

    def accept(self):
        theme.save_mode(self.mode())
        self.settings.setValue(autosave.SETTINGS_KEY, self.autosave_spin.value())
        super().accept()

    def reject(self):
        if self.mode() != self._old_mode:
            theme.apply_theme(self._old_mode)
        super().reject()
