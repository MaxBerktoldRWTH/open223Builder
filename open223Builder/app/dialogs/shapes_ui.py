"""
*Validation → Validation Settings…* dialog (live validation, slow 223P checks on / off, canvas markers, shown
severities). The knowledge
files and passes themselves are managed in *Validate → Knowledge Graphs…* (app/dialogs/knowledge_ui.py).
"""
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout
)

from open223Builder.core.validation import OPTIONAL_CHECKS


class ValidationSettingsDialog(QDialog):
    """*Validation → Validation Settings…*: everything about validation in one window.

    values(): {'live', 'markers', 'show_violation', 'show_warning', 'show_info', 'validate_now', 'skipped_checks'};
    the window applies them. `labels`: labels of the files that run as shapes (summary line); `skipped_checks`:
    core.validation.OPTIONAL_CHECKS keys that are off (one checkbox each, checked = runs).
    """

    def __init__(self, labels, live: bool, markers: bool, show_info: bool,
                 show_violation: bool = True, show_warning: bool = True, parent=None, knowledge_callback=None,
                 skipped_checks=()):
        super().__init__(parent)
        self.setWindowTitle("Validation Settings")
        self.resize(560, 440)
        self.validate_now = False
        self._labels = list(labels)
        layout = QVBoxLayout(self)

        run = QGroupBox("Running")
        run_layout = QVBoxLayout(run)
        self.live = QCheckBox("Live validation (validate in the background after every edit)")
        self.live.setChecked(live)
        self.live.setToolTip("Switch off for large models (e.g. IFC imports) and use Validate Now (F5)")
        run_layout.addWidget(self.live)
        layout.addWidget(run)

        slow = QGroupBox("Slow 223P checks (switch off to validate faster)")
        slow_layout = QVBoxLayout(slow)
        self.checks = {}
        for check in OPTIONAL_CHECKS:
            box = QCheckBox(check.label)
            box.setChecked(check.key not in skipped_checks)
            box.setToolTip(check.description)
            slow_layout.addWidget(box)
            self.checks[check.key] = box
        note = QLabel("Together about half of the 223P validation time. Switched off, their findings are missing "
                      "for every run (live and Validate Now).")
        note.setWordWrap(True)
        slow_layout.addWidget(note)
        layout.addWidget(slow)

        display = QGroupBox("Display")
        display_layout = QVBoxLayout(display)
        self.markers = QCheckBox("Show markers on the canvas (red/orange: 223P, other shapes: their colour)")
        self.markers.setChecked(markers)
        self.show_violation = QCheckBox("Show violations (validation panel and canvas markers)")
        self.show_violation.setChecked(show_violation)
        self.show_warning = QCheckBox("Show warnings (validation panel and canvas markers)")
        self.show_warning.setChecked(show_warning)
        self.show_info = QCheckBox("Show info findings in the validation panel")
        self.show_info.setChecked(show_info)
        display_layout.addWidget(self.markers)
        display_layout.addWidget(self.show_violation)
        display_layout.addWidget(self.show_warning)
        display_layout.addWidget(self.show_info)
        layout.addWidget(display)

        files = QGroupBox("Knowledge files and passes")
        files_layout = QHBoxLayout(files)
        summary = QLabel("Shapes: " + ", ".join(self._labels))
        summary.setWordWrap(True)
        files_layout.addWidget(summary, 1)
        if knowledge_callback is not None:
            button = QPushButton("Knowledge Graphs…")
            button.setAutoDefault(False)
            button.clicked.connect(lambda: (self.reject(), knowledge_callback()))
            files_layout.addWidget(button)
        layout.addWidget(files)
        layout.addStretch(1)

        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        now = box.addButton("OK && Validate Now", QDialogButtonBox.AcceptRole)
        now.clicked.connect(lambda: setattr(self, 'validate_now', True))
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

    def values(self) -> dict:
        return {'live': self.live.isChecked(), 'markers': self.markers.isChecked(),
                'show_violation': self.show_violation.isChecked(),
                'show_warning': self.show_warning.isChecked(),
                'show_info': self.show_info.isChecked(), 'validate_now': self.validate_now,
                'skipped_checks': [key for key, box in self.checks.items() if not box.isChecked()]}
