"""Edit → Preferences… : application-wide settings (currently: appearance).

Changes are previewed immediately; OK saves them (QSettings), Cancel restores the previous state.
New sections go into `PreferencesDialog` as further group boxes.
"""

from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QLabel, QVBoxLayout

from open223Builder.app import theme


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

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(appearance)
        layout.addStretch(1)
        layout.addWidget(buttons)
        self.setMinimumWidth(340)

    def mode(self) -> str:
        return self.theme_combo.currentData()

    def accept(self):
        theme.save_mode(self.mode())
        super().accept()

    def reject(self):
        if self.mode() != self._old_mode:
            theme.apply_theme(self._old_mode)
        super().reject()
