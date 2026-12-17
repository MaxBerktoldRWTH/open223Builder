from typing import Union

from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import (
    QGraphicsScene, QWidget, QFormLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QHBoxLayout,
    QComboBox, QDialog, QDoubleSpinBox, QTabWidget, QGroupBox, QListWidget, QListWidgetItem, QSpinBox,
    QSplitter, QScrollArea, QTreeWidget, QTreeWidgetItem
)

from open223Builder.core.library import (
    connection_point_library
)

import open223Builder.core.enumerations as enums
import rdflib
from open223Builder.app.scene.items import (
    ConnectableItem, Connection, ConnectionPoint, DomainSpace, Property, port_on_side,
    port_side
)
from open223Builder.core.library import medium_library
from open223Builder.core.namespaces import to_label


class PortPlacementEditor(QWidget):
    """
    Where a port sits on its element: side (Left/Right/Top/Bottom) + position along it in %,
    or 'Inside' with x/y in %. Emits changed((rx, ry)) after an edit (not while loading).
    """

    changed = Signal(object)
    SIDES = [('l', "Left"), ('r', "Right"), ('t', "Top"), ('b', "Bottom"), (None, "Inside")]

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.side = QComboBox()
        for key, text in self.SIDES:
            self.side.addItem(text, key)
        self.side.setToolTip("Side of the element (symbol before rotation)")
        self.along = QSpinBox()
        self.along.setRange(0, 100)
        self.along.setSingleStep(5)
        self.along.setSuffix(" %")
        self.along.setToolTip("Position along the side: 0 % = left/top end, 100 % = right/bottom end")
        self.inside_y = QSpinBox()
        self.inside_y.setRange(0, 100)
        self.inside_y.setSingleStep(5)
        self.inside_y.setPrefix("y ")
        self.inside_y.setSuffix(" %")
        layout.addWidget(self.side)
        layout.addWidget(self.along)
        layout.addWidget(self.inside_y)
        self._loading = False
        self.side.currentIndexChanged.connect(self._on_side)
        self.along.valueChanged.connect(self._emit)
        self.inside_y.valueChanged.connect(self._emit)
        self.set_position(0.0, 0.5)

    def set_position(self, rx: float, ry: float):
        self._loading = True
        side, t = port_side(rx, ry)
        self.side.setCurrentIndex(self.side.findData(side))
        if side is None:
            self.along.setPrefix("x ")
            self.along.setValue(round(rx * 100))
            self.inside_y.setValue(round(ry * 100))
        else:
            self.along.setPrefix("")
            self.along.setValue(round(t * 100))
        self.inside_y.setVisible(side is None)
        self._loading = False

    def position(self) -> tuple:
        side = self.side.currentData()
        if side is None:
            return self.along.value() / 100, self.inside_y.value() / 100
        return port_on_side(side, self.along.value() / 100)

    def _on_side(self, _index):
        side = self.side.currentData()
        self.inside_y.setVisible(side is None)
        self.along.setPrefix("x " if side is None else "")
        if not self._loading and side is None:
            self.inside_y.blockSignals(True)
            self.inside_y.setValue(50)
            self.inside_y.blockSignals(False)
        self._emit()

    def _emit(self, *_):
        if not self._loading:
            self.changed.emit(self.position())


def datapoint_owner_classes(owner) -> list:
    """223P class names (incl. superclasses) of an element that owns datapoints."""
    from open223Builder.core.datapoint_presets import owner_classes
    extra = []
    if isinstance(owner, DomainSpace):
        extra.append("DomainSpace")
    elif isinstance(owner, ConnectionPoint):
        extra.append("ConnectionPoint")
    elif isinstance(owner, Connection):
        extra.append("Connection")
    elif isinstance(owner, ConnectableItem) and not str(owner.type_uri).endswith("Junction"):
        extra.append("Equipment")
    return owner_classes(getattr(owner, 'type_uri', None), extra=extra)


def _owner_name(owner) -> str:
    label = getattr(owner, 'label', "") or ""
    type_name = to_label(owner.type_uri) if getattr(owner, 'type_uri', None) is not None else type(owner).__name__
    return f"{label} ({type_name})" if label else str(type_name)


CUSTOM = "__custom__"
HEADER = "__header__"


class AddDatapointDialog(QDialog):
    """
    *Add Datapoint*: left a type chooser (search field + tree: Custom, types suggested for the
    owner, other curated types by group, the Brick point class hierarchy); choosing a type fills
    the 223P, Brick and BACnet sections on the right, which stay editable.
    ``get_property_data()`` returns the dict for ``AddPropertyCommand`` / ``Property.new``.
    """

    def __init__(self, parent_item, parent=None):
        super().__init__(parent)
        from open223Builder.app.panels.brick_widgets import (
            BrickClassPicker, BacnetReferenceEditor, BrickConsistencyLabel, identity_text, SearchField)
        from open223Builder.core import datapoint_presets as presets
        self._presets = presets
        self._identity_text = identity_text
        self.parent_item = parent_item
        self.setWindowTitle(f"Add Datapoint to {_owner_name(parent_item)}")
        self.resize(1000, 720)
        self.enumeration_kind = None
        self._filling = False

        outer = QVBoxLayout(self)
        intro = QLabel("A datapoint is <b>one RDF node</b>: a 223P property that can also be typed as a "
                       "Brick point and carry a BACnet reference. Pick a type on the left to fill all three.")
        intro.setWordWrap(True)
        outer.addWidget(intro)
        splitter = QSplitter(Qt.Horizontal)
        outer.addWidget(splitter, 1)

        # --- type chooser (left) ---------------------------------------------------------------
        chooser = QWidget()
        chooser_layout = QVBoxLayout(chooser)
        chooser_layout.setContentsMargins(0, 0, 0, 0)
        chooser_layout.addWidget(QLabel("<b>Type</b>"))
        self.search = SearchField("Search types and Brick classes, e.g. supply air temp")
        self.search.searchChanged.connect(self._apply_search)
        chooser_layout.addWidget(self.search)
        self.preset = QTreeWidget()
        self.preset.setHeaderHidden(True)
        self.preset.setUniformRowHeights(True)
        self.search.tree = self.preset
        self._fill_presets()
        self.preset.currentItemChanged.connect(lambda item, _prev: self._on_preset_item(item))
        self.preset.itemActivated.connect(lambda item, _col: self.add_button.setFocus())
        chooser_layout.addWidget(self.preset, 1)
        self.preset_count = QLabel()
        self.preset_count.setStyleSheet("color: gray;")
        chooser_layout.addWidget(self.preset_count)
        self.preset_info = QLabel()
        self.preset_info.setWordWrap(True)
        self.preset_info.setMinimumHeight(48)
        self.preset_info.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        chooser_layout.addWidget(self.preset_info)
        splitter.addWidget(chooser)

        fields = QWidget()
        fields_layout = QVBoxLayout(fields)
        fields_layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(fields)
        splitter.addWidget(scroll)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([440, 540])

        # --- 223P ------------------------------------------------------------------------------
        box_223 = QGroupBox("223P property")
        layout = QFormLayout(box_223)
        self.property_type = QComboBox()
        for p_type in Property.allowed_types:
            self.property_type.addItem(to_label(p_type), userData=p_type)
        self.identifier = QLineEdit("P")
        self.identifier.setMaxLength(1)
        self.identifier.setToolTip("Letter shown in the datapoint tag on the canvas")
        self.label_edit = QLineEdit()
        self.comment_edit = QLineEdit()
        self.aspect = QComboBox()
        self.aspect.addItem("— none —", userData=None)
        for aspect in enums.aspects:
            self.aspect.addItem(to_label(aspect), userData=aspect)
        self.medium = QComboBox()
        from open223Builder.core.library import medium_library
        for medium_uri in medium_library:
            self.medium.addItem(to_label(medium_uri) if medium_uri else "— none —", userData=medium_uri)
        self.quantity_kind = QComboBox()
        self.quantity_kind.addItem("— none —", userData=None)
        for qk_uri in enums.quantity_kinds:
            self.quantity_kind.addItem(to_label(qk_uri), userData=qk_uri)
        self.unit = QComboBox()
        self.unit.addItem("— none —", userData=None)
        for unit_uri in enums.units:
            self.unit.addItem(to_label(unit_uri), userData=unit_uri)
        self.enumeration_label = QLabel("— none —")
        self.enumeration_label.setToolTip("s223:hasEnumerationKind (set by the datapoint type)")
        self.value = QLineEdit()
        # s223:hasInternalReference (another datapoint) is picked in the Inspector after adding
        layout.addRow("rdf.type:", self.property_type)
        layout.addRow("Tag letter:", self.identifier)
        layout.addRow("rdfs.label:", self.label_edit)
        layout.addRow("rdfs.comment:", self.comment_edit)
        layout.addRow("s223.hasAspect:", self.aspect)
        layout.addRow("s223.ofMedium:", self.medium)
        layout.addRow("qudt.hasQuantityKind:", self.quantity_kind)
        layout.addRow("qudt.hasUnit:", self.unit)
        layout.addRow("s223.hasEnumerationKind:", self.enumeration_label)
        layout.addRow("s223.hasValue:", self.value)
        fields_layout.addWidget(box_223)

        # --- Brick -----------------------------------------------------------------------------
        box_brick = QGroupBox("Brick point (extra rdf:type on the same node)")
        brick_layout = QFormLayout(box_brick)
        self.brick_class = BrickClassPicker()
        self.brick_class.classChosen.connect(self._on_brick_chosen)
        self.brick_badge = BrickConsistencyLabel()
        brick_layout.addRow("rdf.type (Brick):", self.brick_class)
        brick_layout.addRow("", self.brick_badge)
        fields_layout.addWidget(box_brick)

        # --- BACnet ----------------------------------------------------------------------------
        box_bacnet = QGroupBox("BACnet reference (optional)")
        bacnet_layout = QVBoxLayout(box_bacnet)
        self.external_reference = BacnetReferenceEditor()
        bacnet_layout.addWidget(self.external_reference)
        fields_layout.addWidget(box_bacnet)

        self.identity = QLabel()
        self.identity.setWordWrap(True)
        fields_layout.addWidget(self.identity)
        fields_layout.addStretch(1)

        for combo in (self.property_type, self.aspect, self.medium, self.quantity_kind):
            combo.currentIndexChanged.connect(self._on_223_changed)

        button_box = QHBoxLayout()
        button_box.addStretch(1)
        self.add_button = QPushButton("Add")
        self.add_button.setDefault(True)
        self.add_button.clicked.connect(self.accept)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        button_box.addWidget(self.add_button)
        button_box.addWidget(self.cancel_button)
        outer.addLayout(button_box)

        self._brick_current = None
        self._on_223_changed()
        self._apply_search("")
        self.search.setFocus()

    # --- type list -----------------------------------------------------------------------------
    def _header(self, text, parent=None):
        from open223Builder.app.panels.brick_widgets import SEARCH_ROLE
        item = QTreeWidgetItem(self.preset if parent is None else parent, [text])
        item.setData(0, SEARCH_ROLE, text.lower())
        item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
        font = item.font(0)
        font.setBold(True)
        item.setFont(0, font)
        return item

    def _add_preset_item(self, parent, preset):
        from open223Builder.app.panels.brick_widgets import KEY_ROLE, SEARCH_ROLE, search_text
        item = QTreeWidgetItem(parent, [preset.name])
        item.setData(0, KEY_ROLE, preset.id)
        item.setData(0, SEARCH_ROLE, search_text(preset.name, preset.group, preset.brick_class,
                                                 preset.quantity_kind, preset.medium))
        item.setToolTip(0, preset.summary() + (f"<br>{preset.description}" if preset.description else ""))
        return item

    def _fill_presets(self):
        from open223Builder.app.panels.brick_widgets import KEY_ROLE, SEARCH_ROLE, add_brick_hierarchy
        p = self._presets
        owner_medium = getattr(self.parent_item, 'medium', None)
        fitting, others = p.presets_for(datapoint_owner_classes(self.parent_item), owner_medium)
        custom = QTreeWidgetItem(self.preset, ["Custom – fill in the fields yourself"])
        custom.setData(0, KEY_ROLE, CUSTOM)
        custom.setData(0, SEARCH_ROLE, "custom")
        if fitting:
            header = self._header(f"Suggested for {_owner_name(self.parent_item)}")
            for preset in fitting:
                self._add_preset_item(header, preset)
            header.setExpanded(True)
        if others:
            header = self._header("Other types")
            groups = {}
            for preset in others:
                if preset.group not in groups:
                    groups[preset.group] = self._header(preset.group, header)
                self._add_preset_item(groups[preset.group], preset)
        self._brick_header = self._header("Brick point classes (hierarchy)")
        add_brick_hierarchy(self._brick_header)
        self._brick_header.setExpanded(True)
        self.preset.setCurrentItem(custom)

    def _apply_search(self, text):
        from open223Builder.app.panels.brick_widgets import filter_tree
        from open223Builder.core.brick import load_brick_catalog
        catalog = load_brick_catalog()

        def accept(key):   # deprecated Brick classes stay out (shown only as context)
            if key.startswith("brick:"):
                point = catalog.points.get(key[len("brick:"):])
                return point is not None and not point.deprecated
            return True

        n = filter_tree(self.preset, text, accept)
        self.preset_count.setText(f"{n} matching types" if text.strip() else "")
        if not text.strip():                    # back to the overview: collapse the Brick branches
            for i in range(self._brick_header.childCount()):
                self._brick_header.child(i).setExpanded(False)
        item = self.preset.currentItem()
        if item is not None and not item.isHidden():
            from open223Builder.app.panels.brick_widgets import reveal
            reveal(self.preset, item)

    def select_preset(self, preset_id: str) -> bool:
        """Choose a type by id (curated id or 'brick:<Class>'); used by tests and scripts."""
        from open223Builder.app.panels.brick_widgets import find_item, reveal
        item = find_item(self.preset, preset_id)
        if item is None:
            return False
        if self.preset.currentItem() is item:
            self._on_preset_item(item)
        else:
            reveal(self.preset, item)           # emits currentItemChanged → _on_preset_item
        return True

    def _on_preset_item(self, item):
        from open223Builder.app.panels.brick_widgets import KEY_ROLE
        key = item.data(0, KEY_ROLE) if item is not None else None
        if key in (None, HEADER):
            return
        if key == CUSTOM:
            self.preset_info.setText("")
            return
        p = self._presets
        preset = p.preset_from_brick(key[len("brick:"):]) if key.startswith("brick:") else p.get_preset(key)
        if preset is None:
            return
        self.apply_preset(preset)
        if key.startswith("brick:"):               # show where the class sits in Brick
            from open223Builder.core.brick import load_brick_catalog
            path = " › ".join(load_brick_catalog().ancestors(key[len("brick:"):]))
            self.preset_info.setText(f"<span style='color:gray'>Brick: {path}</span><br>"
                                     + self.preset_info.text())

    def apply_preset(self, preset):
        u = preset.uris()
        self._filling = True
        _select(self.property_type, u['property_type'])
        _select(self.aspect, u['aspect'])
        _select(self.quantity_kind, u['quantity_kind'])
        _select(self.unit, u['unit'])
        owner_medium = getattr(self.parent_item, 'medium', None)
        # a port/pipe's own (maybe more specific) medium wins if it is of the same family
        from open223Builder.core.media import media_compatible
        medium = u['medium']
        if medium is not None and owner_medium is not None and media_compatible(owner_medium, medium):
            medium = owner_medium
        _select(self.medium, medium)
        self.identifier.setText(preset.identifier or "P")
        if not self.label_edit.text() or self.label_edit.text() == getattr(self, '_auto_label', None):
            self.label_edit.setText(preset.name)
            self._auto_label = preset.name
        self.enumeration_kind = u['enumeration_kind']
        self.enumeration_label.setText(to_label(self.enumeration_kind) if self.enumeration_kind else "— none —")
        self._brick_current = u['brick_class']
        self.external_reference.preset_object_type(preset.bacnet_object_type or "")
        self._filling = False
        self.preset_info.setText(preset.summary() + (f"<br>{preset.description}" if preset.description else ""))
        self._on_223_changed()

    # --- Brick section follows the 223P fields ---------------------------------------------------
    def _on_brick_chosen(self, brick_class):
        self._brick_current = brick_class
        self._update_badge()

    def _fields(self):
        s = lambda combo: str(combo.currentData()) if combo.currentData() else None
        return dict(property_type=s(self.property_type), aspect=s(self.aspect),
                    quantity_kind=s(self.quantity_kind), medium=s(self.medium))

    def _on_223_changed(self, *_):
        if self._filling:
            return
        self.brick_class.set_state(current=self._brick_current, **self._fields())
        self._update_badge()

    def _update_badge(self):
        self.brick_badge.show_state(self._brick_current, **self._fields())
        self.identity.setText(self._identity_text(None, self.property_type.currentData(), self._brick_current))

    # --- result --------------------------------------------------------------------------------
    def get_property_data(self):
        """Dictionary for AddPropertyCommand / Property.new (Qt returns combo data as plain str)."""
        uri = lambda combo: rdflib.URIRef(combo.currentData()) if combo.currentData() else None
        return {
            'property_type': uri(self.property_type),
            'identifier': self.identifier.text() or "P",
            'position_x': 0,
            'position_y': 0,
            'label': self.label_edit.text(),
            'comment': self.comment_edit.text(),
            'aspect': uri(self.aspect),
            'medium': uri(self.medium),
            'unit': uri(self.unit),
            'quantity_kind': uri(self.quantity_kind),
            'enumeration_kind': self.enumeration_kind,
            'brick_class': self._brick_current,
            'external_reference': self.external_reference.reference_or_none(),
            'value': self.value.text()
        }




def _select(combo: QComboBox, uri):
    """Select uri in a combo whose userData are URIRefs (adds it if it is not in the fixed list)."""
    if uri is None:
        combo.setCurrentIndex(next((i for i in range(combo.count()) if combo.itemData(i) is None), 0))
        return
    for i in range(combo.count()):
        if combo.itemData(i) is not None and str(combo.itemData(i)) == str(uri):
            combo.setCurrentIndex(i)
            return
    combo.addItem(to_label(uri), userData=rdflib.URIRef(uri))
    combo.setCurrentIndex(combo.count() - 1)


class AddConnectionPointDialog(QDialog):
    def __init__(self, connectable: ConnectableItem, parent=None):
        super().__init__(parent)
        self.connectable = connectable
        self.setWindowTitle("Add Connection Point")
        self.setMinimumWidth(300)

        layout = QFormLayout(self)

        self.placement = PortPlacementEditor()
        side = 'l'
        for candidate in ('l', 'r', 'b', 't'):          # first side with a free slot
            used = {(round(cp.relative_x, 2), round(cp.relative_y, 2)) for cp in connectable.connection_points}
            if port_on_side(candidate, 0.5) not in used:
                side = candidate
                break
        self.placement.set_position(*port_on_side(side, 0.5))

        self.medium = QComboBox()
        for medium_uri in medium_library:
            self.medium.addItem(to_label(medium_uri), userData=medium_uri)

        self.type_uri = QComboBox()
        for connection in connection_point_library:
            self.type_uri.addItem(to_label(connection), userData=connection)

        layout.addRow("Position:", self.placement)
        hint = QLabel("Snaps on the canvas: Shift+drag a connection point to move it.")
        hint.setStyleSheet("color: gray;")
        hint.setWordWrap(True)
        layout.addRow("", hint)
        layout.addRow("s223.hasMedium:", self.medium)
        layout.addRow("rdf.type:", self.type_uri)

        button_box = QHBoxLayout()
        self.add_button = QPushButton("Add")
        self.add_button.clicked.connect(self.accept)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)

        button_box.addWidget(self.add_button)
        button_box.addWidget(self.cancel_button)
        layout.addRow("", button_box)

        self.setLayout(layout)

    def get_connection_point_data(self):
        return {
            'position_x': self.placement.position()[0],
            'position_y': self.placement.position()[1],
            'medium': self.medium.currentData(),
            'type_uri': self.type_uri.currentData()
        }
