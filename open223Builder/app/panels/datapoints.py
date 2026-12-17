"""
Datapoints dock: every s223:Property of the model (on equipment, domain spaces, connection points and
pipes/ducts) as a filterable tree.

Grouping (combo box):
    By owner      Equipment (containers first) → connection point → property;  pipes/ducts → property
    By location   Building → … → room → equipment → connection point → property  ("No location" else)
    By system     System / zone → equipment → … → property  ("No system" else)
    Flat list     one row per property

Filters: free text (name, IRI, Brick class, unit, quantity kind, medium, aspect, BACnet reference,
owner), property kind (observable / actuatable / quantifiable / enumerable / plain), BACnet reference
(with / without), Brick class, quantity kind and medium (values present in the model).

The tree is rebuilt from the scene after every history change (`refresh`). Rows keep only IRIs;
`self._props` maps them to the Property items and is emptied by `clear()`, which must run before
`scene.clear()` (QGraphicsItems are no QObjects; a dangling reference segfaults).

The pure functions (`collect_datapoints`, `datapoint_info`, `matches`, `group_path`) have no widget
dependency and are used by the tests.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLineEdit, QComboBox, QTreeWidget, QTreeWidgetItem,
    QLabel, QToolButton, QAbstractItemView, QHeaderView, QMenu, QApplication
)

from open223Builder.core.namespaces import to_label
from open223Builder.app.scene import relations
from open223Builder.app.scene.items import (
    Property, ConnectionPoint, Connection, ConnectableItem, DomainSpace, SystemItem, Selection,
)

ROLE_URI = Qt.UserRole          # property IRI (str) on property rows
ROLE_KEY = Qt.UserRole + 1      # node key (str) on group rows, used to keep expansion

GROUP_OWNER = "owner"
GROUP_LOCATION = "location"
GROUP_SYSTEM = "system"
GROUP_FLAT = "flat"
GROUPINGS = [(GROUP_OWNER, "By owner"), (GROUP_LOCATION, "By location"),
             (GROUP_SYSTEM, "By system"), (GROUP_FLAT, "Flat list")]

KIND_OBSERVABLE = "Observable"
KIND_ACTUATABLE = "Actuatable"
KIND_QUANTIFIABLE = "Quantifiable"
KIND_ENUMERABLE = "Enumerable"
KIND_PLAIN = "Plain (s223:Property)"
KINDS = [KIND_OBSERVABLE, KIND_ACTUATABLE, KIND_QUANTIFIABLE, KIND_ENUMERABLE, KIND_PLAIN]

ANY = "__any__"       # combo value: no filter
WITH = "__with__"
WITHOUT = "__without__"

COLUMNS = ["Datapoint", "rdf.type", "rdf.type (Brick)", "qudt.hasUnit", "qudt.hasQuantityKind", "s223.ofMedium",
           "s223.hasExternalReference"]


# --- model access (no widgets) -------------------------------------------------------------------

def collect_datapoints(scene) -> List[Property]:
    """All properties in the scene (also those of hidden domain spaces), sorted by name."""
    props = [i for i in scene.items() if isinstance(i, Property)]
    return sorted(props, key=lambda p: (display_name(p).lower(), str(p.inst_uri)))


def display_name(prop: Property) -> str:
    return prop.label or str(prop.inst_uri).split('#')[-1].split('/')[-1]


def kinds_of(property_type) -> List[str]:
    name = str(property_type).split('#')[-1]
    kinds = []
    if "Observable" in name:
        kinds.append(KIND_OBSERVABLE)
    if "Actuatable" in name:
        kinds.append(KIND_ACTUATABLE)
    if "Quantifiable" in name:
        kinds.append(KIND_QUANTIFIABLE)
    if "Enumera" in name:
        kinds.append(KIND_ENUMERABLE)
    return kinds or [KIND_PLAIN]


def effective_medium(prop: Property):
    """The property's own medium, else the medium of its connection point or pipe/duct."""
    if prop.medium is not None:
        return prop.medium
    owner = prop.parent_item
    if isinstance(owner, (ConnectionPoint, Connection)):
        return owner.medium
    return None


def owner_equipment(prop: Property) -> Optional[ConnectableItem]:
    owner = prop.parent_item
    if isinstance(owner, ConnectionPoint):
        return owner.connectable
    return owner if isinstance(owner, ConnectableItem) else None


def item_name(item) -> str:
    if isinstance(item, Connection):
        if item.label:
            return item.label
        kind = str(item.type_uri).split('#')[-1]
        return f"{kind} {relations.display_name(item.source.connectable)} → " \
               f"{relations.display_name(item.target.connectable)}"
    if isinstance(item, ConnectionPoint):
        kind = str(item.type_uri).split('#')[-1].replace("ConnectionPoint", "")
        return item.label or f"{kind} {str(item.inst_uri).split('#')[-1]}"
    return relations.display_name(item)


def owner_text(prop: Property) -> str:
    owner = prop.parent_item
    if isinstance(owner, ConnectionPoint):
        return f"{item_name(owner.connectable)} / {item_name(owner)}"
    return item_name(owner)


@dataclass
class DatapointInfo:
    prop: Property
    name: str
    uri: str
    type_name: str
    kinds: List[str]
    brick_class: Optional[str]          # full IRI
    unit: Optional[str]
    quantity_kind: Optional[str]
    medium: Optional[str]
    aspect: Optional[str]
    reference: str                      # BACnet summary, "" if none
    owner: str
    search_text: str = field(repr=False, default="")


def _short(uri) -> Optional[str]:
    """Local name of an IRI (unit:DEG_C → DEG_C, s223:Fluid-Water → Fluid-Water)."""
    if uri is None:
        return None
    text = str(uri)
    return text.rsplit('#', 1)[-1].rsplit('/', 1)[-1] or to_label(uri) or text


def datapoint_info(prop: Property) -> DatapointInfo:
    ref = prop.external_reference.summary() if prop.external_reference is not None else ""
    medium = effective_medium(prop)
    info = DatapointInfo(
        prop=prop,
        name=display_name(prop),
        uri=str(prop.inst_uri),
        type_name=str(prop.property_type).split('#')[-1],
        kinds=kinds_of(prop.property_type),
        brick_class=str(prop.brick_class) if prop.brick_class else None,
        unit=str(prop.unit) if prop.unit else None,
        quantity_kind=str(prop.quantity_kind) if prop.quantity_kind else None,
        medium=str(medium) if medium else None,
        aspect=str(prop.aspect) if prop.aspect else None,
        reference=ref,
        owner=owner_text(prop),
    )
    parts = [info.name, info.uri, info.type_name, prop.comment, info.owner, ref,
             _short(info.brick_class), _short(info.unit), _short(info.quantity_kind), _short(info.medium),
             _short(info.aspect), prop.value]
    info.search_text = " ".join(p for p in parts if p).lower()
    return info


@dataclass
class Filters:
    text: str = ""
    kind: str = ANY                     # one of KINDS or ANY
    reference: str = ANY                # ANY / WITH / WITHOUT
    brick_class: str = ANY              # IRI, ANY, WITH, WITHOUT
    quantity_kind: str = ANY            # IRI, ANY, WITHOUT
    medium: str = ANY                   # IRI, ANY, WITHOUT

    def active(self) -> bool:
        return bool(self.text.strip()) or any(
            v != ANY for v in (self.kind, self.reference, self.brick_class, self.quantity_kind, self.medium))


def _match_value(value: Optional[str], wanted: str) -> bool:
    if wanted == ANY:
        return True
    if wanted == WITH:
        return value is not None
    if wanted == WITHOUT:
        return value is None
    return value == wanted


def matches(info: DatapointInfo, filters: Filters) -> bool:
    words = filters.text.lower().split()
    if any(w not in info.search_text for w in words):
        return False
    if filters.kind != ANY and filters.kind not in info.kinds:
        return False
    if not _match_value(info.reference or None, filters.reference):
        return False
    return (_match_value(info.brick_class, filters.brick_class)
            and _match_value(info.quantity_kind, filters.quantity_kind)
            and _match_value(info.medium, filters.medium))


# Node of a group path: (key, label, item or None). Keys are stable across refreshes (IRIs).
Node = Tuple[str, str, object]


def _equipment_chain(equipment, scene) -> List[Node]:
    """Containing equipment (outermost first) and the equipment itself."""
    chain = [e for e in reversed(relations.ancestors(equipment, scene)) if relations.is_equipment(e)]
    return [(str(e.inst_uri), item_name(e), e) for e in chain + [equipment]]


def owner_path(prop: Property, scene) -> List[Node]:
    owner = prop.parent_item
    if isinstance(owner, Connection):
        return [(str(owner.inst_uri), item_name(owner), owner)]
    equipment = owner_equipment(prop)
    if equipment is None:
        return []
    if isinstance(equipment, DomainSpace):
        path = [(str(equipment.inst_uri), item_name(equipment), equipment)]
    else:
        path = _equipment_chain(equipment, scene)
    if isinstance(owner, ConnectionPoint):
        path.append((str(owner.inst_uri), item_name(owner), owner))
    return path


def _location(prop: Property, scene):
    owner = prop.parent_item
    if isinstance(owner, Connection):
        return None
    equipment = owner_equipment(prop)
    if equipment is None:
        return None
    room = relations.location_of(equipment, scene)
    if room is None and not isinstance(equipment, DomainSpace):
        for container in relations.ancestors(equipment, scene):     # inherit from containing equipment
            room = relations.location_of(container, scene)
            if room is not None:
                break
    return room


def group_paths(prop: Property, grouping: str, scene, systems=None) -> List[List[Node]]:
    """Group rows above the property row; a property may appear under several systems."""
    if grouping == GROUP_FLAT:
        return [[]]
    if grouping == GROUP_OWNER:
        return [owner_path(prop, scene)]
    if grouping == GROUP_LOCATION:
        room = _location(prop, scene)
        if room is None:
            head = [("~nolocation", "No location", None)]
        else:
            rooms = list(reversed(relations.ancestors(room, scene))) + [room]
            head = [(str(r.inst_uri), relations.display_name(r), r) for r in rooms]
        return [head + owner_path(prop, scene)]
    if grouping == GROUP_SYSTEM:
        systems = systems if systems is not None else [i for i in scene.items() if isinstance(i, SystemItem)]
        owner = prop.parent_item
        equipment = owner_equipment(prop)
        candidates = {owner, equipment} - {None}
        if equipment is not None:
            candidates.update(relations.ancestors(equipment, scene))   # members of a system contain it
        found = [s for s in systems if candidates & set(s.members)]
        tail = owner_path(prop, scene)
        if not found:
            return [[("~nosystem", "No system", None)] + tail]
        found.sort(key=lambda s: relations.display_name(s).lower())
        return [[(str(s.inst_uri), relations.display_name(s), s)] + tail for s in found]
    raise ValueError(grouping)


# --- widget ---------------------------------------------------------------------------------------

class DatapointBrowser(QWidget):
    """Dock content: all datapoints (s223:Property) of the model, grouped and filtered."""

    def __init__(self, window):
        super().__init__(window)
        self.window_ref = window
        self._syncing = False
        self._props: Dict[str, Property] = {}
        self._rows: Dict[str, List[QTreeWidgetItem]] = {}
        self._infos: List[DatapointInfo] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search name, IRI, Brick class, unit, BACnet, owner…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self._rebuild())
        top.addWidget(self.search, 1)
        self.grouping = QComboBox()
        for key, label in GROUPINGS:
            self.grouping.addItem(label, key)
        self.grouping.currentIndexChanged.connect(lambda _: self._rebuild())
        top.addWidget(self.grouping)
        self.filter_button = QToolButton()
        self.filter_button.setText("Filters")
        self.filter_button.setCheckable(True)
        self.filter_button.setToolTip("Show/hide the attribute filters")
        top.addWidget(self.filter_button)
        layout.addLayout(top)

        self.filter_box = QWidget()
        grid = QGridLayout(self.filter_box)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(2)
        self.kind_combo = self._combo()
        self.reference_combo = self._combo()
        self.brick_combo = self._combo()
        self.qk_combo = self._combo()
        self.medium_combo = self._combo()
        self.kind_combo.addItem("any", ANY)
        for kind in KINDS:
            self.kind_combo.addItem(kind, kind)
        for label, value in (("any", ANY), ("with reference", WITH), ("without reference", WITHOUT)):
            self.reference_combo.addItem(label, value)
        for row, (label, combo) in enumerate((("Type", self.kind_combo), ("BACnet", self.reference_combo),
                                              ("Brick class", self.brick_combo)),):
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(combo, row, 1)
        for row, (label, combo) in enumerate((("Quantity kind", self.qk_combo), ("Medium", self.medium_combo))):
            grid.addWidget(QLabel(label), row, 2)
            grid.addWidget(combo, row, 3)
        reset = QToolButton()
        reset.setText("Reset filters")
        reset.clicked.connect(self.reset_filters)
        grid.addWidget(reset, 2, 3, Qt.AlignRight)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        self.filter_box.setVisible(False)
        self.filter_button.toggled.connect(self.filter_box.setVisible)
        layout.addWidget(self.filter_box)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(COLUMNS)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setUniformRowHeights(True)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(0, Qt.AscendingOrder)
        self.tree.header().setSectionResizeMode(QHeaderView.Interactive)
        self.tree.header().setStretchLastSection(True)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemSelectionChanged.connect(self._on_tree_selection)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        layout.addWidget(self.tree, 1)

        self.info = QLabel()
        self.info.setStyleSheet("color: gray;")
        layout.addWidget(self.info)

    def _combo(self) -> QComboBox:
        combo = QComboBox()
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(10)
        combo.currentIndexChanged.connect(lambda _: self._rebuild())
        return combo

    # --- access ------------------------------------------------------------------------------

    @property
    def scene(self):
        return self.window_ref.canvas.scene

    def filters(self) -> Filters:
        return Filters(text=self.search.text(),
                       kind=self.kind_combo.currentData() or ANY,
                       reference=self.reference_combo.currentData() or ANY,
                       brick_class=self.brick_combo.currentData() or ANY,
                       quantity_kind=self.qk_combo.currentData() or ANY,
                       medium=self.medium_combo.currentData() or ANY)

    def set_grouping(self, key: str):
        self.grouping.setCurrentIndex(max(0, self.grouping.findData(key)))

    def reset_filters(self):
        for combo in (self.kind_combo, self.reference_combo, self.brick_combo, self.qk_combo, self.medium_combo):
            combo.blockSignals(True)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self._rebuild()

    def selected_properties(self) -> List[Property]:
        result = []
        for row in self.tree.selectedItems():
            prop = self._props.get(row.data(0, ROLE_URI))
            if prop is not None and prop not in result and prop.scene() is self.scene:
                result.append(prop)
        return result

    def visible_properties(self) -> List[Property]:
        """Properties that pass the current filters (each once)."""
        f = self.filters()
        return [i.prop for i in self._infos if matches(i, f)]

    # --- building ----------------------------------------------------------------------------

    def clear(self):
        """Forget all rows and items. Must run before the scene is cleared."""
        self._syncing = True
        self.tree.blockSignals(True)
        self.tree.clear()
        self._props, self._rows, self._infos = {}, {}, []
        self.tree.blockSignals(False)
        self._syncing = False
        self.info.setText("")

    def refresh_if_stale(self):
        """Dock shown again (DiagramApplication connects visibilityChanged; also showEvent)."""
        if getattr(self, '_stale', False):
            self.refresh(force=True)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_if_stale()

    def refresh(self, force: bool = False):
        """Re-read the datapoints from the scene (history listener). While the dock is hidden (e.g.
        tabbed behind the space tree: still "visible", but off-screen) this waits until it is shown
        again (refresh_if_stale)."""
        window = self.window()
        if not force and window is not self and window.isVisible() and \
                (not self.isVisible() or self.visibleRegion().isEmpty()):
            self._stale = True
            return
        self._stale = False
        self._infos = [datapoint_info(p) for p in collect_datapoints(self.scene)]
        self._props = {i.uri: i.prop for i in self._infos}
        self._fill_value_combos()
        self._rebuild()

    def _fill_value_combos(self):
        def fill(combo, values, with_option):
            current = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("any", ANY)
            if with_option:
                combo.addItem("with any class", WITH)
            combo.addItem("— none —", WITHOUT)
            for value in sorted(values, key=lambda v: (_short(v) or "").lower()):
                combo.addItem(_short(value), value)
                combo.setItemData(combo.count() - 1, value, Qt.ToolTipRole)
            index = combo.findData(current) if current is not None else 0
            if index < 0:                       # value vanished from the model: keep filtering for it
                combo.addItem(_short(current) + " (0)", current)
                index = combo.count() - 1
            combo.setCurrentIndex(index)
            combo.blockSignals(False)

        fill(self.brick_combo, {i.brick_class for i in self._infos if i.brick_class}, True)
        fill(self.qk_combo, {i.quantity_kind for i in self._infos if i.quantity_kind}, False)
        fill(self.medium_combo, {i.medium for i in self._infos if i.medium}, False)

    def _rebuild(self):
        if not hasattr(self, 'info'):       # combo signals while the widget is being built
            return
        scene = self.scene
        grouping = self.grouping.currentData() or GROUP_OWNER
        filters = self.filters()
        selected = {row.data(0, ROLE_URI) for row in self.tree.selectedItems() if row.data(0, ROLE_URI)}
        expanded, collapsed = set(), set()

        def remember(row):
            key = row.data(0, ROLE_KEY)
            if key:
                (expanded if row.isExpanded() else collapsed).add(key)
            for i in range(row.childCount()):
                remember(row.child(i))

        for i in range(self.tree.topLevelItemCount()):
            remember(self.tree.topLevelItem(i))
        scroll = self.tree.verticalScrollBar().value()

        self._syncing = True
        self.tree.blockSignals(True)
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        self._rows = {}
        groups: Dict[str, QTreeWidgetItem] = {}
        counts: Dict[str, int] = {}
        systems = [i for i in scene.items() if isinstance(i, SystemItem)] if grouping == GROUP_SYSTEM else None
        bold = QFont()
        bold.setBold(True)
        shown = 0
        for info in self._infos:
            if not matches(info, filters):
                continue
            shown += 1
            for path in group_paths(info.prop, grouping, scene, systems):
                parent, key = None, ""
                for node_key, label, item in path:
                    key = f"{key}/{node_key}"
                    row = groups.get(key)
                    if row is None:
                        row = QTreeWidgetItem([label])
                        row.setData(0, ROLE_KEY, key)
                        if item is None or isinstance(item, SystemItem):
                            row.setFont(0, bold)
                        if item is not None:
                            row.setToolTip(0, f"{str(getattr(item, 'type_uri', '')).split('#')[-1]}\n{item.inst_uri}")
                        (parent.addChild(row) if parent is not None else self.tree.addTopLevelItem(row))
                        groups[key] = row
                    counts[key] = counts.get(key, 0) + 1
                    parent = row
                row = self._property_row(info)
                if grouping == GROUP_FLAT:
                    row.setToolTip(0, f"{info.uri}\non {info.owner}")
                (parent.addChild(row) if parent is not None else self.tree.addTopLevelItem(row))
                self._rows.setdefault(info.uri, []).append(row)
                if info.uri in selected:
                    row.setSelected(True)
        for key, row in groups.items():
            row.setText(0, f"{row.text(0)}  ({counts[key]})")
            # new groups start expanded; a group the user collapsed stays collapsed (unless filtering)
            if filters.active() or key in expanded or key not in collapsed:
                row.setExpanded(True)
        self.tree.setSortingEnabled(True)
        self.tree.setRootIsDecorated(grouping != GROUP_FLAT)
        self.tree.blockSignals(False)
        self._syncing = False
        if not self._infos:
            self.info.setText("No datapoints. Add datapoints to equipment, connection points or pipes/ducts, "
                              "or drop points from the point list.")
        else:
            self.info.setText(f"{shown} of {len(self._infos)} datapoints" if filters.active()
                              else f"{len(self._infos)} datapoints")
        self.tree.resizeColumnToContents(0)
        self.tree.verticalScrollBar().setValue(scroll)

    def _property_row(self, info: DatapointInfo) -> QTreeWidgetItem:
        brick = _short(info.brick_class) or ""
        row = QTreeWidgetItem([info.name, info.type_name.replace("Property", "") or "Property", brick,
                               _short(info.unit) or "", _short(info.quantity_kind) or "",
                               _short(info.medium) or "", info.reference])
        row.setData(0, ROLE_URI, info.uri)
        row.setToolTip(0, f"{info.uri}\non {info.owner}" + (f"\n{info.prop.comment}" if info.prop.comment else ""))
        row.setToolTip(1, info.type_name)
        if info.brick_class:
            row.setToolTip(2, info.brick_class)
        if info.medium and info.prop.medium is None:
            row.setForeground(5, QBrush(QColor(130, 130, 130)))
            row.setToolTip(5, "inherited from the connection point / pipe")
        if not info.reference:
            row.setText(6, "—")
            row.setForeground(6, QBrush(QColor(160, 160, 160)))
        return row

    # --- selection ---------------------------------------------------------------------------

    def _on_tree_selection(self):
        if self._syncing:
            return
        props = self.selected_properties()
        self._syncing = True
        try:
            self.scene.clearSelection()
            for prop in props:
                if prop.isVisible():
                    prop.setSelected(True)
        finally:
            self._syncing = False
        window = self.window_ref
        if hasattr(window, 'property_panel'):
            # properties of hidden domain spaces cannot be selected on the canvas: show them directly
            selection = Selection(props) if props and not self.scene.selectedItems() else window.panel_selection()
            window.property_panel.update_properties(selection)

    def sync_from_scene(self):
        """Highlight the rows of the properties selected on the canvas."""
        if self._syncing:
            return
        selected = [i for i in self.scene.selectedItems() if isinstance(i, Property)]
        self._syncing = True
        self.tree.blockSignals(True)
        try:
            self.tree.clearSelection()
            first = None
            for prop in selected:
                for row in self._rows.get(str(prop.inst_uri), []):
                    row.setSelected(True)
                    first = first or row
            if first is not None:
                self.tree.scrollToItem(first)
        finally:
            self.tree.blockSignals(False)
            self._syncing = False

    def _on_double_click(self, row, _column):
        prop = self._props.get(row.data(0, ROLE_URI))
        if prop is not None and hasattr(self.window_ref, 'reveal_item'):
            self.window_ref.reveal_item(prop)

    # --- context menu ------------------------------------------------------------------------

    def _context_menu(self, pos):
        menu = QMenu(self)
        row = self.tree.itemAt(pos)
        prop = self._props.get(row.data(0, ROLE_URI)) if row is not None else None
        if prop is not None:
            menu.addAction("Show on Canvas").triggered.connect(lambda: self.window_ref.reveal_item(prop))
            menu.addAction("Copy IRI").triggered.connect(
                lambda: QApplication.clipboard().setText(str(prop.inst_uri)))
            menu.addSeparator()
        menu.addAction("Copy list as table (TSV)").triggered.connect(self.copy_table)
        menu.addAction("Expand all").triggered.connect(self.tree.expandAll)
        menu.addAction("Collapse all").triggered.connect(self.tree.collapseAll)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def table_text(self) -> str:
        """Filtered datapoints as tab-separated text (header + one line per datapoint)."""
        lines = ["\t".join(["Datapoint", "IRI", "Owner"] + COLUMNS[1:])]
        f = self.filters()
        for i in self._infos:
            if matches(i, f):
                lines.append("\t".join([i.name, i.uri, i.owner, i.type_name, _short(i.brick_class) or "",
                                        _short(i.unit) or "", _short(i.quantity_kind) or "",
                                        _short(i.medium) or "", i.reference]))
        return "\n".join(lines)

    def copy_table(self):
        QApplication.clipboard().setText(self.table_text())
