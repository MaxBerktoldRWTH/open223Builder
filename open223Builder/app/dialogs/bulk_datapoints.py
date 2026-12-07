"""
*Edit → Add Datapoints to Many Elements…* (Ctrl+Shift+B): one set of datapoints for every element of a
class (equipment, junctions, DomainSpaces, pipes/ducts) – only where a datapoint is still missing. Three steps in one dialog:

1. **Elements:** class tree (classes in the model and their superclasses, with counts) + search,
   *include subclasses*, scope (all / selected / current page), single items can be unticked.
2. **Datapoints:** a checklist from a BACtwin template (defaults ticked) and/or *from an example*: the
   datapoints of one element that is already set up are copied (label, type, unit, Brick class, …;
   no BACnet reference). Datapoints on a connection point of the example go to the matching port
   (same type + medium, same position among those) of every target.
3. **Preview:** item × datapoint table – ✓ already there (linked/found by `bactwin.match_template`),
   + will be added, ? possible match (not added unless clicked), – skipped (click toggles), ! no port.

*Apply* = one undo step. The model side (`Spec`, `bactwin_specs`, `example_specs`, `plan`,
`apply_command`, `class_tree`) has no widgets and is tested in `tests/test_bulk_datapoints.py`.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from open223Builder.core import bactwin
from open223Builder.core.namespaces import S223, to_label

# cell states of the preview
PRESENT, ADD, POSSIBLE, SKIP, NO_PORT = "present", "add", "possible", "skip", "noport"
EXAMPLE_TEMPLATE = "EXAMPLE"


@dataclass
class Spec:
    """One datapoint the dialog may add: a BACtwin datapoint and/or a property of an example item."""
    key: str
    label: str
    source: str                         # "BACtwin" / "Example"
    template: bactwin.Template          # real template, or the synthetic EXAMPLE one (matching)
    datapoint: bactwin.Datapoint
    example: object = None              # Property of the example equipment (copied when added)
    tooltip: str = ""

    @property
    def example_port(self):
        """Connection point of the example the property sits on (None: on the equipment)."""
        from open223Builder.app.scene.items import ConnectionPoint
        owner = getattr(self.example, 'parent_item', None) if self.example is not None else None
        return owner if isinstance(owner, ConnectionPoint) else None


# --- elements -------------------------------------------------------------------------------------
#
# Every element that can own datapoints: equipment (incl. junctions), DomainSpaces (grouped by domain:
# "DomainSpace (HVAC)" below "DomainSpace") and connections (pipes, ducts, … below "Connection").
# PhysicalSpaces carry no datapoints in 223P – room conditions belong to their DomainSpaces.

def _name(type_uri) -> str:
    return str(type_uri).rsplit("#", 1)[-1].rsplit("/", 1)[-1]


def elements(scene) -> list:
    from open223Builder.app.scene import relations
    from open223Builder.app.scene.items import Connection, ConnectableItem
    return [i for i in scene.items() if i.scene() is scene
            and (isinstance(i, ConnectableItem) or isinstance(i, Connection))]


equipment = elements          # old name (scripts)


def lineage(item, catalog) -> List[str]:
    """Class keys of an element, most specific first, ending at its group root."""
    from open223Builder.app.scene.items import Connection, DomainSpace
    if isinstance(item, DomainSpace):
        domain = _name(item.domain).replace("Domain-", "") if item.domain else "no domain"
        return [f"DomainSpace ({domain})", "DomainSpace"]
    name = _name(item.type_uri)
    chain = [name] + (catalog.ancestors(item.type_uri) if item.type_uri in catalog else [])
    if "Equipment" in chain:
        return chain[:chain.index("Equipment") + 1]
    if isinstance(item, Connection):
        return [name, "Connection"] if name != "Connection" else [name]
    return chain


def class_tree(items, catalog=None) -> Tuple[Dict[str, Optional[str]], Dict[str, int], Dict[str, int]]:
    """
    Class keys of the items and their parents up to the group roots (Equipment, Junction, DomainSpace,
    Connection). Returns (parent of each key or None, own count, count incl. subclasses).
    """
    if catalog is None:
        from open223Builder.core.catalog import load_catalog
        catalog = load_catalog()
    parent: Dict[str, Optional[str]] = {}
    own: Dict[str, int] = defaultdict(int)
    total: Dict[str, int] = defaultdict(int)
    for item in items:
        chain = lineage(item, catalog)
        own[chain[0]] += 1
        for i, cls in enumerate(chain):
            total[cls] += 1
            parent.setdefault(cls, chain[i + 1] if i + 1 < len(chain) else None)
    return parent, dict(own), dict(total)


def targets(items, class_key: str, include_subclasses: bool = True, catalog=None) -> list:
    """Items of the class key (and, with include_subclasses, below it), sorted by label."""
    if catalog is None:
        from open223Builder.core.catalog import load_catalog
        catalog = load_catalog()
    out = []
    for item in items:
        chain = lineage(item, catalog)
        if chain[0] == class_key or (include_subclasses and class_key in chain):
            out.append(item)
    return sorted(out, key=lambda i: ((getattr(i, 'label', "") or "").lower(), str(i.inst_uri)))


def template_class(class_key: str):
    """s223 class to look BACtwin templates up for (None for DomainSpace groups / Connection)."""
    if class_key.startswith("DomainSpace") or class_key == "Connection":
        return None
    return S223[class_key]


# --- datapoint specs ------------------------------------------------------------------------------

def bactwin_specs(template: bactwin.Template, keys) -> List[Spec]:
    specs = []
    for key in keys:
        dp = template.datapoint(key)
        if dp is None:
            continue
        specs.append(Spec(key=f"bt:{template.ref(dp)}", label=dp.label, source="BACtwin", template=template,
                          datapoint=dp, tooltip=f"BACtwin {template.id} / {dp.object_template}\n{dp.summary()}"
                                                + (f"\nBrick: {dp.brick_class}" if dp.brick_class else "")))
    return specs


def _object_type(prop) -> str:
    from open223Builder.app.dialogs import bulk_points
    long_name = bulk_points.object_type_for(prop)
    return bactwin.BACNET_TYPES.get(long_name, "")


def _enumeration_kind(uri) -> Optional[str]:
    if not uri:
        return None
    text = str(uri)
    prefix = str(bactwin.BACTWIN) + "EnumerationKind-"
    if text.startswith(prefix):
        return "bactwin:" + text[len(prefix):]
    return text.rsplit("#", 1)[-1] if text.startswith(str(S223)) else None


def synthetic_datapoint(prop, key: str) -> bactwin.Datapoint:
    """A property described as a template datapoint, so `bactwin.match_template` can look for it."""
    from open223Builder.app.panels.datapoints import display_name
    loc = bactwin._local
    return bactwin.Datapoint(
        key=key, object_template="", object_type=_object_type(prop), label=display_name(prop),
        property_type=loc(prop.property_type) or "Property", aspect=loc(prop.aspect) or None,
        enumeration_kind=_enumeration_kind(getattr(prop, 'enumeration_kind', None)),
        unit=loc(prop.unit) or None, quantity_kind=loc(prop.quantity_kind) or None,
        identifier=prop.identifier or "P", brick_class=loc(prop.brick_class) or None)


def example_specs(props) -> List[Spec]:
    """Specs that copy these properties. A property made from a BACtwin datapoint is matched as that
    datapoint (so targets that got it from the template count as 'already there')."""
    from open223Builder.app.panels.datapoints import datapoint_info, item_name
    library = bactwin.load_library()
    synthetic = bactwin.Template(id=EXAMPLE_TEMPLATE, name="Example")
    specs = []
    for i, prop in enumerate(props):
        info = datapoint_info(prop)
        where = "" if not hasattr(prop.parent_item, 'connectable') else f" @ {item_name(prop.parent_item)}"
        template, dp = library.resolve(getattr(prop, 'template_ref', "") or "")
        if dp is None:
            dp = synthetic_datapoint(prop, f"ex{i}")
            synthetic.datapoints.append(dp)
            template = synthetic
        specs.append(Spec(key=f"ex:{prop.inst_uri}", label=info.name + where, source="Example",
                          template=template, datapoint=dp, example=prop,
                          tooltip=f"copied from the example\n{info.type_name}"
                                  + (f"\nBrick: {bactwin._local(info.brick_class)}" if info.brick_class else "")))
    return specs


# --- ports ----------------------------------------------------------------------------------------

def _port_key(cp):
    return (str(cp.type_uri), str(getattr(cp, 'medium', None)))


def matching_port(example_cp, target):
    """Connection point of `target` that corresponds to `example_cp` (same type and medium, same
    position among those; the role decides between several)."""
    example = example_cp.connectable
    key = _port_key(example_cp)
    same = [cp for cp in example.connection_points if _port_key(cp) == key]
    candidates = [cp for cp in target.connection_points if _port_key(cp) == key]
    if not candidates:
        return None
    role = getattr(example_cp, 'role', None)
    if role is not None:
        by_role = [cp for cp in candidates if getattr(cp, 'role', None) == role]
        if len(by_role) == 1:
            return by_role[0]
    index = same.index(example_cp) if example_cp in same else 0
    return candidates[index] if index < len(candidates) else None


# --- plan + apply ---------------------------------------------------------------------------------

def match_states(item, specs: List[Spec]) -> Dict[str, Tuple[str, object]]:
    """spec.key -> (state, matched property or None) for one item; ADD where nothing fits."""
    from open223Builder.app.panels.bactwin_ui import item_properties
    props = item_properties(item)
    by_template = defaultdict(list)
    for spec in specs:
        by_template[id(spec.template)].append(spec)
    out = {}
    for group in by_template.values():
        template = group[0].template
        # real templates: assign against all their datapoints (1:1 like the BACtwin tab)
        datapoints = template.datapoints if template.id != EXAMPLE_TEMPLATE else [s.datapoint for s in group]
        matches = {m.datapoint.key: m for m in bactwin.match_template(template, datapoints, props)}
        for spec in group:
            m = matches.get(spec.datapoint.key)
            if m is not None and m.status in ("linked", "found"):
                out[spec.key] = (PRESENT, m.prop)
            elif m is not None and m.status == "possible":
                out[spec.key] = (POSSIBLE, m.prop)
            elif spec.example_port is not None and matching_port(spec.example_port, item) is None:
                out[spec.key] = (NO_PORT, None)
            else:
                out[spec.key] = (ADD, None)
    return out


def plan(items, specs: List[Spec]) -> Dict[Tuple[int, str], str]:
    """(index of item, spec.key) -> PRESENT / ADD / POSSIBLE / NO_PORT."""
    out = {}
    for i, item in enumerate(items):
        for key, (state, _prop) in match_states(item, specs).items():
            out[(i, key)] = state
    return out


def _copy_data(prop) -> dict:
    """prop_data of an example property (no IRI, no BACnet reference, no internal reference)."""
    return {
        'property_type': prop.property_type, 'identifier': prop.identifier or "P",
        'label': prop.label, 'comment': prop.comment, 'aspect': prop.aspect,
        'enumeration_kind': getattr(prop, 'enumeration_kind', None), 'medium': prop.medium,
        'unit': prop.unit, 'quantity_kind': prop.quantity_kind, 'brick_class': prop.brick_class,
        'value': prop.value, 'template_ref': getattr(prop, 'template_ref', "") or "",
    }


def apply_command(items, specs: List[Spec], decisions: Dict[Tuple[int, str], str]):
    """One CompoundCommand adding every cell decided ADD. None: nothing to do."""
    from open223Builder.app.scene.items import CanvasProperties, Connection, Property
    from open223Builder.app.scene.commands import AddPropertyCommand, CompoundCommand

    grid = CanvasProperties.grid_size or 25
    compound = CompoundCommand(f"Add datapoints to {len(items)} elements")
    for i, item in enumerate(items):
        n_tags = len([p for p in getattr(item, 'properties', []) if p.scene() is not None])
        x = (int(item.boundingRect().width() // grid) + 1) * grid if not isinstance(item, Connection) else 0
        port_tags = defaultdict(int)
        for spec in specs:
            if decisions.get((i, spec.key)) != ADD:
                continue
            parent = item
            if spec.example_port is not None:
                parent = matching_port(spec.example_port, item)
                if parent is None:
                    continue
            if spec.example is not None:
                data = _copy_data(spec.example)
                if isinstance(item, Connection):
                    pass                                   # placed below
                elif parent is item:
                    data['position_x'], data['position_y'] = x, -grid + grid * n_tags
                else:
                    data['position_x'], data['position_y'] = spec.example.pos().x(), \
                        spec.example.pos().y() + grid * port_tags[id(parent)]
            else:
                data = bactwin.property_data(spec.template, spec.datapoint, index=n_tags, x=x, y0=-grid, step=grid)
            if isinstance(item, Connection):
                # pipes/ducts: tags at the middle of the route, stacked above it
                data['anchor_t'] = 0.5
                data['position_x'], data['position_y'] = 20, -20 - grid * n_tags
            if parent is item:
                n_tags += 1
            else:
                port_tags[id(parent)] += 1
            prop = Property.new(parent=parent, prop_data=data)
            compound.add_command(AddPropertyCommand(parent_item=parent, property=prop))
    return compound if compound.commands else None


def combine(bt: List[Spec], ex: List[Spec]) -> List[Spec]:
    """BACtwin specs + example specs; an example property made from a ticked BACtwin datapoint
    replaces that datapoint (copied as set up in the example)."""
    from_example = {s.template.ref(s.datapoint) for s in ex if s.template.id != EXAMPLE_TEMPLATE}
    return [s for s in bt if s.template.ref(s.datapoint) not in from_example] + list(ex)


def toggled(state: str, original: str) -> str:
    """Next decision when a preview cell is clicked (present / no port cannot change)."""
    if original in (PRESENT, NO_PORT):
        return original
    if original == POSSIBLE:
        return ADD if state == POSSIBLE else POSSIBLE
    return SKIP if state == ADD else ADD


def header_text(label: str, width: int = 11) -> str:
    """Column header of the preview: the label on at most two lines (word wrap, '…' if longer)."""
    lines, line = [], ""
    for word in label.split():
        if line and len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    lines.append(line)
    if len(lines) > 2:
        lines = [lines[0], (lines[1] + " " + lines[2])]
    return "\n".join(l if len(l) <= width else l[:width - 1] + "…" for l in lines)


def summary(decisions) -> Tuple[int, int]:
    """(datapoints to add, items that get at least one)."""
    adds = [k for k, v in decisions.items() if v == ADD]
    return len(adds), len({i for i, _ in adds})


# --- dialog ---------------------------------------------------------------------------------------

CELL_LOOK = {      # state -> (text, background, tooltip)
    PRESENT: ("✓", "#d8efd8", "already there"),
    ADD: ("+", "#cfe3ff", "will be added (click: skip)"),
    POSSIBLE: ("?", "#ffe2b8", "a similar datapoint exists – not added (click: add anyway)"),
    SKIP: ("–", "#eeeeee", "skipped (click: add)"),
    NO_PORT: ("!", "#f4cccc", "no matching connection point – not added"),
}


def bulk_datapoints_dialog(window):
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QBrush, QColor
    from PySide6.QtWidgets import (
        QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
        QLineEdit, QListWidget, QListWidgetItem, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
        QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget
    )
    from open223Builder.app.scene import relations
    from open223Builder.app.panels.datapoints import item_name
    from open223Builder.app.panels.bactwin_ui import default_keys, item_properties
    from open223Builder.app.scene.proxies import model_item
    from open223Builder.core.catalog import load_catalog

    scene = window.canvas.scene
    catalog = load_catalog()
    library = bactwin.load_library()
    all_items = elements(scene)
    if not all_items:
        window._output_to_status_bar("No elements that can have datapoints in the model.")
        return
    selected = [model_item(i) for i in scene.selectedItems()]
    in_model = set(all_items)
    selected = [i for i in dict.fromkeys(selected) if i in in_model]
    canvas = window.current_canvas()
    page = getattr(canvas, 'page', None) if getattr(canvas, 'sheet_owner', None) is None else None
    on_page = [i for i in all_items if page is not None and scene.pages.page_of(i) is page]

    dialog = QDialog(window)
    dialog.setWindowTitle("Add Datapoints to Many Elements")
    dialog.resize(1200, 720)
    outer = QVBoxLayout(dialog)
    splitter = QSplitter(Qt.Horizontal)
    outer.addWidget(splitter, 1)

    def pane(title):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4)
        head = QLabel(f"<b>{title}</b>")
        lay.addWidget(head)
        splitter.addWidget(w)
        return lay

    # --- 1 elements ---
    lay1 = pane("1 · Elements")
    scope = QComboBox()
    scope.addItem(f"All elements ({len(all_items)})", "all")
    if selected:
        scope.addItem(f"Selected elements ({len(selected)})", "selected")
    if page is not None:
        scope.addItem(f"On page '{page.label}' ({len(on_page)})", "page")
    if selected:
        scope.setCurrentIndex(1)
    lay1.addWidget(scope)
    search = QLineEdit()
    search.setPlaceholderText("Search class…")
    search.setClearButtonEnabled(True)
    lay1.addWidget(search)
    class_tree_w = QTreeWidget()
    class_tree_w.setHeaderLabels(["Class", "Items"])
    class_tree_w.header().setSectionResizeMode(0, QHeaderView.Stretch)
    class_tree_w.header().setStretchLastSection(False)
    lay1.addWidget(class_tree_w, 2)
    subclasses = QCheckBox("Include subclasses")
    subclasses.setChecked(True)
    lay1.addWidget(subclasses)
    item_list = QListWidget()
    lay1.addWidget(item_list, 3)
    row = QHBoxLayout()
    items_all, items_none = QPushButton("All"), QPushButton("None")
    items_info = QLabel()
    for w in (items_all, items_none):
        row.addWidget(w)
    row.addWidget(items_info, 1)
    lay1.addLayout(row)

    # --- 2 datapoints ---
    lay2 = pane("2 · Datapoints")
    sources = QTabWidget()
    lay2.addWidget(sources, 1)
    bt_page = QWidget()
    bt_lay = QVBoxLayout(bt_page)
    template_combo = QComboBox()
    bt_lay.addWidget(template_combo)
    bt_tree = QTreeWidget()
    bt_tree.setHeaderLabels(["Datapoint", "Object", "Brick class"])
    bt_tree.setRootIsDecorated(False)
    bt_lay.addWidget(bt_tree, 1)
    bt_row = QHBoxLayout()
    bt_default, bt_all, bt_none = QPushButton("Defaults"), QPushButton("All"), QPushButton("None")
    for w in (bt_default, bt_all, bt_none):
        bt_row.addWidget(w)
    bt_row.addStretch(1)
    bt_lay.addLayout(bt_row)
    sources.addTab(bt_page, "BACtwin template")

    ex_page = QWidget()
    ex_lay = QVBoxLayout(ex_page)
    example_combo = QComboBox()
    ex_lay.addWidget(example_combo)
    ex_tree = QTreeWidget()
    ex_tree.setHeaderLabels(["Datapoint", "Kind", "Brick class"])
    ex_tree.setRootIsDecorated(False)
    ex_lay.addWidget(ex_tree, 1)
    ex_hint = QLabel("None of these elements has datapoints yet. Add them to one element first (Inspector "
                     "→ Datapoints tab), then pick it here as the example.")
    ex_hint.setWordWrap(True)
    ex_lay.addWidget(ex_hint)
    ex_row = QHBoxLayout()
    ex_all, ex_none = QPushButton("All"), QPushButton("None")
    for w in (ex_all, ex_none):
        ex_row.addWidget(w)
    ex_row.addStretch(1)
    ex_lay.addLayout(ex_row)
    sources.addTab(ex_page, "From an example")
    specs_info = QLabel()
    specs_info.setWordWrap(True)
    lay2.addWidget(specs_info)

    # --- 3 preview ---
    lay3 = pane("3 · Preview")
    table = QTableWidget()
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionMode(QAbstractItemView.NoSelection)
    table.horizontalHeader().setDefaultSectionSize(34)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
    lay3.addWidget(table, 1)
    legend = QLabel("  ".join(f"<span style='background:{c}; color:#202020'>&nbsp;{t}&nbsp;</span> {tip.split(' (')[0]}"
                              for t, c, tip in CELL_LOOK.values()))
    legend.setWordWrap(True)
    lay3.addWidget(legend)
    hint = QLabel("Click a cell to add or skip it; click a column header to switch the whole column.")
    hint.setWordWrap(True)
    lay3.addWidget(hint)
    result_info = QLabel()
    result_info.setWordWrap(True)
    lay3.addWidget(result_info)
    splitter.setSizes([330, 380, 490])

    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    apply_button = buttons.button(QDialogButtonBox.Ok)
    apply_button.setText("Apply")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    outer.addWidget(buttons)

    state = {'items': [], 'specs': [], 'states': {}, 'decisions': {}}
    timer = QTimer(dialog)
    timer.setSingleShot(True)
    timer.setInterval(150)

    def scope_items():
        mode = scope.currentData()
        return selected if mode == "selected" else on_page if mode == "page" else all_items

    def current_class():
        node = class_tree_w.currentItem()
        return node.data(0, Qt.UserRole) if node is not None else None

    def fill_classes():
        keep = current_class()
        parent, own, total = class_tree(scope_items(), catalog)
        class_tree_w.blockSignals(True)
        class_tree_w.clear()
        nodes = {}

        def node_for(name):
            if name in nodes:
                return nodes[name]
            text = f"{name}" + (f"  ({own[name]})" if own.get(name) else "")
            node = QTreeWidgetItem([text, str(total.get(name, 0))])
            node.setData(0, Qt.UserRole, name)
            cls = template_class(name) if ' ' not in name else None
            node.setToolTip(0, catalog.comment(cls) if cls is not None and cls in catalog else name)
            up = parent.get(name)
            (node_for(up).addChild(node) if up else class_tree_w.addTopLevelItem(node))
            nodes[name] = node
            return node

        for name in sorted(parent):
            node_for(name)
        class_tree_w.expandAll()
        class_tree_w.sortItems(0, Qt.AscendingOrder)
        def root(key):
            while parent.get(key):
                key = parent[key]
            return key
        if keep in nodes:
            start = keep
        elif selected and selected[0] in scope_items():
            start = lineage(selected[0], catalog)[0]      # class of the selection
        else:                                            # biggest equipment class, else biggest class
            ranked = sorted(own, key=lambda n: (root(n) != "Equipment", -own[n]))
            start = ranked[0] if ranked else None
        if start in nodes:
            class_tree_w.setCurrentItem(nodes[start])
        class_tree_w.blockSignals(False)
        apply_search()
        fill_items()

    def apply_search():
        words = search.text().lower().split()

        def visit(node) -> bool:
            shown_child = False
            for i in range(node.childCount()):
                shown_child = visit(node.child(i)) or shown_child
            own_hit = all(w in (node.data(0, Qt.UserRole) or "").lower() for w in words)
            node.setHidden(not (own_hit or shown_child))
            return own_hit or shown_child

        for i in range(class_tree_w.topLevelItemCount()):
            visit(class_tree_w.topLevelItem(i))

    def fill_items():
        name = current_class()
        found = targets(scope_items(), name, subclasses.isChecked(), catalog) if name else []
        item_list.blockSignals(True)
        item_list.clear()
        for item in found:
            n = len(item_properties(item))
            room = relations.location_of(item, scene)
            where = relations.display_name(room) if room is not None else ""
            text = item_name(item) + (f"  – {where}" if where and where != item_name(item) else "") \
                + f"  [{n} dp]"
            entry = QListWidgetItem(text)
            entry.setData(Qt.UserRole, item)
            entry.setFlags(entry.flags() | Qt.ItemIsUserCheckable)
            entry.setCheckState(Qt.Checked)
            entry.setToolTip(f"{_name(item.type_uri)}\n{item.inst_uri}")
            item_list.addItem(entry)
        item_list.blockSignals(False)
        fill_templates()
        fill_examples(found)
        schedule()

    def checked_items():
        out = []
        for i in range(item_list.count()):
            entry = item_list.item(i)
            if entry.checkState() == Qt.Checked:
                out.append(entry.data(Qt.UserRole))
        return out

    def fill_templates():
        name = current_class()
        keep = template_combo.currentData()
        template_combo.blockSignals(True)
        template_combo.clear()
        template_combo.addItem("(no BACtwin template)", None)
        cls = template_class(name) if name and ' ' not in name else None
        offered = library.templates_for(cls, catalog) if cls is not None else []
        for t in offered:
            template_combo.addItem(f"{t.id} – {t.name}", t.id)
        index = template_combo.findData(keep) if keep else -1
        template_combo.setCurrentIndex(index if index > 0 else (1 if offered else 0))
        template_combo.blockSignals(False)
        sources.setTabEnabled(0, bool(offered))
        sources.setTabToolTip(0, "" if offered else "No BACtwin template for this class – use an example")
        if not offered:
            sources.setCurrentIndex(1)
        fill_bt_tree()

    def fill_bt_tree():
        bt_tree.blockSignals(True)
        bt_tree.clear()
        template = library.get(template_combo.currentData()) if template_combo.currentData() else None
        if template is not None:
            defaults = set(default_keys(template))
            for dp in template.datapoints:
                variant = f"  [{library.variant_group_names.get(dp.variant_group, dp.variant_group)}: " \
                          f"{dp.variant_option}]" if dp.variant else ""
                node = QTreeWidgetItem([dp.label + variant + (" (optional)" if dp.optional else ""),
                                        dp.object_type, dp.brick_class or ""])
                node.setData(0, Qt.UserRole, dp.key)
                node.setFlags(node.flags() | Qt.ItemIsUserCheckable)
                node.setCheckState(0, Qt.Checked if dp.key in defaults else Qt.Unchecked)
                node.setToolTip(0, f"{dp.object_template}\n{dp.summary()}\n{dp.description_de}".strip())
                bt_tree.addTopLevelItem(node)
            bt_tree.resizeColumnToContents(0)
        bt_tree.blockSignals(False)
        schedule()

    def fill_examples(found):
        keep = example_combo.currentData()
        example_combo.blockSignals(True)
        example_combo.clear()
        example_combo.addItem("(no example)", None)
        with_points = sorted((i for i in found if item_properties(i)), key=lambda i: -len(item_properties(i)))
        for item in with_points:
            example_combo.addItem(f"{item_name(item)}  [{len(item_properties(item))} dp]", item)
        index = example_combo.findData(keep) if keep is not None else -1
        if index < 0 and template_combo.currentData() is None and example_combo.count() > 1:
            index = 1                    # no template for this class: start with the richest example
        example_combo.setCurrentIndex(max(index, 0))
        example_combo.blockSignals(False)
        ex_hint.setVisible(example_combo.count() == 1)
        fill_ex_tree()

    def fill_ex_tree():
        from open223Builder.app.panels.datapoints import datapoint_info
        ex_tree.blockSignals(True)
        ex_tree.clear()
        example = example_combo.currentData()
        if example is not None:
            for prop in sorted(item_properties(example), key=lambda p: (p.label or "").lower()):
                info = datapoint_info(prop)
                where = f" @ {item_name(prop.parent_item)}" if hasattr(prop.parent_item, 'connectable') else ""
                node = QTreeWidgetItem([info.name + where, ", ".join(info.kinds),
                                        bactwin._local(info.brick_class) if info.brick_class else ""])
                node.setData(0, Qt.UserRole, prop)
                node.setFlags(node.flags() | Qt.ItemIsUserCheckable)
                node.setCheckState(0, Qt.Checked)
                ex_tree.addTopLevelItem(node)
            ex_tree.resizeColumnToContents(0)
        ex_tree.blockSignals(False)
        schedule()

    def checked(tree):
        out = []
        for i in range(tree.topLevelItemCount()):
            node = tree.topLevelItem(i)
            if node.checkState(0) == Qt.Checked:
                out.append(node.data(0, Qt.UserRole))
        return out

    def set_all(tree, value, only=None):
        tree.blockSignals(True)
        for i in range(tree.topLevelItemCount()):
            node = tree.topLevelItem(i)
            on = value if only is None else node.data(0, Qt.UserRole) in only
            node.setCheckState(0, Qt.Checked if on else Qt.Unchecked)
        tree.blockSignals(False)
        schedule()

    def set_all_items(value):
        item_list.blockSignals(True)
        for i in range(item_list.count()):
            item_list.item(i).setCheckState(Qt.Checked if value else Qt.Unchecked)
        item_list.blockSignals(False)
        schedule()

    def schedule():
        timer.start()

    def recompute():
        items = checked_items()
        template = library.get(template_combo.currentData()) if template_combo.currentData() else None
        bt = bactwin_specs(template, checked(bt_tree)) if template is not None else []
        specs = combine(bt, example_specs(checked(ex_tree)))
        states = plan(items, specs) if items and specs else {}
        state.update(items=items, specs=specs, states=states, decisions=dict(states))
        items_info.setText(f"{len(items)} of {item_list.count()} ticked")
        specs_info.setText(f"{len(specs)} datapoint(s) chosen" + (
            f" ({len(bt)} BACtwin, {len(specs) - len(bt)} from the example)" if specs else
            " – tick datapoints in a template and/or pick an example."))
        fill_table()

    def fill_table():
        items, specs = state['items'], state['specs']
        table.clear()
        table.setRowCount(len(items))
        table.setColumnCount(len(specs))
        for c, spec in enumerate(specs):
            head = QTableWidgetItem(header_text(spec.label))
            head.setToolTip(f"{spec.label}\n{spec.tooltip}")
            table.setHorizontalHeaderItem(c, head)
        for r, item in enumerate(items):
            table.setVerticalHeaderItem(r, QTableWidgetItem(item_name(item)))
            for c, spec in enumerate(specs):
                table.setItem(r, c, QTableWidgetItem())
                paint_cell(r, c)
        table.horizontalHeader().setFixedHeight(48)
        table.resizeColumnsToContents()
        for c in range(len(specs)):
            table.setColumnWidth(c, max(36, min(table.columnWidth(c), 100)))
        update_result()

    def paint_cell(r, c):
        spec = state['specs'][c]
        decision = state['decisions'].get((r, spec.key), SKIP)
        text, color, tip = CELL_LOOK[decision]
        cell = table.item(r, c)
        cell.setText(text)
        cell.setTextAlignment(Qt.AlignCenter)
        cell.setBackground(QBrush(QColor(color)))
        cell.setForeground(QBrush(QColor(32, 32, 32)))     # light cell colours: dark text in both themes
        cell.setToolTip(f"{item_name(state['items'][r])} · {spec.label}\n{tip}")

    def on_cell(r, c):
        key = (r, state['specs'][c].key)
        original = state['states'].get(key)
        if original is None:
            return
        state['decisions'][key] = toggled(state['decisions'][key], original)
        paint_cell(r, c)
        update_result()

    def on_header(c):
        key = state['specs'][c].key
        rows = [r for r in range(len(state['items'])) if state['states'].get((r, key)) in (ADD, POSSIBLE)]
        any_add = any(state['decisions'][(r, key)] == ADD for r in rows)
        for r in rows:
            original = state['states'][(r, key)]
            state['decisions'][(r, key)] = (POSSIBLE if original == POSSIBLE else SKIP) if any_add else ADD
            paint_cell(r, c)
        update_result()

    def update_result():
        n, m = summary(state['decisions'])
        result_info.setText(f"<b>{n}</b> datapoint(s) will be added to <b>{m}</b> element(s)."
                            if n else "Nothing to add.")
        apply_button.setEnabled(n > 0)

    timer.timeout.connect(recompute)
    scope.currentIndexChanged.connect(lambda _: fill_classes())
    search.textChanged.connect(lambda _: apply_search())
    class_tree_w.currentItemChanged.connect(lambda *_: fill_items())
    subclasses.toggled.connect(lambda _: fill_items())
    item_list.itemChanged.connect(lambda _: schedule())
    items_all.clicked.connect(lambda: set_all_items(True))
    items_none.clicked.connect(lambda: set_all_items(False))
    template_combo.currentIndexChanged.connect(lambda _: fill_bt_tree())
    bt_tree.itemChanged.connect(lambda *_: schedule())
    bt_default.clicked.connect(lambda: set_all(bt_tree, True, only=set(default_keys(
        library.get(template_combo.currentData()))) if template_combo.currentData() else set()))
    bt_all.clicked.connect(lambda: set_all(bt_tree, True))
    bt_none.clicked.connect(lambda: set_all(bt_tree, False))
    example_combo.currentIndexChanged.connect(lambda _: fill_ex_tree())
    ex_tree.itemChanged.connect(lambda *_: schedule())
    ex_all.clicked.connect(lambda: set_all(ex_tree, True))
    ex_none.clicked.connect(lambda: set_all(ex_tree, False))
    table.cellClicked.connect(on_cell)
    table.horizontalHeader().sectionClicked.connect(on_header)

    fill_classes()
    dialog._state = state            # tests / debugging
    dialog._recompute = recompute
    if getattr(window, '_bulk_dialog_no_exec', False):
        return dialog
    if dialog.exec() != QDialog.Accepted:
        return
    if timer.isActive():             # a change the preview has not shown yet
        timer.stop()
        recompute()
    command = apply_command(state['items'], state['specs'], state['decisions'])
    if command is None:
        window._output_to_status_bar("Nothing to add")
        return
    window.canvas.command_history.push(command)
    n, m = summary(state['decisions'])
    window._output_to_status_bar(f"Added {n} datapoint(s) to {m} element(s)")
