"""
Point list dock: load a Brick/BACnet point list (Turtle, e.g. bacnet.ttl) and attach its points
to equipment, domain spaces or connection points.

Drag a point onto an item on the canvas (or select one item and double-click the point). The new
223P property takes the point's IRI, Brick class, unit and BACnet reference, so the 223 model,
the point list and other graphs (e.g. VDI 3814 function graphs) share the same node.
"""
import os
from typing import Dict, Optional

import rdflib
from PySide6.QtCore import Qt, QMimeData, QByteArray, QPointF, Signal
from PySide6.QtGui import QDrag, QBrush, QColor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTreeWidget, QTreeWidgetItem, QToolButton, QLineEdit, QLabel,
    QAbstractItemView
)

from open223Builder.core.brick import (
    PointRecord, read_point_list, load_brick_catalog, property_type_for_point,
    quantity_kind_for_point,
)
from open223Builder.core.namespaces import to_label

POINT_MIME = "application/x-open223-point"


def _identifier_for(record: PointRecord) -> str:
    qk = quantity_kind_for_point(record.brick_class)
    if qk is not None:
        return str(qk).rsplit("/", 1)[-1][:1].upper()
    point = load_brick_catalog().get(record.brick_class) if record.brick_class else None
    return (point.kind or "P")[:1] if point else "P"


def property_data_for_point(record: PointRecord) -> dict:
    """prop_data for Property.new(): IRI, types, unit, quantity kind and reference of the point."""
    return {
        'inst_uri': rdflib.URIRef(record.uri),
        'property_type': property_type_for_point(record.brick_class),
        'brick_class': rdflib.URIRef(record.brick_class) if record.brick_class else None,
        'identifier': _identifier_for(record),
        'position_x': 25, 'position_y': -25,
        'label': record.name,
        'comment': record.comment,
        'unit': rdflib.URIRef(record.unit) if record.unit else None,
        'quantity_kind': quantity_kind_for_point(record.brick_class),
        'external_reference': record.reference.copy() if record.reference else None,
        'value': "",
    }


def used_points(scene) -> Dict[str, object]:
    """IRI -> Property item for all properties in the scene."""
    from open223Builder.app.scene.items import Property
    return {str(i.inst_uri): i for i in scene.items() if isinstance(i, Property)}


def attach_point(scene, record: PointRecord, target, scene_pos=None):
    """
    Create the property for `record` on `target` (ConnectableItem / DomainSpace / ConnectionPoint /
    Connection; on a connection it hangs at scene_pos along the route). Returns (property, None) or
    (None, reason). Pushes one undoable command.
    """
    from open223Builder.app.scene.items import Property, ConnectableItem, ConnectionPoint, PhysicalSpace, Connection
    from open223Builder.app.scene.commands import AddPropertyCommand

    if not isinstance(target, (ConnectableItem, ConnectionPoint, Connection)) or isinstance(target, PhysicalSpace):
        return None, "Points can only be attached to equipment, domain spaces, connection points or pipes/ducts."
    existing = used_points(scene).get(record.uri)
    if existing is not None:
        owner = existing.parent_item
        name = getattr(owner, 'label', '') or to_label(getattr(owner, 'inst_uri', ''))
        return None, f"Point '{record.name}' is already used on {name}."
    data = property_data_for_point(record)
    if isinstance(target, Connection) and scene_pos is not None:
        data['anchor_t'] = target.fraction_at(scene_pos)
        data['position_x'], data['position_y'] = 20, -20
    prop = Property.new(parent=target, prop_data=data)
    command = AddPropertyCommand(parent_item=target, property=prop)
    history = getattr(scene, 'command_history', None)
    if history is not None:
        history.push(command)
    else:
        command.execute()
    return prop, None


class _PointTree(QTreeWidget):
    def startDrag(self, supported_actions):
        item = self.currentItem()
        if item is None or item.data(0, Qt.UserRole) is None:
            return
        mime = QMimeData()
        mime.setData(POINT_MIME, QByteArray(item.data(0, Qt.UserRole).encode()))
        mime.setText(item.text(0))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.CopyAction)


class PointListBrowser(QWidget):
    """Dock content: list of the points of a Brick/BACnet TTL file."""

    load_requested = Signal()
    attach_requested = Signal(object)     # PointRecord (double-click)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.records: Dict[str, PointRecord] = {}
        self.path: Optional[str] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        self.load_button = QToolButton()
        self.load_button.setText("Load point list…")
        self.load_button.clicked.connect(self.load_requested.emit)
        top.addWidget(self.load_button)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("filter")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        top.addWidget(self.filter, 1)
        layout.addLayout(top)

        self.info = QLabel("No point list loaded. Load a Brick/BACnet Turtle file, then drag points "
                           "onto equipment, domain spaces or connection points.")
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color: gray;")
        layout.addWidget(self.info)

        self.tree = _PointTree()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Point", "Brick class", "Unit", "BACnet"])
        self.tree.setRootIsDecorated(False)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(0, Qt.AscendingOrder)
        self.tree.setDragEnabled(True)
        self.tree.setDragDropMode(QAbstractItemView.DragOnly)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        layout.addWidget(self.tree, 1)

    def load(self, path: str):
        records = read_point_list(path)
        self.path = path
        self.records = {r.uri: r for r in records}
        self.tree.clear()
        catalog = load_brick_catalog()
        for r in records:
            cls = r.brick_class.split("#")[-1] if r.brick_class else "—"
            if r.brick_class and r.brick_class not in catalog:
                cls += " (not in Brick 1.4)"
            ref = r.reference.summary() if r.reference else ""
            row = QTreeWidgetItem([r.name, cls, to_label(r.unit) if r.unit else "", ref])
            row.setData(0, Qt.UserRole, r.uri)
            row.setToolTip(0, f"{r.uri}\n{r.comment}".strip())
            self.tree.addTopLevelItem(row)
        for col in range(4):
            self.tree.resizeColumnToContents(col)
        self.info.setText(f"{os.path.basename(path)}: {len(records)} points")
        self._apply_filter()

    def record(self, uri: str) -> Optional[PointRecord]:
        return self.records.get(uri)

    def refresh_usage(self, scene):
        """Grey out points that are already attached and show where."""
        used = used_points(scene)
        count = 0
        for i in range(self.tree.topLevelItemCount()):
            row = self.tree.topLevelItem(i)
            prop = used.get(row.data(0, Qt.UserRole))
            brush = QBrush(QColor("gray")) if prop is not None else QBrush()
            for col in range(4):
                row.setForeground(col, brush)
            if prop is not None:
                count += 1
                owner = prop.parent_item
                row.setToolTip(1, "used on " + (getattr(owner, 'label', '') or to_label(owner.inst_uri)))
        if self.path:
            self.info.setText(f"{os.path.basename(self.path)}: {len(self.records)} points, {count} used")

    def _apply_filter(self):
        text = self.filter.text().lower()
        for i in range(self.tree.topLevelItemCount()):
            row = self.tree.topLevelItem(i)
            row.setHidden(bool(text) and not any(text in row.text(c).lower() for c in range(4)))

    def _on_double_click(self, row, _column):
        record = self.records.get(row.data(0, Qt.UserRole))
        if record is not None:
            self.attach_requested.emit(record)
