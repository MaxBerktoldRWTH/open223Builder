from PySide6.QtWidgets import (
    QFormLayout, QLabel, QLineEdit, QPushButton, QComboBox, QDialog, QDoubleSpinBox, QWidget, QHBoxLayout,
    QMenu, QToolButton, QVBoxLayout, QCheckBox
)

import open223Builder.core.enumerations as enums
from open223Builder.core.library import connection_point_library
from open223Builder.app.dialogs.add_dialogs import AddDatapointDialog, AddConnectionPointDialog, PortPlacementEditor
import rdflib
import shiboken6
from PySide6.QtCore import Qt
from open223Builder.app.scene.commands import (
    AddConnectionPointCommand, AddPropertyCommand, ChangeAttributeCommand, ChangeConnectionMediumCommand, ChangeConnectionTypeCommand, Command,
    MovePortCommand, ResizeCommand, RotateCommand
)
from open223Builder.app.scene.items import (
    ConnectableItem, Connection, ConnectionPoint, DomainSpace, PhysicalSpace, Property,
    Selection, SystemItem, ZoneItem, push_command_to_scene
)
from open223Builder.core.library import connection_library, medium_library
from open223Builder.core.namespaces import S223, to_label
from open223Builder.app.scene import relations
from open223Builder.app.scene import relation_picker
from open223Builder.app.panels.brick_widgets import (
    BrickClassPicker, BacnetReferenceEditor, BrickConsistencyLabel, identity_text
)
from open223Builder.app.scene.commands import CompoundCommand


# --- relation editors (inline in the property panel) -------------------------------------------

NONE_TEXT = "— none —"
MIXED_TEXT = "(different values)"


def fill_item_combo(combo: QComboBox, options, current, mixed=False, prefix=None):
    """Combo of scene items (userData = the item). current=None selects '— none —'."""
    combo.blockSignals(True)
    combo.clear()
    combo.addItem(NONE_TEXT, None)
    for item in sorted(options, key=lambda i: (prefix(i) if prefix else "", relations.display_name(i).lower())):
        text = relations.display_name(item)
        if prefix:
            text = f"{prefix(item)} {text}"
        if not item.isVisible():
            text += "  (tree only)"
        combo.addItem(text, item)
    index = 0
    if mixed:
        combo.insertItem(0, MIXED_TEXT, "mixed")
    else:
        for i in range(combo.count()):
            if combo.itemData(i) is current:
                index = i
                break
    combo.setCurrentIndex(index)
    combo.blockSignals(False)


def combo_choice(combo: QComboBox, index: int):
    """(changed, item) for a combo filled by fill_item_combo."""
    data = combo.itemData(index)
    if isinstance(data, str) and data == "mixed":
        return False, None
    return True, data


class LinkRow(QWidget):
    """Read-only relation value with an action button (e.g. 'Open')."""

    def __init__(self, button_text: str, on_click):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.text = QLabel(NONE_TEXT)
        self.text.setWordWrap(True)
        layout.addWidget(self.text, 1)
        self.button = QPushButton(button_text)
        self.button.clicked.connect(on_click)
        layout.addWidget(self.button)

    def set(self, text: str, enabled: bool):
        self.text.setText(text or NONE_TEXT)
        self.button.setEnabled(enabled)


def _link_text(target, uri=None) -> str:
    """Rich text for a relation target: a link (href = index) or the bare IRI if it is not in the scene."""
    if target is None:
        return (str(uri).split('#')[-1] + "  (not in model)") if uri is not None else NONE_TEXT
    name = relation_picker.target_name(target).replace("&", "&amp;").replace("<", "&lt;")
    hidden = "" if target.isVisible() else "  (tree only)"
    return f'<a href="show">{name}</a>{hidden}'


class _PickButtonMixin:
    """'Pick' tool button that starts / cancels relation_picker pick mode for the row's kind."""

    def _make_pick_button(self, text="Pick"):
        button = QToolButton()
        button.setText(text)
        button.setCheckable(True)
        spec = relation_picker.KINDS[self.kind]
        button.setToolTip(f"Pick the {spec.title} on the canvas: click a {spec.hint} "
                          f"(any page or sheet; Esc or right click cancels)")
        button.toggled.connect(self._on_pick_toggled)
        self.pick_button = button
        return button

    def _scene(self):
        items = list(self.items_of())
        return items[0].scene() if items else None

    def _on_pick_toggled(self, on: bool):
        scene = self._scene()
        if scene is None:
            return
        if on:
            relation_picker.start_pick(scene, list(self.items_of()), self.kind, on_end=self._on_pick_end)
        else:
            relation_picker.cancel_pick(scene)

    def _on_pick_end(self):
        self.pick_button.blockSignals(True)
        self.pick_button.setChecked(False)
        self.pick_button.blockSignals(False)

    def _sync_pick_button(self, items):
        """Check the button while picking for exactly these items; a pick for other items is cancelled."""
        mode = relation_picker.active_pick(items[0].scene()) if items else None
        picking = mode is not None and mode.kind.key == self.kind and mode.sources == items
        self.pick_button.blockSignals(True)
        self.pick_button.setChecked(picking)
        self.pick_button.blockSignals(False)
        self.pick_button.setEnabled(bool(items))
        if items and not picking and mode is not None and mode.kind.key == self.kind:
            mode.cancel()           # selection changed while picking for other items

    def _reveal(self, target):
        window = _window_of(target)
        if target is not None and hasattr(window, 'reveal_item'):
            window.reveal_item(target)

    def _push(self, command):
        items = list(self.items_of())
        if command is not None and items:
            push_command_to_scene(items[0].scene(), command)


class RelationRow(_PickButtonMixin, QWidget):
    """Single-valued relation (app/relation_picker.KINDS): target as a link (click: show it),
    'Pick' (pick on the canvas) and '✕' (clear)."""

    def __init__(self, kind: str, items_of, tooltip: str = ""):
        super().__init__()
        self.kind = kind                    # relation_picker.KINDS key
        self.items_of = items_of            # () -> items the relation is edited for
        self.target = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.text = QLabel(NONE_TEXT)
        self.text.setWordWrap(True)
        self.text.setTextFormat(Qt.RichText)
        self.text.linkActivated.connect(lambda _href: self._reveal(self.target))
        self.text.setToolTip(tooltip)
        layout.addWidget(self.text, 1)
        layout.addWidget(self._make_pick_button())
        self.clear_button = QToolButton()
        self.clear_button.setText("✕")
        self.clear_button.setToolTip("Remove the relation")
        self.clear_button.clicked.connect(self._on_clear)
        layout.addWidget(self.clear_button)

    def refresh(self):
        items = list(self.items_of())
        target, mixed = relation_picker.current_target(items, self.kind) if items else (None, False)
        self.target = target
        spec = relation_picker.KINDS[self.kind]
        uri = getattr(items[0], spec.attr, None) if items and not mixed and spec.key != "location" else None
        self.text.setText(MIXED_TEXT if mixed else _link_text(target, uri))
        self.clear_button.setEnabled(bool(items) and (mixed or target is not None or uri is not None))
        self._sync_pick_button(items)

    def _on_clear(self):
        self._push(relation_picker.set_relation_command(list(self.items_of()), self.kind, None))


class RelationListRow(_PickButtonMixin, QWidget):
    """Multi-valued relation (e.g. s223:actuatedByProperty): one line per target (link + '✕') and
    '+ Pick' to add one. Targets not on every selected item are marked '(some)'."""

    def __init__(self, kind: str, items_of, tooltip: str = ""):
        super().__init__()
        self.kind = kind
        self.items_of = items_of
        self.setToolTip(tooltip)
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(2)
        self.entries = QVBoxLayout()
        self.entries.setSpacing(1)
        self.layout_.addLayout(self.entries)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(self._make_pick_button("+ Pick"))
        self.layout_.addLayout(bottom)
        self.rows = []      # (uri, QLabel, remove button)

    def refresh(self):
        items = list(self.items_of())
        while self.entries.count():
            widget = self.entries.takeAt(0).widget()
            if widget is not None:
                widget.hide()               # else the old line stays painted over the new ones until deleted
                widget.setParent(None)
                widget.deleteLater()
        self.rows = []
        targets = relation_picker.current_targets(items, self.kind) if items else []
        if not targets:
            label = QLabel(NONE_TEXT)
            self.entries.addWidget(label)
        for target, uri, on_all in targets:
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            label = QLabel(_link_text(target, uri) + ("" if on_all else "  (some)"))
            label.setTextFormat(Qt.RichText)
            label.setWordWrap(True)
            label.linkActivated.connect(lambda _href, t=target: self._reveal(t))
            row.addWidget(label, 1)
            remove = QToolButton()
            remove.setText("✕")
            remove.setToolTip("Remove this datapoint from the relation")
            remove.clicked.connect(lambda _=False, u=uri: self._push(
                relation_picker.remove_target_command(list(self.items_of()), self.kind, u)))
            row.addWidget(remove)
            self.entries.addWidget(line)
            self.rows.append((uri, label, remove))
        self.updateGeometry()               # the form row grows / shrinks with the number of lines
        self._sync_pick_button(items)


def _window_of(item):

    scene = item.scene() if item is not None else None
    views = scene.views() if scene is not None else []
    return views[0].window() if views else None


def _names(items, limit=6) -> str:
    names = [relations.display_name(i) for i in sorted(items, key=relations.display_name)]
    if not names:
        return NONE_TEXT
    return ", ".join(names[:limit]) + (f" … (+{len(names) - limit})" if len(names) > limit else "")


class BasePropertyPanel(QFormLayout):
    """Form for one kind of element. Row order in every subclass:
    instance, type, label, comment (_add_identity_rows) – then classification (role, medium, …),
    relations, geometry and finally action buttons."""

    def __init__(self):
        super().__init__()

        self.label = QLineEdit()
        self.label.setPlaceholderText("Enter label")
        self.label.editingFinished.connect(self.on_label_changed)

        self.comment = QLineEdit()
        self.comment.setPlaceholderText("Enter comment")
        self.comment.editingFinished.connect(self.on_comment_changed)

        self.selected_items = []

    def _add_identity_rows(self, instance_widget, type_label: str, type_widget):
        """instance, type, rdfs.label, rdfs.comment – the first four rows of every form."""
        self.addRow(QLabel("<b>instance:</b>"), instance_widget)
        self.addRow(QLabel(f"<b>{type_label}</b>"), type_widget)
        self.addRow(QLabel("<b>rdfs.label:</b>"), self.label)
        self.addRow(QLabel("<b>rdfs.comment:</b>"), self.comment)

    def _alive_items(self) -> list:
        """Selected items whose Qt object still exists (editingFinished can fire after a scene was cleared)."""
        self.selected_items = [i for i in self.selected_items if shiboken6.isValid(i)]
        return self.selected_items

    def on_label_changed(self):
        if not self._alive_items(): return
        new_label = str(self.label.text())
        scene = self.selected_items[0].scene()

        command = ChangeAttributeCommand(self.selected_items, 'label', new_label)
        push_command_to_scene(scene, command)

    def on_comment_changed(self):
        if not self._alive_items(): return
        new_comment = str(self.comment.text())
        scene = self.selected_items[0].scene()

        command = ChangeAttributeCommand(self.selected_items, 'comment', new_comment)
        push_command_to_scene(scene, command)

    def _hide(self):
        for i in range(self.rowCount()):
            row_widget = self.itemAt(i, QFormLayout.SpanningRole)
            if row_widget and row_widget.widget():
                row_widget.widget().hide()
                continue

            label_item = self.itemAt(i, QFormLayout.LabelRole)
            field_item = self.itemAt(i, QFormLayout.FieldRole)

            if label_item and label_item.widget():
                label_item.widget().hide()
            if field_item and field_item.widget():
                field_item.widget().hide()

    def _show(self):
        for i in range(self.rowCount()):
            row_widget = self.itemAt(i, QFormLayout.SpanningRole)
            if row_widget and row_widget.widget():
                row_widget.widget().show()
                continue

            label_item = self.itemAt(i, QFormLayout.LabelRole)
            field_item = self.itemAt(i, QFormLayout.FieldRole)

            if label_item and label_item.widget():
                label_item.widget().show()
            if field_item and field_item.widget():
                field_item.widget().show()


class ConnectableProperties(BasePropertyPanel):

    def _setup_relation_rows(self):

        # relation rows: link to the target, 'Pick' on the canvas, '✕' clears (app/scene/relation_picker.py).
        # Sensor / actuator rows are shown only if every selected item is a Sensor / Actuator.
        items_of = lambda: self.selected_items
        self.relation_rows = {}     # kind -> (label, row)

        def relation_row(kind, label, tooltip, row_class=RelationRow):
            row = row_class(kind, items_of, tooltip)
            label_widget = QLabel(f"<b>{label}</b>")
            self.addRow(label_widget, row)
            self.relation_rows[kind] = (label_widget, row)
            return row

        self.location = relation_row("location", "s223.hasPhysicalLocation:",
                                     "Room the equipment is in (s223:hasPhysicalLocation). Click to show it.")
        self.observation = relation_row("observation", "s223.hasObservationLocation:",
                                        "Where the sensor observes (s223:hasObservationLocation): equipment, "
                                        "connection point or connection. Click to show it.")
        self.reference = relation_row("reference", "s223.hasReferenceLocation:",
                                      "Location of the baseline (reference) of a differential measurement "
                                      "(s223:hasReferenceLocation, optional).")
        self.observes = relation_row("observes", "s223.observes:",
                                     "Datapoint (observable property) the sensor measures (s223:observes). Picking it also "
                                     "sets an empty observation location to the datapoint's owner.")
        self.actuates = relation_row("actuates", "s223.actuates:",
                                     "Equipment this actuator actuates (s223:actuates, optional).")
        self.actuated_by = relation_row("actuated_by", "s223.actuatedByProperty:",
                                        "Datapoints (actuatable properties) the equipment responds to, e.g. a "
                                        "pump's start/stop command (s223:actuatedByProperty; required, at least "
                                        "one, for actuators).", RelationListRow)

        self.contains = LinkRow("Open", self._on_open_inside)
        self.contains.setToolTip("Equipment inside (s223:contains). Open the inside to add or arrange it.")
        self.addRow(QLabel("<b>s223.contains:</b>"), self.contains)

        # 223P has no inverse of s223:contains; this row is the reverse lookup, never written as a triple
        self.part_of = LinkRow("Show", self._on_show_container)
        self.part_of.setToolTip("Equipment that contains this one (reverse of s223:contains; 223P defines "
                                "no inverse relation). Use 'Move Into' / 'Move Out' in the canvas context "
                                "menu to change it.")
        self.addRow(QLabel("<b>^s223.contains:</b>"), self.part_of)
        # the IFC origin is shown in the property panel's *IFC Metadata* tab (app/panels/ifc_tab.py)

    def _setup_action_buttons(self):
        self.add_connection_button = QPushButton("Add Connection Point")
        self.add_connection_button.clicked.connect(self._on_add_connection_clicked)
        self.addRow("", self.add_connection_button)

        self.add_property_button = QPushButton("Add Datapoint…")
        self.add_property_button.clicked.connect(self._on_add_property_clicked)
        self.addRow("", self.add_property_button)

    def _on_add_property_clicked(self):

        if not self.selected_items or len(self.selected_items) != 1:
            return

        connectable = self.selected_items[0]
        dialog = AddDatapointDialog(connectable)
        result = dialog.exec()

        if result == QDialog.Accepted:
            property_data = dialog.get_property_data()

            command = AddPropertyCommand(connectable, property_data)
            scene = connectable.scene()
            push_command_to_scene(scene, command)

    def update_properties(self, selection: Selection):

        equipment_selection = Selection([
            item for item in selection.getConnectable
            if not isinstance(item, (DomainSpace, PhysicalSpace))
        ])

        if equipment_selection.isEmpty:
            self._hide()
            if self.selected_items:     # selection gone while picking a target for it
                mode = relation_picker.active_pick(self.selected_items[0].scene())
                if mode is not None and mode.sources == list(self.selected_items):
                    mode.cancel()

            if hasattr(self, 'add_property_button'): self.add_property_button.hide()

            self.selected_items = []
            return

        self._show()

        if hasattr(self, 'add_property_button'): self.add_property_button.show()

        self.selected_items = equipment_selection

        if len(equipment_selection) == 1:
            self.update_single_connectable(equipment_selection.last)
        else:
            self.update_multiple_connectable(equipment_selection)

    def update_single_connectable(self, item: ConnectableItem):

        self.instance_uri.setText(to_label(item.inst_uri))
        self.type_uri.setText(to_label(item.type_uri))
        self.position.setText(f"{item.x():.1f}, {item.y():.1f}")
        self.rotation.setText(f"{item.rotation()}")
        self.label.setText(f'{item.label}')

        self._update_role([item])

        self.add_connection_button.setEnabled(True)
        self.rotate_90_button.setEnabled(True)
        self._update_relations([item])
        self.rotation.setEnabled(True)

        if hasattr(self, 'add_property_button'): self.add_property_button.setEnabled(True)

    def update_multiple_connectable(self, items):

        self.instance_uri.setText("Multiselection")
        self.type_uri.setText("Multiselection")
        self.position.setText("Multiselection")
        self.rotation.clear();
        self.rotation.setPlaceholderText("Multiselection")
        self.label.clear();
        self.label.setPlaceholderText("Multiselection")

        self._update_role(list(items))

        self.add_connection_button.setEnabled(False)
        self.rotate_90_button.setEnabled(True)
        self._update_relations(list(items))
        self.rotation.setEnabled(True)

        if hasattr(self, 'add_property_button'): self.add_property_button.setEnabled(False)

    def _update_relations(self, items):
        scene = items[0].scene()
        if scene is None:
            return
        for kind, (label, row) in self.relation_rows.items():
            visible = relation_picker.applies_to(kind, items)
            label.setVisible(visible)
            row.setVisible(visible)
            if visible:
                row.refresh()
            else:
                mode = relation_picker.active_pick(scene)
                if mode is not None and mode.kind.key == kind:
                    mode.cancel()

        if len(items) == 1:
            container = relations.container_of(items[0], scene)
            self.part_of.set(relations.display_name(container) if container else "", container is not None)
            inside = [c for c in items[0].contained_items if c.scene() is scene]
            self.contains.set(_names(inside), True)
        else:
            self.part_of.set("Multiselection", False)
            self.contains.set("Multiselection", False)

    def _on_show_container(self):
        if len(self.selected_items) == 1:
            container = relations.container_of(self.selected_items[0])
            window = _window_of(self.selected_items[0])
            if container is not None and hasattr(window, 'reveal_item'):
                window.reveal_item(container)

    def _on_open_inside(self):
        if len(self.selected_items) == 1:
            window = _window_of(self.selected_items[0])
            if hasattr(window, 'open_interior'):
                window.open_interior(self.selected_items[0])

    def __init__(self):
        super().__init__()
        self._setup_standard_properties()
        self._setup_relation_rows()
        self._setup_rotation_controls()
        self._setup_action_buttons()
        self._hide()

    def _setup_standard_properties(self):
        self.instance_uri = QLabel("No entity selected")
        self.type_uri = QLabel("No entity selected")
        self._add_identity_rows(self.instance_uri, "rdf.type:", self.type_uri)
        self._setup_role_selector()

    def _setup_role_selector(self):
        # "(none)" removes the role; row hidden when the selection has no item with a role (junctions)
        self.role = make_role_combo(self._on_role_changed)
        self.role.setToolTip("s223:hasRole – e.g. Role-Heating. Not defined for junctions in 223P.")
        self.role_label = QLabel("<b>s223.hasRole:</b>")
        self.addRow(self.role_label, self.role)
        self.extra_roles = ExtraRolesRow(lambda: self._role_items())
        self.extra_roles_label = QLabel("<b>s223.hasRole (additional):</b>")
        self.addRow(self.extra_roles_label, self.extra_roles)

    def _role_items(self, items=None):
        """Selected items that may carry s223:hasRole (not junctions)."""
        items = self.selected_items if items is None else items
        return [item for item in items if getattr(item, 'supports_role', True)]

    def _update_role(self, items):
        targets = self._role_items(items)
        self.role.setVisible(bool(targets))
        self.role_label.setVisible(bool(targets))
        self.extra_roles.setVisible(bool(targets))
        self.extra_roles_label.setVisible(bool(targets))
        show_role(self.role, targets)
        if targets:
            self.extra_roles.refresh()

    def _setup_rotation_controls(self):
        self.position = QLabel("No entity selected")
        self.addRow(QLabel("<b>viz.position:</b>"), self.position)

        # one row: [Rotate 90°] [degrees field]
        self.rotate_90_button = QPushButton("Rotate 90°")
        self.rotate_90_button.clicked.connect(self._on_rotate_90_clicked)

        self.rotation = QLineEdit()
        self.rotation.setPlaceholderText("degrees")
        self.rotation.editingFinished.connect(self._on_rotation_changed)

        rotation_row = QWidget()
        rotation_layout = QHBoxLayout(rotation_row)
        rotation_layout.setContentsMargins(0, 0, 0, 0)
        rotation_layout.addWidget(self.rotate_90_button)
        rotation_layout.addWidget(self.rotation, 1)
        self.addRow(QLabel("<b>viz.rotation:</b>"), rotation_row)

    def _on_rotation_changed(self):
        try:
            rotation = float(self.rotation.text())
        except ValueError:
            return

        if not self.selected_items:
            return

        old_rotations = [item.rotation() for item in self.selected_items]
        new_rotations = [rotation for _ in self.selected_items]

        scene = self.selected_items[0].scene()
        if scene:
            command = RotateCommand(self.selected_items, old_rotations, new_rotations)
            push_command_to_scene(scene, command)

    def _on_rotate_90_clicked(self):
        if not self.selected_items:
            return

        old_rotations = [item.rotation() for item in self.selected_items]
        new_rotations = [item.rotation() + 90 for item in self.selected_items]

        scene = self.selected_items[0].scene()

        command = RotateCommand(self.selected_items, old_rotations, new_rotations)
        push_command_to_scene(scene, command)

        if len(self.selected_items) == 1:
            self.rotation.setText(f"{self.selected_items[0].rotation()}")

    def _on_add_connection_clicked(self):
        if not self.selected_items or len(self.selected_items) != 1:
            return

        connectable = self.selected_items[0]
        dialog = AddConnectionPointDialog(connectable)
        result = dialog.exec()

        if result == QDialog.Accepted:
            data = dialog.get_connection_point_data()

            cp = ConnectionPoint(
                connectable=connectable,
                position=(data['position_x'], data['position_y']),
                medium=data['medium'],
                type_uri=data['type_uri']
            )

            command = AddConnectionPointCommand(cp)

            scene = connectable.scene()
            if scene and hasattr(scene.views()[0], 'command_history'):
                push_command_to_scene(scene, command)

    def _on_role_changed(self, index):
        push_role_change(self.role, self._role_items(), index)


def _ensure_option(combo: QComboBox, uri):
    """Add a value that is not in the fixed enumeration (e.g. a unit from an imported point list)."""
    if uri and combo.findData(str(uri)) == -1:
        combo.addItem(to_label(uri), userData=str(uri))


def make_role_combo(on_change) -> QComboBox:
    """s223:hasRole selector with a "(none)" entry that removes the role."""
    combo = QComboBox()
    combo.addItem("(none)", userData=None)
    for role_uri in enums.roles:
        combo.addItem(to_label(role_uri), userData=str(role_uri))
    combo.setToolTip("s223:hasRole – e.g. Role-Supply / Role-Return for a pipe, duct or connection point")
    combo.currentIndexChanged.connect(on_change)
    return combo


def show_role(combo: QComboBox, items):
    """Show the common role of the items (blank if they differ)."""
    roles = {getattr(item, 'role', None) for item in items}
    combo.blockSignals(True)
    if len(roles) == 1:
        role = roles.pop()
        _ensure_option(combo, role)
        combo.setCurrentIndex(combo.findData(str(role)) if role else 0)
    else:
        combo.setCurrentIndex(-1)
    combo.blockSignals(False)


def push_role_change(combo: QComboBox, items, index):
    """One undoable ChangeAttributeCommand for all items whose role differs from the chosen one."""
    if index < 0 or not items:
        return
    role_str = combo.itemData(index)
    role = rdflib.URIRef(role_str) if role_str else None
    targets = [item for item in items if getattr(item, 'role', None) != role]
    if targets and targets[0].scene() is not None:
        # pipes/ducts are drawn in a role color (library.connection_color): repaint them at once
        def repaint(item):
            if hasattr(item, 'update_path') and hasattr(item, 'route_points'):
                item.update_path()
            elif hasattr(item, 'port_color'):
                item.update_appearance()          # connection point (and its junction)
                if item.scene() is not None and getattr(item.scene(), 'pages', None) is not None:
                    item.scene().pages.element_changed(item.connectable)   # its ports on other pages
        push_command_to_scene(targets[0].scene(), ChangeAttributeCommand(targets, 'role', role, update_func=repaint))


class ExtraRolesRow(QWidget):
    """Further s223:hasRole values (`extra_roles`; the role combo above edits the primary `role`):
    one line per role with '✕', '+ Add role' offers the same list as the role combo. Roles not on
    every selected item are marked '(some)'. Every change is one undoable command."""

    def __init__(self, items_of):
        super().__init__()
        self.items_of = items_of            # () -> items that may carry roles
        self.setToolTip("Additional s223:hasRole values – 223P allows several roles per element "
                        "(e.g. Role-Heating and Role-Cooling for a reversible coil). The primary role "
                        "above decides the supply/return colors.")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.entries = QVBoxLayout()
        self.entries.setSpacing(1)
        layout.addLayout(self.entries)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.add_button = QToolButton()
        self.add_button.setText("+ Add role")
        self.add_button.setToolTip("Add a further s223:hasRole")
        self.add_button.setPopupMode(QToolButton.InstantPopup)
        self.add_menu = QMenu(self.add_button)
        self.add_menu.aboutToShow.connect(self._fill_menu)
        self.add_button.setMenu(self.add_menu)
        bottom.addWidget(self.add_button)
        layout.addLayout(bottom)
        self.rows = []      # (role, QLabel, remove button)

    def _items(self):
        return [i for i in self.items_of() if getattr(i, 'supports_role', True) and hasattr(i, 'extra_roles')]

    def refresh(self):
        items = self._items()
        while self.entries.count():
            widget = self.entries.takeAt(0).widget()
            if widget is not None:
                widget.deleteLater()
        self.rows = []
        roles = []
        for item in items:
            for role in item.extra_roles:
                if role not in roles and role != item.role:
                    roles.append(role)
        if not roles:
            self.entries.addWidget(QLabel(NONE_TEXT))
        for role in roles:
            on_all = all(role in item.extra_roles for item in items)
            line = QWidget()
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            label = QLabel(to_label(role) + ("" if on_all else "  (some)"))
            row.addWidget(label, 1)
            remove = QToolButton()
            remove.setText("✕")
            remove.setToolTip("Remove this role")
            remove.clicked.connect(lambda _=False, r=role: self.remove_role(r))
            row.addWidget(remove)
            self.entries.addWidget(line)
            self.rows.append((role, label, remove))
        self.add_button.setEnabled(bool(items))

    def _fill_menu(self):
        self.add_menu.clear()
        items = self._items()
        for role_uri in enums.roles:
            action = self.add_menu.addAction(to_label(role_uri))
            action.setEnabled(not all(role_uri == i.role or role_uri in i.extra_roles for i in items))
            action.triggered.connect(lambda _=False, r=role_uri: self.add_role(r))

    def _push(self, compound):
        items = self._items()
        if compound.commands and items and items[0].scene() is not None:
            push_command_to_scene(items[0].scene(), compound)
        self.refresh()

    def add_role(self, role):
        """Add `role` to every selected item that does not have it yet (primary or extra) – one undo step."""
        compound = CompoundCommand(f"Add role {to_label(role)}")
        for item in self._items():
            if role != item.role and role not in item.extra_roles:
                compound.add_command(ChangeAttributeCommand([item], 'extra_roles', list(item.extra_roles) + [role]))
        self._push(compound)

    def remove_role(self, role):
        compound = CompoundCommand(f"Remove role {to_label(role)}")
        for item in self._items():
            if role in item.extra_roles:
                compound.add_command(ChangeAttributeCommand(
                    [item], 'extra_roles', [r for r in item.extra_roles if r != role]))
        self._push(compound)


def _section_label(title: str, note: str = "") -> QLabel:
    """Spanning header row that separates the 223P / Brick / BACnet parts of a datapoint form."""
    text = f"<b>{title}</b>" + (f" <span style='color:gray'>({note})</span>" if note else "")
    label = QLabel(text)
    label.setStyleSheet("border-bottom: 1px solid #c8c8c8; padding-top: 6px;")
    return label


class PropertyProperties(BasePropertyPanel):

    def __init__(self):
        super().__init__()

        self.instance_uri = QLabel("No datapoint selected")

        # one node, three views: the identity line shows the rdf:types of the node
        self.identity = QLabel()
        self.identity.setWordWrap(True)
        self.identity.setToolTip("A datapoint is ONE RDF node: a 223P property, optionally also typed as a "
                                 "Brick point (extra rdf:type) and linked to a BACnet reference.")
        self.addRow(self.identity)
        self.addRow(_section_label("223P property", "s223:Property"))

        self.property_type = QComboBox()

        for p_type in Property.allowed_types:
            self.property_type.addItem(to_label(p_type), userData=str(p_type))
        self.property_type.currentIndexChanged.connect(self.on_property_type_changed)
        self._add_identity_rows(self.instance_uri, "rdf.type:", self.property_type)

        self.identifier = QLineEdit()
        self.identifier.setMaxLength(1)
        self.identifier.setToolTip("Letter shown in the datapoint tag on the canvas")
        self.identifier.editingFinished.connect(self.on_identifier_changed)
        self.addRow(QLabel("<b>Tag letter:</b>"), self.identifier)

        self.aspect = QComboBox()
        self.aspect.addItem("Select aspect", userData=None)
        for aspect_uri in enums.aspects:
            self.aspect.addItem(to_label(aspect_uri), userData=str(aspect_uri))
        self.aspect.currentIndexChanged.connect(self.on_aspect_changed)
        self.addRow(QLabel("<b>s223.hasAspect:</b>"), self.aspect)

        self.medium = QComboBox()
        self.medium.addItem("Select medium", userData=None)
        for medium_uri in medium_library:
            self.medium.addItem(to_label(medium_uri), userData=str(medium_uri))
        self.medium.currentIndexChanged.connect(self.on_medium_changed)
        self.addRow(QLabel("<b>s223.ofMedium:</b>"), self.medium)

        self.quantity_kind = QComboBox()
        self.quantity_kind.addItem("Select Quantity Kind", userData=None)
        for qk_uri in enums.quantity_kinds:
            self.quantity_kind.addItem(to_label(qk_uri), userData=str(qk_uri))
        self.quantity_kind.currentIndexChanged.connect(self.on_quantity_kind_changed)
        self.addRow(QLabel("<b>qudt.hasQuantityKind:</b>"), self.quantity_kind)

        self.unit = QComboBox()
        self.unit.addItem("Select Unit", userData=None)
        for unit_uri in enums.units:
            self.unit.addItem(to_label(unit_uri), userData=str(unit_uri))
        self.unit.currentIndexChanged.connect(self.on_unit_changed)
        self.addRow(QLabel("<b>qudt.hasUnit:</b>"), self.unit)

        # s223:hasEnumerationKind – same value set as the Add Datapoint types (enums.enumeration_kinds)
        self.enumeration_kind = QComboBox()
        self.enumeration_kind.addItem(NONE_TEXT, userData=None)
        for kind_uri in enums.enumeration_kinds:
            self.enumeration_kind.addItem(to_label(kind_uri), userData=str(kind_uri))
        self.enumeration_kind.setToolTip(
            "s223:hasEnumerationKind – the value set of an enumerable datapoint (e.g. Binary-OnOff). 223P: an "
            "EnumerableProperty (incl. enumerated observable/actuatable) needs exactly one; its value must be "
            "an instance of that kind. Editable for enumerable 223P classes only.")
        self.enumeration_kind.currentIndexChanged.connect(self.on_enumeration_kind_changed)
        self.addRow(QLabel("<b>s223.hasEnumerationKind:</b>"), self.enumeration_kind)

        self.delta_quantity = QCheckBox("value is a difference")
        self.delta_quantity.setToolTip(
            "Differential measurement, e.g. a pressure difference. 223P requires it exactly when the observing "
            "sensor has a reference location (s223:hasReferenceLocation); picking or clearing the reference "
            "location sets it. Only written for quantifiable properties.")
        self.delta_quantity.clicked.connect(self.on_delta_quantity_changed)
        self.addRow(QLabel("<b>qudt.isDeltaQuantity:</b>"), self.delta_quantity)

        self.value = QLineEdit()
        self.value.editingFinished.connect(self.on_value_changed)
        self.addRow(QLabel("<b>s223.hasValue:</b>"), self.value)

        self.internal_reference = RelationRow(
            "internal", lambda: self.selected_items,
            "Another datapoint this one stands for (s223:hasInternalReference), e.g. a zone temperature that "
            "is the temperature measured in one of its rooms. Not together with a value or a BACnet reference.")
        self.addRow(QLabel("<b>s223.hasInternalReference:</b>"), self.internal_reference)

        self.addRow(_section_label("Brick point", "extra rdf:type on the same node"))
        self.brick_class = BrickClassPicker()
        self.brick_class.classChosen.connect(self.on_brick_class_changed)
        self.addRow(QLabel("<b>rdf.type (Brick):</b>"), self.brick_class)
        self.brick_badge = BrickConsistencyLabel()
        self.fill_from_brick = QPushButton("Fill 223P fields from Brick class")
        self.fill_from_brick.setToolTip("Set 223P class, aspect, quantity kind, unit, medium and tag letter "
                                        "to match the Brick class (one undo step)")
        self.fill_from_brick.clicked.connect(self.on_fill_from_brick)
        badge_row = QWidget()
        badge_layout = QVBoxLayout(badge_row)
        badge_layout.setContentsMargins(0, 0, 0, 0)
        badge_layout.addWidget(self.brick_badge)
        badge_layout.addWidget(self.fill_from_brick)
        self.addRow("", badge_row)

        self.addRow(_section_label("BACnet reference", "s223: and ref:hasExternalReference"))
        self.external_reference = BacnetReferenceEditor()
        self.external_reference.changed.connect(self.on_external_reference_changed)
        self.addRow(QLabel("<b>s223.hasExternalReference:</b>"), self.external_reference)

        self._hide()

    def update_properties(self, selection: Selection):

        properties = selection.getProperty

        if not properties:
            self._hide()
            self.selected_items = []
            return

        self._show()
        self.selected_items = properties

        if len(properties) == 1:
            self.update_single_property(properties[0])
        else:
            self.update_multiple_properties(properties)

    def update_single_property(self, item: Property):

        self.instance_uri.setText(to_label(item.inst_uri))
        self.label.setText(item.label)
        self.label.setPlaceholderText("Enter label")
        self.comment.setText(item.comment)
        self.comment.setPlaceholderText("Enter comment")

        self.property_type.blockSignals(True)
        index = self.property_type.findData(str(item.property_type))
        self.property_type.setCurrentIndex(index if index != -1 else 0)
        self.property_type.setEnabled(True)
        self.property_type.blockSignals(False)

        self.identifier.setText(item.identifier)
        self.identifier.setEnabled(True)

        self.aspect.blockSignals(True)
        index = self.aspect.findData(str(item.aspect))
        self.aspect.setCurrentIndex(index if index != -1 else 0)
        self.aspect.setEnabled(True)
        self.aspect.blockSignals(False)

        self.medium.blockSignals(True)
        index = self.medium.findData(str(item.medium))
        self.medium.setCurrentIndex(index if index != -1 else 0)
        self.medium.setEnabled(True)
        self.medium.blockSignals(False)

        self.unit.blockSignals(True)
        _ensure_option(self.unit, item.unit)
        index = self.unit.findData(str(item.unit))
        self.unit.setCurrentIndex(index if index != -1 else 0)
        self.unit.setEnabled(True)
        self.unit.blockSignals(False)

        self.quantity_kind.blockSignals(True)
        _ensure_option(self.quantity_kind, item.quantity_kind)
        index = self.quantity_kind.findData(str(item.quantity_kind))
        self.quantity_kind.setCurrentIndex(index if index != -1 else 0)
        self.quantity_kind.setEnabled(True)
        self.quantity_kind.blockSignals(False)

        self._refresh_brick()
        self.external_reference.set_reference(item.external_reference)
        self.internal_reference.refresh()
        self._refresh_delta()
        self._refresh_enumeration_kind()
        self.value.setText(str(item.value))
        self.value.setEnabled(True)

    def update_multiple_properties(self, items: Selection):

        self.instance_uri.setText("Multiselection")
        self.label.setText("")
        self.label.setPlaceholderText("Multiselection")
        self.comment.setText("")
        self.comment.setPlaceholderText("Multiselection")

        self.property_type.blockSignals(True)
        self.property_type.setCurrentIndex(-1)
        self.property_type.setEnabled(True)
        self.property_type.blockSignals(False)

        self.identifier.setText("")
        self.identifier.setPlaceholderText("Multi")
        self.identifier.setEnabled(True)

        self.aspect.blockSignals(True)
        self.aspect.setCurrentIndex(-1)
        self.aspect.setEnabled(True)
        self.aspect.blockSignals(False)

        self.medium.blockSignals(True)
        self.medium.setCurrentIndex(-1)
        self.medium.setEnabled(True)
        self.medium.blockSignals(False)

        self.unit.blockSignals(True)
        self.unit.setCurrentIndex(-1)
        self.unit.setEnabled(True)
        self.unit.blockSignals(False)

        self.quantity_kind.blockSignals(True)
        self.quantity_kind.setCurrentIndex(-1)
        self.quantity_kind.setEnabled(True)
        self.quantity_kind.blockSignals(False)

        self._refresh_brick()
        self.external_reference.set_reference(
            None, enabled=False, placeholder="Multiselection: edit references one at a time")
        self.internal_reference.refresh()
        self._refresh_delta()
        self._refresh_enumeration_kind()
        self.value.setText("")
        self.value.setPlaceholderText("Multiselection")
        self.value.setEnabled(True)

    def on_unit_changed(self, index):
        if not self.selected_items:
            return
        new_unit = self.unit.itemData(index)
        scene = self.selected_items[0].scene()
        command = ChangeAttributeCommand(self.selected_items, 'unit', rdflib.URIRef(new_unit))
        push_command_to_scene(scene, command)

    def on_quantity_kind_changed(self, index):
        if not self.selected_items:
            return
        new_qk = self.quantity_kind.itemData(index)
        scene = self.selected_items[0].scene()
        command = ChangeAttributeCommand(self.selected_items, 'quantity_kind', rdflib.URIRef(new_qk))
        push_command_to_scene(scene, command)
        self._refresh_brick()

    def on_property_type_changed(self, index):

        if not self.selected_items:
            return
        new_type = self.property_type.itemData(index)

        if new_type is None:
            return
        scene = self.selected_items[0].scene()
        command = ChangeAttributeCommand(self.selected_items, 'property_type', rdflib.URIRef(new_type))
        push_command_to_scene(scene, command)
        self._refresh_brick()
        self._refresh_delta()
        self._refresh_enumeration_kind()

    ENUMERABLE_TYPES = (S223.EnumerableProperty, S223.EnumeratedObservableProperty, S223.EnumeratedActuatableProperty)

    def _refresh_enumeration_kind(self):
        """Common kind of the selection (blank if mixed); enabled for enumerable 223P classes, or to clear
        a kind that a non-enumerable datapoint carries."""
        items = self.selected_items
        kinds = {getattr(i, 'enumeration_kind', None) for i in items}
        combo = self.enumeration_kind
        combo.blockSignals(True)
        if len(kinds) == 1:
            kind = next(iter(kinds))
            _ensure_option(combo, kind)            # e.g. a BACtwin multi-state kind
            combo.setCurrentIndex(combo.findData(str(kind)) if kind is not None else 0)
        else:
            combo.setCurrentIndex(-1)
        combo.setEnabled(bool(items) and (all(i.property_type in self.ENUMERABLE_TYPES for i in items)
                                          or any(k is not None for k in kinds)))
        combo.blockSignals(False)

    def on_enumeration_kind_changed(self, index):
        if not self.selected_items or index < 0:
            return
        data = self.enumeration_kind.itemData(index)
        kind = rdflib.URIRef(data) if data else None
        targets = [i for i in self.selected_items if getattr(i, 'enumeration_kind', None) != kind]
        if targets and targets[0].scene() is not None:
            push_command_to_scene(targets[0].scene(), ChangeAttributeCommand(targets, 'enumeration_kind', kind))

    def on_identifier_changed(self):
        if not self.selected_items: return
        new_id = self.identifier.text()[:1] or "P"
        scene = self.selected_items[0].scene()

        command = ChangeAttributeCommand(self.selected_items, 'identifier', new_id,
                                         update_func=lambda item: item.update())
        push_command_to_scene(scene, command)

        if len(self.selected_items) == 1:
            self.identifier.setText(new_id)

    def on_aspect_changed(self, index):
        if not self.selected_items: return
        new_aspect = self.aspect.itemData(index)
        scene = self.selected_items[0].scene()
        command = ChangeAttributeCommand(self.selected_items, 'aspect', new_aspect)
        push_command_to_scene(scene, command)
        self._refresh_brick()

    def on_medium_changed(self, index):
        if not self.selected_items: return
        new_medium = self.medium.itemData(index)
        scene = self.selected_items[0].scene()
        command = ChangeAttributeCommand(self.selected_items, 'medium', new_medium)
        push_command_to_scene(scene, command)
        self._refresh_brick()

    def on_external_reference_changed(self, new_ref):
        if len(self.selected_items) != 1:
            return
        scene = self.selected_items[0].scene()
        command = ChangeAttributeCommand(self.selected_items, 'external_reference', new_ref)
        push_command_to_scene(scene, command)
        self._refresh_badge()

    def on_brick_class_changed(self, brick_class):
        if not self.selected_items: return
        scene = self.selected_items[0].scene()
        push_command_to_scene(scene, ChangeAttributeCommand(self.selected_items, 'brick_class', brick_class))
        self._refresh_badge()     # not the picker: we are inside its activated signal

    def on_fill_from_brick(self):
        """223P fields of every selected datapoint from its Brick class – one undo step."""
        from open223Builder.core.datapoint_presets import fields_from_brick
        items = [i for i in self.selected_items if i.brick_class is not None]
        if not items:
            return
        compound = CompoundCommand("Fill 223P fields from Brick class")
        for item in items:
            fields = fields_from_brick(item.brick_class, item.medium)
            for attr in ('property_type', 'aspect', 'quantity_kind', 'unit', 'medium', 'identifier'):
                value = fields.get(attr)
                if attr == 'aspect' and value is None and item.aspect is not None \
                        and str(item.aspect).endswith(("Setpoint", "Alarm")):
                    value = None          # drop an aspect that only belonged to the old kind
                elif value is None:
                    continue
                if (str(getattr(item, attr)) if getattr(item, attr) is not None else None) != \
                        (str(value) if value is not None else None):
                    compound.add_command(ChangeAttributeCommand(
                        [item], attr, value, update_func=lambda i: i.update()))
        if compound.commands:
            push_command_to_scene(items[0].scene(), compound)
        if len(self.selected_items) == 1:
            self.update_single_property(self.selected_items[0])
        else:
            self._refresh_brick()

    def _refresh_brick(self):
        """Refill the Brick class list; the filter follows type, aspect, quantity kind and medium."""
        items = self.selected_items
        if not items:
            return
        first = items[0]

        def common(attr):
            values = {str(getattr(i, attr)) if getattr(i, attr) else None for i in items}
            return values.pop() if len(values) == 1 else None

        classes = {i.brick_class for i in items}
        fields = dict(property_type=common('property_type'), aspect=common('aspect'),
                      quantity_kind=common('quantity_kind'), medium=common('medium'))
        current = first.brick_class if len(classes) == 1 else None
        self.brick_class.set_state(current=current, mixed=len(classes) > 1, **fields)
        self._refresh_badge()

    def _refresh_badge(self):
        """Consistency badge, identity line and the Fill button (after any 223P or Brick change)."""
        items = self.selected_items
        if not items:
            return
        first = items[0]

        def common(attr):
            values = {str(getattr(i, attr)) if getattr(i, attr) else None for i in items}
            return values.pop() if len(values) == 1 else None

        classes = {i.brick_class for i in items}
        fields = dict(property_type=common('property_type'), aspect=common('aspect'),
                      quantity_kind=common('quantity_kind'), medium=common('medium'))
        current = first.brick_class if len(classes) == 1 else None
        self.brick_badge.show_state(current, mixed=len(classes) > 1, **fields)
        self.fill_from_brick.setEnabled(any(i.brick_class is not None for i in items))
        if len(items) == 1:
            self.identity.setText(identity_text(first.inst_uri, first.property_type, first.brick_class,
                                                first.external_reference is not None))
        else:
            self.identity.setText(f"<span style='color:gray'>{len(items)} datapoints</span>")

    def _refresh_delta(self):
        """Checkbox: checked / partially checked (mixed); enabled for quantifiable properties only."""
        items = self.selected_items
        quantifiable = bool(items) and all("Quantifiable" in str(i.property_type) for i in items)
        values = {bool(i.delta_quantity) for i in items}
        self.delta_quantity.blockSignals(True)
        self.delta_quantity.setTristate(len(values) > 1)
        self.delta_quantity.setCheckState(Qt.PartiallyChecked if len(values) > 1 else
                                          Qt.Checked if values == {True} else Qt.Unchecked)
        self.delta_quantity.setEnabled(quantifiable)
        self.delta_quantity.blockSignals(False)

    def on_delta_quantity_changed(self, checked: bool):
        items = [i for i in self.selected_items if "Quantifiable" in str(i.property_type)]
        if not items:
            return
        self.delta_quantity.setTristate(False)
        push_command_to_scene(items[0].scene(), ChangeAttributeCommand(items, 'delta_quantity', bool(checked)))

    def on_value_changed(self):
        if not self.selected_items: return
        new_val = self.value.text()
        scene = self.selected_items[0].scene()
        command = ChangeAttributeCommand(self.selected_items, 'value', new_val)
        push_command_to_scene(scene, command)


class DomainSpaceProperties(BasePropertyPanel):
    def __init__(self):
        super().__init__()

        self.instance_uri = QLabel("No domain space selected")
        self.type_uri = QLabel("s223:DomainSpace")
        self._add_identity_rows(self.instance_uri, "rdf.type:", self.type_uri)

        self.domain = QComboBox()
        self.domain.addItem("Please select domain", userData=None)
        for domain_uri in enums.domains:
            self.domain.addItem(to_label(domain_uri), userData=str(domain_uri))
        self.domain.currentIndexChanged.connect(self._on_domain_changed)
        self.addRow(QLabel("<b>s223.hasDomain:</b>"), self.domain)

        self.room = LinkRow("Rooms…", self._on_edit_rooms)
        self.room.setToolTip("PhysicalSpaces that enclose this DomainSpace (s223:encloses). "
                             "223P allows several, e.g. one HVAC space over an open-plan area.")
        self.addRow(QLabel("<b>^s223.encloses:</b>"), self.room)

        self.width_spin = QDoubleSpinBox()
        self.width_spin.setRange(DomainSpace.MIN_SIZE, 5000)
        self.width_spin.setSingleStep(10)
        self.width_spin.setDecimals(0)
        self.width_spin.valueChanged.connect(self._on_size_changed)
        self.addRow(QLabel("<b>Width:</b>"), self.width_spin)

        self.height_spin = QDoubleSpinBox()
        self.height_spin.setRange(DomainSpace.MIN_SIZE, 5000)
        self.height_spin.setSingleStep(10)
        self.height_spin.setDecimals(0)
        self.height_spin.valueChanged.connect(self._on_size_changed)
        self.addRow(QLabel("<b>Height:</b>"), self.height_spin)

        self._hide()

    def _update_room(self, items):
        scene = items[0].scene()
        if scene is None:
            return
        room_sets = [set(relations.enclosing_rooms(i, scene)) for i in items]
        common = set.intersection(*room_sets) if room_sets else set()
        text = _names(common)
        if any(r != common for r in room_sets):
            text = (text + " + different per space") if common else MIXED_TEXT
        self.room.set(text, True)

    def _on_edit_rooms(self):
        """Checkable list of all rooms; ticking/unticking adds/removes s223:encloses for the selection."""
        if not self.selected_items:
            return
        scene = self.selected_items[0].scene()
        menu = QMenu(self.room)
        for room in sorted(relations.physical_spaces(scene), key=relations.display_name):
            action = menu.addAction(relations.display_name(room) + ("" if room.isVisible() else "  (tree only)"))
            action.setCheckable(True)
            action.setChecked(all(room in relations.enclosing_rooms(ds, scene) for ds in self.selected_items))
            action.setData(room)
        if menu.isEmpty():
            menu.addAction("No PhysicalSpace in the model").setEnabled(False)
        chosen = menu.exec(self.room.button.mapToGlobal(self.room.button.rect().bottomLeft()))
        if chosen is None or chosen.data() is None:
            return
        room = chosen.data()
        if chosen.isChecked():
            command = relations.add_room_command(self.selected_items, room, scene)
        else:
            command = relations.remove_room_command(self.selected_items, room)
        if command is not None:
            push_command_to_scene(scene, command)
        self._update_room(list(self.selected_items))

    def update_properties(self, selection: Selection):
        domain_spaces = selection.getDomainSpace

        if not domain_spaces:
            self._hide()
            self.selected_items = []
            return

        self._show()
        self.selected_items = domain_spaces

        if len(domain_spaces) == 1:
            self.update_single_domain_space(domain_spaces[0])
        else:
            self.update_multiple_domain_spaces(domain_spaces)

    def update_single_domain_space(self, item: DomainSpace):
        self.instance_uri.setText(to_label(item.inst_uri))
        self.label.setText(item.label)
        self.label.setPlaceholderText("Enter label")

        self.width_spin.blockSignals(True)
        self.width_spin.setValue(item.width)
        self.width_spin.setEnabled(True)
        self.width_spin.blockSignals(False)

        self.height_spin.blockSignals(True)
        self.height_spin.setValue(item.height)
        self.height_spin.setEnabled(True)
        self.height_spin.blockSignals(False)

        self.domain.blockSignals(True)
        domain_str = str(item.domain) if item.domain else None
        index = self.domain.findData(domain_str)
        self.domain.setCurrentIndex(index if index != -1 else 0)
        self.domain.setEnabled(True)
        self.domain.blockSignals(False)
        self._update_room([item])

    def update_multiple_domain_spaces(self, items):
        self.instance_uri.setText("Multiselection")
        self.label.setText("")
        self.label.setPlaceholderText("Multiselection")

        self.width_spin.blockSignals(True)
        self.width_spin.setValue(0)
        self.width_spin.setEnabled(False)
        self.width_spin.blockSignals(False)

        self.height_spin.blockSignals(True)
        self.height_spin.setValue(0)
        self.height_spin.setEnabled(False)
        self.height_spin.blockSignals(False)

        self.domain.blockSignals(True)
        self.domain.setCurrentIndex(-1)
        self.domain.setEnabled(True)
        self.domain.blockSignals(False)
        self._update_room(list(items))

    def _on_size_changed(self):

        if not self.selected_items or len(self.selected_items) != 1:
            return

        item = self.selected_items[0]
        new_width = self.width_spin.value()
        new_height = self.height_spin.value()

        if new_width == item.width and new_height == item.height:
            return

        scene = item.scene()
        if scene:
            old_size = (item.width, item.height)
            new_size = (new_width, new_height)

            command = ResizeCommand(item, old_size, new_size)
            push_command_to_scene(scene, command)

    def _on_domain_changed(self, index):
        if not self.selected_items:
            return

        domain_str = self.domain.itemData(index)
        new_domain = rdflib.URIRef(domain_str) if domain_str else None

        scene = self.selected_items[0].scene()
        if scene:
            command = ChangeAttributeCommand(self.selected_items, 'domain', new_domain)
            push_command_to_scene(scene, command)


class ConnectionProperties(BasePropertyPanel):
    def __init__(self):
        super().__init__()

        self.instance_uri = QLabel("No entity selected")

        self.type_uri = QComboBox()
        for connection_uri in connection_library:
            self.type_uri.addItem(to_label(connection_uri), userData=str(connection_uri))
        self.type_uri.currentIndexChanged.connect(self.on_type_uri_changed)
        self._add_identity_rows(self.instance_uri, "rdf.type:", self.type_uri)

        self.medium = QComboBox()
        for medium_uri in medium_library:
            self.medium.addItem(to_label(medium_uri), userData=str(medium_uri))
        self.medium.currentIndexChanged.connect(self.on_medium_changed)
        self.addRow(QLabel("<b>s223.hasMedium:</b>"), self.medium)

        self.role = make_role_combo(lambda i: push_role_change(self.role, self.selected_items, i))
        self.addRow(QLabel("<b>s223.hasRole:</b>"), self.role)
        self.extra_roles = ExtraRolesRow(lambda: self.selected_items)
        self.addRow(QLabel("<b>s223.hasRole (additional):</b>"), self.extra_roles)

        self.source_uri = QLabel("No entity selected")
        self.addRow(QLabel("<b>s223.connectsAt:</b>"), self.source_uri)

        self.target_uri = QLabel("No entity selected")
        self.addRow(QLabel("<b>s223.connectsAt:</b>"), self.target_uri)

        self.add_property_button = QPushButton("Add Datapoint…")
        self.add_property_button.setToolTip("Datapoint of the pipe/duct itself (s223:hasProperty on the "
                                            "connection). Right-click the pipe to attach it at a point.")
        self.add_property_button.clicked.connect(self._on_add_property_clicked)
        self.addRow("", self.add_property_button)

        self._hide()

    def _on_add_property_clicked(self):
        if len(self.selected_items) != 1:
            return
        connection = self.selected_items[0]
        dialog = AddDatapointDialog(connection)
        if dialog.exec() == QDialog.Accepted:
            data = dialog.get_property_data()
            data['position_x'], data['position_y'] = 20, -20
            push_command_to_scene(connection.scene(), AddPropertyCommand(connection, data))

    def update_properties(self, selection: Selection):
        if selection.isEmpty or not selection.onlyConnection:
            self._hide()
            return

        self._show()
        self.selected_items = selection.getConnection

        if len(self.selected_items) == 1:
            self.update_single_connection(self.selected_items[0])
        else:
            self.update_multiple_connections(self.selected_items)

    def on_type_uri_changed(self, index):
        if not Selection(self.selected_items).onlyConnection:
            return

        new_type_uri_str = self.type_uri.itemData(index)
        if new_type_uri_str is None:
            return

        new_type_uri = rdflib.URIRef(new_type_uri_str)

        scene = self.selected_items[0].scene()
        if scene and hasattr(scene.views()[0], 'command_history'):
            command = ChangeConnectionTypeCommand(self.selected_items, new_type_uri)
            push_command_to_scene(scene, command)

    def on_medium_changed(self, index):
        if not Selection(self.selected_items).onlyConnection:
            return

        new_medium_str = self.medium.itemData(index)
        if new_medium_str is None:
            return

        new_medium = rdflib.URIRef(new_medium_str)

        scene = self.selected_items[0].scene()
        if scene and hasattr(scene.views()[0], 'command_history'):
            command = ChangeConnectionMediumCommand(self.selected_items, new_medium)
            push_command_to_scene(scene, command)

    def update_single_connection(self, connection: Connection):
        self.instance_uri.setText(to_label(connection.inst_uri))

        # refreshing the form must not fire on_medium_changed / on_type_uri_changed (would push commands)
        medium_index = self.medium.findData(str(connection.source.medium))
        if medium_index != -1:
            self.medium.blockSignals(True)
            self.medium.setCurrentIndex(medium_index)
            self.medium.blockSignals(False)

        type_uri_index = self.type_uri.findData(str(connection.type_uri))
        if type_uri_index != -1:
            self.type_uri.blockSignals(True)
            self.type_uri.setCurrentIndex(type_uri_index)
            self.type_uri.blockSignals(False)

        self.source_uri.setText(to_label(connection.source.inst_uri))
        self.target_uri.setText(to_label(connection.target.inst_uri))
        show_role(self.role, [connection])
        self.extra_roles.refresh()

    def update_multiple_connections(self, connections):
        self.instance_uri.setText("Multiselection")
        self.source_uri.setText("Multiselection")
        self.target_uri.setText("Multiselection")

        self.type_uri.blockSignals(True)
        self.type_uri.setCurrentIndex(-1)
        self.type_uri.blockSignals(False)

        self.medium.blockSignals(True)
        self.medium.setCurrentIndex(-1)
        self.medium.blockSignals(False)

        show_role(self.role, connections)
        self.extra_roles.refresh()


class ConnectionPointProperties(BasePropertyPanel):

    def __init__(self):
        super().__init__()

        self.instance_uri = QLabel("No entity selected")

        self.type_uri = QComboBox()
        for connection in connection_point_library:
            self.type_uri.addItem(to_label(connection), userData=str(connection))
        self.type_uri.currentIndexChanged.connect(self.on_type_uri_changed)
        self._add_identity_rows(self.instance_uri, "rdf.type:", self.type_uri)

        self.medium = QComboBox()
        for medium_uri in medium_library:
            self.medium.addItem(to_label(medium_uri), userData=str(medium_uri))
        self.medium.currentIndexChanged.connect(self.on_medium_changed)
        self.addRow(QLabel("<b>s223.hasMedium:</b>"), self.medium)

        self.role = make_role_combo(lambda i: push_role_change(self.role, self.selected_items, i))
        self.addRow(QLabel("<b>s223.hasRole:</b>"), self.role)
        self.extra_roles = ExtraRolesRow(lambda: self.selected_items)
        self.addRow(QLabel("<b>s223.hasRole (additional):</b>"), self.extra_roles)

        self.connected_to = QLabel("No entity selected")
        self.addRow(QLabel("<b>s223.connectsThrough:</b>"), self.connected_to)

        self.maps_to = LinkRow("Remove", self._on_clear_maps_to)
        self.maps_to.setToolTip("Connection point of the containing equipment this one stands for (s223:mapsTo). "
                                "Set it inside the container by dragging to a port on the frame.")
        self.addRow(QLabel("<b>s223.mapsTo:</b>"), self.maps_to)

        # s223:pairedConnectionPoint (symmetric): inlet/outlet of the same flow path through the equipment
        self.paired = QComboBox()
        self.paired.setToolTip("Paired connection point (s223:pairedConnectionPoint, symmetric): the inlet/outlet "
                               "of the same flow path through this equipment, e.g. the two air streams of a heat "
                               "exchanger. Offered: connection points of the same equipment with a fitting type "
                               "(inlet ↔ outlet, bidirectional ↔ any) and medium. Setting it also unpairs the old "
                               "partners.")
        self.paired.currentIndexChanged.connect(self._on_paired_changed)
        self.addRow(QLabel("<b>s223.pairedConnectionPoint:</b>"), self.paired)

        self.placement = PortPlacementEditor()
        self.placement.setToolTip("Or Shift+drag the connection point on the canvas (snaps to the grid "
                                  "and to the border of its element)")
        self.placement.changed.connect(self.on_position_changed)
        self.addRow(QLabel("<b>Position:</b>"), self.placement)

        self.add_property_button = QPushButton("Add Datapoint…")
        self.add_property_button.clicked.connect(self._on_add_property_clicked)
        self.addRow("", self.add_property_button)

        self._hide()

    @staticmethod
    def _point_text(cp) -> str:
        medium = f" · {to_label(cp.medium)}" if cp.medium is not None else ""
        name = cp.label or to_label(cp.type_uri)
        return f"{name}{medium}" if cp.label else f"{name}{medium}  ({to_label(cp.inst_uri)})"

    def _update_paired(self, items):
        """Single selection: '— none —' + pairing candidates (relations.pairing_candidates); else disabled."""
        self.paired.blockSignals(True)
        self.paired.clear()
        if len(items) != 1:
            self.paired.addItem("Multiselection", "mixed")
            self.paired.setEnabled(False)
        else:
            cp = items[0]
            self.paired.addItem(NONE_TEXT, None)
            for other in relations.pairing_candidates(cp):
                self.paired.addItem(self._point_text(other), other)
            index = next((i for i in range(self.paired.count()) if self.paired.itemData(i) is cp.paired_with), 0)
            self.paired.setCurrentIndex(index)
            self.paired.setEnabled(True)
        self.paired.blockSignals(False)

    def _on_paired_changed(self, index):
        if len(self.selected_items) != 1 or index < 0:
            return
        partner = self.paired.itemData(index)
        if isinstance(partner, str):
            return
        cp = self.selected_items[0]
        command = relations.set_pairing_command(cp, partner)
        if command is not None and cp.scene() is not None:
            push_command_to_scene(cp.scene(), command)

    def _on_clear_maps_to(self):
        for point in list(self.selected_items):
            if point.maps_to is not None:
                point.map_to(None)
        if len(self.selected_items) == 1:
            self.update_single_point(self.selected_items[0])

    def update_properties(self, selection: Selection):
        connection_points_selection = selection.getConnectionPoint

        if connection_points_selection.isEmpty:
            self._hide()

            self.add_property_button.hide()

            self.selected_items = []
            return

        self._show()

        self.add_property_button.show()

        self.selected_items = connection_points_selection

        if len(self.selected_items) == 1:
            self.update_single_point(self.selected_items[0])
        else:
            self.update_multiple_points(self.selected_items)

    def update_single_point(self, item: ConnectionPoint):
        self.instance_uri.setText(to_label(item.inst_uri))
        self.label.setText(item.label)
        self.comment.setText(item.comment)

        index = self.type_uri.findData(str(item.type_uri))
        self.type_uri.blockSignals(True)
        self.type_uri.setCurrentIndex(index if index != -1 else 0)
        self.type_uri.blockSignals(False)

        self.medium.blockSignals(True)
        if item.medium is None:
            self.medium.setCurrentIndex(0)
        else:
            index = self.medium.findData(str(item.medium))
            self.medium.setCurrentIndex(index if index != -1 else 0)
        self.medium.blockSignals(False)

        show_role(self.role, [item])
        self.extra_roles.refresh()
        self._update_paired([item])

        self.placement.set_position(item.relative_x, item.relative_y)
        self.placement.setDisabled(False)

        has_connection = item.connected_to is not None
        self.type_uri.setDisabled(has_connection)
        self.medium.setDisabled(has_connection)

        if has_connection:
            self.connected_to.setText(to_label(item.connected_to.inst_uri))
        else:
            self.connected_to.setText("No connection")

        target = item.maps_to if item.maps_to is not None and item.maps_to.scene() is not None else None
        if target is not None:
            self.maps_to.set(f"{relations.display_name(target.connectable)} · "
                             f"{target.label or to_label(target.type_uri)}", True)
        else:
            self.maps_to.set("", False)

        self.add_property_button.setEnabled(True)

    def update_multiple_points(self, connection_points):
        self.instance_uri.setText("Multiselection")
        self.label.setText("")
        self.label.setPlaceholderText("Multiselection")
        self.comment.setText("")
        self.comment.setPlaceholderText("Multiselection")

        self.type_uri.blockSignals(True)
        self.type_uri.setCurrentIndex(-1)
        self.type_uri.blockSignals(False)
        self.type_uri.setDisabled(False)

        self.medium.blockSignals(True)
        self.medium.setCurrentIndex(-1)
        self.medium.blockSignals(False)
        self.medium.setDisabled(False)

        show_role(self.role, connection_points)
        self.extra_roles.refresh()
        self._update_paired(list(connection_points))

        self.placement.setDisabled(True)

        self.connected_to.setText("N/A")
        self.maps_to.set("Multiselection", any(p.maps_to is not None for p in connection_points))

        self.add_property_button.setEnabled(False)

    def _on_add_property_clicked(self):

        if not self.selected_items or len(self.selected_items) != 1:
            return

        connection_point = self.selected_items[0]

        dialog = AddDatapointDialog(connection_point)
        result = dialog.exec()

        if result == QDialog.Accepted:
            property_data = dialog.get_property_data()

            command = AddPropertyCommand(connection_point, property_data)
            scene = connection_point.scene()
            push_command_to_scene(scene, command)

    def on_type_uri_changed(self, index):
        if not self.selected_items:
            return

        type_uri_str = self.type_uri.itemData(index)
        if type_uri_str is None:
            return

        type_uri = rdflib.URIRef(type_uri_str)

        scene = self.selected_items[0].scene()
        if scene and hasattr(scene.views()[0], 'command_history'):
            class ChangeConnectionPointTypeCommand(Command):
                def __init__(self, points, new_type_uri):
                    self.points = [p for p in points if p.connected_to is None]
                    self.new_type_uri = new_type_uri
                    self.old_type_uris = [p.type_uri for p in self.points]

                def _execute(self):
                    for point in self.points:
                        point.type_uri = self.new_type_uri

                def _undo(self):
                    for i, point in enumerate(self.points):
                        point.type_uri = self.old_type_uris[i]

            command = ChangeConnectionPointTypeCommand(self.selected_items, type_uri)
            push_command_to_scene(scene, command)

    def on_medium_changed(self, index):
        if not self.selected_items:
            return

        medium_str = self.medium.itemData(index)
        if medium_str is None:
            return

        medium = rdflib.URIRef(medium_str)

        scene = self.selected_items[0].scene()
        if scene and hasattr(scene.views()[0], 'command_history'):
            class ChangeConnectionPointMediumCommand(Command):
                def __init__(self, points, new_medium):
                    self.points = [p for p in points if p.connected_to is None]
                    self.new_medium = new_medium
                    self.old_media = [p.medium for p in self.points]

                def _execute(self):
                    for point in self.points:
                        point.medium = self.new_medium

                def _undo(self):
                    for i, point in enumerate(self.points):
                        point.medium = self.old_media[i]

            command = ChangeConnectionPointMediumCommand(self.selected_items, medium)
            push_command_to_scene(scene, command)

    def on_position_changed(self, position):
        if not self.selected_items or len(self.selected_items) != 1:
            return
        item = self.selected_items[0]
        if tuple(position) == (item.relative_x, item.relative_y) or item.scene() is None:
            return
        push_command_to_scene(item.scene(), MovePortCommand(item, position))


class SystemProperties(BasePropertyPanel):
    def __init__(self):
        super().__init__()

        self.instance_uri = QLabel("No system selected")
        self.type_uri = QLabel("s223:System")
        self._add_identity_rows(self.instance_uri, "rdf.type:", self.type_uri)

        # s223:hasRole exists for System, not for Zone (ZoneItem is a SystemItem here): row hidden for zones
        self.role = make_role_combo(lambda i: push_role_change(self.role, self.selected_items, i))
        self.role_label = QLabel("<b>s223.hasRole:</b>")
        self.addRow(self.role_label, self.role)
        self.extra_roles = ExtraRolesRow(lambda: self.selected_items)
        self.extra_roles_label = QLabel("<b>s223.hasRole (additional):</b>")
        self.addRow(self.extra_roles_label, self.extra_roles)

        self.member_count = QLabel("0")
        self.addRow(QLabel("<b>s223.hasMember:</b>"), self.member_count)

        self._hide()

    def _show_role_row(self, items):
        visible = not any(isinstance(item, ZoneItem) for item in items)
        self.role_label.setVisible(visible)
        self.role.setVisible(visible)
        self.extra_roles_label.setVisible(visible)
        self.extra_roles.setVisible(visible)
        if visible:
            show_role(self.role, items)
            self.extra_roles.refresh()

    def update_properties(self, selection: Selection):
        if selection.isEmpty or not all(isinstance(item, SystemItem) for item in selection):
            self._hide()
            self.selected_items = []
            return

        self._show()
        self.selected_items = selection

        if len(selection) == 1:
            self.update_single_system(selection[0])
        else:
            self.update_multiple_systems(selection)

    def update_single_system(self, item: SystemItem):
        self.instance_uri.setText(to_label(item.inst_uri))
        self.label.setText(item.label)
        self.label.setPlaceholderText("Enter label")
        self.member_count.setText(str(len(item.members)))
        self._show_role_row([item])

    def update_multiple_systems(self, items: Selection):
        self.instance_uri.setText("Multiselection")
        self.label.setText("")
        self.label.setPlaceholderText("Multiselection")
        self.member_count.setText("Multiselection")
        self._show_role_row(list(items))


class PhysicalSpaceProperties(BasePropertyPanel):
    def __init__(self):
        super().__init__()

        self.instance_uri = QLabel("No physical space selected")
        self.type_uri = QLabel("s223:PhysicalSpace")
        self._add_identity_rows(self.instance_uri, "rdf.type:", self.type_uri)

        self.contained = QLabel(NONE_TEXT)
        self.contained.setWordWrap(True)
        self.addRow(QLabel("<b>s223.contains:</b>"), self.contained)

        # reverse lookup of s223:contains (223P defines no inverse), never written as a triple
        self.container = QComboBox()
        self.container.setToolTip("PhysicalSpace that contains this one, e.g. the floor of a room "
                                  "(reverse of s223:contains; 223P defines no inverse relation)")
        self.container.currentIndexChanged.connect(self._on_container_changed)
        self.addRow(QLabel("<b>^s223.contains:</b>"), self.container)

        self.enclosed = QLabel(NONE_TEXT)
        self.enclosed.setWordWrap(True)
        self.addRow(QLabel("<b>s223.encloses:</b>"), self.enclosed)

        self.located = QLabel(NONE_TEXT)
        self.located.setWordWrap(True)
        self.addRow(QLabel("<b>^s223.hasPhysicalLocation:</b>"), self.located)

        self.quantities = QLabel(NONE_TEXT)
        self.quantities.setWordWrap(True)
        self.quantities.setToolTip("s223:QuantifiableProperty with a value (e.g. imported from IFC)")
        self.addRow(QLabel("<b>s223.hasProperty:</b>"), self.quantities)

        self.width_spin = QDoubleSpinBox()
        self.width_spin.setRange(PhysicalSpace.MIN_SIZE, 5000)
        self.width_spin.setSingleStep(10)
        self.width_spin.setDecimals(0)
        self.width_spin.valueChanged.connect(self._on_size_changed)
        self.addRow(QLabel("<b>Width:</b>"), self.width_spin)

        self.height_spin = QDoubleSpinBox()
        self.height_spin.setRange(PhysicalSpace.MIN_SIZE, 5000)
        self.height_spin.setSingleStep(10)
        self.height_spin.setDecimals(0)
        self.height_spin.valueChanged.connect(self._on_size_changed)
        self.addRow(QLabel("<b>Height:</b>"), self.height_spin)

        self.domain_spaces_btn = QPushButton("Add Domain Spaces…")
        self.domain_spaces_btn.clicked.connect(self._on_add_domain_spaces)
        self.addRow("", self.domain_spaces_btn)

        self.tree_btn = QPushButton("Show in Space Tree")
        self.tree_btn.clicked.connect(self._on_show_in_tree)
        self.addRow("", self.tree_btn)

        # No s223:hasRole here: 223P defines roles for Equipment, Connection, ConnectionPoint and System only.

        self._hide()

    def _update_relations(self, items):
        scene = items[0].scene()
        if scene is None:
            return
        excluded = set(items)
        for item in items:
            excluded.update(relations.descendants(item, scene))
        options = [s for s in relations.physical_spaces(scene) if s not in excluded]
        parents = {relations.container_of(i, scene) for i in items}
        fill_item_combo(self.container, options, next(iter(parents)) if len(parents) == 1 else None,
                        mixed=len(parents) > 1)
        if len(items) == 1:
            children = relations.children_of(items[0], scene)
            self.contained.setText(_names([c for c in children if isinstance(c, PhysicalSpace)]))
            self.enclosed.setText(_names([c for c in children if isinstance(c, DomainSpace)]))
            self.located.setText(_names(relations.located_equipment(items[0], scene)))
        else:
            for label in (self.contained, self.enclosed, self.located):
                label.setText("Multiselection")

    def _on_container_changed(self, index):
        changed, container = combo_choice(self.container, index)
        if not changed or not self.selected_items:
            return
        scene = self.selected_items[0].scene()
        command, reason = relations.set_container_command(self.selected_items, container, scene)
        if command is not None:
            push_command_to_scene(scene, command)

    def _on_add_domain_spaces(self):
        window = _window_of(self.selected_items[0]) if self.selected_items else None
        if hasattr(window, 'space_browser'):
            window.space_browser.add_domain_spaces(list(self.selected_items))

    def _on_show_in_tree(self):
        window = _window_of(self.selected_items[0]) if self.selected_items else None
        if hasattr(window, 'space_browser'):
            window.space_browser.select_items(list(self.selected_items), focus=True)

    def update_properties(self, selection: Selection):
        physical_spaces = selection.getPhysicalSpace

        if not physical_spaces:
            self._hide()
            self.selected_items = []
            return

        self._show()
        self.selected_items = physical_spaces

        if len(physical_spaces) == 1:
            self.update_single_space(physical_spaces[0])
        else:
            self.update_multiple_spaces(physical_spaces)

    def update_single_space(self, item: PhysicalSpace):

        self.instance_uri.setText(to_label(item.inst_uri))
        self.label.setText(item.label)
        self.label.setPlaceholderText("Enter label")

        self.width_spin.blockSignals(True)
        self.width_spin.setValue(item.width)
        self.width_spin.setEnabled(True)
        self.width_spin.blockSignals(False)

        self.height_spin.blockSignals(True)
        self.height_spin.setValue(item.height)
        self.height_spin.setEnabled(True)
        self.height_spin.blockSignals(False)

        self._update_relations([item])

        self.quantities.setText("\n".join(q.text() for q in item.quantities) or NONE_TEXT)

    def update_multiple_spaces(self, items: Selection):

        self.instance_uri.setText("Multiselection")
        self.label.setText("")
        self.label.setPlaceholderText("Multiselection")
        self._update_relations(list(items))
        self.quantities.setText("Multiselection")

        self.width_spin.blockSignals(True)
        self.width_spin.setValue(0)
        self.width_spin.setEnabled(False)
        self.width_spin.blockSignals(False)

        self.height_spin.blockSignals(True)
        self.height_spin.setValue(0)
        self.height_spin.setEnabled(False)
        self.height_spin.blockSignals(False)

    def _on_size_changed(self):
        if not self.selected_items or len(self.selected_items) != 1:
            return

        item = self.selected_items[0]
        new_width = self.width_spin.value()
        new_height = self.height_spin.value()

        if new_width == item.width and new_height == item.height:
            return

        scene = item.scene()
        if scene:
            old_size = (item.width, item.height)
            new_size = (new_width, new_height)

            command = ResizeCommand(item, old_size, new_size)
            push_command_to_scene(scene, command)
