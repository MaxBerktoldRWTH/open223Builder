"""
Widgets for the open223-ifc options in the *Import IFC* preview dialog (app/hvac_import.py).
Values live in `app/ifc_options.IfcImportOptions` (no Qt).

* `ConversionPanel`: packaged rules profiles (checkable, applied in list order), own rules YAML files
  (applied after them), 223P ontology. Changing them needs *Re-convert* (handled by the dialog).
* `ContentPanel`: what kinds of content are taken (`app/import_content.ContentOptions`: datapoints,
  spaces, networks, domain spaces, room-air links, zones, systems, unconnected equipment, IFC metadata);
  also for 223 Turtle input, no re-conversion.
* `LayoutPanel`: the open223-ifc floor plan settings (snap, collision, spacing, search radius,
  no free spot, scale / page size, symbol sizes); *Load…* / *Save…* use the open223-ifc
  `--layout-config` YAML, *Defaults* resets.
* `Collapsible`: header button with arrow + summary that shows / hides a panel.
"""
import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QSpinBox, QToolButton, QVBoxLayout, QWidget, QLabel
)

from open223Builder.app.ifc_options import (LAYOUT_DEFAULTS, NO_SPOT_MODES, IfcImportOptions,
                                           load_layout_yaml, save_layout_yaml)

_FILE_ROLE = Qt.UserRole + 1


class Collapsible(QWidget):
    """Arrow button with a title + summary; toggles `body`."""

    def __init__(self, title: str, body: QWidget, expanded: bool = False, parent=None):
        super().__init__(parent)
        self.title = title
        self.body = body
        self.button = QToolButton()
        self.button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.button.setCheckable(True)
        self.button.setAutoRaise(True)
        self.button.toggled.connect(self._toggled)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(2)
        box.addWidget(self.button)
        box.addWidget(body)
        self.set_summary("")
        self.button.setChecked(expanded)
        self._toggled(expanded)

    def _toggled(self, on):
        self.button.setArrowType(Qt.DownArrow if on else Qt.RightArrow)
        self.body.setVisible(on)

    def set_summary(self, text: str):
        self.button.setText(f"{self.title}" + (f"  –  {text}" if text else ""))


class ConversionPanel(QWidget):
    """Rules profiles, own rules files and the 223P ontology for open223_ifc.convert."""
    changed = Signal()

    def __init__(self, options: IfcImportOptions, available, defaults, parent=None):
        super().__init__(parent)
        self.defaults = list(defaults)
        box = QVBoxLayout(self)
        box.setContentsMargins(16, 0, 0, 0)
        hint = QLabel("Rules decide how IFC classes, PredefinedTypes and names become 223P classes and "
                      "roles. Base rules are always applied, then the checked profiles and rules files "
                      "in list order (later ones win).")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")
        box.addWidget(hint)
        self.list = QListWidget()
        self.list.setMaximumHeight(110)
        active = self.defaults if options.profiles is None else options.profiles
        for name in list(available) + [p for p in active if p not in available]:
            item = QListWidgetItem(f"{name}  (default)" if name in self.defaults else name)
            item.setData(Qt.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if name in active else Qt.Unchecked)
            item.setToolTip("Rules profile packaged with open223-ifc")
            self.list.addItem(item)
        for path in options.rules_files:
            self._add_file_item(path)
        self.list.itemChanged.connect(lambda *_: self.changed.emit())
        self.list.currentItemChanged.connect(lambda *_: self._update_buttons())
        box.addWidget(self.list)
        row = QHBoxLayout()
        add = QPushButton("Add rules file…")
        add.setToolTip("Own rules YAML (same format as the open223-ifc profiles, see its "
                       "documentation/RULES.md); applied after the packaged profiles")
        add.clicked.connect(self._add_file)
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(self._remove_file)
        row.addWidget(add)
        row.addWidget(self.remove_button)
        row.addStretch(1)
        box.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("223P ontology:"))
        self.ontology_edit = QLineEdit(options.ontology)
        self.ontology_edit.setPlaceholderText("packaged with open223-ifc")
        self.ontology_edit.setToolTip("223P .ttl the rules are checked against, e.g. a newer 223P release")
        self.ontology_edit.textChanged.connect(lambda *_: self.changed.emit())
        row.addWidget(self.ontology_edit, 1)
        browse = QPushButton("…")
        browse.setFixedWidth(32)
        browse.clicked.connect(self._browse_ontology)
        row.addWidget(browse)
        box.addLayout(row)
        self._update_buttons()

    def _add_file_item(self, path):
        item = QListWidgetItem(os.path.basename(path))
        item.setData(_FILE_ROLE, path)
        item.setToolTip(path)
        self.list.addItem(item)

    def _update_buttons(self):
        item = self.list.currentItem()
        self.remove_button.setEnabled(item is not None and bool(item.data(_FILE_ROLE)))

    def _add_file(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Rules file", "", "Rules (*.yaml *.yml);;All Files (*)")
        known = set(self.values()["rules_files"])
        for path in paths:
            if path not in known:
                self._add_file_item(path)
        if paths:
            self.changed.emit()

    def _remove_file(self):
        item = self.list.currentItem()
        if item is not None and item.data(_FILE_ROLE):
            self.list.takeItem(self.list.row(item))
            self.changed.emit()

    def _browse_ontology(self):
        path, _ = QFileDialog.getOpenFileName(self, "223P ontology", "", "Turtle (*.ttl);;All Files (*)")
        if path:
            self.ontology_edit.setText(path)

    def values(self) -> dict:
        profiles, files = [], []
        for i in range(self.list.count()):
            item = self.list.item(i)
            if item.data(_FILE_ROLE):
                files.append(item.data(_FILE_ROLE))
            elif item.checkState() == Qt.Checked:
                profiles.append(item.data(Qt.UserRole))
        return {"profiles": profiles, "rules_files": files, "ontology": self.ontology_edit.text().strip()}


class ContentPanel(QWidget):
    """What kinds of content the import takes (app/import_content.ContentOptions); no re-conversion."""
    changed = Signal()

    def __init__(self, content, parent=None):
        super().__init__(parent)
        from open223Builder.app.import_content import NETWORK_MODES, PROPERTY_MODES, SPATIAL_MODES
        form = QFormLayout(self)
        form.setContentsMargins(16, 0, 0, 0)

        def combo(modes, texts, tip):
            c = QComboBox()
            for mode, text in zip(modes, texts):
                c.addItem(text, mode)
            c.setToolTip(tip)
            c.currentIndexChanged.connect(lambda *_: self.changed.emit())
            return c

        def check(text, tip):
            c = QCheckBox(text)
            c.setToolTip(tip)
            c.toggled.connect(lambda *_: self.changed.emit())
            return c

        self.properties = combo(PROPERTY_MODES, ("All", "Only what sensors observe", "None"),
                                "Datapoints (223P properties) created by the import: sensor values and actuator "
                                "commands.\n'Only what sensors observe' keeps the model valid (223P requires every "
                                "sensor to observe a property);\n'None' leaves sensors without 'observes' "
                                "(validation violation).")
        self.spatial = combo(SPATIAL_MODES, ("Site, building, storeys and rooms", "Storeys, no rooms",
                                             "None"),
                             "Physical spaces. 'Storeys, no rooms': equipment in a room is located in its "
                             "storey; the rooms' domain spaces go as well.\n'None': no physical spaces at all.")
        self.network = combo(NETWORK_MODES, ("Air and water", "Air only", "Water only (incl. refrigerant)"),
                             "Equipment that is only on the other network and pipes/ducts of the other medium "
                             "are left out;\nequipment on both (AHU, coils) stays with its ports of this network.")
        self.domain_spaces = check("Domain spaces of the rooms (HVAC)",
                                   "Off: no DomainSpaces. Air terminals and radiators lose their room-air "
                                   "connection, zones are left out,\nroom sensors lose their observation location "
                                   "(validation violation); their observed property moves to the room.")
        self.room_air = check("Room-air connections (air terminals, radiators ↔ room)",
                              "Off: the DomainSpaces stay, the connections from air terminals / radiators to "
                              "them are left out.\nPorts left without connection are removed unless 223P "
                              "requires them (radiator air port).")
        self.zones = check("Zones", "IfcZone → s223:Zone")
        self.systems = check("Systems", "IfcSystem → s223:System")
        self.unconnected = check("Equipment without any connection",
                                 "Off: equipment without pipe, duct or other connection is left out. Sensors, "
                                 "actuators, what they observe or act on,\ncomposites and their parts stay.")
        self.ifc_metadata = check("IFC metadata (GlobalId, IFC class, names)",
                                  "Off: the elements carry no IFC reference (lean model). Linking to the IFC "
                                  "model, the IFC Metadata tab and\nre-import by GlobalId then do not work. The "
                                  "floor plan layout still uses the GlobalIds during the import.")
        form.addRow("Datapoints:", self.properties)
        form.addRow("Spaces:", self.spatial)
        form.addRow("Networks:", self.network)
        for w in (self.domain_spaces, self.room_air, self.zones, self.systems, self.unconnected,
                  self.ifc_metadata):
            form.addRow(w)
        reset = QPushButton("Defaults")
        reset.clicked.connect(self._reset)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(reset)
        form.addRow(row)
        self.domain_spaces.toggled.connect(self._update)
        self.set_values(content)

    def _reset(self):
        from open223Builder.app.import_content import ContentOptions
        self.set_values(ContentOptions())
        self.changed.emit()

    def _update(self, *_):
        self.room_air.setEnabled(self.domain_spaces.isChecked())

    def set_values(self, content):
        for name in ("properties", "spatial", "network"):
            box = getattr(self, name)
            box.setCurrentIndex(max(0, box.findData(getattr(content, name))))
        for name in ("domain_spaces", "room_air", "zones", "systems", "unconnected", "ifc_metadata"):
            getattr(self, name).setChecked(bool(getattr(content, name)))
        self._update()

    def values(self):
        from open223Builder.app.import_content import ContentOptions
        return ContentOptions(
            properties=self.properties.currentData(), domain_spaces=self.domain_spaces.isChecked(),
            room_air=self.room_air.isChecked(), zones=self.zones.isChecked(), systems=self.systems.isChecked(),
            spatial=self.spatial.currentData(), unconnected=self.unconnected.isChecked(),
            network=self.network.currentData(), ifc_metadata=self.ifc_metadata.isChecked())


class LayoutPanel(QWidget):
    """open223-ifc floor plan settings (LayoutOptions without grid / networks / route_runs)."""
    changed = Signal()
    loaded = Signal(dict)          # load_layout_yaml result (may carry separate_networks / route_runs)

    def __init__(self, options: IfcImportOptions, current_options=None, grid=None, parent=None):
        super().__init__(parent)
        self._current_options = current_options     # callable -> IfcImportOptions (for Save…)
        self._grid = grid
        form = QFormLayout(self)
        form.setContentsMargins(16, 0, 0, 0)
        self.form = form
        self._top_rows = 0
        self.snap = QCheckBox("Align positions, room corners and route bends to the grid")
        self.collision = QCheckBox("Move symbols to the nearest free spot (no overlaps)")
        self.spacing = QDoubleSpinBox()
        self.spacing.setRange(-1, 1000)
        self.spacing.setDecimals(0)
        self.spacing.setSuffix(" px")
        self.spacing.setSpecialValueText("auto (grid / 4)")
        self.spacing.setToolTip("Minimum gap between symbols")
        self.radius = QSpinBox()
        self.radius.setRange(0, 1000)
        self.radius.setSuffix(" grid steps")
        self.radius.setToolTip("How far a symbol may move from its IFC point to find a free spot")
        self.no_spot = QComboBox()
        for mode, text in zip(NO_SPOT_MODES, ("Leave to the builder's auto layout", "Place it anyway (overlap)",
                                              "Park it in a strip below the plan")):
            self.no_spot.addItem(text, mode)
        self.scale = QDoubleSpinBox()
        self.scale.setRange(0, 10000)
        self.scale.setDecimals(1)
        self.scale.setSuffix(" px/m")
        self.scale.setSpecialValueText("auto (from page size)")
        self.page_size = QDoubleSpinBox()
        self.page_size.setRange(0, 100000)
        self.page_size.setDecimals(0)
        self.page_size.setSingleStep(500)
        self.page_size.setSuffix(" px")
        self.page_size.setSpecialValueText("auto (~4000 px)")
        self.page_size.setToolTip("Length of the longer plan side; the scale stays within 40..160 px/m")
        self.box_scale = QDoubleSpinBox()
        self.box_scale.setRange(0.1, 10)
        self.box_scale.setDecimals(2)
        self.box_scale.setSingleStep(0.1)
        self.box_scale.setPrefix("× ")
        self.box_scale.setToolTip("Factor on all nominal symbol sizes used for the placement")
        self.boxes = QLineEdit()
        self.boxes.setPlaceholderText("open223-ifc defaults")
        self.boxes.setToolTip("YAML with symbol sizes, merged over open223-ifc data/layout_boxes.yaml")
        boxes_row = QHBoxLayout()
        boxes_row.addWidget(self.boxes, 1)
        browse = QPushButton("…")
        browse.setFixedWidth(32)
        browse.clicked.connect(self._browse_boxes)
        boxes_row.addWidget(browse)
        form.addRow(self.snap)
        form.addRow(self.collision)
        form.addRow("Spacing:", self.spacing)
        form.addRow("Search radius:", self.radius)
        form.addRow("No free spot:", self.no_spot)
        form.addRow("Scale:", self.scale)
        form.addRow("Page size:", self.page_size)
        form.addRow("Symbol sizes:", self.box_scale)
        form.addRow("Symbol sizes file:", boxes_row)
        buttons = QHBoxLayout()
        load = QPushButton("Load…")
        load.setToolTip("Read an open223-ifc layout settings YAML (--layout-config); its grid is ignored, "
                        "the canvas grid is used")
        load.clicked.connect(self._load)
        save = QPushButton("Save…")
        save.setToolTip("Write these settings as open223-ifc layout settings YAML (usable with --layout-config)")
        save.clicked.connect(self._save)
        reset = QPushButton("Defaults")
        reset.clicked.connect(lambda: (self.set_values(LAYOUT_DEFAULTS), self.changed.emit()))
        buttons.addWidget(load)
        buttons.addWidget(save)
        buttons.addStretch(1)
        buttons.addWidget(reset)
        form.addRow(buttons)
        self.set_values(options.layout)
        for w in (self.snap, self.collision):
            w.toggled.connect(lambda *_: self.changed.emit())
        for w in (self.spacing, self.radius, self.scale, self.page_size, self.box_scale):
            w.valueChanged.connect(lambda *_: self.changed.emit())
        self.no_spot.currentIndexChanged.connect(lambda *_: self.changed.emit())
        self.boxes.textChanged.connect(lambda *_: self.changed.emit())

    def add_top_row(self, widget: QWidget):
        """Page options owned by the import dialog (separate networks, routes along IFC runs) as the
        first rows of the panel, in the order added."""
        self.form.insertRow(self._top_rows, widget)
        self._top_rows += 1

    def set_values(self, layout: dict):
        v = dict(LAYOUT_DEFAULTS)
        v.update(layout or {})
        self.snap.setChecked(bool(v["snap"]))
        self.collision.setChecked(bool(v["collision"]))
        self.spacing.setValue(-1 if v["spacing"] is None else float(v["spacing"]))
        self.radius.setValue(int(v["search_radius"]))
        self.no_spot.setCurrentIndex(max(0, self.no_spot.findData(v["on_no_spot"])))
        self.scale.setValue(0 if v["scale"] is None else float(v["scale"]))
        self.page_size.setValue(0 if v["page_size"] is None else float(v["page_size"]))
        self.box_scale.setValue(float(v["box_scale"]))
        self.boxes.setText(v["boxes"] or "")

    def values(self) -> dict:
        return {
            "snap": self.snap.isChecked(),
            "collision": self.collision.isChecked(),
            "spacing": None if self.spacing.value() < 0 else self.spacing.value(),
            "search_radius": self.radius.value(),
            "on_no_spot": self.no_spot.currentData(),
            "scale": self.scale.value() or None,
            "page_size": self.page_size.value() or None,
            "box_scale": self.box_scale.value(),
            "boxes": self.boxes.text().strip() or None,
        }

    def _browse_boxes(self):
        path, _ = QFileDialog.getOpenFileName(self, "Symbol sizes", "", "YAML (*.yaml *.yml);;All Files (*)")
        if path:
            self.boxes.setText(path)

    def _load(self):
        path, _ = QFileDialog.getOpenFileName(self, "Load layout settings", "", "YAML (*.yaml *.yml);;All Files (*)")
        if not path:
            return
        try:
            data = load_layout_yaml(path)
        except Exception as e:
            QMessageBox.warning(self, "Layout settings", f"Could not read {os.path.basename(path)}:\n{e}")
            return
        self.set_values(data["layout"])
        self.loaded.emit(data)
        self.changed.emit()

    def _save(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save layout settings", "layout_settings.yaml",
                                              "YAML (*.yaml *.yml)")
        if not path:
            return
        options = self._current_options() if self._current_options else IfcImportOptions(layout=self.values())
        grid = self._grid() if callable(self._grid) else self._grid
        try:
            save_layout_yaml(path, options, grid)
        except Exception as e:
            QMessageBox.warning(self, "Layout settings", f"Could not write {os.path.basename(path)}:\n{e}")
