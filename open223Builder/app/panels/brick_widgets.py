"""
Widgets for the Brick view of a property (used by widgets.PropertyProperties and AddDatapointDialog):

- Searchable class tree helpers (``add_brick_hierarchy``, ``filter_tree``): Brick point classes as
  their rdfs:subClassOf hierarchy (Point → Sensor → Temperature_Sensor → …); a search field
  filters by words in name/label and keeps the ancestors of every hit (grey) for context.
- BrickClassBrowser: search field + hierarchy + description; optional "consistent with the 223P
  fields" filter (core.brick.BrickCatalog.candidates). BrickClassDialog wraps it.
- BrickClassPicker: button showing the current class; click opens BrickClassDialog (no dropdown).
- BacnetReferenceEditor: structured BACnet external reference (object type + instance,
  object name, device instance) instead of a free-text field.

All only emit signals; the property panel turns them into undoable commands.
"""
import re
from typing import Callable, Optional

import rdflib
from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QBrush, QPalette
from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QComboBox, QCheckBox, QLabel, QLineEdit, QSpinBox, QCompleter,
    QPushButton, QToolButton, QTreeWidget, QTreeWidgetItem, QDialog, QDialogButtonBox, QTreeWidgetItemIterator
)

from open223Builder.core.namespaces import to_label
from open223Builder.core.brick import (
    BRICK, BACNET_OBJECT_TYPES, ExternalReference, load_brick_catalog, search_words,
)

NO_CLASS = "— no Brick class —"
MIXED = "(different values)"

# --- searchable tree (shared by BrickClassBrowser and the Add Datapoint type chooser) -------------

KEY_ROLE = Qt.UserRole            # str key of a selectable item ("brick:<Class>", preset id, …)
SEARCH_ROLE = Qt.UserRole + 1     # lower-case text the search looks in
MATCH_ROLE = Qt.UserRole + 2      # set by filter_tree: item itself matches (not only shown as context)


def search_text(*parts) -> str:
    return " ".join(str(p).replace("_", " ") for p in parts if p).lower()


def brick_tooltip(point) -> str:
    lines = [f"<b>brick:{point.name}</b>"]
    if point.definition:
        lines.append(point.definition)
    facts = []
    if point.kind:
        facts.append(f"kind: {point.kind}")
    if point.quantities:
        facts.append("quantity: " + point.quantities[0].rsplit("/", 1)[-1])
    if point.substances:
        facts.append("substance: " + point.substances[0])
    if len(point.parents) > 1:
        facts.append("is a: " + ", ".join(point.parents))
    if point.deprecated:
        facts.append("deprecated" + (f", use {point.replaced_by}" if point.replaced_by else ""))
    if facts:
        lines.append("<span style='color:gray'>" + " · ".join(facts) + "</span>")
    return "<br>".join(lines)


def add_brick_hierarchy(parent, catalog=None, key_prefix="brick:") -> None:
    """Add the Brick point class tree below ``parent`` (QTreeWidget or QTreeWidgetItem).
    Classes with several superclasses appear under each one."""
    catalog = catalog or load_brick_catalog()

    def add(under, name, path):
        for child in catalog.children(name):
            if child in path:
                continue
            point = catalog.points[child]
            item = QTreeWidgetItem(under, [child + ("  (deprecated)" if point.deprecated else "")])
            item.setData(0, KEY_ROLE, key_prefix + child)
            item.setData(0, SEARCH_ROLE, search_text(child, point.label))
            item.setToolTip(0, brick_tooltip(point))
            add(item, child, path | {child})

    add(parent, "Point", frozenset())


def filter_tree(tree: QTreeWidget, text: str, accept: Optional[Callable[[str], bool]] = None) -> int:
    """
    Show an item if it matches (every search word in its SEARCH_ROLE text and ``accept(key)``) or
    one of its descendants does; ancestors shown only for context are greyed. With a search text,
    branches with hits are expanded. Returns the number of matching selectable items.
    """
    words = search_words(text)
    dim = QBrush(tree.palette().color(QPalette.Disabled, QPalette.Text))
    normal = QBrush(tree.palette().color(QPalette.Active, QPalette.Text))
    hits = set()

    def visit(item) -> bool:
        key = item.data(0, KEY_ROLE)
        haystack = item.data(0, SEARCH_ROLE) or ""
        own = key is not None and all(w in haystack for w in words) and (accept is None or accept(key))
        child_hit = False
        for i in range(item.childCount()):
            child_hit = visit(item.child(i)) or child_hit
        shown = own or child_hit
        if key is None and not words and accept is None:
            shown = True                        # empty headers stay without a filter
        item.setHidden(not shown)
        item.setForeground(0, normal if own or key is None else dim)
        item.setData(0, MATCH_ROLE, own)
        if words and child_hit:
            item.setExpanded(True)
        if own:
            hits.add(key)
        return shown

    tree.setUpdatesEnabled(False)
    for i in range(tree.topLevelItemCount()):
        visit(tree.topLevelItem(i))
    tree.setUpdatesEnabled(True)
    return len(hits)


def find_item(tree: QTreeWidget, key: str) -> Optional[QTreeWidgetItem]:
    it = QTreeWidgetItemIterator(tree)
    while it.value() is not None:
        if it.value().data(0, KEY_ROLE) == key:
            return it.value()
        it += 1
    return None


def reveal(tree: QTreeWidget, item: QTreeWidgetItem) -> None:
    """Expand the parents of ``item``, select it and scroll to it (without emitting twice)."""
    parent = item.parent()
    while parent is not None:
        parent.setExpanded(True)
        parent = parent.parent()
    tree.setCurrentItem(item)
    tree.scrollToItem(item, QTreeWidget.PositionAtCenter)


class SearchField(QLineEdit):
    """Line edit with clear button and a debounced ``searchChanged(text)`` signal.
    Down arrow moves the focus into the attached tree."""

    searchChanged = Signal(str)

    def __init__(self, placeholder="", parent=None):
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setClearButtonEnabled(True)
        self.tree: Optional[QTreeWidget] = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(lambda: self.searchChanged.emit(self.text()))
        self.textChanged.connect(lambda _: self._timer.start())

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Down and self.tree is not None:
            self._timer.stop()
            self.searchChanged.emit(self.text())
            it = QTreeWidgetItemIterator(self.tree, QTreeWidgetItemIterator.NotHidden)
            while it.value() is not None and not it.value().data(0, MATCH_ROLE):
                it += 1        # first real hit, not a context ancestor
            if it.value() is not None:
                self.tree.setCurrentItem(it.value())
            self.tree.setFocus()
            return
        super().keyPressEvent(event)


class BrickClassBrowser(QWidget):
    """
    Search field + Brick point class hierarchy + description of the selected class.
    ``set_filter(...)`` with 223P fields enables "Only consistent with the 223P fields".
    Signals: classSelected(URIRef|None) on selection, classActivated(URIRef) on double-click/Enter.
    """

    classSelected = Signal(object)
    classActivated = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.catalog = load_brick_catalog()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.search = SearchField("Search Brick classes, e.g. supply air temp sensor")
        self.search.searchChanged.connect(lambda _: self._apply_filter())
        layout.addWidget(self.search)
        row = QHBoxLayout()
        self.consistent_only = QCheckBox("Only consistent with the 223P fields")
        self.consistent_only.setToolTip("Hide classes whose kind, quantity kind or substance contradicts "
                                        "the datapoint's 223P class, aspect, quantity kind and medium")
        self.consistent_only.toggled.connect(lambda _: self._apply_filter())
        self.show_deprecated = QCheckBox("Deprecated")
        self.show_deprecated.setToolTip("Also show classes deprecated in Brick " + self.catalog.brick_version)
        self.show_deprecated.toggled.connect(lambda _: self._apply_filter())
        row.addWidget(self.consistent_only)
        row.addWidget(self.show_deprecated)
        row.addStretch(1)
        self.count = QLabel()
        self.count.setStyleSheet("color: gray;")
        row.addWidget(self.count)
        layout.addLayout(row)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setUniformRowHeights(True)
        self.search.tree = self.tree
        root = QTreeWidgetItem(self.tree, ["Point"])
        root.setData(0, SEARCH_ROLE, "point")
        add_brick_hierarchy(root, self.catalog)
        root.setExpanded(True)
        self.tree.currentItemChanged.connect(self._on_current)
        self.tree.itemActivated.connect(self._on_activated)
        layout.addWidget(self.tree, 1)

        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.RichText)
        self.info.setMinimumHeight(60)
        self.info.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        layout.addWidget(self.info)

        self._allowed: Optional[set] = None
        self.consistent_only.setEnabled(False)
        self._apply_filter()

    # --- public --------------------------------------------------------------------------
    def set_filter(self, property_type=None, aspect=None, quantity_kind=None, medium=None, enabled=True):
        f = dict(property_type=property_type, aspect=aspect, quantity_kind=quantity_kind, medium=medium)
        f = {k: (rdflib.URIRef(v) if v else None) for k, v in f.items()}
        self._allowed = {p.name for p in self.catalog.candidates(include_deprecated=True, **f)}
        self.consistent_only.setEnabled(True)
        self.consistent_only.setChecked(enabled and any(f.values()))
        self._apply_filter()

    def set_current(self, uri) -> None:
        if uri is None:
            self.tree.setCurrentItem(None)
            return
        name = str(uri).split("#")[-1]
        item = find_item(self.tree, "brick:" + name)
        if item is not None and item.isHidden():
            self.consistent_only.setChecked(False)
            if self.catalog.points.get(name) and self.catalog.points[name].deprecated:
                self.show_deprecated.setChecked(True)
        if item is not None:
            reveal(self.tree, item)

    def current(self) -> Optional[rdflib.URIRef]:
        item = self.tree.currentItem()
        key = item.data(0, KEY_ROLE) if item is not None else None
        return BRICK[key[len("brick:"):]] if key else None

    # --- internals -----------------------------------------------------------------------
    def _accept(self, key: str) -> bool:
        name = key[len("brick:"):]
        point = self.catalog.points.get(name)
        if point is None:
            return False
        if point.deprecated and not self.show_deprecated.isChecked():
            return False
        if self.consistent_only.isChecked() and self._allowed is not None and name not in self._allowed:
            return False
        return True

    def _apply_filter(self):
        n = filter_tree(self.tree, self.search.text(), self._accept)
        self.count.setText(f"{n} classes")
        item = self.tree.currentItem()
        if item is not None and not item.isHidden():
            self.tree.scrollToItem(item)

    def _on_current(self, item, _previous=None):
        key = item.data(0, KEY_ROLE) if item is not None else None
        point = self.catalog.points.get(key[len("brick:"):]) if key else None
        if point is None:
            self.info.setText("<span style='color:gray'>Select a class – hover for its definition.</span>")
        else:
            path = " › ".join(self.catalog.ancestors(point.name))
            self.info.setText(f"<span style='color:gray'>{path}</span><br>" + brick_tooltip(point))
        self.classSelected.emit(point.uri if point else None)

    def _on_activated(self, item, _column=0):
        if item is not None and item.data(0, KEY_ROLE):
            self.classActivated.emit(self.current())


class BrickClassDialog(QDialog):
    """Pick a Brick point class from the hierarchy (with search). ``choose()`` = convenience."""

    def __init__(self, current=None, parent=None, **fields):
        super().__init__(parent)
        self.setWindowTitle("Choose Brick point class")
        self.resize(560, 640)
        layout = QVBoxLayout(self)
        self.browser = BrickClassBrowser()
        self.browser.set_filter(**fields)
        self.browser.set_current(current)
        self.browser.classActivated.connect(lambda _: self.accept())
        layout.addWidget(self.browser, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.none_button = buttons.addButton("No Brick class", QDialogButtonBox.ResetRole)
        self.none_button.clicked.connect(self._choose_none)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._none = False
        self.browser.search.setFocus()

    def _choose_none(self):
        self._none = True
        self.accept()

    def selected(self) -> Optional[rdflib.URIRef]:
        return None if self._none else self.browser.current()

    @staticmethod
    def choose(parent=None, current=None, **fields):
        """(accepted, URIRef|None)."""
        dialog = BrickClassDialog(current, parent, **fields)
        ok = dialog.exec() == QDialog.Accepted
        return ok, dialog.selected() if ok else current


class BrickClassPicker(QWidget):
    """Button showing the current Brick class; click → BrickClassDialog (hierarchy, search,
    "only consistent with the 223P fields", deprecated). Emits classChosen(URIRef or None)."""

    classChosen = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.button = QPushButton()
        self.button.setStyleSheet("text-align: left; padding: 3px 6px;")
        self.button.setToolTip("Choose the Brick point class (hierarchy with search)")
        self.button.clicked.connect(self._browse)
        layout.addWidget(self.button)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color: gray;")
        layout.addWidget(self.info)

        self._filter = {}
        self._current = None
        self._mixed = False

    # --- public --------------------------------------------------------------------------

    def set_state(self, current, mixed=False, property_type=None, aspect=None,
                  quantity_kind=None, medium=None):
        self._current = current
        self._mixed = mixed
        self._filter = dict(property_type=property_type, aspect=aspect,
                            quantity_kind=quantity_kind, medium=medium)
        self._update()

    def current(self):
        return None if self._mixed else self._current

    # --- internals -----------------------------------------------------------------------

    def _update(self):
        catalog = load_brick_catalog()
        point = catalog.get(self._current) if self._current is not None and not self._mixed else None
        if self._mixed:
            text = MIXED
        elif self._current is None:
            text = NO_CLASS
        else:
            text = str(self._current).split("#")[-1]
        self.button.setText(text + "  …")
        self.button.setToolTip((point.definition or point.label) if point is not None and
                               (point.definition or point.label) else
                               "Choose the Brick point class (hierarchy with search)")
        info = ""
        if point is not None and point.deprecated:
            info = f"<span style='color:#b36b00'>Deprecated in Brick {catalog.brick_version}" + \
                   (f", use {point.replaced_by}" if point.replaced_by else "") + "</span>"
        elif self._current is not None and not self._mixed and point is None:
            info = f"<span style='color:#b36b00'>Class not found in Brick {catalog.brick_version}</span>"
        self.info.setText(info)
        self.info.setVisible(bool(info))

    def _browse(self):
        ok, value = BrickClassDialog.choose(self, None if self._mixed else self._current, **self._filter)
        if not ok or (value == self._current and not self._mixed):
            return
        self._current, self._mixed = value, False
        self._update()
        self.classChosen.emit(value)


class BacnetReferenceEditor(QWidget):
    """BACnet object type + instance, object name, device instance. Emits changed(ExternalReference|None)."""

    changed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        row1 = QHBoxLayout()
        self.object_type = QComboBox()
        self.object_type.setEditable(True)
        self.object_type.addItem("")
        self.object_type.addItems(BACNET_OBJECT_TYPES)
        self.object_type.setToolTip("BACnet object type (bacnet:object-identifier = type,instance)")
        self.object_instance = QSpinBox()
        self.object_instance.setRange(0, 4194302)
        self.object_instance.setSpecialValueText("–")
        self.object_instance.setToolTip("Object instance (0 = not set)")
        row1.addWidget(self.object_type, 2)
        row1.addWidget(self.object_instance, 1)
        layout.addLayout(row1)

        row2 = QHBoxLayout()
        self.object_name = QLineEdit()
        self.object_name.setPlaceholderText("object name")
        self.device_instance = QSpinBox()
        self.device_instance.setRange(0, 4194302)
        self.device_instance.setPrefix("device ")
        self.device_instance.setSpecialValueText("device –")
        self.device_instance.setToolTip("Device instance (bacnet:device-identifier = device,instance)")
        row2.addWidget(self.object_name, 2)
        row2.addWidget(self.device_instance, 1)
        layout.addLayout(row2)

        row3 = QHBoxLayout()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color: gray;")
        row3.addWidget(self.status, 1)
        self.clear_button = QPushButton("Clear")
        self.clear_button.setToolTip("Remove the external reference")
        self.clear_button.clicked.connect(self._clear)
        row3.addWidget(self.clear_button)
        layout.addLayout(row3)

        self.object_type.activated.connect(lambda _: self._emit())
        self.object_type.lineEdit().editingFinished.connect(self._emit)
        self.object_instance.editingFinished.connect(self._emit)
        self.object_name.editingFinished.connect(self._emit)
        self.device_instance.editingFinished.connect(self._emit)

        self._ref: Optional[ExternalReference] = None
        self._loading = False

    def set_reference(self, ref: Optional[ExternalReference], enabled=True, placeholder=""):
        self._loading = True
        self._ref = ref.copy() if ref is not None else None
        r = ref or ExternalReference()
        obj_type, obj_inst = _split_id(r.object_identifier)
        _, dev_inst = _split_id(r.device_identifier)
        self.object_type.setCurrentText(obj_type)
        self.object_instance.setValue(obj_inst)
        self.object_name.setText(r.object_name if r.protocol != "legacy" else r.text)
        self.object_name.setPlaceholderText(placeholder or "object name")
        self.device_instance.setValue(dev_inst)
        for w in (self.object_type, self.object_instance, self.object_name, self.device_instance,
                  self.clear_button):
            w.setEnabled(enabled)
        self._show_status(ref if enabled else None, placeholder)
        self._loading = False

    def _show_status(self, ref, placeholder=""):
        if placeholder:
            self.status.setText(placeholder)
        elif ref is None:
            self.status.setText("no external reference")
        elif ref.problems():
            self.status.setText("<span style='color:#c00000'>" + "; ".join(ref.problems()) + "</span>")
        else:
            self.status.setText("s223:BACnetExternalReference + ref:BACnetReference")

    def _clear(self):
        self.set_reference(None)
        self.changed.emit(None)

    def _current(self) -> Optional[ExternalReference]:
        obj_type = self.object_type.currentText().strip()
        obj_inst = self.object_instance.value()
        dev_inst = self.device_instance.value()
        base = self._ref.copy() if self._ref is not None else ExternalReference()
        base.protocol = "bacnet"
        base.text = ""
        base.object_identifier = f"{obj_type},{obj_inst}" if obj_type and obj_inst else \
            (obj_type if obj_type else "")
        base.object_name = self.object_name.text().strip()
        new_dev = f"device,{dev_inst}" if dev_inst else ""
        if new_dev != base.device_identifier:
            base.device = None          # device node follows the identifier
        base.device_identifier = new_dev
        return None if base.is_empty() else base

    def _emit(self):
        if self._loading or not self.isEnabled():
            return
        ref = self._current()
        if ref == self._ref:
            return
        self._ref = ref.copy() if ref is not None else None
        self._show_status(ref)
        self.changed.emit(ref)


    # --- used by the Add Datapoint dialog --------------------------------------------------
    def preset_object_type(self, object_type: str):
        """Pre-select a BACnet object type (from a datapoint type) without emitting."""
        if self._ref is not None and not self._ref.is_empty():
            return
        self._loading = True
        self.object_type.setCurrentText(object_type or "")
        self._loading = False

    def reference_or_none(self) -> Optional[ExternalReference]:
        """The entered reference; None if only the object type is set (nothing addresses a point yet)."""
        if not (self.object_instance.value() or self.object_name.text().strip()
                or self.device_instance.value()):
            return None
        return self._current()


# --- datapoint identity -----------------------------------------------------------------------

BADGE_COLORS = {"ok": "#2e7d32", "mismatch": "#b36b00", "unknown": "#c00000", "none": "gray"}
BADGE_TEXT = {"ok": "✓ consistent with 223P", "mismatch": "⚠ not consistent with 223P",
              "unknown": "⚠ unknown Brick class", "none": "no Brick class (223P only)"}


class BrickConsistencyLabel(QLabel):
    """Badge: does the Brick class fit the 223P fields? (datapoint_presets.brick_consistency)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWordWrap(True)
        self.state = "none"

    def show_state(self, brick_class, property_type=None, aspect=None, quantity_kind=None, medium=None,
                   mixed=False):
        from open223Builder.core.datapoint_presets import brick_consistency
        if mixed:
            self.state, why = "none", ""
            self.setText("<span style='color:gray'>(different Brick classes)</span>")
            self.setToolTip("")
            return
        as_uri = lambda v: rdflib.URIRef(v) if v else None
        self.state, why = brick_consistency(as_uri(brick_class), as_uri(property_type), as_uri(aspect),
                                            as_uri(quantity_kind), as_uri(medium))
        text = BADGE_TEXT[self.state]
        if self.state == "mismatch":
            text += f": {why}"
        self.setText(f"<span style='color:{BADGE_COLORS[self.state]}'>{text}</span>")
        self.setToolTip(why)


def identity_text(inst_uri, property_type, brick_class, has_reference=False) -> str:
    """One line that shows that the datapoint is ONE node typed as 223P property and Brick point."""
    def short(uri, prefix):
        return f"{prefix}:{str(uri).rsplit('#', 1)[-1].rsplit('/', 1)[-1]}" if uri else None
    subject = re.sub(r"^(\w+)\.", r"\1:", str(to_label(inst_uri))) if inst_uri else "(new datapoint)"
    types = [t for t in (short(property_type, "s223"), short(brick_class, "brick")) if t]
    text = f"{subject} a {', '.join(types) or 's223:Property'}"
    if has_reference:
        text += " ; s223/ref:hasExternalReference [BACnet]"
    return f"<span style='font-family:monospace;color:gray'>{text}</span>"


def _split_id(identifier: str):
    if identifier and "," in identifier:
        t, _, inst = identifier.partition(",")
        try:
            return t, int(inst)
        except ValueError:
            return t, 0
    return identifier or "", 0
