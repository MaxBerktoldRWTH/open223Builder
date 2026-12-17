"""
*Datapoints (n)* tab of the property panel: all properties of the one selected element (equipment,
DomainSpace, connection point or pipe/duct; for equipment also those of its connection points) as a
list with an inline editor, so the property tags on the canvas can stay hidden
(*Display → Datapoints (Property Tags)*).

* Selecting rows shows the usual property form (`widgets.PropertyProperties`) below the list; edits go
  through the form's commands (undo, live validation).
* *Add…* opens the *Add Property* dialog for the element (or for the connection point of the selected
  row), *Delete* removes the selected datapoints – each one undo step.
* `PropertyPanel` (window.py) shows the tab and calls `set_owner`; the main window calls `refresh()`
  after every history change (deferred, a button must not be deleted inside its own click).

`datapoint_rows` has no widgets (tests).
"""
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QScrollArea,
    QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget
)

from open223Builder.app.scene.items import (Connection, ConnectableItem, ConnectionPoint, PhysicalSpace, Property,
                                      Selection, push_command_to_scene)
from open223Builder.app.panels import datapoints as dp

PROP_ROLE = Qt.UserRole
OWNER_ROLE = Qt.UserRole + 1
COLUMNS = ["Datapoint", "rdf.type", "qudt.hasUnit", "rdf.type (Brick)", "s223.hasExternalReference"]


def can_own_datapoints(item) -> bool:
    if isinstance(item, PhysicalSpace):
        return False
    return isinstance(item, (ConnectableItem, ConnectionPoint, Connection))


def datapoint_rows(owner) -> List[Tuple[object, List[Property]]]:
    """[(element, its properties)] – the owner first, then (equipment) every connection point with
    properties. Properties sorted by name; only items that are still in a scene."""
    def props(item):
        found = [p for p in getattr(item, 'properties', []) if p.scene() is not None]
        return sorted(found, key=lambda p: (dp.display_name(p).lower(), str(p.inst_uri)))

    rows = [(owner, props(owner))]
    if isinstance(owner, ConnectableItem):
        for cp in getattr(owner, 'connection_points', []):
            cp_props = props(cp)
            if cp_props:
                rows.append((cp, cp_props))
    return rows


def count(owner) -> int:
    return sum(len(p) for _, p in datapoint_rows(owner))


class DatapointTab(QWidget):

    def __init__(self, parent=None):
        super().__init__(parent)
        from open223Builder.app.panels.widgets import PropertyProperties
        self.owner = None
        self._refresh_pending = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.title = QLabel()
        self.title.setWordWrap(True)
        layout.addWidget(self.title)

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter datapoints…")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        layout.addWidget(self.filter)

        splitter = QSplitter(Qt.Vertical)
        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(COLUMNS)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setRootIsDecorated(True)
        self.tree.setUniformRowHeights(True)
        self.tree.header().setSectionResizeMode(QHeaderView.Interactive)
        self.tree.header().setStretchLastSection(True)
        self.tree.itemSelectionChanged.connect(self._on_selection)
        splitter.addWidget(self.tree)

        self.form = PropertyProperties()
        form_widget = QWidget()
        form_layout = QVBoxLayout(form_widget)
        form_layout.addLayout(self.form)
        form_layout.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.NoFrame)
        area.setWidget(form_widget)
        splitter.addWidget(area)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

        buttons = QHBoxLayout()
        self.add_button = QPushButton("Add…")
        self.add_button.setToolTip("Add a datapoint to the element (or to the connection point of the selected row)")
        self.add_button.clicked.connect(self._add)
        self.delete_button = QPushButton("Delete")
        self.delete_button.clicked.connect(self._delete)
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.delete_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self._update_buttons()

    # --- public ---------------------------------------------------------------------------------

    def set_owner(self, owner):
        if owner is not self.owner:
            self.owner = owner
            self.filter.blockSignals(True)
            self.filter.clear()
            self.filter.blockSignals(False)
            self._rebuild(keep=[])
        else:
            self._rebuild()

    def refresh(self):
        """After a history change: rebuild later (keeps the selected datapoints)."""
        if self._refresh_pending:
            return
        self._refresh_pending = True
        QTimer.singleShot(0, self._deferred_refresh)

    def _deferred_refresh(self):
        self._refresh_pending = False
        if self.owner is not None and self.owner.scene() is None:
            self.owner = None
        self._rebuild()

    def selected_properties(self) -> List[Property]:
        return [i.data(0, PROP_ROLE) for i in self.tree.selectedItems() if i.data(0, PROP_ROLE) is not None]

    # --- building -------------------------------------------------------------------------------

    def _rebuild(self, keep: Optional[list] = None):
        keep = self.selected_properties() if keep is None else keep
        self.tree.blockSignals(True)
        self.tree.clear()
        if self.owner is None:
            self.title.setText("No element selected")
            self.tree.blockSignals(False)
            self._on_selection()
            return
        rows = datapoint_rows(self.owner)
        total = sum(len(p) for _, p in rows)
        self.title.setText(f"<b>{dp.item_name(self.owner)}</b> – {total} datapoint(s)")
        restore = []
        for element, props in rows:
            if element is self.owner:
                parent = self.tree.invisibleRootItem()
            else:
                parent = QTreeWidgetItem([dp.item_name(element)])
                parent.setData(0, OWNER_ROLE, element)
                parent.setFlags(Qt.ItemIsEnabled)
                font = parent.font(0)
                font.setItalic(True)
                parent.setFont(0, font)
                self.tree.addTopLevelItem(parent)
                parent.setExpanded(True)
            for prop in props:
                info = dp.datapoint_info(prop)
                row = QTreeWidgetItem([info.name, ", ".join(info.kinds), dp._short(info.unit) or "",
                                       dp._short(info.brick_class) or "", info.reference])
                row.setData(0, PROP_ROLE, prop)
                row.setData(0, OWNER_ROLE, element)
                row.setToolTip(0, f"{info.uri}\n{info.type_name}")
                row.setData(0, Qt.UserRole + 2, info.search_text)
                parent.addChild(row)
                if prop in keep:
                    restore.append(row)
        for col in range(len(COLUMNS) - 1):
            self.tree.resizeColumnToContents(col)
        for row in restore:
            row.setSelected(True)
        self.tree.blockSignals(False)
        self._apply_filter()
        self._on_selection()

    def _apply_filter(self):
        words = self.filter.text().lower().split()
        root = self.tree.invisibleRootItem()

        def visit(node) -> bool:
            any_shown = False
            for i in range(node.childCount()):
                child = node.child(i)
                if child.data(0, PROP_ROLE) is not None:
                    text = child.data(0, Qt.UserRole + 2) or ""
                    shown = all(w in text for w in words)
                else:
                    shown = visit(child)
                child.setHidden(not shown)
                any_shown = any_shown or shown
            return any_shown

        visit(root)

    # --- reactions ------------------------------------------------------------------------------

    def _on_selection(self):
        props = self.selected_properties()
        self.form.update_properties(Selection(props))
        self._update_buttons()

    def _update_buttons(self):
        self.add_button.setEnabled(self.owner is not None)
        self.delete_button.setEnabled(bool(self.selected_properties()))

    def _target(self):
        """Element that *Add…* adds to: the connection point of the current row, else the owner."""
        current = self.tree.currentItem()
        element = current.data(0, OWNER_ROLE) if current is not None and current.isSelected() else None
        return element if element is not None else self.owner

    def _add(self):
        from open223Builder.app.scene.commands import AddPropertyCommand
        from open223Builder.app.dialogs.add_dialogs import AddDatapointDialog
        target = self._target()
        if target is None or target.scene() is None:
            return
        dialog = AddDatapointDialog(target, self)
        if dialog.exec() != QDialog.Accepted:
            return
        data = dialog.get_property_data()
        if isinstance(target, Connection):
            data['position_x'], data['position_y'] = 20, -20   # tag next to the route (as the panel does)
        command = AddPropertyCommand(target, data)
        if push_command_to_scene(target.scene(), command):
            self._rebuild(keep=[command.property])

    def _delete(self):
        from open223Builder.app.scene.commands import RemoveItemCommand
        props = self.selected_properties()
        if not props:
            return
        scene = props[0].scene()
        push_command_to_scene(scene, RemoveItemCommand(scene, Selection(props)))
