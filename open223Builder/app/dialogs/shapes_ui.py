"""
Several shapes files (spec F7) and the *Validation → Validation Settings…* dialog
(live validation, canvas markers, info findings; the files themselves are managed in
*Validate → Knowledge Graphs…*, app/dialogs/knowledge_ui.py). `ShapesList` is the older list widget (kept for scripts).

QSettings key `validation/shapes_paths` = ["1|path", "0|path", ...] (first = 223P standard, the others
project conventions, 1 = enabled). The old key `validation/shapes_path` (one file) is migrated once.
A file `<model>.shapes.ttl` next to an opened model is added for that session (`model_shapes_for`).
"""
import os
from typing import List

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout, QWidget
)

from open223Builder.core.validation import (CONVENTIONS_PATH, DEFAULT_SHAPES_PATH, ShapesSource,
                                       decode_sources, encode_sources, is_further_shapes)

KEY = "validation/shapes_paths"
OLD_KEY = "validation/shapes_path"


def default_sources() -> List[ShapesSource]:
    sources = [ShapesSource(DEFAULT_SHAPES_PATH)]
    if os.path.isfile(CONVENTIONS_PATH):
        sources.append(ShapesSource(CONVENTIONS_PATH))
    return sources


def load_sources(settings) -> List[ShapesSource]:
    values = settings.value(KEY, None)
    if isinstance(values, str):
        values = [values]
    decoded = decode_sources(values or [])
    sources = [s for s in decoded if os.path.isfile(s.path)]
    if sources and (not os.path.isfile(decoded[0].path) or is_further_shapes(sources[0].path)):
        # the first entry is the 223P standard: if its file is gone (or settings saved while it was gone put
        # e.g. REQ rules there), put the bundled one back in front; re-add the conventions dropped with it
        sources = default_sources()[:1] + [s for s in sources if s.path != DEFAULT_SHAPES_PATH]
        if os.path.isfile(CONVENTIONS_PATH) and all(s.path != CONVENTIONS_PATH for s in sources):
            sources.insert(1, ShapesSource(CONVENTIONS_PATH))
        settings.setValue(KEY, encode_sources(sources))
    if not sources:
        sources = default_sources()
        old = settings.value(OLD_KEY, "", type=str)
        if old and os.path.isfile(old):                       # migration of the single-file setting
            sources[0] = ShapesSource(old)
        settings.setValue(KEY, encode_sources(sources))
    return sources


def save_sources(settings, sources):
    settings.setValue(KEY, encode_sources([s for s in sources if not getattr(s, 'session_only', False)]))


def model_shapes_for(model_path: str):
    """<model>.shapes.ttl next to the model, as a session-only source (or None)."""
    if not model_path:
        return None
    path = os.path.splitext(model_path)[0] + ".shapes.ttl"
    if not os.path.isfile(path):
        return None
    source = ShapesSource(path, label="Model shapes")
    source.session_only = True
    return source


class ShapesList(QWidget):
    """List of shapes files: checkbox = enabled; the first (223P) can be replaced but not removed."""

    def __init__(self, sources, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        note = QLabel("The model is validated against every checked file. The first file is the "
                      "223P standard; the others are project conventions (findings are grouped "
                      "by file in the validation panel).")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.list = QListWidget()
        layout.addWidget(self.list, 1)
        for index, source in enumerate(sources):
            self._add_row(source, main=index == 0)
        buttons = QHBoxLayout()
        add = QPushButton("Add…")
        add.clicked.connect(self._add)
        remove = QPushButton("Remove")
        remove.clicked.connect(self._remove)
        replace = QPushButton("Replace 223P File…")
        replace.clicked.connect(self._replace_main)
        for b in (add, remove, replace):
            b.setAutoDefault(False)
            buttons.addWidget(b)
        buttons.addStretch(1)
        layout.addLayout(buttons)

    def _add_row(self, source: ShapesSource, main=False):
        row = QListWidgetItem(f"{source.label}  –  {source.path}")
        row.setData(Qt.UserRole, source)
        flags = row.flags() | Qt.ItemIsUserCheckable
        if main:
            flags &= ~Qt.ItemIsUserCheckable
        row.setFlags(flags)
        row.setCheckState(Qt.Checked if (source.enabled or main) else Qt.Unchecked)
        self.list.addItem(row)

    def _add(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add shapes files", os.path.dirname(CONVENTIONS_PATH),
                                                "Turtle Files (*.ttl *.turtle);;All Files (*)")
        known = {self.list.item(i).data(Qt.UserRole).path for i in range(self.list.count())}
        for path in paths:
            if path not in known:
                self._add_row(ShapesSource(path))

    def _remove(self):
        row = self.list.currentRow()
        if row > 0:
            self.list.takeItem(row)

    def _replace_main(self):
        path, _ = QFileDialog.getOpenFileName(self, "223P shapes file", os.path.dirname(DEFAULT_SHAPES_PATH),
                                              "Turtle Files (*.ttl *.turtle);;All Files (*)")
        if path:
            self.list.takeItem(0)
            row = QListWidgetItem(f"223P  –  {path}")
            row.setData(Qt.UserRole, ShapesSource(path, label="223P"))
            self.list.insertItem(0, row)

    def sources(self) -> List[ShapesSource]:
        out = []
        for i in range(self.list.count()):
            row = self.list.item(i)
            source = row.data(Qt.UserRole)
            source.enabled = i == 0 or row.checkState() == Qt.Checked
            out.append(source)
        return out


class ValidationSettingsDialog(QDialog):
    """*Validation → Validation Settings…*: everything about validation in one window.

    values(): {'live', 'markers', 'show_violation', 'show_warning', 'show_info', 'sources',
    'validate_now'}; the window applies them.
    """

    def __init__(self, sources, live: bool, markers: bool, show_info: bool,
                 show_violation: bool = True, show_warning: bool = True, parent=None, knowledge_callback=None):
        super().__init__(parent)
        self.setWindowTitle("Validation Settings")
        self.resize(560, 320)
        self.validate_now = False
        self._sources = list(sources)
        layout = QVBoxLayout(self)

        run = QGroupBox("Running")
        run_layout = QVBoxLayout(run)
        self.live = QCheckBox("Live validation (validate in the background after every edit)")
        self.live.setChecked(live)
        self.live.setToolTip("Switch off for large models (e.g. IFC imports) and use Validate Now (F5)")
        run_layout.addWidget(self.live)
        layout.addWidget(run)

        display = QGroupBox("Display")
        display_layout = QVBoxLayout(display)
        self.markers = QCheckBox("Show markers on the canvas (red/orange: 223P, other shapes: their colour)")
        self.markers.setChecked(markers)
        self.show_violation = QCheckBox("Show violations in the validation panel")
        self.show_violation.setChecked(show_violation)
        self.show_warning = QCheckBox("Show warnings in the validation panel")
        self.show_warning.setChecked(show_warning)
        self.show_info = QCheckBox("Show info findings in the validation panel")
        self.show_info.setChecked(show_info)
        display_layout.addWidget(self.markers)
        display_layout.addWidget(self.show_violation)
        display_layout.addWidget(self.show_warning)
        display_layout.addWidget(self.show_info)
        layout.addWidget(display)

        files = QGroupBox("Shapes, ontologies and instances")
        files_layout = QHBoxLayout(files)
        enabled = [s.label for s in self._sources if s.enabled]
        summary = QLabel("Shapes: " + ", ".join(enabled))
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
                'show_info': self.show_info.isChecked(), 'sources': self._sources,
                'validate_now': self.validate_now}
