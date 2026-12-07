"""
Space tree ("Spaces & Composition" dock): the spatial structure and the equipment composition of the
model as a tree, edited by drag & drop.

    Building                     rooms that no other room contains
      Floor 1                    PhysicalSpace  --s223:contains-->  PhysicalSpace
        Room 01
          Room 01 HVAC           DomainSpace    <--s223:encloses--  PhysicalSpace
          Radiator 01            Equipment      --s223:hasPhysicalLocation-->  PhysicalSpace
    Domain spaces without room
    Equipment composition        Equipment      --s223:contains-->  Equipment   (drill-down sheets)
    Zones                        Zone           --s223:hasDomainSpace-->  DomainSpace
    Systems                      System         --s223:hasMember-->  Equipment
    Equipment                    all equipment, grouped by class

Rooms and domain spaces do not have to be drawn on the canvas ("hidden"): a building with 50 rooms
can live in the tree only, while the schematic shows the plant.

Every element row can be dragged onto a diagram page (ELEMENT_MIME): elements not drawn yet appear
there, elements drawn on another page get a proxy (app/scene/pages.py, documentation/PAGES_SPEC.md).
"""
from typing import List, Optional

from PySide6.QtCore import Qt, QPointF, QRectF, QSize, QByteArray
from PySide6.QtGui import QColor, QFont, QIcon, QPixmap, QPainter, QPen, QBrush, QDrag
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLineEdit, QTreeWidget, QTreeWidgetItem, QAbstractItemView,
    QPushButton, QCheckBox, QMenu, QLabel, QDialog, QMessageBox, QHeaderView
)

import open223Builder.core.enumerations as enums
from open223Builder.core.library import domain_styles, NO_DOMAIN_STYLE
from open223Builder.app.scene import relations
from open223Builder.app.scene.items import (
    PhysicalSpace, DomainSpace, ConnectableItem, ZoneItem, SystemItem, CanvasProperties, Selection, resolve_svg,
)
from open223Builder.app.scene.commands import (
    CompoundCommand, AddItemCommand, SetRoomCommand, SetVisibleCommand, MoveItemsCommand, ChangeAttributeCommand,
    RemoveItemCommand, CreateSystemCommand,
)

ROLE_ITEM = Qt.UserRole
ROLE_SECTION = Qt.UserRole + 1

# Drag from the tree onto the canvas: newline-separated URIs of the dragged *hidden* spaces
# (PhysicalSpaces / DomainSpaces). Only set when there is at least one, so the canvas refuses other drags.
SPACE_MIME = "application/x-open223-hidden-spaces"
# Drag from the tree onto a page: newline-separated URIs of all dragged elements (rooms, domain spaces,
# equipment, systems/zones = their members). See SpaceBrowser.drop_on_page.
ELEMENT_MIME = "application/x-open223-elements"

SECTION_BUILDING = "building"
SECTION_UNASSIGNED = "unassigned"
SECTION_COMPOSITION = "composition"
SECTION_ZONES = "zones"
SECTION_SYSTEMS = "systems"
SECTION_EQUIPMENT = "equipment"      # class rows: "equipment:<Class>"


# --- icons ---------------------------------------------------------------------------------------

_icon_cache = {}


def _icon(kind: str, color=None, type_uri=None) -> QIcon:
    key = (kind, tuple(color) if color else None, str(type_uri))
    if key in _icon_cache:
        return _icon_cache[key]
    size = 16
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    if kind == "space":
        painter.setPen(QPen(QColor(70, 70, 70), 1.3))
        painter.setBrush(QBrush(QColor(235, 235, 235)))
        painter.drawRect(QRectF(2, 3, 12, 10))
    elif kind == "domain":
        painter.setPen(QPen(QColor(*color).darker(130), 1))
        painter.setBrush(QBrush(QColor(*color)))
        painter.drawRoundedRect(QRectF(2, 4, 12, 9), 3, 3)
    elif kind == "zone":
        painter.setPen(QPen(QColor(*color), 1.6, Qt.DashLine))
        painter.drawRoundedRect(QRectF(2, 2, 12, 12), 4, 4)
    else:
        svg = resolve_svg(type_uri) if type_uri is not None else None
        if svg:
            renderer = QSvgRenderer(QByteArray(svg.encode()))
            view = renderer.viewBoxF()
            scale = (size - 2) / max(view.width(), view.height(), 1)
            w, h = view.width() * scale, view.height() * scale
            renderer.render(painter, QRectF((size - w) / 2, (size - h) / 2, w, h))
        else:
            painter.setPen(QPen(QColor(90, 90, 90), 1))
            painter.setBrush(QBrush(Qt.white))
            painter.drawRoundedRect(QRectF(2, 3, 12, 10), 2, 2)
    painter.end()
    _icon_cache[key] = QIcon(pixmap)
    return _icon_cache[key]


def domain_name(domain) -> str:
    return domain_styles.get(domain, NO_DOMAIN_STYLE)[1]


# --- shared actions (also used by the canvas) -----------------------------------------------------

def ask_domains(parent, title: str):
    """Dialog: which domains? Returns (domains, one_zone_each) or (None, False) if cancelled."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("Create one DomainSpace per domain in each room:"))
    boxes = []
    for domain in enums.domains:
        box = QCheckBox(domain_name(domain))
        box.setChecked(str(domain).endswith(('Domain-HVAC', 'Domain-Lighting')))
        boxes.append((domain, box))
        layout.addWidget(box)
    zone_box = QCheckBox("Also put each new DomainSpace into its own zone")
    layout.addWidget(zone_box)
    buttons = QHBoxLayout()
    ok_button, cancel_button = QPushButton("Create"), QPushButton("Cancel")
    ok_button.clicked.connect(dialog.accept)
    cancel_button.clicked.connect(dialog.reject)
    buttons.addStretch(1)
    buttons.addWidget(ok_button)
    buttons.addWidget(cancel_button)
    layout.addLayout(buttons)
    if dialog.exec() != QDialog.Accepted:
        return None, False
    return [d for d, box in boxes if box.isChecked()], zone_box.isChecked()


def domain_spaces_command(scene, rooms, domains, fallback_pos: QPointF):
    """
    One undo step creating a DomainSpace per (room, domain), enclosed by the room. Rooms drawn on
    the canvas get their spaces tiled inside; for rooms that are only in the tree they stay hidden.
    """
    compound = CompoundCommand("Add Domain Spaces")
    created = []
    grid = CanvasProperties.grid_size
    for room in rooms:
        columns = 2 if len(domains) > 1 else 1
        rows = (len(domains) + columns - 1) // columns
        margin, top, gap = grid, grid, grid
        cell_w = max(2 * grid, ((room.width - 2 * margin - (columns - 1) * gap) / columns // grid) * grid)
        cell_h = max(2 * grid, ((room.height - top - margin - (rows - 1) * gap) / rows // grid) * grid)
        for i, domain in enumerate(domains):
            ds = DomainSpace()
            ds.domain = domain
            ds.label = f"{room.label} {domain_name(domain)}"
            if room.isVisible():
                ds.width, ds.height = cell_w, cell_h
                ds.setTransformOriginPoint(cell_w / 2, cell_h / 2)
                col, row = i % columns, i // columns
                ds.setPos(room.pos() + QPointF(margin + col * (cell_w + gap), top + row * (cell_h + gap)))
            else:
                ds.setVisible(False)
                ds.setPos(fallback_pos)
            compound.add_command(AddItemCommand(scene, ds))
            compound.add_command(SetRoomCommand(ds, room))
            created.append(ds)
    return compound, created


def zone_for(domain_spaces) -> Optional[ZoneItem]:
    domains = {ds.domain for ds in domain_spaces}
    if len(domains) != 1:
        return None
    zone = ZoneItem(members=list(domain_spaces))
    rooms = {relations.display_name(r) for r in (relations.container_of(ds) for ds in domain_spaces) if r}
    zone.label = f"{rooms.pop()} {domain_name(zone.domain)} Zone" if len(rooms) == 1 \
        else f"{domain_name(zone.domain)} Zone"
    return zone


# --- the widget -----------------------------------------------------------------------------------

class _SpaceTree(QTreeWidget):
    """QTreeWidget whose drops change 223P relations instead of moving rows."""

    def __init__(self, browser: 'SpaceBrowser'):
        super().__init__()
        self.browser = browser
        self.setColumnCount(2)
        self.setHeaderLabels(["Element", "Info"])
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.Interactive)
        self.header().resizeSection(1, 95)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setEditTriggers(QAbstractItemView.EditKeyPressed | QAbstractItemView.SelectedClicked)
        self.setIconSize(QSize(16, 16))
        self.setContextMenuPolicy(Qt.CustomContextMenu)

    def mimeData(self, rows):
        data = super().mimeData(rows)
        hidden, elements = [], []
        for row in rows:
            item = row.data(0, ROLE_ITEM)
            if isinstance(item, (PhysicalSpace, DomainSpace)) and not item.isVisible() and item not in hidden:
                hidden.append(item)
            if isinstance(item, (PhysicalSpace, ConnectableItem, SystemItem)) and item not in elements:
                elements.append(item)
        if hidden:
            data.setData(SPACE_MIME, QByteArray("\n".join(str(i.inst_uri) for i in hidden).encode()))
        if elements:
            data.setData(ELEMENT_MIME, QByteArray("\n".join(str(i.inst_uri) for i in elements).encode()))
        return data

    def startDrag(self, supported_actions):
        # Own QDrag: the default implementation removes the rows after a MoveAction drop outside the tree.
        rows = self.selectedItems()
        if not rows:
            return
        drag = QDrag(self)
        drag.setMimeData(self.mimeData(rows))
        drag.exec(Qt.MoveAction | Qt.CopyAction, Qt.MoveAction)

    def _target(self, event):
        row = self.itemAt(event.position().toPoint())
        if row is None:
            return None, SECTION_BUILDING
        return row.data(0, ROLE_ITEM), row.data(0, ROLE_SECTION)

    def dragMoveEvent(self, event):
        super().dragMoveEvent(event)
        target, section = self._target(event)
        if self.browser.drop_command(self.browser.selected_model_items(), target, section, dry_run=True):
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event):
        target, section = self._target(event)
        dragged = self.browser.selected_model_items()
        add = bool(event.keyboardModifiers() & Qt.ControlModifier)
        event.setDropAction(Qt.IgnoreAction)
        event.accept()
        self.browser.drop_command(dragged, target, section, add=add)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Delete:
            self.browser.delete_selected()
            return
        super().keyPressEvent(event)


class SpaceBrowser(QWidget):

    def __init__(self, window):
        super().__init__(window)
        self.window_ref = window
        self._syncing = False
        self._rows = {}  # model item -> list of rows showing it

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        top = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter…")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        top.addWidget(self.filter, 1)
        self.new_space_button = QPushButton("New Space")
        self.new_space_button.setToolTip("New PhysicalSpace inside the selected space (only in the tree; "
                                         "use 'Show on Canvas' or drag it onto the canvas to draw it)")
        self.new_space_button.clicked.connect(lambda: self.new_space(self._selected_space()))
        top.addWidget(self.new_space_button)
        layout.addLayout(top)

        self.tree = _SpaceTree(self)
        self.tree.itemSelectionChanged.connect(self._on_tree_selection)
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        self.tree.itemChanged.connect(self._on_item_renamed)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        layout.addWidget(self.tree, 1)

        bottom = QHBoxLayout()
        self.show_equipment = QCheckBox("Show located equipment")
        self.show_equipment.setChecked(True)
        self.show_equipment.toggled.connect(lambda _: self.refresh())
        bottom.addWidget(self.show_equipment)
        bottom.addStretch(1)
        layout.addLayout(bottom)

        hint = QLabel("Drag rows onto a room: rooms → contains, domain spaces → encloses (hold Ctrl to add "
                      "a further room), equipment → physical location. Drag equipment onto equipment to "
                      "move it inside. Drag rows onto a page to draw them there (again).")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray; font-size: 11px;")
        layout.addWidget(hint)

    # --- access ------------------------------------------------------------------------------

    @property
    def scene(self):
        return self.window_ref.canvas.scene

    def _push(self, command) -> bool:
        return bool(command is not None and self.scene.command_history.push(command))

    def selected_model_items(self) -> list:
        items = []
        for row in self.tree.selectedItems():
            item = row.data(0, ROLE_ITEM)
            if item is not None and item not in items and item.scene() is self.scene:
                items.append(item)
        return items

    def _selected_space(self) -> Optional[PhysicalSpace]:
        spaces = [i for i in self.selected_model_items() if isinstance(i, PhysicalSpace)]
        return spaces[0] if len(spaces) == 1 else None

    # --- building the tree -------------------------------------------------------------------

    def clear(self):
        """Forget all rows. Must run before the scene is cleared: QGraphicsItems are not QObjects, so
        rows pointing to deleted items would crash on access."""
        self._syncing = True
        self.tree.blockSignals(True)
        self.tree.clear()
        self._rows = {}
        self.tree.blockSignals(False)
        self._syncing = False

    def _defer_refresh(self) -> bool:
        """While the dock is hidden (e.g. tabbed behind *Datapoints*) the rebuild waits until it is
        shown again (refresh_if_stale): rebuilding a large tree after every edit costs ~0.2 s."""
        window = self.window()
        # a tabified dock in the background stays "visible" but is moved off-screen: empty region
        if window is not self and window.isVisible() and \
                (not self.isVisible() or self.visibleRegion().isEmpty()):
            self._stale = True
            return True
        return False

    def refresh_if_stale(self):
        """Dock shown again (DiagramApplication connects visibilityChanged; also showEvent)."""
        if getattr(self, '_stale', False):
            self.refresh(force=True)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_if_stale()

    def refresh(self, force: bool = False):
        if not force and self._defer_refresh():
            return
        self._stale = False
        scene = self.scene
        expanded, selected = set(), {getattr(i, 'inst_uri', None) for i in self.selected_model_items()}
        collapsed_sections = set()

        def remember(row):
            key = row.data(0, ROLE_ITEM)
            key = getattr(key, 'inst_uri', None) or row.data(0, ROLE_SECTION)
            if row.isExpanded():
                expanded.add(key)
            elif row.data(0, ROLE_SECTION) and row.data(0, ROLE_ITEM) is None:
                collapsed_sections.add(key)
            for i in range(row.childCount()):
                remember(row.child(i))

        first_build = self.tree.topLevelItemCount() == 0
        for i in range(self.tree.topLevelItemCount()):
            remember(self.tree.topLevelItem(i))
        scroll = self.tree.verticalScrollBar().value()

        self._syncing = True
        self.tree.blockSignals(True)
        self.tree.clear()
        self._rows = {}

        spaces = relations.physical_spaces(scene)
        dspaces = relations.domain_spaces(scene)
        equipment = relations.equipment(scene)

        # relation maps, computed once
        space_parent = {}
        for space in spaces:
            for child in space.contained_items:
                if child.scene() is scene:
                    space_parent.setdefault(child, space)
        enclosed_by = {}  # DomainSpace URI -> rooms enclosing it (223P allows several)
        for space in spaces:
            for uri in space.enclosed_domain_spaces:
                enclosed_by.setdefault(uri, []).append(space)
        located = {}
        if self.show_equipment.isChecked():
            space_by_uri = {s.inst_uri: s for s in spaces}
            for eq in equipment:
                room = space_by_uri.get(eq.physical_location_uri)
                if room is not None:
                    located.setdefault(room, []).append(eq)
        eq_parent = {}
        for eq in equipment:
            for child in eq.contained_items:
                if child.scene() is scene:
                    eq_parent.setdefault(child, eq)

        bold = QFont()
        bold.setBold(True)
        pages = scene.pages

        def page_names(item):
            if not isinstance(item, (PhysicalSpace, ConnectableItem)):
                return []
            return [p.label for p in pages.pages_showing(item)]

        def on_sheet(item):
            return item.isVisible() and scene.sheets.sheet_of(item) is not None

        def section(title, key, tooltip):
            row = QTreeWidgetItem([title, ""])
            row.setFont(0, bold)
            row.setData(0, ROLE_SECTION, key)
            row.setFlags(Qt.ItemIsEnabled | Qt.ItemIsDropEnabled)
            row.setToolTip(0, tooltip)
            self.tree.addTopLevelItem(row)
            return row

        def add_row(parent, item, info="", icon=None, editable=True, section_key=None):
            row = QTreeWidgetItem([relations.display_name(item), info])
            row.setData(0, ROLE_ITEM, item)
            row.setData(0, ROLE_SECTION, section_key)
            flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled | Qt.ItemIsDropEnabled
            if editable:
                flags |= Qt.ItemIsEditable
            row.setFlags(flags)
            if icon is not None:
                row.setIcon(0, icon)
            shown = page_names(item)
            if not shown and not on_sheet(item):
                font = QFont()
                font.setItalic(True)
                row.setFont(0, font)
                row.setToolTip(0, "Only in the model (not drawn on a page) – drag it onto a page to draw it")
            elif len(shown) > 1 or (shown and pages.has_several()):
                row.setToolTip(0, "Drawn on: " + ", ".join(shown))
                if len(shown) > 1:
                    row.setText(1, (info + " · " if info else "") + f"{len(shown)} pages")
            parent.addChild(row)
            self._rows.setdefault(item, []).append(row)
            return row

        def add_space(parent, space, seen):
            if space in seen:
                return
            seen = seen | {space}
            children = [s for s in spaces if space_parent.get(s) is space]
            ds_here = [d for d in dspaces if space in enclosed_by.get(d.inst_uri, [])]
            eq_here = located.get(space, [])
            parts = []
            if ds_here:
                parts.append(f"{len(ds_here)} DS")
            if eq_here:
                parts.append(f"{len(eq_here)} eq")
            if not space.isVisible():
                parts.append("tree only")
            row = add_row(parent, space, " · ".join(parts), _icon("space"), section_key=SECTION_BUILDING)
            for child in sorted(children, key=relations.display_name):
                add_space(row, child, seen)
            for ds in sorted(ds_here, key=relations.display_name):
                color, name = domain_styles.get(ds.domain, NO_DOMAIN_STYLE)
                rooms = enclosed_by.get(ds.inst_uri, [])
                ds_row = add_row(row, ds, f"{name} · {len(rooms)} rooms" if len(rooms) > 1 else name,
                                 _icon("domain", color), section_key=SECTION_BUILDING)
                if len(rooms) > 1:
                    ds_row.setToolTip(0, "Enclosed by " + ", ".join(sorted(relations.display_name(r) for r in rooms)))
            for eq in sorted(eq_here, key=relations.display_name):
                eq_row = add_row(row, eq, str(eq.type_uri).split('#')[-1], _icon("equipment", type_uri=eq.type_uri),
                                 section_key=SECTION_BUILDING)
                eq_row.setForeground(0, QColor(110, 110, 110))

        building = section("Building", SECTION_BUILDING,
                           "PhysicalSpaces (s223:contains), their DomainSpaces (s223:encloses) and the "
                           "equipment located in them (s223:hasPhysicalLocation). Drop here to make top level.")
        for space in sorted([s for s in spaces if s not in space_parent], key=relations.display_name):
            add_space(building, space, set())
        building.setText(1, f"{len(spaces)} spaces")

        unassigned = [d for d in dspaces if d.inst_uri not in enclosed_by]
        if unassigned:
            loose = section("Domain spaces without room", SECTION_UNASSIGNED,
                            "Every DomainSpace should be enclosed by a PhysicalSpace. Drag them onto a room.")
            loose.setForeground(0, QColor(180, 90, 0))
            loose.setText(1, str(len(unassigned)))
            for ds in sorted(unassigned, key=relations.display_name):
                color, name = domain_styles.get(ds.domain, NO_DOMAIN_STYLE)
                add_row(loose, ds, name, _icon("domain", color), section_key=SECTION_UNASSIGNED)

        containers = [e for e in equipment if any(c.scene() is scene for c in e.contained_items)]
        composition = section("Equipment composition", SECTION_COMPOSITION,
                              "Equipment that contains equipment (s223:contains). Double-click to open its inside. "
                              "Drag equipment onto a container to move it inside.")

        def add_assembly(parent, eq, seen):
            if eq in seen:
                return
            seen = seen | {eq}
            inner = [c for c in eq.contained_items if c.scene() is scene]
            row = add_row(parent, eq, f"{len(inner)} inside" if inner else str(eq.type_uri).split('#')[-1],
                          _icon("equipment", type_uri=eq.type_uri), section_key=SECTION_COMPOSITION)
            for child in sorted(inner, key=relations.display_name):
                add_assembly(row, child, seen)

        for eq in sorted([c for c in containers if c not in eq_parent], key=relations.display_name):
            add_assembly(composition, eq, set())
        composition.setText(1, f"{len(containers)} assemblies")

        zones = [z for z in scene.items() if isinstance(z, ZoneItem)]
        if zones:
            zone_section = section("Zones", SECTION_ZONES, "s223:Zone with its DomainSpaces (s223:hasDomainSpace)")
            for zone in sorted(zones, key=lambda z: z.label or ""):
                color, name = domain_styles.get(zone.domain, NO_DOMAIN_STYLE)
                zone_row = QTreeWidgetItem([zone.label or "Zone", name])
                zone_row.setIcon(0, _icon("zone", color))
                zone_row.setData(0, ROLE_ITEM, zone)
                zone_row.setData(0, ROLE_SECTION, SECTION_ZONES)
                zone_row.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                zone_section.addChild(zone_row)
                self._rows.setdefault(zone, []).append(zone_row)
                for ds in sorted([m for m in zone.members if m.scene() is scene], key=relations.display_name):
                    member = add_row(zone_row, ds, "", _icon("domain", domain_styles.get(ds.domain, NO_DOMAIN_STYLE)[0]),
                                     editable=False, section_key=SECTION_ZONES)
                    member.setFlags(member.flags() & ~Qt.ItemIsDragEnabled)

        systems = [s for s in scene.items() if isinstance(s, SystemItem) and not isinstance(s, ZoneItem)]
        if systems:
            system_section = section("Systems", SECTION_SYSTEMS,
                                     "s223:System with its members (s223:hasMember). Drag a system onto a page to "
                                     "show all its members there.")
            system_section.setText(1, str(len(systems)))
            for system in sorted(systems, key=lambda x: x.label or ""):
                system_row = QTreeWidgetItem([system.label or "System", f"{len(system.members)} members"])
                system_row.setIcon(0, _icon("zone", (110, 110, 110)))
                system_row.setData(0, ROLE_ITEM, system)
                system_row.setData(0, ROLE_SECTION, SECTION_SYSTEMS)
                system_row.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled)
                system_section.addChild(system_row)
                self._rows.setdefault(system, []).append(system_row)
                for member in sorted([m for m in system.members if m.scene() is scene], key=relations.display_name):
                    add_row(system_row, member, str(member.type_uri).split('#')[-1],
                            _icon("equipment", type_uri=member.type_uri), editable=False, section_key=SECTION_SYSTEMS)

        if equipment:
            all_equipment = section("Equipment", SECTION_EQUIPMENT,
                                    "All equipment by class. Drag rows onto a page to draw them there "
                                    "(again: a further drawing of the same element).")
            all_equipment.setText(1, str(len(equipment)))
            by_class = {}
            for eq in equipment:
                by_class.setdefault(str(eq.type_uri).split('#')[-1], []).append(eq)
            for cls in sorted(by_class):
                class_row = QTreeWidgetItem([cls, str(len(by_class[cls]))])
                class_row.setIcon(0, _icon("equipment", type_uri=by_class[cls][0].type_uri))
                class_row.setData(0, ROLE_SECTION, f"{SECTION_EQUIPMENT}:{cls}")
                class_row.setFlags(Qt.ItemIsEnabled)
                all_equipment.addChild(class_row)
                for eq in sorted(by_class[cls], key=relations.display_name):
                    add_row(class_row, eq, "", None, section_key=SECTION_EQUIPMENT)

        # restore expansion / selection
        def restore(row, depth=0):
            item = row.data(0, ROLE_ITEM)
            key = getattr(item, 'inst_uri', None) or row.data(0, ROLE_SECTION)
            if item is None and first_build and str(key).startswith((SECTION_EQUIPMENT, SECTION_SYSTEMS)):
                row.setExpanded(False)        # long lists start collapsed
            elif item is None:  # section
                row.setExpanded(key not in collapsed_sections)
            elif first_build:
                row.setExpanded(depth < 2)
            else:
                row.setExpanded(key in expanded)
            if item is not None and getattr(item, 'inst_uri', None) in selected:
                row.setSelected(True)
            for i in range(row.childCount()):
                restore(row.child(i), depth + 1)

        for i in range(self.tree.topLevelItemCount()):
            restore(self.tree.topLevelItem(i))
        self.tree.blockSignals(False)
        self._syncing = False
        self._apply_filter(self.filter.text())
        self.tree.verticalScrollBar().setValue(scroll)

    def _apply_filter(self, text: str):
        text = text.strip().lower()

        def visit(row) -> bool:
            child_visible = False
            for i in range(row.childCount()):
                child_visible |= visit(row.child(i))
            matches = not text or text in row.text(0).lower() or text in row.text(1).lower()
            visible = matches or child_visible or (row.data(0, ROLE_ITEM) is None and not text)
            row.setHidden(not visible)
            if text and child_visible:
                row.setExpanded(True)
            return visible and (matches or child_visible)

        for i in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(i))

    # --- selection sync ----------------------------------------------------------------------

    def _on_tree_selection(self):
        if self._syncing:
            return
        items = self.selected_model_items()
        self._syncing = True
        try:
            scene = self.scene
            scene.clearSelection()
            current = getattr(self.window_ref, 'current_page', lambda: None)()
            for item in items:
                # the drawing on the visible page, if there is one (else the item itself)
                rep = scene.pages.representation_on(item, current) if current is not None and \
                    isinstance(item, (PhysicalSpace, ConnectableItem)) else None
                if rep is not None:
                    rep.setSelected(True)
                elif item.isVisible():
                    item.setSelected(True)
        finally:
            self._syncing = False
        self.window_ref.property_panel.update_properties(self.window_ref.panel_selection())

    def sync_from_scene(self):
        if self._syncing:
            return
        from open223Builder.app.scene.proxies import model_item
        selected = {model_item(i) for i in self.scene.selectedItems()}
        self._syncing = True
        self.tree.blockSignals(True)
        try:
            self.tree.clearSelection()
            first = None
            for item in selected:
                for row in self._rows.get(item, []):
                    row.setSelected(True)
                    first = first or row
            if first is not None:
                self.tree.scrollToItem(first)
        finally:
            self.tree.blockSignals(False)
            self._syncing = False

    def select_items(self, items, focus=False):
        if getattr(self, '_stale', False):
            self.refresh(force=True)
        self.tree.clearSelection()
        first = None
        for item in items:
            for row in self._rows.get(item, []):
                parent = row.parent()
                while parent is not None:
                    parent.setExpanded(True)
                    parent = parent.parent()
                row.setSelected(True)
                first = first or row
        if first is not None:
            self.tree.scrollToItem(first)
        if focus:
            dock = self.parentWidget()
            if dock is not None and hasattr(dock, 'raise_'):
                dock.show()
                dock.raise_()
            self.tree.setFocus()

    def _on_double_click(self, row, column):
        item = row.data(0, ROLE_ITEM)
        if item is None:
            return
        if row.data(0, ROLE_SECTION) == SECTION_COMPOSITION and relations.is_equipment(item):
            self.window_ref.open_interior(item)
        elif item.isVisible():
            self.window_ref.reveal_item(item)

    def _on_item_renamed(self, row, column):
        item = row.data(0, ROLE_ITEM)
        if item is None or column != 0:
            return
        text = row.text(0).strip()
        if text and text != relations.display_name(item):
            self._push(ChangeAttributeCommand([item], 'label', text, update_func=lambda i: i.update()))
            self.window_ref.panel_selection_changed()

    # --- drag & drop -------------------------------------------------------------------------

    def drop_command(self, dragged: list, target, section, dry_run=False, add=False) -> bool:
        """
        Apply (or with dry_run only check) dropping `dragged` onto a row. add=True (Ctrl held): a
        DomainSpace keeps its rooms and is enclosed by the target room as well.
        """
        if not dragged or target in dragged:
            return False
        scene = self.scene
        compound = CompoundCommand("Re-organize")
        if isinstance(target, SystemItem) or section in (SECTION_ZONES, SECTION_SYSTEMS) \
                or str(section).startswith(SECTION_EQUIPMENT):
            return False

        if relations.is_equipment(target) and section == SECTION_COMPOSITION:
            if not all(relations.is_equipment(i) for i in dragged):
                return False
            if dry_run:
                return True
            command, reason = relations.move_into_command(dragged, target, scene)
            if command is None:
                QMessageBox.information(self, "Move Into", reason)
                return False
            return self._push(command)

        if target is not None and not isinstance(target, PhysicalSpace):
            # dropping onto a domain space / located equipment means: onto its room
            target = relations.location_of(target, scene) if isinstance(target, (DomainSpace, ConnectableItem)) \
                else None
            if target is None:
                return False

        for item in dragged:
            if isinstance(item, DomainSpace) and add and isinstance(target, PhysicalSpace):
                command = relations.add_room_command([item], target, scene)
                if command is not None:
                    compound.add_command(command)
            elif isinstance(item, (PhysicalSpace, DomainSpace)):
                container = target if section != SECTION_UNASSIGNED else None
                if isinstance(item, PhysicalSpace) and section == SECTION_UNASSIGNED:
                    return False
                command, reason = relations.set_container_command([item], container, scene)
                if command is None and reason:
                    return False
                if command is not None:
                    compound.add_command(command)
            elif relations.is_equipment(item):
                if section == SECTION_UNASSIGNED:
                    return False
                command = relations.set_location_command([item], target)
                if command is not None:
                    compound.add_command(command)
            else:
                return False
        if dry_run:
            return True
        return self._push(compound) if compound.commands else False

    # --- actions -----------------------------------------------------------------------------

    def _view_center(self) -> QPointF:
        canvas = self.window_ref.canvas
        return CanvasProperties.snap_to_grid(canvas.mapToScene(canvas.viewport().rect().center()))

    def new_space(self, parent: Optional[PhysicalSpace] = None):
        scene = self.scene
        space = PhysicalSpace()
        count = len(relations.physical_spaces(scene)) + 1
        space.label = f"Space {count:02d}"
        space.setVisible(False)
        space.setPos(self._view_center())
        compound = CompoundCommand("New Space")
        compound.add_command(AddItemCommand(scene, space))
        if parent is not None:
            compound.add_command(relations.SetContainerCommand(space, parent, scene))
        if self._push(compound):
            self.select_items([space])
            rows = self._rows.get(space, [])
            if rows:
                self.tree.editItem(rows[0], 0)

    def add_domain_spaces(self, rooms: List[PhysicalSpace]):
        domains, zones = ask_domains(self, "Add Domain Spaces")
        if not domains:
            return
        compound, created = domain_spaces_command(self.scene, rooms, domains, self._view_center())
        if not self._push(compound):
            return
        if zones:
            for ds in created:
                zone = zone_for([ds])
                if zone is not None:
                    self._push(CreateSystemCommand(self.scene, zone))
        self.select_items(created)

    def set_shown(self, items, visible: bool):
        items = [i for i in items if i.isVisible() != visible]
        if not visible:
            items = [i for i in items if not any(cp.connected_to for cp in getattr(i, 'connection_points', []))]
        if not items:
            return
        compound = CompoundCommand("Show on Canvas" if visible else "Hide from Canvas")
        compound.add_command(SetVisibleCommand(items, visible))
        if visible:
            # items far outside the visible part of the main diagram are brought to its center
            canvas = self.window_ref.canvas
            visible_rect = canvas.mapToScene(canvas.viewport().rect()).boundingRect()
            lost = [i for i in items if not visible_rect.intersects(i.sceneBoundingRect())]
            if lost:
                center = self._view_center()
                new_positions, offset = [], 0
                for item in lost:
                    new_positions.append(center + QPointF(offset, offset))
                    offset += 2 * CanvasProperties.grid_size
                compound.add_command(MoveItemsCommand(lost, [QPointF(i.pos()) for i in lost], new_positions))
        self._push(compound)
        if visible:
            self.window_ref.canvas_tabs.setCurrentIndex(0)
            self.scene.clearSelection()
            for item in items:
                item.setSelected(True)
            self.window_ref.canvas.centerOn(items[0])

    def drop_on_canvas(self, uris: List[str], scene_pos: QPointF, room_at, add: bool = False) -> str:
        """
        Rows dragged from the tree onto the main canvas: show the hidden spaces at the drop position
        (cascaded by two grid steps). A DomainSpace that lands on a visible room box becomes enclosed by it
        (replaces its rooms; add=True / Ctrl keeps them), as when dropping it there on the canvas.
        PhysicalSpaces keep their relations (where a room is drawn is layout). One undo step.
        Returns a status message ('' if nothing happened).
        """
        wanted = {str(u) for u in uris if u}
        items = [i for i in self.scene.items() if isinstance(i, (PhysicalSpace, DomainSpace))
                 and str(i.inst_uri) in wanted and not i.isVisible()]
        if not items:
            return ""
        # parents before children, so nested rooms are cascaded after their containers
        items.sort(key=lambda i: relations.depth(i, self.scene))

        compound = CompoundCommand("Show on Canvas")
        new_positions, offset, room_changes = [], 0, []
        for item in items:
            new_positions.append(scene_pos + QPointF(offset, offset))
            offset += 2 * CanvasProperties.grid_size
        compound.add_command(MoveItemsCommand(items, [QPointF(i.pos()) for i in items], new_positions))
        compound.add_command(SetVisibleCommand(items, True))
        for item, pos in zip(items, new_positions):
            if not isinstance(item, DomainSpace):
                continue
            center = item.sceneBoundingRect().translated(pos - item.pos()).center()
            room = room_at(center, exclude=item)  # only visible rooms: the dragged ones are still hidden
            if room is None or room in relations.enclosing_rooms(item, self.scene):
                continue
            if add:
                command = relations.add_room_command([item], room, self.scene)
            else:
                command = relations.SetContainerCommand(item, room, self.scene)
            if command is not None:
                compound.add_command(command)
                room_changes.append(f"{relations.display_name(item)} → {relations.display_name(room)}")
        if not self._push(compound):
            return ""
        self.scene.clearSelection()
        for item in items:
            item.setSelected(True)
        message = f"Shown on canvas: {len(items)} space(s)"
        if room_changes:
            message += ("; also enclosed by " if add else "; now enclosed by ") + ", ".join(room_changes)
        return message

    def drop_on_page(self, uris: List[str], scene_pos: QPointF, page, room_at=None, add: bool = False) -> str:
        """
        Rows dragged from the tree onto a page: show the elements there (app/scene/pages.py). Hidden spaces keep
        the behaviour of drop_on_canvas (DomainSpace onto a room box → enclosed by it, Ctrl adds the room);
        an element drawn on another page gets a proxy here; systems/zones bring their members.
        One undo step. Returns a status message ('' if nothing happened).
        """
        from open223Builder.app.scene import pages as pagesmod
        wanted = [str(u) for u in uris if u]
        by_uri = {str(getattr(i, 'inst_uri', '')): i for i in self.scene.items()
                  if isinstance(i, (PhysicalSpace, ConnectableItem, SystemItem))}
        items = [by_uri[u] for u in wanted if u in by_uri]
        if not items or page is None:
            return ""
        hidden_spaces = [i for i in items if isinstance(i, (PhysicalSpace, DomainSpace)) and not i.isVisible()
                         and not self.scene.pages.proxies_of(i)]
        if hidden_spaces and len(hidden_spaces) == len(items) and page.is_main:
            return self.drop_on_canvas([str(i.inst_uri) for i in hidden_spaces], scene_pos, room_at, add)
        elements = pagesmod.elements_of(items)
        command, new, existing = pagesmod.show_on_page_command(self.scene, elements, page, scene_pos, room_at)
        if command is None:
            if existing:
                self.scene.clearSelection()
                for rep in existing:
                    rep.setSelected(True)
                return f"Already shown on '{page.label}'"
            return ""
        if not self._push(command):
            return ""
        self.scene.clearSelection()
        for rep in new + existing:
            if rep.scene() is self.scene and rep.isVisible():
                rep.setSelected(True)
        message = f"Shown on '{page.label}': {len(new)} element(s)"
        if existing:
            message += f" ({len(existing)} already there)"
        return message

    def delete_selected(self):
        items = [i for i in self.selected_model_items() if not isinstance(i, SystemItem)]
        if not items:
            return
        extra = []
        for item in items:
            if relations.is_equipment(item):
                extra += relations.interior_items(item, self.scene)
        command = RemoveItemCommand(self.scene, Selection(list(dict.fromkeys(items + extra))))
        self._push(command)

    def _context_menu(self, pos):
        row = self.tree.itemAt(pos)
        menu = QMenu(self)
        items = self.selected_model_items() if row is not None and row.isSelected() else \
            ([row.data(0, ROLE_ITEM)] if row is not None and row.data(0, ROLE_ITEM) is not None else [])
        section = row.data(0, ROLE_SECTION) if row is not None else SECTION_BUILDING
        spaces = [i for i in items if isinstance(i, PhysicalSpace)]
        dspaces = [i for i in items if isinstance(i, DomainSpace)]
        equipment = [i for i in items if relations.is_equipment(i)]
        scene = self.scene

        if not items:
            menu.addAction("New Space").triggered.connect(lambda: self.new_space(None))
        if len(spaces) == 1:
            menu.addAction("New Space Inside").triggered.connect(lambda: self.new_space(spaces[0]))
        if spaces and len(spaces) == len(items):
            menu.addAction(f"Add Domain Spaces to {len(spaces)} Space(s)…").triggered.connect(
                lambda: self.add_domain_spaces(spaces))
        if dspaces and len(dspaces) == len(items) and len({d.domain for d in dspaces}) == 1:
            def create_zone():
                zone = zone_for(dspaces)
                if zone is not None:
                    self._push(CreateSystemCommand(scene, zone))
            menu.addAction("Create Zone from Selection").triggered.connect(create_zone)

        if len(items) == 1 and row is not None and row.flags() & Qt.ItemIsEditable:
            menu.addAction("Rename").triggered.connect(lambda: self.tree.editItem(row, 0))

        drawable = [i for i in items if isinstance(i, (PhysicalSpace, DomainSpace))]
        if drawable:
            menu.addSeparator()
            hidden = [i for i in drawable if not i.isVisible()]
            shown = [i for i in drawable if i.isVisible()]
            if hidden:
                menu.addAction(f"Show on Canvas ({len(hidden)})").triggered.connect(
                    lambda: self.set_shown(hidden, True))
            if shown:
                menu.addAction(f"Hide from Canvas ({len(shown)})").triggered.connect(
                    lambda: self.set_shown(shown, False))
        visible = [i for i in items if i.isVisible()]
        if len(visible) == 1:
            menu.addAction("Reveal on Canvas").triggered.connect(lambda: self.window_ref.reveal_item(visible[0]))
        if len(equipment) == 1:
            menu.addAction("Open Inside").triggered.connect(lambda: self.window_ref.open_interior(equipment[0]))

        if items and section in (SECTION_BUILDING, SECTION_UNASSIGNED):
            menu.addSeparator()
            parent_room = row.parent().data(0, ROLE_ITEM) if row is not None and row.parent() is not None else None
            if dspaces and isinstance(parent_room, PhysicalSpace) and \
                    any(len(relations.enclosing_rooms(d, scene)) > 1 for d in dspaces):
                menu.addAction(f"Remove from '{relations.display_name(parent_room)}' only").triggered.connect(
                    lambda: self._push(relations.remove_room_command(dspaces, parent_room)))
            removable = [i for i in spaces + dspaces if relations.container_of(i, scene) is not None]
            if removable:
                def take_out():
                    command, _ = relations.set_container_command(removable, None, scene)
                    self._push(command)
                menu.addAction("Remove from Containing Space").triggered.connect(take_out)
            located = [e for e in equipment if e.physical_location_uri is not None]
            if located:
                menu.addAction("Clear Physical Location").triggered.connect(
                    lambda: self._push(relations.set_location_command(located, None)))
        if items and section != SECTION_ZONES:
            menu.addSeparator()
            menu.addAction("Delete").triggered.connect(self.delete_selected)

        menu.addSeparator()
        menu.addAction("Expand All").triggered.connect(self.tree.expandAll)
        menu.addAction("Collapse All").triggered.connect(self.tree.collapseAll)
        menu.exec(self.tree.viewport().mapToGlobal(pos))
