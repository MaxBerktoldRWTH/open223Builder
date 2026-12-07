"""
*Validate → Knowledge Graphs…*: the files validation works with, in three sections.

* **Shapes** – what is checked. First row = 223P (checks the model alone; can be replaced, not removed).
  Every further file checks the model + ontologies + instances; each has a label and a colour (badges on the
  canvas, *Source* column of the validation panel). App-wide: QSettings `validation/shapes_paths`
  (shapes_ui.load_sources / save_sources).
* **Ontologies** – class definitions (TBox), e.g. the REQ vocabulary. App-wide: `validation/ontology_paths`;
  default = REQ `req.ttl` when the REQ project is found (validation.req_dir). 223P, Brick (incl. the REC room
  tree) and QUDT are built in and listed read-only.
* **Instances** – extra data (ABox), e.g. a room book. Per project: saved in the model file as
  `visu:canvas visu:instanceFile "<path relative to the model>"`, always loaded (no on/off).

Files are re-read automatically when they change on disk (validation.load_graph); *Reload* refreshes the
status column. No Qt in the helpers above the dialog class.
"""
import datetime
import os
import subprocess
import sys
from typing import List

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QColorDialog, QDialog, QDialogButtonBox, QFileDialog, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout
)

from open223Builder.core import validation
from open223Builder.core.validation import (BRICK_PATH, DEFAULT_SHAPES_PATH, INSTANCE, ONTOLOGY, SHAPES, ShapesSource,
                                       decode_sources, describe_source, encode_sources)

ONTOLOGY_KEY = "validation/ontology_paths"
REQ_SHAPES_KEY = "validation/req_shapes_offered"     # legacy flag: the LEGACY_OFFERED files were appended
REQ_OFFERED_KEY = "validation/req_shapes_offered_files"   # REQ shapes files (relative) already appended once
LEGACY_OFFERED = ("rules/req_rules.ttl", "rules/link_223p.ttl")
DEFAULT_COLOR = "#7a3db8"                           # violet: further shapes without own colour
PALETTE = ("#7a3db8", "#1f8a70", "#c2185b", "#3949ab", "#8d6e00", "#00838f", "#5d4037", "#d84315")
TURTLE_FILTER = "Turtle Files (*.ttl *.turtle);;All Files (*)"


# --- settings (no Qt widgets) ---------------------------------------------------------------------

def default_ontologies() -> List[ShapesSource]:
    return [ShapesSource(p, kind=ONTOLOGY) for p in validation.req_files(validation.REQ_ONTOLOGIES)]


def load_ontologies(settings) -> List[ShapesSource]:
    values = settings.value(ONTOLOGY_KEY, None)
    if values is None:
        sources = default_ontologies()
        settings.setValue(ONTOLOGY_KEY, encode_sources(sources))
        return sources
    if isinstance(values, str):
        values = [values]
    return decode_sources(values, kind=ONTOLOGY)


def save_ontologies(settings, sources):
    settings.setValue(ONTOLOGY_KEY, encode_sources(sources))


def offer_req_shapes(settings, sources: List[ShapesSource]) -> List[ShapesSource]:
    """Append REQ's rules (disabled) to the shapes list, each file once (one added to REQ later is offered then),
    so they can be switched on in the window. Drops REQ files that REQ has removed (`REQ_REMOVED_SHAPES`) and
    that no longer exist."""
    def norm(path):
        return os.path.normcase(os.path.abspath(path))

    offered = settings.value(REQ_OFFERED_KEY, None)
    if offered is None:     # older settings: a flag for the first REQ files
        offered = list(LEGACY_OFFERED) if settings.value(REQ_SHAPES_KEY, False, type=bool) else []
    elif isinstance(offered, str):
        offered = [offered]
    root = validation.req_dir()
    if root:
        removed = {norm(os.path.join(root, rel)) for rel in validation.REQ_REMOVED_SHAPES}
        sources = [s for s in sources if norm(s.path) not in removed or os.path.isfile(s.path)]
    known = {norm(s.path) for s in sources}
    req_known = [s for s in sources if root and norm(s.path).startswith(norm(root))]
    used = {s.color for s in sources}
    color = req_known[0].color if req_known else next((c for c in PALETTE[1:] if c not in used), PALETTE[1])
    for rel in validation.REQ_SHAPES:
        if rel in offered:
            continue
        for path in validation.req_files((rel,)):
            if norm(path) not in known:
                sources.append(ShapesSource(path, enabled=False, color=color))
            offered.append(rel)
    settings.setValue(REQ_OFFERED_KEY, offered)
    return sources


def next_color(sources) -> str:
    used = {s.color or DEFAULT_COLOR for s in sources}
    return next((c for c in PALETTE if c not in used), PALETTE[len(sources) % len(PALETTE)])


def relative_instance_path(path: str, model_path: str) -> str:
    """Path stored in the model file: relative to the model's folder when possible (else absolute)."""
    if not model_path:
        return path
    try:
        return os.path.relpath(path, os.path.dirname(os.path.abspath(model_path))).replace("\\", "/")
    except ValueError:              # other drive on Windows
        return path


def resolve_instance_path(stored: str, model_path: str) -> str:
    if os.path.isabs(stored) or not model_path:
        return os.path.normpath(stored)
    return os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(model_path)), stored))


def color_icon(color: str) -> QIcon:
    pixmap = QPixmap(14, 14)
    pixmap.fill(QColor(color))
    return QIcon(pixmap)


def show_in_folder(path: str):
    folder = os.path.dirname(path) if os.path.isfile(path) else path
    if not os.path.isdir(folder):
        return
    if sys.platform.startswith("win"):
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)] if os.path.isfile(path) else
                         ["explorer", os.path.normpath(folder)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", folder])
    else:
        subprocess.Popen(["xdg-open", folder])


# --- dialog ---------------------------------------------------------------------------------------

class _Section(QGroupBox):
    """One list of files (tree with Name · Colour · Status · Path) + buttons."""

    COL_NAME, COL_COLOR, COL_STATUS, COL_PATH = range(4)

    def __init__(self, title, note, kind, sources, parent=None, builtin=()):
        super().__init__(title, parent)
        self.kind = kind
        layout = QVBoxLayout(self)
        label = QLabel(note)
        label.setWordWrap(True)
        label.setStyleSheet("color: gray")
        layout.addWidget(label)
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Name", "Colour" if kind == SHAPES else "", "Status", "Path"])
        if kind != SHAPES:
            self.tree.hideColumn(self.COL_COLOR)
        header = self.tree.header()
        header.setSectionResizeMode(self.COL_PATH, QHeaderView.Stretch)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        layout.addWidget(self.tree, 1)
        for name, path in builtin:
            row = QTreeWidgetItem([name, "", "built in (class hierarchy / units)", path])
            row.setFlags(Qt.ItemIsEnabled)
            row.setForeground(self.COL_NAME, QBrush(QColor("gray")))
            row.setData(0, Qt.UserRole, None)
            self.tree.addTopLevelItem(row)
        for index, source in enumerate(sources):
            self._add_row(source, main=(kind == SHAPES and index == 0))

        buttons = QHBoxLayout()
        self.add_button = self._button(buttons, "Add…", self._add)
        self._button(buttons, "Remove", self._remove)
        if kind == SHAPES:
            self._button(buttons, "Up", lambda: self._move(-1))
            self._button(buttons, "Down", lambda: self._move(1))
            self._button(buttons, "Colour…", self._pick_color)
            self._button(buttons, "Replace 223P File…", self._replace_main)
        self._button(buttons, "Show in Folder", self._show_in_folder)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        for column in (self.COL_NAME, self.COL_COLOR, self.COL_STATUS):
            self.tree.resizeColumnToContents(column)

    @staticmethod
    def _button(layout, text, slot):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return button

    # rows
    def _add_row(self, source: ShapesSource, main=False, at=None):
        row = QTreeWidgetItem([source.label, "", "", source.path])
        row.setData(0, Qt.UserRole, source)
        row.setData(0, Qt.UserRole + 1, main)
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if not main:
            flags |= Qt.ItemIsEditable          # label
            if self.kind != INSTANCE:
                flags |= Qt.ItemIsUserCheckable
        row.setFlags(flags)
        if self.kind != INSTANCE and not main:
            row.setCheckState(self.COL_NAME, Qt.Checked if source.enabled else Qt.Unchecked)
        if main:
            row.setText(self.COL_COLOR, "red / orange")
            row.setToolTip(self.COL_COLOR, "223P findings use the severity colours")
        self._paint(row)
        if at is None:
            self.tree.addTopLevelItem(row)
        else:
            self.tree.insertTopLevelItem(at, row)
        return row

    def _paint(self, row):
        source = row.data(0, Qt.UserRole)
        if source is None:
            return
        if self.kind == SHAPES and not row.data(0, Qt.UserRole + 1):
            color = source.color or DEFAULT_COLOR
            row.setIcon(self.COL_COLOR, color_icon(color))
            row.setText(self.COL_COLOR, color)
        info = describe_source(source)
        row.setText(self.COL_STATUS, info["message"])
        row.setForeground(self.COL_STATUS, QBrush(QColor("gray") if info["ok"] else QColor(200, 40, 40)))
        if info["modified"] > 0:
            stamp = datetime.datetime.fromtimestamp(info["modified"]).strftime("%Y-%m-%d %H:%M")
            row.setToolTip(self.COL_STATUS, f"Last modified {stamp}")
        row.setToolTip(self.COL_PATH, source.path)

    def refresh(self):
        for i in range(self.tree.topLevelItemCount()):
            self._paint(self.tree.topLevelItem(i))

    def _rows(self):
        return [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())
                if self.tree.topLevelItem(i).data(0, Qt.UserRole) is not None]

    def sources(self) -> List[ShapesSource]:
        out = []
        for row in self._rows():
            source = row.data(0, Qt.UserRole)
            main = bool(row.data(0, Qt.UserRole + 1))
            label = row.text(self.COL_NAME).strip()
            if label and not main:
                source.label = label
            if self.kind == INSTANCE or main:
                source.enabled = True
            else:
                source.enabled = row.checkState(self.COL_NAME) == Qt.Checked
            source.kind = self.kind
            out.append(source)
        return out

    # actions
    def _add(self):
        paths, _ = QFileDialog.getOpenFileNames(self, f"Add {self.title().lower()} files", self._start_dir(),
                                                TURTLE_FILTER)
        self.add_paths(paths)

    def add_paths(self, paths):
        known = {os.path.normcase(os.path.abspath(s.path)) for s in self.sources()}
        for path in paths:
            if os.path.normcase(os.path.abspath(path)) in known:
                continue
            source = ShapesSource(path, kind=self.kind)
            if self.kind == SHAPES:
                source.color = next_color(self.sources())
            self._add_row(source)
            known.add(os.path.normcase(os.path.abspath(path)))
        self.tree.resizeColumnToContents(self.COL_NAME)

    def _start_dir(self):
        rows = self._rows()
        if rows:
            return os.path.dirname(rows[-1].data(0, Qt.UserRole).path)
        return validation.req_dir() or os.path.dirname(DEFAULT_SHAPES_PATH)

    def _remove(self):
        row = self.tree.currentItem()
        if row is None or row.data(0, Qt.UserRole) is None or row.data(0, Qt.UserRole + 1):
            return
        self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(row))

    def _move(self, step):
        row = self.tree.currentItem()
        if row is None or row.data(0, Qt.UserRole + 1):
            return
        index = self.tree.indexOfTopLevelItem(row)
        target = index + step
        if target < 1 or target >= self.tree.topLevelItemCount():     # 223P stays first
            return
        checked = row.checkState(self.COL_NAME)
        self.tree.takeTopLevelItem(index)
        self.tree.insertTopLevelItem(target, row)
        row.setCheckState(self.COL_NAME, checked)
        self.tree.setCurrentItem(row)

    def _pick_color(self, row=None):
        row = row or self.tree.currentItem()
        if row is None or row.data(0, Qt.UserRole) is None or row.data(0, Qt.UserRole + 1):
            return
        source = row.data(0, Qt.UserRole)
        color = QColorDialog.getColor(QColor(source.color or DEFAULT_COLOR), self, f"Colour of {source.label}")
        if color.isValid():
            source.color = color.name()
            self._paint(row)

    def _double_clicked(self, row, column):
        if self.kind == SHAPES and column == self.COL_COLOR:
            self._pick_color(row)

    def _replace_main(self):
        path, _ = QFileDialog.getOpenFileName(self, "223P shapes file", os.path.dirname(DEFAULT_SHAPES_PATH),
                                              TURTLE_FILTER)
        if path:
            self.tree.takeTopLevelItem(0)
            self._add_row(ShapesSource(path, label=validation.MAIN_LABEL), main=True, at=0)

    def _show_in_folder(self):
        row = self.tree.currentItem()
        path = row.text(self.COL_PATH) if row is not None else ""
        if path:
            show_in_folder(path)


class KnowledgeGraphsDialog(QDialog):
    """Shapes · Ontologies · Instances. values(): {'shapes', 'ontologies', 'instances', 'validate_now'}."""

    def __init__(self, shapes, ontologies, instances, model_path: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Knowledge Graphs")
        self.resize(900, 680)
        self.validate_now = False
        layout = QVBoxLayout(self)

        copy = lambda items: [ShapesSource(s.path, label=s.label, enabled=s.enabled, color=s.color, kind=s.kind)
                              for s in items]
        session = [s for s in shapes if getattr(s, 'session_only', False)]
        self._session_only = session
        self.shapes = _Section(
            "Shapes", "What is checked. 223P checks the model alone; every further file checks the model "
            "together with the ontologies and instances below (their rules run together first). "
            "Name = label in the validation panel, colour = canvas badge. Double-click a colour to change it.",
            SHAPES, copy([s for s in shapes if s not in session]))
        self.ontologies = _Section(
            "Ontologies", "Class definitions added to the data of the further shapes (app-wide), "
            "e.g. the REQ vocabulary.", ONTOLOGY, copy(ontologies),
            builtin=(("223P", DEFAULT_SHAPES_PATH), ("Brick", BRICK_PATH), ("QUDT", "data/qudt/ (used units only)")))
        where = os.path.basename(model_path) if model_path else "the model file (once saved)"
        self.instances = _Section(
            "Instances", f"Project data, e.g. a room book. Saved in {where} (path relative to the model) "
            "and always loaded with it.", INSTANCE, copy(instances))
        for section, stretch in ((self.shapes, 3), (self.ontologies, 2), (self.instances, 2)):
            layout.addWidget(section, stretch)

        if session:
            note = QLabel("Also used this session: " + ", ".join(f"{s.label} ({s.path})" for s in session))
            note.setStyleSheet("color: gray")
            note.setWordWrap(True)
            layout.addWidget(note)

        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        reload_button = box.addButton("Reload", QDialogButtonBox.ResetRole)
        reload_button.setToolTip("Read every file again and refresh the status column")
        reload_button.clicked.connect(self._reload)
        now = box.addButton("OK && Validate Now", QDialogButtonBox.AcceptRole)
        now.clicked.connect(lambda: setattr(self, 'validate_now', True))
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout.addWidget(box)

    def _reload(self):
        validation._GRAPH_CACHE.clear()
        for section in (self.shapes, self.ontologies, self.instances):
            section.refresh()

    def values(self) -> dict:
        return {'shapes': self.shapes.sources() + self._session_only, 'ontologies': self.ontologies.sources(),
                'instances': self.instances.sources(), 'validate_now': self.validate_now}
