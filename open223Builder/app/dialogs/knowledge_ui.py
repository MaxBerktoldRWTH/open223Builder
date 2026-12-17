"""
*Validate → Knowledge Graphs…*: the validation pipeline (core/pipeline.py) as a matrix of files × passes.

* **Rows** – one per knowledge file (.ttl or folder), nothing special-cased: checkbox = enabled, name = label of its
  findings (editable), *Saved in* (App / Project / Session), colour (canvas badges; findings labelled 223P use red /
  orange), status (shapes / rules / classes / triples), path. *Change Path…* (button, row menu, double-click on
  the path) points a row at another file / folder, keeping its uses; *Show in Explorer* opens the nearest existing
  folder when the file is missing. Only the name is edited inline.
* **Pass columns** – each cell = what the file does in that pass: – · *Checks* (only files with shapes; greyed out
  otherwise) · *Knowledge: used terms / hierarchy / everything* · *Data*. The header shows that pass's last run
  (time · inferred triples · findings; tooltip: `format_pass` + knowledge counts); a cell's tooltip what the last run
  loaded there ("312 of 13,649 triples"). Above the table one checkbox per pass turns it on / off (a pass that
  is off is skipped completely); double-click a header (or its menu) to rename a pass. *+ Pass* adds a pass
  (knowledge / data copied from the last one); right-click a header: rename / turn off / remove / move the pass;
  right-click a cell: *Use Like Pass n in All Passes*. *Up* / *Down* change the row order (display only).
* **New files** (`new_row`): shapes -> checks in the last pass; classes -> knowledge "used terms" in every pass;
  otherwise data in every pass.
* **Saved:** App rows in QSettings `validation/pipeline` (`load_pipeline` / `save_pipeline`, converted by
  `pipeline.upgrade_pipeline` when `validation/pipeline_version` is older; settings before 2026-12-11 migrated by
  `pipeline.from_legacy`); Project rows in the model file (`visu:knowledgeFile`, undoable); *Project-specific
  pipeline* = the model file keeps the whole table and its pass settings. Pass settings of the app: QSettings
  `validation/pipeline_passes` (`load_passes` / `save_passes`). *Reset to Default* = `pipeline.default_pipeline()`. Defaults
  that appear later (REQ checked out, a new built-in) are appended once (`validation/pipeline_offered`).

Files are re-read automatically when they change on disk; *Reload* refreshes the status column. No Qt in the
helpers above the dialog class.
"""
import datetime
import json
import os
import subprocess
import sys
from dataclasses import replace
from typing import List

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QMenu, QPushButton, QStyledItemDelegate, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout
)

from open223Builder.core import pipeline, validation
from open223Builder.core.pipeline import KnowledgeFile, PassSetting

PIPELINE_KEY = "validation/pipeline"
PASSES_KEY = "validation/pipeline_passes"       # pipeline.encode_passes: names, on / off
OFFERED_KEY = "validation/pipeline_offered"
VERSION_KEY = "validation/pipeline_version"     # pipeline.PIPELINE_VERSION of the saved rows
# settings before 2026-12-11 (read once by load_pipeline)
LEGACY_SHAPES_KEY, LEGACY_ONTOLOGY_KEY, LEGACY_BUILTIN_OFF_KEY = \
    "validation/shapes_paths", "validation/ontology_paths", "validation/builtin_off"
DEFAULT_COLOR = "#7a3db8"                           # violet: rows without own colour
PALETTE = ("#7a3db8", "#1f8a70", "#c2185b", "#3949ab", "#8d6e00", "#00838f", "#5d4037", "#d84315")
TURTLE_FILTER = "Turtle Files (*.ttl *.turtle);;All Files (*)"


# --- settings (no Qt widgets) ---------------------------------------------------------------------

def _list(value):
    if value is None:
        return []
    return [value] if isinstance(value, str) else list(value)


def _legacy_entries(values):
    out = []
    for value in _list(values):
        try:
            entry = json.loads(str(value))
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("path"):
            out.append(entry)
    return out


def load_pipeline(settings) -> List[KnowledgeFile]:
    """App rows: saved pipeline, else migrated from the settings before 2026-12-11, else the default. Defaults
    that were never offered (REQ checked out later, new built-ins) are appended once. Saves the result."""
    values = settings.value(PIPELINE_KEY, None)
    if values is not None:
        try:
            version = int(settings.value(VERSION_KEY, 1))
        except (TypeError, ValueError):
            version = 1
        files = pipeline.upgrade_pipeline(pipeline.decode_files(_list(values)), version)
        offered = _list(settings.value(OFFERED_KEY, None))
    elif settings.value(LEGACY_SHAPES_KEY, None) is not None or settings.value(LEGACY_ONTOLOGY_KEY, None) is not None:
        files = pipeline.from_legacy(_legacy_entries(settings.value(LEGACY_SHAPES_KEY, None)),
                                     _legacy_entries(settings.value(LEGACY_ONTOLOGY_KEY, None)),
                                     _list(settings.value(LEGACY_BUILTIN_OFF_KEY, None)))
        offered = []
    else:
        files, offered = pipeline.default_pipeline(), []
    new, offered = pipeline.missing_defaults(files, offered)
    files += new
    settings.setValue(OFFERED_KEY, offered)
    settings.setValue(VERSION_KEY, pipeline.PIPELINE_VERSION)
    save_pipeline(settings, files)
    return files


def save_pipeline(settings, files):
    """App rows only (project and session rows are not saved here)."""
    settings.setValue(PIPELINE_KEY, pipeline.encode_files([f for f in files if not f.project]))


def load_passes(settings) -> List[PassSetting]:
    """App pass settings (names, on / off); missing passes are on and unnamed."""
    return pipeline.decode_passes(_list(settings.value(PASSES_KEY, None)))


def save_passes(settings, passes):
    settings.setValue(PASSES_KEY, pipeline.encode_passes(passes))


def model_shapes_for(model_path: str):
    """<model>.shapes.ttl next to the model: a session row with checks in pass 2 (or None)."""
    if not model_path:
        return None
    path = os.path.splitext(model_path)[0] + ".shapes.ttl"
    if not os.path.isfile(path):
        return None
    return KnowledgeFile(path, uses={2: pipeline.CHECKS}, label="Model shapes", project=True, session_only=True)


def next_color(files) -> str:
    used = {f.color or DEFAULT_COLOR for f in files}
    return next((c for c in PALETTE if c not in used), PALETTE[len(files) % len(PALETTE)])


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


def new_row(path: str, files, count: int = 0) -> KnowledgeFile:
    """A file added in the window: shapes / rules -> checks in the last pass; class / property definitions ->
    knowledge "used terms" in every pass; otherwise data in every pass (instance data)."""
    count = max(count, pipeline.pass_count(files, enabled_only=False))
    info = validation.describe_source(KnowledgeFile(path))
    if info["runnable"]:
        return KnowledgeFile(path, uses={count: pipeline.CHECKS}, color=next_color(files))
    try:
        ontology = pipeline.looks_like_ontology(pipeline.load_graph(path))
    except Exception:
        ontology = False
    return KnowledgeFile(path, uses=pipeline.uses_all(pipeline.KNOWN_USED if ontology else pipeline.DATA, count))


def color_icon(color: str) -> QIcon:
    pixmap = QPixmap(14, 14)
    pixmap.fill(QColor(color))
    return QIcon(pixmap)


SHOW_IN_FOLDER = ("Show in Explorer" if sys.platform.startswith("win") else
                  "Show in Finder" if sys.platform == "darwin" else "Show in Folder")


def existing_folder(path: str) -> str:
    """Nearest existing folder of a path (the path itself if it is a folder); "" if none."""
    folder = os.path.abspath(path) if path else ""
    if os.path.isfile(folder):
        folder = os.path.dirname(folder)
    while folder and not os.path.isdir(folder):
        parent = os.path.dirname(folder)
        folder = "" if parent == folder else parent
    return folder


def show_in_folder(path: str):
    """Open the file manager at the file (selected) or folder; a missing path opens its nearest existing folder."""
    folder = existing_folder(path)
    if not folder:
        return
    if not os.path.exists(path):
        path = folder
    if sys.platform.startswith("win"):
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)] if os.path.isfile(path) else
                         ["explorer", os.path.normpath(folder)])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", folder])
    else:
        subprocess.Popen(["xdg-open", folder])


def open_path(path: str):
    """Open a file (or folder) with the system's default application."""
    if not os.path.exists(path):
        return
    if sys.platform.startswith("win"):
        os.startfile(os.path.normpath(path))        # noqa: no such attribute elsewhere
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


# --- dialog ---------------------------------------------------------------------------------------

USE_ORDER = ("", pipeline.CHECKS, pipeline.KNOWN_USED, pipeline.KNOWN_HIERARCHY, pipeline.KNOWN_ALL, pipeline.DATA)
USE_TIPS = {
    "": "Not used in this pass",
    pipeline.CHECKS: "Its shapes and rules run in this pass (only files with shapes)",
    pipeline.KNOWN_USED: "Background knowledge, only what the model, data, inferences and checks of this pass refer "
                         "to (+ the class tree above it). Never checked.",
    pipeline.KNOWN_HIERARCHY: "Background knowledge: rdfs:subClassOf / subPropertyOf only. Never checked.",
    pipeline.KNOWN_ALL: "Background knowledge: every triple except shapes. Never checked.",
    pipeline.DATA: "Checked together with the model in this pass (instance data, e.g. a room book)",
}
KNOWLEDGE_BG, DATA_BG = "#ececec", "#dbe9f7"


class _NameOnlyDelegate(QStyledItemDelegate):
    """Inline editing only in the name column (the path is changed via *Change Path…*)."""

    def createEditor(self, parent, option, index):
        return super().createEditor(parent, option, index) if index.column() == 0 else None


class _Matrix(QGroupBox):
    """Files × passes: one row per knowledge file, one column per pass; each cell = what the file does there."""

    COL_NAME, COL_SAVED, COL_COLOR, COL_STATUS = range(4)
    FIXED = ["File", "Saved in", "Colour", "Status"]

    def __init__(self, files, on_change, has_model: bool, last_passes=(), parent=None, passes=()):
        super().__init__("Files and passes", parent)
        self._on_change = on_change
        self._has_model = has_model
        self._project_only = False
        self._last = {p.number: p for p in last_passes if p.number}
        self._count = 1
        self._passes: List[PassSetting] = [replace(p) for p in passes or []]
        layout = QVBoxLayout(self)
        self._toggles_layout = QHBoxLayout()            # one checkbox per pass: on / off
        self._toggles = []
        layout.addLayout(self._toggles_layout)
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setItemDelegate(_NameOnlyDelegate(self.tree))
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemChanged.connect(lambda *_: self._changed())
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        header = self.tree.header()
        header.setContextMenuPolicy(Qt.CustomContextMenu)
        header.customContextMenuRequested.connect(self._header_menu)
        header.sectionDoubleClicked.connect(lambda column: self.rename_pass(self.pass_of(column)))
        header.setDefaultAlignment(Qt.AlignCenter)
        copy_shortcut = QShortcut(QKeySequence.Copy, self.tree)
        copy_shortcut.setContext(Qt.WidgetShortcut)
        copy_shortcut.activated.connect(self._copy_paths)
        layout.addWidget(self.tree, 1)
        buttons = QHBoxLayout()
        self._button(buttons, "Add Files…", self._add)
        self._button(buttons, "Add Folder…", self._add_folder)
        self._button(buttons, "Remove", self._remove)
        self._button(buttons, "Up", lambda: self.move_row(-1))
        self._button(buttons, "Down", lambda: self.move_row(1))
        self._button(buttons, "Colour…", self._pick_color)
        self._button(buttons, "+ Pass", self.add_pass)
        self._button(buttons, "Reset to Default", self.reset)
        self._button(buttons, "Change Path…", lambda: self.change_path())
        self._button(buttons, SHOW_IN_FOLDER, self._show_in_folder)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.set_files(files)

    @staticmethod
    def _button(layout, text, slot):
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(slot)
        layout.addWidget(button)
        return button

    def col(self, n: int) -> int:
        """Column of pass n."""
        return len(self.FIXED) + n - 1

    def pass_of(self, column: int) -> int:
        """Pass number of a column (0 = no pass column)."""
        n = column - len(self.FIXED) + 1
        return n if 1 <= n <= self._count else 0

    # building
    def set_files(self, files, count: int = 0, current: int = -1):
        files = list(files)
        self._count = max(count, pipeline.pass_count(files, enabled_only=False), len(self._passes))
        while len(self._passes) < self._count:
            self._passes.append(PassSetting())
        del self._passes[self._count:]
        self.tree.blockSignals(True)
        self.tree.clear()
        self.tree.setColumnCount(len(self.FIXED) + self._count + 1)
        self.tree.setHeaderLabels(self.FIXED + [f"Pass {n}" for n in range(1, self._count + 1)] + ["Path"])
        self.tree.blockSignals(False)
        for f in files:
            self._add_row(f)
        if 0 <= current < self.tree.topLevelItemCount():
            self.tree.setCurrentItem(self.tree.topLevelItem(current))
        self._build_toggles()
        self.tree.header().setSectionResizeMode(self.tree.columnCount() - 1, QHeaderView.Stretch)
        for column in range(self.tree.columnCount() - 1):
            self.tree.resizeColumnToContents(column)
        self._changed()

    def _add_row(self, f: KnowledgeFile):
        f = replace(f, uses=dict(f.uses))
        row = QTreeWidgetItem([f.label, "", "", ""] + [""] * self._count + [f.path])
        row.setData(0, Qt.UserRole, f)
        flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable
        if not f.session_only:
            flags |= Qt.ItemIsEditable
        row.setFlags(flags)
        self.tree.blockSignals(True)
        row.setCheckState(self.COL_NAME, Qt.Checked if f.enabled else Qt.Unchecked)
        self.tree.blockSignals(False)
        self.tree.addTopLevelItem(row)

        saved = QComboBox()
        if f.session_only:
            saved.addItem("Session")
            saved.setEnabled(False)
        else:
            saved.addItems(["App", "Project"])
            saved.setCurrentIndex(1 if f.project else 0)
            saved.setEnabled(self._has_model and not self._project_only)
        saved.setToolTip("App: used for every model (app settings). Project: saved in this model file.")
        self.tree.setItemWidget(row, self.COL_SAVED, saved)

        info = validation.describe_source(f)
        runnable = info["runnable"] or not info["ok"]
        for n in range(1, self._count + 1):
            cell = QComboBox()
            for use in USE_ORDER:
                cell.addItem(pipeline.USES[use], use)
                cell.setItemData(cell.count() - 1, USE_TIPS[use], Qt.ToolTipRole)
            if not runnable:
                cell.model().item(USE_ORDER.index(pipeline.CHECKS)).setEnabled(False)
            use = f.uses.get(n, "")
            if use == pipeline.CHECKS and not runnable:
                use = ""
            cell.setCurrentIndex(USE_ORDER.index(use))
            cell.currentIndexChanged.connect(lambda _i, r=row, c=cell, k=n: (self._style_cell(r, c, k),
                                                                             self._changed()))
            self.tree.setItemWidget(row, self.col(n), cell)
            self._style_cell(row, cell, n)
        self._paint(row, info)
        return row

    def _style_cell(self, row, cell, n):
        f = row.data(0, Qt.UserRole)
        use = cell.currentData()
        if use == pipeline.CHECKS:
            color = QColor(f.color or (DEFAULT_COLOR if f.label != validation.MAIN_LABEL else "#c82828"))
            color.setAlpha(70)
            cell.setStyleSheet(f"QComboBox {{ background: rgba({color.red()},{color.green()},{color.blue()},70); "
                               f"font-weight: bold; }}")
        elif use in pipeline.KNOWLEDGE:
            cell.setStyleSheet(f"QComboBox {{ background: {KNOWLEDGE_BG}; font-style: italic; }}")
        elif use == pipeline.DATA:
            cell.setStyleSheet(f"QComboBox {{ background: {DATA_BG}; }}")
        else:
            cell.setStyleSheet("QComboBox { color: gray; }")
        cell.setToolTip(self._cell_tip(f, use, n))

    def _cell_tip(self, f, use, n) -> str:
        """What the cell does + what the last run loaded there ('QUDT (used terms): 312 of 13,649 triples')."""
        tip = USE_TIPS[use]
        last = self._last.get(n)
        if last is None or not use or use == pipeline.CHECKS:
            return tip
        label = validation.use_label(f, use) if use in pipeline.KNOWLEDGE else f.label
        counts = dict(last.known if use in pipeline.KNOWLEDGE else last.data)
        if counts.get(label) is None:
            return tip
        total = validation.describe_source(f)["triples"]
        return f"{tip}\nLast run: {counts[label]:,} of {total:,} triples"

    def _paint(self, row, info=None):
        f = row.data(0, Qt.UserRole)
        info = info or validation.describe_source(f)
        color = f.color or (None if f.label == validation.MAIN_LABEL else DEFAULT_COLOR)
        self.tree.blockSignals(True)
        if color:
            row.setIcon(self.COL_COLOR, color_icon(color))
            row.setText(self.COL_COLOR, color)
        else:
            row.setIcon(self.COL_COLOR, QIcon())
            row.setText(self.COL_COLOR, "red / orange")
        row.setText(self.COL_STATUS, info["message"])
        row.setForeground(self.COL_STATUS, QBrush(QColor("gray") if info["ok"] else QColor(200, 40, 40)))
        tip = f.path
        if info["modified"] > 0:
            tip += "\nLast modified " + datetime.datetime.fromtimestamp(info["modified"]).strftime("%Y-%m-%d %H:%M")
        if not info["runnable"] and info["ok"]:
            tip += "\nNo shapes or rules – cannot be Checks"
        row.setToolTip(self.COL_STATUS, tip)
        row.setToolTip(self.COL_NAME, f.path)
        self.tree.blockSignals(False)

    def _changed(self):
        self._update_headers()
        self._on_change()

    def _update_headers(self):
        """Pass headers: number + name, and the last run of that pass (or why there is none)."""
        planned = {p.number: p for p in validation.describe_passes(self.files(), self._passes)}
        model = self.tree.headerItem()
        for n in range(1, self._count + 1):
            p, last = planned.get(n), self._last.get(n)
            if p is None or p.skipped:
                line = p.skipped if p is not None else "no checks"
            elif last is None or last.seconds is None:
                line = "not run yet"
            elif last.shapes != p.shapes:
                line = "files changed"
            else:
                line = f"{last.seconds:.2f} s · +{last.inferred:,} · {last.findings} found"
            model.setText(self.col(n), f"{pipeline.pass_title(self._passes, n)}\n{line}")
            model.setForeground(self.col(n), QBrush(QColor("gray") if line == "turned off" else
                                                   self.palette().windowText().color()))
            tip = validation.format_pass(last) if last is not None and line not in ("no checks", "files changed",
                                                                                     "turned off") else ""
            if last is not None and last.known and line != "turned off":
                tip += "\nKnowledge: " + ", ".join(f"{label} {n_:,}" for label, n_ in last.known if n_ is not None)
            model.setToolTip(self.col(n), (tip.strip() + "\n" if tip.strip() else "") +
                             "Double-click: rename · right-click: turn off, remove, move")

    def _build_toggles(self):
        """One checkbox per pass (its title): checked = the pass runs."""
        for box in self._toggles:
            self._toggles_layout.removeWidget(box)
            box.deleteLater()
        self._toggles = []
        while self._toggles_layout.count():
            item = self._toggles_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        label = QLabel("Passes:")
        self._toggles_layout.addWidget(label)
        for n in range(1, self._count + 1):
            box = QCheckBox(pipeline.pass_title(self._passes, n))
            box.setChecked(self._passes[n - 1].enabled)
            box.setToolTip("Unchecked: the pass is skipped completely (nothing runs, nothing is inferred)")
            box.toggled.connect(lambda on, k=n: self.set_pass_enabled(k, on))
            self._toggles_layout.addWidget(box)
            self._toggles.append(box)
        self._toggles_layout.addStretch(1)

    def passes(self) -> List[PassSetting]:
        return [replace(p) for p in self._passes[:self._count]]

    def set_pass_enabled(self, n: int, on: bool):
        if 1 <= n <= self._count and self._passes[n - 1].enabled != on:
            self._passes[n - 1].enabled = on
            if self._toggles and self._toggles[n - 1].isChecked() != on:
                self._toggles[n - 1].setChecked(on)
            self._changed()

    def rename_pass(self, n: int, name=None):
        """New name of pass n (dialog unless `name` is given); empty = just 'Pass n'."""
        if not n:
            return
        if name is None:
            name, ok = QInputDialog.getText(self, "Rename Pass", f"Name of pass {n} (empty: none):",
                                            text=self._passes[n - 1].name)
            if not ok:
                return
        self._passes[n - 1].name = name.strip()
        if self._toggles:
            self._toggles[n - 1].setText(pipeline.pass_title(self._passes, n))
        self._changed()

    def move_row(self, step: int):
        """Move the current row up / down (order is only for display)."""
        row = self.tree.currentItem()
        if row is None:
            return
        index = self.tree.indexOfTopLevelItem(row)
        target = index + step
        files = self.files()
        if not 0 <= target < len(files):
            return
        files[index], files[target] = files[target], files[index]
        self.set_files(files, count=self._count, current=target)

    def refresh(self):
        for row in self._rows():
            self._paint(row)

    def _rows(self):
        return [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]

    def files(self) -> List[KnowledgeFile]:
        out = []
        for row in self._rows():
            f = replace(row.data(0, Qt.UserRole))
            f.label = row.text(self.COL_NAME).strip() or pipeline.label_for(f.path)
            f.enabled = row.checkState(self.COL_NAME) == Qt.Checked
            f.uses = {}
            for n in range(1, self._count + 1):
                cell = self.tree.itemWidget(row, self.col(n))
                if cell is not None and cell.currentData():
                    f.uses[n] = cell.currentData()
            saved = self.tree.itemWidget(row, self.COL_SAVED)
            if not f.session_only and saved is not None:
                f.project = self._project_only or saved.currentIndex() == 1
            out.append(f)
        return out

    # passes
    def add_pass(self):
        """New last pass: knowledge and data cells copied from the pass before, no checks."""
        files = self.files()
        last = self._count
        for f in files:
            use = f.uses.get(last, "")
            if use and use != pipeline.CHECKS:
                f.uses[last + 1] = use
        self._passes.append(PassSetting())
        self.set_files(files, count=last + 1)

    def remove_pass(self, n: int):
        files = self.files()
        for f in files:
            f.uses = {(m if m < n else m - 1): u for m, u in f.uses.items() if m != n}
        if self._count > 1:
            del self._passes[n - 1]
        self._last = {(m if m < n else m - 1): p for m, p in self._last.items() if m != n}
        self.set_files(files, count=max(1, self._count - 1))

    def move_pass(self, n: int, step: int):
        other = n + step
        if not 1 <= other <= self._count:
            return
        files = self.files()
        for f in files:
            a, b = f.uses.pop(n, ""), f.uses.pop(other, "")
            if a:
                f.uses[other] = a
            if b:
                f.uses[n] = b
        self._passes[n - 1], self._passes[other - 1] = self._passes[other - 1], self._passes[n - 1]
        a_last, b_last = self._last.pop(n, None), self._last.pop(other, None)
        if a_last is not None:
            self._last[other] = a_last
        if b_last is not None:
            self._last[n] = b_last
        self.set_files(files, count=self._count)

    def _header_menu(self, pos):
        n = self.pass_of(self.tree.header().logicalIndexAt(pos))
        if not n:
            return
        menu = QMenu(self.tree)
        menu.addAction("Rename…", lambda: self.rename_pass(n))
        on = self._passes[n - 1].enabled
        menu.addAction("Turn Off" if on else "Turn On", lambda: self.set_pass_enabled(n, not on))
        menu.addSeparator()
        menu.addAction(f"Remove Pass {n}", lambda: self.remove_pass(n)).setEnabled(self._count > 1)
        menu.addAction("Move Left", lambda: self.move_pass(n, -1)).setEnabled(n > 1)
        menu.addAction("Move Right", lambda: self.move_pass(n, 1)).setEnabled(n < self._count)
        menu.addAction("Add Pass", self.add_pass)
        menu.exec(self.tree.header().mapToGlobal(pos))

    def use_everywhere(self, row, n: int):
        """The row does in every pass what it does in pass n."""
        cell = self.tree.itemWidget(row, self.col(n))
        index = cell.currentIndex() if cell is not None else 0
        for m in range(1, self._count + 1):
            other = self.tree.itemWidget(row, self.col(m))
            if other is not None and other.model().item(index).isEnabled():
                other.setCurrentIndex(index)

    def set_project_only(self, on: bool):
        """Project-specific pipeline: every row is saved in the model file. Switched off again: every row goes back
        to App (else the app rows would run twice); set single rows to Project again where wanted."""
        self._project_only = on
        for row in self._rows():
            saved = self.tree.itemWidget(row, self.COL_SAVED)
            f = row.data(0, Qt.UserRole)
            if saved is not None and not f.session_only:
                saved.setEnabled(self._has_model and not on)
                saved.setCurrentIndex(1 if on else 0)
        self._changed()

    # files
    def _add(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add knowledge files", self._start_dir(), TURTLE_FILTER)
        self.add_paths(paths)

    def _add_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Add a folder of .ttl files", self._start_dir())
        if path:
            self.add_paths([path])

    def add_paths(self, paths):
        """New rows (a file already listed is skipped); see knowledge_ui.new_row."""
        files = self.files()
        for path in paths:
            if any(pipeline._norm(f.path) == pipeline._norm(path) for f in files):
                continue
            files.append(new_row(path, files, self._count))
        self.set_files(files, count=self._count)

    def reset(self):
        """Back to pipeline.default_pipeline() (project rows and session rows are kept)."""
        keep = [f for f in self.files() if f.project or f.session_only]
        self._passes = []
        self.set_files(pipeline.default_pipeline() + keep)

    def _start_dir(self):
        rows = self._rows()
        if rows:
            return os.path.dirname(rows[-1].data(0, Qt.UserRole).path)
        return validation.req_dir() or os.path.dirname(validation.DEFAULT_SHAPES_PATH)

    def _remove(self):
        rows = self.tree.selectedItems() or ([self.tree.currentItem()] if self.tree.currentItem() else [])
        for row in rows:
            self.tree.takeTopLevelItem(self.tree.indexOfTopLevelItem(row))
        self._changed()

    def _pick_color(self, row=None):
        row = row or self.tree.currentItem()
        if row is None:
            return
        f = row.data(0, Qt.UserRole)
        color = QColorDialog.getColor(QColor(f.color or DEFAULT_COLOR), self, f"Colour of {f.label}")
        if color.isValid():
            f.color = color.name()
            self._paint(row)
            for n in range(1, self._count + 1):
                self._style_cell(row, self.tree.itemWidget(row, self.col(n)), n)

    def _double_clicked(self, row, column):
        if column == self.COL_COLOR:
            self._pick_color(row)
        elif column == self.tree.columnCount() - 1:         # Path column
            self.change_path(row)

    def change_path(self, row=None, new_path=None):
        """Point a row at another file / folder (dialog unless `new_path` is given). Uses, colour and enabled state
        are kept; a label that was the default of the old path follows the new one. Session rows are derived from
        the model file and cannot be changed."""
        row = row or self.tree.currentItem()
        if row is None:
            return
        f = row.data(0, Qt.UserRole)
        if f.session_only:
            return
        if new_path is None:
            start = existing_folder(f.path) or self._start_dir()
            if os.path.isdir(f.path) or (not os.path.exists(f.path) and not os.path.splitext(f.path)[1]):
                new_path = QFileDialog.getExistingDirectory(self, f"New folder for {f.label}", start)
            else:
                new_path, _ = QFileDialog.getOpenFileName(self, f"New file for {f.label}", start, TURTLE_FILTER)
            if not new_path:
                return
        new_path = os.path.normpath(new_path)
        index = self.tree.indexOfTopLevelItem(row)
        files = self.files()
        if any(i != index and pipeline._norm(g.path) == pipeline._norm(new_path) for i, g in enumerate(files)):
            return                                          # already listed in another row
        old = files[index]
        if old.label == pipeline.label_for(old.path):
            old.label = pipeline.label_for(new_path)
        old.path = new_path
        self.set_files(files, count=self._count, current=index)

    def _show_in_folder(self):
        row = self.tree.currentItem()
        if row is not None:
            show_in_folder(row.data(0, Qt.UserRole).path)

    def selected_paths(self) -> List[str]:
        selected = set(map(id, self.tree.selectedItems()))
        return [r.data(0, Qt.UserRole).path for r in self._rows() if id(r) in selected]

    def _copy_paths(self):
        paths = self.selected_paths()
        if paths:
            QApplication.clipboard().setText("\n".join(paths))

    def _context_menu(self, pos):
        row = self.tree.itemAt(pos)
        if row is None:
            return
        if not row.isSelected():
            self.tree.setCurrentItem(row)
        n = self.pass_of(self.tree.columnAt(pos.x()))
        f = row.data(0, Qt.UserRole)
        path = f.path
        exists = os.path.exists(path)
        menu = QMenu(self.tree)
        if n:
            menu.addAction(f"Use Like Pass {n} in All Passes", lambda: self.use_everywhere(row, n))
            menu.addSeparator()
        menu.addAction("Open Folder" if os.path.isdir(path) else "Open File",
                       lambda: open_path(path)).setEnabled(exists)
        menu.addAction(SHOW_IN_FOLDER, lambda: show_in_folder(path)).setEnabled(bool(existing_folder(path)))
        count = len(self.selected_paths())
        menu.addAction("Copy Paths" if count > 1 else "Copy Path", self._copy_paths)
        change = menu.addAction("Change Path…", lambda: self.change_path(row))
        change.setEnabled(not f.session_only and count <= 1)
        if f.session_only:
            change.setToolTip("Derived from the model file name")
        menu.addSeparator()
        menu.addAction("Colour…", lambda: self._pick_color(row))
        menu.addAction("Remove", self._remove)
        menu.exec(self.tree.viewport().mapToGlobal(pos))


class KnowledgeGraphsDialog(QDialog):
    """Files × passes matrix. values(): {'files', 'passes', 'project_override', 'validate_now'}; `files` = all rows
    (KnowledgeFile.project tells where each is saved; session rows included)."""

    def __init__(self, files, model_path: str = "", parent=None, last_passes=(), project_override: bool = False,
                 passes=()):
        super().__init__(parent)
        self.setWindowTitle("Knowledge Graphs")
        self.resize(1150, 680)
        self.validate_now = False
        layout = QVBoxLayout(self)
        note = QLabel("Each cell says what a file does in that pass. <b>Checks</b>: its shapes and rules run. "
                      "<b>Knowledge</b>: background (classes, units) that is never checked – <i>used terms</i> loads "
                      "only what is referred to. <b>Data</b>: checked together with the model. Only the model and "
                      "the inferred triples go on to the next pass. Right-click a pass header to remove or move it.")
        note.setWordWrap(True)
        note.setStyleSheet("color: gray")
        layout.addWidget(note)
        where = os.path.basename(model_path) if model_path else "the model file (once saved)"
        self.project_override = QCheckBox(f"Project-specific pipeline (the whole table is saved in {where}; "
                                          "the app rows are not used for this model)")
        self.project_override.setChecked(project_override)
        self.project_override.setEnabled(bool(model_path))
        layout.addWidget(self.project_override)
        self.table = _Matrix(files, lambda: None, has_model=bool(model_path), last_passes=last_passes, passes=passes)
        layout.addWidget(self.table, 1)
        if project_override:
            self.table.set_project_only(True)
        self.project_override.toggled.connect(self.table.set_project_only)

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
        pipeline.clear_caches()
        self.table.refresh()

    def values(self) -> dict:
        return {'files': self.table.files(), 'passes': self.table.passes(),
                'project_override': self.project_override.isChecked(), 'validate_now': self.validate_now}
