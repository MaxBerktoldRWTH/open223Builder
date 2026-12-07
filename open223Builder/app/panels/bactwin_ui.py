"""
BACtwin datapoint templates in the UI (see core/bactwin.py for the data side).

- ``BactwinPanel``: own dock tab *BACtwin Datapoints* (tabbed with *Spaces & Composition* /
  *Datapoints*); follows the selection (equipment only) and hosts the ``BactwinSection``.
- ``BactwinSection``: template combo (templates for the
  class first, *all* for the rest), one combo per variant group (e.g. local override as binary or
  multi-state object) and a table of the template's datapoints with their Brick class and what the
  equipment already has (matched with ``bactwin.match_template``: linked / found / possible / missing).
  Every row has its own buttons: *Add* (missing), *Use* (confirm a possible match), *Remove*.
  *Add all missing* adds the rest; every click is one undo step.
- ``add_command`` / ``remove_command`` / ``link_command`` / ``apply_defaults_command``: the commands
  behind it (usable from tests/scripts).
- ``DropHint``: small non-modal bar shown in the canvas after equipment was dropped
  (setting ``bactwin/on_drop``: ask / auto / never).
"""

from typing import Dict, Iterable, List, Optional

from PySide6.QtCore import Qt, QSettings, QTimer
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget
)

from open223Builder.core import bactwin
from open223Builder.core.catalog import load_catalog

SETTINGS_KEY = "bactwin/on_drop"
ON_DROP_MODES = ("ask", "auto", "never")
PRESENT = ("linked", "found")


def _settings():
    return QSettings("EONERC", "open223Builder")


def on_drop_mode() -> str:
    mode = str(_settings().value(SETTINGS_KEY, "ask"))
    return mode if mode in ON_DROP_MODES else "ask"


def set_on_drop_mode(mode: str):
    _settings().setValue(SETTINGS_KEY, mode)


# --- model side ----------------------------------------------------------------------------------

def item_properties(item) -> list:
    """Properties of an equipment and of its connection points that are in the scene."""
    props = list(getattr(item, 'properties', []))
    for cp in getattr(item, 'connection_points', []):
        props += list(getattr(cp, 'properties', []))
    return [p for p in props if p.scene() is not None]


def template_properties(item) -> Dict[str, object]:
    """template_ref -> Property for the properties created from (or confirmed for) a template."""
    return {p.template_ref: p for p in item_properties(item) if getattr(p, 'template_ref', "")}


def templates_in_use(item, library=None) -> List[str]:
    """IDs of the templates the equipment has datapoints of (in library order)."""
    library = library or bactwin.load_library()
    used = {ref.split("/", 1)[0] for ref in template_properties(item)}
    return [t.id for t in library.templates if t.id in used]


def best_template(item, library=None) -> Optional[bactwin.Template]:
    library = library or bactwin.load_library()
    for tid in templates_in_use(item, library):
        return library.get(tid)
    offered = library.templates_for(item.type_uri, load_catalog())
    return offered[0] if offered else None


def default_keys(template: bactwin.Template, variants: Optional[Dict[str, str]] = None) -> List[str]:
    """Datapoints added by default: the chosen variants, without the optional ones."""
    return [d.key for d in template.selected(variants) if not d.optional]


def match_item(item, template: bactwin.Template, datapoints=None) -> List[bactwin.Match]:
    datapoints = template.datapoints if datapoints is None else datapoints
    return bactwin.match_template(template, datapoints, item_properties(item))


def _history_push(scene, command):
    if command is None:
        return
    history = getattr(scene, 'command_history', None)
    if history is not None:
        history.push(command)
    else:
        command.execute()


push = _history_push


def add_command(items: Iterable, template: bactwin.Template, keys: Iterable[str]):
    """
    Add the datapoints `keys` to every item that does not have them yet (linked or found by the
    matching; a 'possible' match does not count, use link_command to confirm it). None: nothing to do.
    """
    from open223Builder.app.scene.items import CanvasProperties, Property
    from open223Builder.app.scene.commands import AddPropertyCommand, CompoundCommand

    keys = list(keys)
    compound = CompoundCommand(f"BACtwin: add datapoints ({template.id})")
    grid = CanvasProperties.grid_size or 25
    for item in items:
        present = {m.datapoint.key for m in match_item(item, template) if m.status in PRESENT}
        # tags in a column right of the symbol, one grid step apart (positions snap to the grid)
        n_tags = len([p for p in getattr(item, 'properties', []) if p.scene() is not None])
        x = (int(item.boundingRect().width() // grid) + 1) * grid
        for key in keys:
            dp = template.datapoint(key)
            if dp is None or key in present:
                continue
            data = bactwin.property_data(template, dp, index=n_tags, x=x, y0=-grid, step=grid)
            n_tags += 1
            prop = Property.new(parent=item, prop_data=data)
            compound.add_command(AddPropertyCommand(parent_item=item, property=prop))
    return compound if compound.commands else None


def remove_command(props: Iterable):
    """Remove existing properties (whatever created them) as one undo step."""
    from open223Builder.app.scene.items import Selection
    from open223Builder.app.scene.commands import RemoveItemCommand
    props = [p for p in props if p is not None and p.scene() is not None]
    if not props:
        return None
    return RemoveItemCommand(props[0].scene(), Selection(props))


def link_command(prop, template: bactwin.Template, dp: bactwin.Datapoint):
    """Confirm that an existing property is this datapoint: template_ref, Brick class if it has none."""
    from open223Builder.app.scene.commands import ChangeAttributeCommand, CompoundCommand
    compound = CompoundCommand("BACtwin: use existing datapoint")
    compound.add_command(ChangeAttributeCommand([prop], 'template_ref', template.ref(dp)))
    if not getattr(prop, 'brick_class', None) and dp.brick_class:
        compound.add_command(ChangeAttributeCommand([prop], 'brick_class', bactwin.BRICK[dp.brick_class]))
    return compound


def apply_defaults_command(item, template: Optional[bactwin.Template] = None):
    template = template or best_template(item)
    if template is None:
        return None
    return add_command([item], template, default_keys(template))


# --- property panel section ----------------------------------------------------------------------

STATUS_TEXT = {"linked": "✓ linked\n{}", "found": "✓ found\n{}", "possible": "? maybe\n{}", "missing": "missing"}
STATUS_COLOR = {"linked": "#2e7d32", "found": "#2e7d32", "possible": "#b26a00", "missing": "#888888"}


def _prop_name(prop) -> str:
    from open223Builder.core.namespaces import to_label
    return getattr(prop, 'label', "") or to_label(prop.inst_uri)


class BactwinSection(QWidget):
    """Datapoints of a BACtwin aggregate template and which of them the selected equipment has."""

    # two-line rows: label + Brick class | status + existing property | buttons (fits a narrow dock)
    COLUMNS = ["Datapoint / Brick class", "On equipment", ""]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.library = bactwin.load_library()
        self.items = []
        self._variant_combos: Dict[str, QComboBox] = {}
        self._updating = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        row = QHBoxLayout()
        self.template = QComboBox()
        self.template.setToolTip("AMEV BACtwin aggregate template (standard datapoints of the device)")
        self.template.currentIndexChanged.connect(self._on_template_changed)
        row.addWidget(self.template, 1)
        self.show_all = QCheckBox("all")
        self.show_all.setToolTip("Offer every BACtwin aggregate template, not only those for this class")
        self.show_all.toggled.connect(lambda _: self.refresh())
        row.addWidget(self.show_all)
        layout.addLayout(row)

        self.variants_widget = QWidget()
        self.variants_box = QVBoxLayout(self.variants_widget)
        self.variants_box.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.variants_widget)

        self.table = QTreeWidget()
        self.table.setColumnCount(len(self.COLUMNS))
        self.table.setHeaderLabels(self.COLUMNS)
        self.table.setRootIsDecorated(False)
        self.table.setUniformRowHeights(False)
        self.table.setWordWrap(True)
        self.table.setAlternatingRowColors(True)
        self.table.setMinimumHeight(200)
        self.table.setMaximumHeight(360)
        header = self.table.header()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setStretchLastSection(False)
        layout.addWidget(self.table)

        buttons = QHBoxLayout()
        self.add_all_btn = QPushButton("Add all missing")
        self.add_all_btn.setToolTip("Add every missing datapoint of the chosen variant (not the optional ones)")
        self.add_all_btn.clicked.connect(self._on_add_all)
        buttons.addWidget(self.add_all_btn)
        layout.addLayout(buttons)

        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setStyleSheet("color: gray;")
        layout.addWidget(self.info)

    # --- state ---
    def set_items(self, items):
        self.items = [i for i in items if hasattr(i, 'type_uri')]
        self.refresh()

    def current_template(self) -> Optional[bactwin.Template]:
        tid = self.template.currentData()
        return self.library.get(tid) if tid else None

    def current_variants(self) -> Dict[str, str]:
        return {g: c.currentData() for g, c in self._variant_combos.items()}

    def refresh(self):
        """Rebuild the template combo for the current items, keep the chosen template if possible."""
        if not self.items or not len(self.library):
            self.template.clear()
            self.table.clear()
            self.setEnabled(bool(self.items) and bool(len(self.library)))
            self.info.setText("" if len(self.library) else
                              "BACtwin library not found (open223Builder/data/bactwin_aggregates.json).")
            return
        self.setEnabled(True)
        previous = self.template.currentData()
        catalog = load_catalog()
        offered = None
        for t in {i.type_uri for i in self.items}:
            ids = [x.id for x in self.library.templates_for(t, catalog)]
            offered = ids if offered is None else [x for x in offered if x in ids]
        offered = offered or []
        in_use = []
        for item in self.items:
            in_use += [t for t in templates_in_use(item, self.library) if t not in in_use]

        self._updating = True
        self.template.blockSignals(True)
        self.template.clear()
        self.template.addItem("— choose a template —", None)
        listed = []
        for tid in in_use + [x for x in offered if x not in in_use]:
            t = self.library.get(tid)
            self.template.addItem(f"{'● ' if tid in in_use else ''}{t.name}", t.id)
            self.template.setItemData(self.template.count() - 1, t.id, Qt.ToolTipRole)
            listed.append(tid)
        if self.show_all.isChecked():
            self.template.insertSeparator(self.template.count())
            for t in sorted(self.library.templates, key=lambda t: t.name.lower()):
                if t.id not in listed:
                    self.template.addItem(t.name, t.id)
                    self.template.setItemData(self.template.count() - 1, t.id, Qt.ToolTipRole)
        choice = previous if previous in listed or (previous and self.show_all.isChecked()) else None
        choice = choice or (in_use[0] if in_use else (offered[0] if offered else None))
        index = self.template.findData(choice) if choice else 0
        self.template.setCurrentIndex(max(index, 0))
        self.template.blockSignals(False)
        self._updating = False
        self._on_template_changed(keep_variants=True)

    def _on_template_changed(self, *_, keep_variants=False):
        if self._updating:
            return
        template = self.current_template()
        old_variants = self.current_variants() if keep_variants else {}
        while self.variants_box.count():
            w = self.variants_box.takeAt(0).widget()
            if w is not None:
                w.hide()            # deleteLater alone leaves it painted until the next event loop turn
                w.deleteLater()
        self._variant_combos = {}
        if template is not None:
            # preselect the variant the equipment already has (matching over all datapoints)
            present = {m.datapoint.key for item in self.items for m in match_item(item, template)
                       if m.status in PRESENT}
            for group, options in template.variant_groups.items():
                box = QWidget()
                h = QHBoxLayout(box)
                h.setContentsMargins(0, 0, 0, 0)
                h.addWidget(QLabel(self.library.variant_group_names.get(group, f"Variant {group}") + ":"))
                combo = QComboBox()
                for option in options:
                    combo.addItem(option, option)
                combo.addItem("none", bactwin.NO_VARIANT)
                used = [d.variant_option for d in template.datapoints
                        if d.variant_group == group and d.key in present]
                wanted = old_variants.get(group) or (used[0] if used else None)
                if wanted:
                    combo.setCurrentIndex(max(combo.findData(wanted), 0))
                combo.currentIndexChanged.connect(lambda _=None: self._fill_table())
                h.addWidget(combo, 1)
                self.variants_box.addWidget(box)
                self._variant_combos[group] = combo
        self.variants_widget.setVisible(bool(self._variant_combos))
        self.variants_box.activate()
        self.layout().activate()
        self.updateGeometry()
        self._fill_table()

    # --- table ---
    def _matches(self, template, datapoints) -> List[List[bactwin.Match]]:
        """Per item: one Match per datapoint (same order)."""
        return [match_item(item, template, datapoints) for item in self.items]

    def _fill_table(self):
        template = self.current_template()
        self.table.clear()
        if template is None:
            self.info.setText("Datapoint templates from the AMEV BACtwin library.")
            self.add_all_btn.setEnabled(False)
            return
        datapoints = template.selected(self.current_variants())
        per_item = self._matches(template, datapoints)
        n_items = len(self.items)
        n_present = 0
        missing_defaults = False
        for row, dp in enumerate(datapoints):
            matches = [m[row] for m in per_item]
            have = [m for m in matches if m.status in PRESENT]
            maybe = [m for m in matches if m.status == "possible"]
            n_present += bool(have) and len(have) == n_items
            if len(have) < n_items and not dp.optional:
                missing_defaults = True

            entry = QTreeWidgetItem([dp.label + (" (optional)" if dp.optional else "")
                                     + f"\n{dp.brick_class or 'no Brick class'}", "", ""])
            if n_items == 1:
                m = matches[0]
                status = m.status
                entry.setText(1, STATUS_TEXT[status].format(_prop_name(m.prop) if m.prop is not None else ""))
                if m.reasons:
                    entry.setToolTip(1, "Matched by: " + ", ".join(m.reasons))
            else:
                status = "linked" if len(have) == n_items else ("possible" if have or maybe else "missing")
                entry.setText(1, f"{len(have)} of {n_items}" + (f"\n+{len(maybe)} maybe" if maybe else ""))
            entry.setForeground(1, QBrush(QColor(STATUS_COLOR[status])))
            tip = f"{dp.object_template} – {dp.summary()}\n{dp.property_type}"
            if dp.brick_class:
                tip += f"\nBrick: {dp.brick_class}"
            if dp.description_de:
                tip += f"\nBACtwin: {dp.description_de}"
            if dp.note_de:
                tip += f"\nNote: {dp.note_de}"
            entry.setToolTip(0, tip)
            self.table.addTopLevelItem(entry)
            self.table.setItemWidget(entry, 2, self._row_buttons(template, dp, matches))

        self.add_all_btn.setEnabled(missing_defaults)
        classes = ", ".join(template.s223_classes) or "no specific s223 class"
        self.info.setText(f"{template.id} · for {classes} · {n_present} of {len(datapoints)} datapoints present"
                          + ("" if n_items == 1 else f" on all {n_items} items"))

    def _row_buttons(self, template, dp, matches) -> QWidget:
        box = QWidget()
        h = QVBoxLayout(box)            # stacked: fits the two-line rows and a narrow dock
        h.setContentsMargins(0, 1, 2, 1)
        h.setSpacing(1)

        def button(text, tip, slot):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.setStyleSheet("padding: 1px 6px;")
            b.clicked.connect(slot)
            h.addWidget(b)

        lacking = [item for item, m in zip(self.items, matches) if m.status not in PRESENT]
        present = [m.prop for m in matches if m.status in PRESENT]
        possible = [m for m in matches if m.status == "possible"]
        if len(self.items) == 1 and possible:
            m = possible[0]
            button("Use", f"Yes, '{_prop_name(m.prop)}' is this datapoint (links it to the template)",
                   lambda _=False, m=m: self._run(link_command(m.prop, template, dp)))
        if lacking:
            button("Add", "Add this datapoint" + ("" if len(self.items) == 1 else f" to {len(lacking)} items"),
                   lambda _=False, items=lacking: self._run(add_command(items, template, [dp.key])))
        if present:
            button("Remove", "Remove the existing datapoint" + ("" if len(present) == 1 else f"s ({len(present)})"),
                   lambda _=False, props=present: self._run(remove_command(props)))
        h.addStretch(1)
        return box

    def _run(self, command):
        if command is None or not self.items:
            return
        _history_push(self.items[0].scene(), command)
        self.schedule_refresh()

    def schedule_refresh(self):
        """Refresh after the current event: the clicked row button must not be deleted in its own slot."""
        if not getattr(self, '_refresh_pending', False):
            self._refresh_pending = True

            def run():
                self._refresh_pending = False
                self.refresh()
            QTimer.singleShot(0, run)

    def _on_add_all(self):
        template = self.current_template()
        if template is not None:
            self._run(add_command(self.items, template, default_keys(template, self.current_variants())))


# --- hint after a drop ---------------------------------------------------------------------------

class BactwinPanel(QWidget):
    """Dock content: header naming the selected equipment + the BactwinSection (full height)."""

    HINT = "Select equipment on the canvas to see its BACtwin datapoints."

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.header = QLabel(self.HINT)
        self.header.setWordWrap(True)
        layout.addWidget(self.header)
        self.section = BactwinSection()
        self.section.table.setMaximumHeight(16777215)      # the dock gives it the whole height
        layout.addWidget(self.section, 1)
        self._dirty = False

    def set_selection(self, items):
        """Model items of the current selection; only equipment (no spaces, DomainSpaces) is used."""
        from open223Builder.app.scene.relations import is_equipment
        from open223Builder.core.namespaces import to_label
        equipment = [i for i in items if is_equipment(i)]
        if not equipment:
            self.header.setText(self.HINT)
        elif len(equipment) == 1:
            item = equipment[0]
            name = getattr(item, 'label', "") or to_label(item.inst_uri)
            self.header.setText(f"<b>{name}</b> ({to_label(item.type_uri)})")
        else:
            self.header.setText(f"<b>{len(equipment)} equipment items</b>")
        if self.isVisible() or not equipment:
            self.section.set_items(equipment)
            self._dirty = False
        else:                                   # tab in the background: match when it is shown
            self.section.items = equipment
            self._dirty = True

    def refresh(self):
        """After a history change: refresh now if shown, else when the tab becomes visible."""
        if not self.section.items:
            return
        if self.isVisible():
            self.section.schedule_refresh()
        else:
            self._dirty = True

    def showEvent(self, event):
        super().showEvent(event)
        if self._dirty:
            self._dirty = False
            self.section.schedule_refresh()

    def clear(self):
        """Drop item references (before scene.clear(); QGraphicsItems are no QObjects)."""
        self.set_selection([])


class DropHint(QFrame):
    """Non-modal bar at the top of a canvas: 'Pump: add BACtwin datapoints?' [Add defaults] [Choose…] [×]."""

    def __init__(self, view, item, template: bactwin.Template, on_choose=None):
        super().__init__(view.viewport())
        self.view, self.item, self.template, self.on_choose = view, item, template, on_choose
        self.setFrameShape(QFrame.StyledPanel)
        # Qt style sheets don't pass `color` on to child widgets, so label and buttons get their colours
        # explicitly; otherwise the dark theme's light text lands on the light background (unreadable).
        from open223Builder.app.theme import is_dark
        bg, fg, border, btn = (("#4a3f1a", "#f5e9c4", "#8a7330", "#5c4f22") if is_dark()
                               else ("#fff8dc", "#3a2800", "#d0b060", "#fffbea"))
        self.setStyleSheet(
            f"DropHint {{ background: {bg}; border: 1px solid {border}; border-radius: 4px; }}"
            f"DropHint QLabel {{ color: {fg}; background: transparent; }}"
            f"DropHint QPushButton {{ color: {fg}; background: {btn}; border: 1px solid {border};"
            f" border-radius: 3px; padding: 2px 8px; }}"
            f"DropHint QPushButton:hover {{ border-color: {fg}; }}")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 4, 4)
        n = len(default_keys(template))
        layout.addWidget(QLabel(f"BACtwin <b>{template.name}</b>: add {n} standard datapoints?"))
        add = QPushButton("Add defaults")
        add.clicked.connect(self._add)
        layout.addWidget(add)
        choose = QPushButton("Choose…")
        choose.clicked.connect(self._choose)
        layout.addWidget(choose)
        close = QPushButton("×")
        close.setFixedWidth(24)
        close.setToolTip("Dismiss (Datapoints → BACtwin Datapoints on Drop changes this behaviour)")
        close.clicked.connect(self.close)
        layout.addWidget(close)
        self.adjustSize()
        self.move(10, 10)
        self.show()
        self.raise_()
        QTimer.singleShot(12000, self.close)

    def _add(self):
        if self.item.scene() is not None:
            _history_push(self.item.scene(), apply_defaults_command(self.item, self.template))
        self.close()

    def _choose(self):
        if self.on_choose:
            self.on_choose(self.item)
        self.close()


def on_equipment_dropped(view, item, on_choose=None):
    """Called by the canvas after a new equipment was dropped. Returns the hint (ask) or None."""
    mode = on_drop_mode()
    if mode == "never":
        return None
    template = best_template(item)
    if template is None:
        return None
    if mode == "auto":
        _history_push(item.scene(), apply_defaults_command(item, template))
        return None
    old = getattr(view, '_bactwin_hint', None)
    if old is not None:
        try:
            old.close()
        except RuntimeError:
            pass
    view._bactwin_hint = DropHint(view, item, template, on_choose)
    return view._bactwin_hint
