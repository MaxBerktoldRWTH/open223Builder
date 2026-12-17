"""
*Validation* dock: findings list, quick fixes (`quick_fixes_for`), `find_item_by_uri`, *Save Report…*
(`save_report` → `core.validation.write_findings`: .ttl / .csv / .md).
"""
import logging
import os
import re

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QFileDialog, QGraphicsScene, QHBoxLayout, QLabel, QMenu, QMessageBox,
    QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget
)

import open223Builder.core.enumerations as enums
from open223Builder.core import validation
from open223Builder.app.dialogs import knowledge_ui
from open223Builder.app.scene import relations
from open223Builder.app.scene.commands import AddConnectionPointCommand, ChangeAttributeCommand
from open223Builder.app.scene.items import ConnectableItem, ConnectionPoint, DomainSpace, Property
from open223Builder.app.scene.sheets import port_text
from open223Builder.app.util import push_command_to_scene
from open223Builder.core.namespaces import S223, to_label
from open223Builder.core.validation import MAIN_LABEL


log = logging.getLogger(__name__)

_ROLE_RE = re.compile(r"shall have the role ((?:`Role-[\w-]+`(?:,? or |, )?)+)")
_CP_RE = re.compile(
    r"shall have at least one (inlet|outlet|bidirectional connection point)s? using the medium `([\w-]+)`")
_CP_TYPES = {
    "inlet": S223.InletConnectionPoint,
    "outlet": S223.OutletConnectionPoint,
    "bidirectional connection point": S223.BidirectionalConnectionPoint,
}
_FREE_CP_POSITIONS = [
    (0.5, 0.0), (0.5, 1.0), (0.0, 0.25), (1.0, 0.25), (0.0, 0.75), (1.0, 0.75),
    (0.25, 0.0), (0.75, 0.0), (0.25, 1.0), (0.75, 1.0),
]


def _add_connection_point_fix(scene, item, type_uri, medium):
    used = {(round(cp.relative_x, 2), round(cp.relative_y, 2)) for cp in item.connection_points}
    position = next((p for p in _FREE_CP_POSITIONS if p not in used), (0.5, 0.5))
    connection_point = ConnectionPoint(connectable=item, medium=medium, type_uri=type_uri, position=position)
    push_command_to_scene(scene, AddConnectionPointCommand(connection_point=connection_point))


def quick_fixes_for(finding, item, scene) -> list:
    """Return [(label, callable)] repairs for a validation finding on a scene item."""
    if item is None:
        return []
    fixes = []
    message = finding.message

    match = _ROLE_RE.search(message)
    if match and hasattr(item, 'role'):
        for role_name in re.findall(r"`(Role-[\w-]+)`", match.group(1)):
            fixes.append((f"Set role {role_name}",
                          lambda _=False, r=S223[role_name]: push_command_to_scene(
                              scene, ChangeAttributeCommand([item], 'role', r))))

    match = _CP_RE.search(message)
    if match and isinstance(item, ConnectableItem):
        type_uri = _CP_TYPES[match.group(1)]
        medium = S223[match.group(2)]
        fixes.append((f"Add {match.group(1)} ({match.group(2)})",
                      lambda: _add_connection_point_fix(scene, item, type_uri, medium)))

    if "missing a `mapsTo`" in message and isinstance(item, ConnectionPoint):
        container = relations.container_of(item.connectable, scene)
        for cp in getattr(container, 'connection_points', []):
            if item.can_map_to(cp) and cp.scene() is scene:
                fixes.append((f"Map to port '{port_text(cp)}' of {relations.display_name(container)}",
                              lambda _=False, c=cp: item.map_to(c)))

    if "actuatedByProperty" in message and isinstance(item, Property):
        from open223Builder.app.scene import relation_picker
        equipment = relation_picker.actuated_equipment(item)
        if equipment is not None and item.inst_uri not in equipment.actuated_by_uris:
            fixes.append((f"Link from {relations.display_name(equipment)} (actuatedByProperty)",
                          lambda: push_command_to_scene(scene, relation_picker.add_target_command(
                              [equipment], "actuated_by", item))))

    if "EnumerationKind-Domain" in message and isinstance(item, DomainSpace):
        for domain in enums.domains:
            fixes.append((f"Set domain {to_label(domain).split('.', 1)[-1]}",
                          lambda _=False, d=domain: push_command_to_scene(
                              scene, ChangeAttributeCommand([item], 'domain', d))))
    return fixes


def find_item_by_uri(scene, uri):
    if uri is None:
        return None
    for item in scene.items():
        if getattr(item, 'inst_uri', None) == uri:
            return item
    return None


class _FindingRow(QTreeWidgetItem):
    """Findings row: Severity sorts by rank (Violation < Warning < Info), other columns by text (case-insensitive);
    ties keep the validator's order (finding index)."""

    def __lt__(self, other):
        tree = self.treeWidget()
        column = tree.sortColumn() if tree is not None else 0
        if column == 0:
            key = lambda r: validation.SEVERITY_ORDER.get(r.text(0), 9)
        else:
            key = lambda r: r.text(column).casefold()
        index = lambda r: r.data(0, Qt.UserRole) or 0
        return (key(self), index(self)) < (key(other), index(other))


class ValidationPanel(QWidget):
    """Shows SHACL findings; double-click a row to select the element, right-click for quick fixes."""

    SEVERITY_COLORS = {
        "Violation": QColor(200, 40, 40),
        "Warning": QColor(200, 130, 0),
        "Info": QColor(60, 110, 200),
    }

    def __init__(self, scene: QGraphicsScene, parent=None):
        super().__init__(parent)
        self.scene = scene
        self.findings = []
        self.validated = False      # findings belong to a real run (enables *Save Report…*)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        top = QHBoxLayout()
        self.summary = QLabel("Not validated yet.")
        top.addWidget(self.summary, 1)
        self.source_filter = QComboBox()     # all / one shapes file (F7)
        self.source_filter.setToolTip("Show the findings of all shapes files or of one")
        self.source_filter.addItem("All sources", None)
        self.source_filter.currentIndexChanged.connect(lambda _: self._rebuild())
        top.addWidget(self.source_filter)
        # severity filters: rows here; violations/warnings also canvas badges + tooltips (window connects
        # toggled -> _on_severity_filter_changed); the summary is not affected
        self.show_violation = QCheckBox("Show violations")
        self.show_warning = QCheckBox("Show warnings")
        self.show_info = QCheckBox("Show info")
        for box, checked in ((self.show_violation, True), (self.show_warning, True), (self.show_info, False)):
            box.setChecked(checked)
            box.toggled.connect(lambda _: self._rebuild())
            top.addWidget(box)
        self.severity_boxes = {"Violation": self.show_violation, "Warning": self.show_warning,
                               "Info": self.show_info}
        self.validate_button = QPushButton("Validate Now")   # connected by the main window
        self.validate_button.setToolTip("Validate against all enabled shapes files (F5)")
        top.addWidget(self.validate_button)
        self.save_button = QPushButton("Save Report…")
        self.save_button.setToolTip("Save all findings of the last run (Turtle SHACL report, CSV or Markdown)")
        self.save_button.clicked.connect(
            lambda: self.save_report(model_path=getattr(self.window(), 'current_file', None) or ""))
        top.addWidget(self.save_button)
        self.copy_button = QPushButton("Copy")
        self.copy_button.setToolTip("Copy the selected findings (none selected: all shown ones) to the clipboard "
                                    "as tab-separated text – pastes as a table into Excel / Word (Ctrl+C)")
        self.copy_button.clicked.connect(lambda: self.copy_to_clipboard())
        top.addWidget(self.copy_button)
        self.knowledge_button = QPushButton("Knowledge Graphs…")   # connected by the main window
        self.knowledge_button.setToolTip("Shapes files, ontologies and instance data used by the validation")
        top.addWidget(self.knowledge_button)
        self.settings_button = QPushButton("Settings…")   # connected by the main window
        self.settings_button.setToolTip("Live validation, canvas markers, shown severities")
        top.addWidget(self.settings_button)
        self.source_colors = {}     # label -> "#rrggbb" of the further shapes files (set by the window)
        layout.addLayout(top)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["Severity", "Source", "Element", "Path", "Message"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)   # Shift/Ctrl+click, Ctrl+C copies
        self.tree.installEventFilter(self)
        self.tree.setSortingEnabled(True)       # click a header to sort (_FindingRow.__lt__)
        self.tree.sortByColumn(0, Qt.AscendingOrder)
        self.tree.itemDoubleClicked.connect(self._select_focus_item)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        layout.addWidget(self.tree)

    def _element_name(self, uri, finding=None) -> str:
        item = find_item_by_uri(self.scene, uri)
        if item is not None:
            label = getattr(item, 'label', '') or ''
            type_uri = getattr(item, 'type_uri', None) or getattr(item, 'property_type', None)
            kind = to_label(type_uri) if type_uri else type(item).__name__
            return f"{label} ({kind})" if label else f"{kind} {to_label(uri)}"
        name = to_label(uri) if uri is not None else ""
        if "://" in name:       # namespace without prefix (e.g. a room book): local name only
            name = str(uri).rstrip("/#").replace("#", "/").rsplit("/", 1)[-1]
        if finding is not None and finding.focus_label:
            name = f"{finding.focus_label} ({name})"
        return f"{name} – not in diagram" if name else ""

    def _target_item(self, finding):
        """Canvas item of a finding: its focus node, else a model element linked to it (e.g. the room of a
        room-book row, Finding.linked)."""
        if finding is None:
            return None
        item = find_item_by_uri(self.scene, finding.focus_node)
        if item is None:
            for uri in finding.linked:
                item = find_item_by_uri(self.scene, uri)
                if item is not None:
                    break
        return item

    def show_findings(self, findings, elapsed: float):
        self.findings = findings
        self.validated = elapsed > 0      # show_findings([], 0.0) = cleared (new/opened model)
        self._update_sources()
        counts = self._rebuild()
        main = [f for f in findings if f.source == MAIN_LABEL]
        violations = sum(f.severity == "Violation" for f in main)
        warnings = sum(f.severity == "Warning" for f in main)
        if violations == 0:
            state = "Model conforms to 223P" if warnings == 0 else "No 223P violations"
        else:
            state = f"{violations} 223P violation(s)"
        text = f"{state} | {warnings} warning(s)"
        others = {}
        for f in findings:
            if f.source != MAIN_LABEL and f.severity in ("Violation", "Warning"):
                others[f.source] = others.get(f.source, 0) + 1
        for label, n in sorted(others.items()):
            text += f" | {label}: {n}"
        self.summary.setText(f"{text} | {elapsed:.2f} s")
        return counts

    def _update_sources(self):
        labels = sorted({f.source for f in self.findings}, key=lambda l: (l != MAIN_LABEL, l))
        current = self.source_filter.currentData()
        known = [self.source_filter.itemData(i) for i in range(1, self.source_filter.count())]
        if labels != known:
            self.source_filter.blockSignals(True)
            self.source_filter.clear()
            self.source_filter.addItem("All sources", None)
            for label in labels:
                self.source_filter.addItem(label, label)
            index = self.source_filter.findData(current)
            self.source_filter.setCurrentIndex(max(0, index))
            self.source_filter.blockSignals(False)

    def _rebuild(self):
        self.tree.setSortingEnabled(False)      # no re-sort per inserted row; the chosen sort is kept
        self.tree.clear()
        counts = {"Violation": 0, "Warning": 0, "Info": 0}
        only = self.source_filter.currentData()
        for index, finding in enumerate(self.findings):
            counts[finding.severity] = counts.get(finding.severity, 0) + 1
            box = self.severity_boxes.get(finding.severity)
            if box is not None and not box.isChecked():
                continue
            if only is not None and finding.source != only:
                continue
            row = _FindingRow([
                finding.severity,
                finding.source,
                self._element_name(finding.focus_node, finding),
                finding.path_label,
                finding.message.replace("s223: ", "", 1),
            ])
            row.setData(0, Qt.UserRole, index)
            if finding.severity in self.SEVERITY_COLORS:
                row.setForeground(0, self.SEVERITY_COLORS[finding.severity])
            row.setToolTip(4, finding.message)
            if finding.source != MAIN_LABEL:
                row.setForeground(1, QColor(self.source_colors.get(finding.source, knowledge_ui.DEFAULT_COLOR)))
            if find_item_by_uri(self.scene, finding.focus_node) is None:
                font = row.font(2)
                font.setItalic(True)
                row.setFont(2, font)
                row.setForeground(2, QColor("gray"))
                row.setToolTip(2, str(finding.focus_node) + (
                    "\nDouble-click: show the linked element" if finding.linked else ""))
            self.tree.addTopLevelItem(row)
        self.tree.setSortingEnabled(True)
        for column in range(4):
            self.tree.resizeColumnToContents(column)
        return counts

    def save_report(self, path: str = None, model_path: str = "") -> bool:
        """Write all findings of the last run (filters ignored). Without `path` a file dialog asks;
        format by extension (validation.REPORT_FORMATS)."""
        if not self.validated and path is None:
            self.summary.setText("Nothing to save – validate first (F5).")
            return False
        if path is None:
            base = os.path.splitext(model_path)[0] if model_path else "model"
            filters = ";;".join(f"{label} (*{ext})" for ext, label in validation.REPORT_FORMATS.items())
            path, chosen = QFileDialog.getSaveFileName(self, "Save Validation Report",
                                                       f"{base}_validation.ttl", filters)
            if not path:
                return False
            if os.path.splitext(path)[1].lower() not in validation.REPORT_FORMATS:
                ext = next((e for e, label in validation.REPORT_FORMATS.items() if chosen.startswith(label)), ".ttl")
                path += ext
        title = os.path.basename(model_path) if model_path else ""
        try:
            validation.write_findings(self.findings, path, lambda f: self._element_name(f.focus_node, f), title)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Save Validation Report", f"Could not write {path}:\n{exc}")
            return False
        log.info("validation report (%d findings) written to %s", len(self.findings), path)
        return True

    def clipboard_text(self, selected_only: bool = True) -> str:
        """Tab-separated header + rows in the shown order (sort + filters); selected rows if any, else all shown."""
        rows = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        if selected_only and any(r.isSelected() for r in rows):
            rows = [r for r in rows if r.isSelected()]
        header = self.tree.headerItem()
        columns = range(self.tree.columnCount())
        clean = lambda text: text.replace("\t", " ").replace("\n", " ")
        lines = ["\t".join(header.text(c) for c in columns)]
        for row in rows:
            finding = self._finding_for_row(row)
            message = finding.message if finding is not None else row.text(4)    # full text, not the shortened one
            lines.append("\t".join(clean(message if c == 4 else row.text(c)) for c in columns))
        return "\n".join(lines)

    def copy_to_clipboard(self, selected_only: bool = True) -> int:
        """Copy findings as tab-separated text; returns the number of rows copied."""
        text = self.clipboard_text(selected_only)
        QApplication.clipboard().setText(text)
        return text.count("\n")

    def eventFilter(self, obj, event):
        # Ctrl+C in the list copies findings instead of triggering the window-wide canvas *Copy*
        if obj is self.tree and event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress) \
                and event.matches(QKeySequence.Copy):
            event.accept()
            if event.type() == QEvent.KeyPress:
                self.copy_to_clipboard()
            return True
        return super().eventFilter(obj, event)

    def show_error(self, text: str):
        self.summary.setText(f"Validation failed: {text}")

    def _finding_for_row(self, row):
        index = row.data(0, Qt.UserRole) if row else None
        return self.findings[index] if index is not None and index < len(self.findings) else None

    def _select_focus_item(self, row, _column=0):
        finding = self._finding_for_row(row)
        item = self._target_item(finding)
        if item is None:
            return
        window = self.window()
        if hasattr(window, 'reveal_item'):
            window.reveal_item(item)
            return
        self.scene.clearSelection()
        item.setSelected(True)
        for view in self.scene.views():
            view.centerOn(item)

    def _context_menu(self, pos):
        row = self.tree.itemAt(pos)
        finding = self._finding_for_row(row)
        menu = QMenu(self)
        if row is not None and not row.isSelected():
            self.tree.setCurrentItem(row)       # right-click on an unselected row selects just that row
        if finding is not None:
            item = find_item_by_uri(self.scene, finding.focus_node)
            fixes = quick_fixes_for(finding, item, self.scene)
            for label, fix in fixes:
                menu.addAction(label).triggered.connect(fix)
            if fixes:
                menu.addSeparator()
            select_action = menu.addAction("Select Element" if item is not None else "Select Linked Element")
            select_action.setEnabled(self._target_item(finding) is not None)
            select_action.triggered.connect(lambda: self._select_focus_item(row))
            menu.addSeparator()
        selected = len(self.tree.selectedItems())
        if selected:
            menu.addAction(f"Copy Selected Findings ({selected})\tCtrl+C").triggered.connect(
                lambda: self.copy_to_clipboard(True))
        menu.addAction("Copy All Shown Findings").triggered.connect(lambda: self.copy_to_clipboard(False))
        if finding is not None:
            menu.addAction("Copy Message").triggered.connect(
                lambda: QApplication.clipboard().setText(finding.message))
            menu.addAction("Copy Focus Node IRI").triggered.connect(
                lambda: QApplication.clipboard().setText(str(finding.focus_node)))
        menu.exec(self.tree.viewport().mapToGlobal(pos))
