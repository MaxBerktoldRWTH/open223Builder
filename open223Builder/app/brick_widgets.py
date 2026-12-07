"""
Widgets for the Brick view of a property (used by widgets.PropertyProperties):

- BrickClassPicker: searchable combo of Brick point classes, filtered by the 223P property
  (class, aspect, quantity kind, medium; see ontology.brick.BrickCatalog.candidates).
- BacnetReferenceEditor: structured BACnet external reference (object type + instance,
  object name, device instance) instead of a free-text field.

Both only emit signals; the property panel turns them into undoable commands.
"""
import re
from typing import Optional

import rdflib
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QComboBox, QCheckBox, QLabel, QLineEdit, QSpinBox, QCompleter,
    QPushButton
)

from open223Builder.ontology.namespaces import to_label
from open223Builder.ontology.brick import (
    BRICK, BACNET_OBJECT_TYPES, ExternalReference, load_brick_catalog,
)

NO_CLASS = "— no Brick class —"
MIXED = "(different values)"


class BrickClassPicker(QWidget):
    """Combo (type to search) + 'all' checkbox. Emits classChosen(URIRef or None)."""

    classChosen = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.combo = QComboBox()
        self.combo.setEditable(True)
        self.combo.setInsertPolicy(QComboBox.NoInsert)
        self.combo.setMaxVisibleItems(20)
        self.combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(18)
        completer = self.combo.completer()
        completer.setFilterMode(Qt.MatchContains)
        completer.setCompletionMode(QCompleter.PopupCompletion)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.combo.activated.connect(self._on_activated)
        row.addWidget(self.combo, 1)
        self.show_all = QCheckBox("all")
        self.show_all.setToolTip("Show all Brick point classes, not only those consistent with "
                                 "the property class, aspect, quantity kind and medium")
        self.show_all.toggled.connect(lambda _: self._fill())
        row.addWidget(self.show_all)
        layout.addLayout(row)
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
        self._fill()

    # --- internals -----------------------------------------------------------------------

    def _fill(self):
        catalog = load_brick_catalog()
        f = {k: (rdflib.URIRef(v) if v else None) for k, v in self._filter.items()}
        if self.show_all.isChecked():
            points = sorted(catalog.points.values(), key=lambda p: p.name)
        else:
            points = catalog.candidates(**f)
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem(NO_CLASS, None)
        names = set()
        for p in points:
            text = p.name + ("  (deprecated)" if p.deprecated else "")
            self.combo.addItem(text, str(p.uri))
            self.combo.setItemData(self.combo.count() - 1, p.definition or p.label, Qt.ToolTipRole)
            names.add(str(p.uri))
        index = 0
        if self._mixed:
            self.combo.insertItem(0, MIXED, "mixed")
        elif self._current is not None:
            if str(self._current) not in names:   # keep a current class outside the filter
                point = catalog.get(self._current)
                text = str(self._current).split("#")[-1] + "  (not matching)"
                if point is None:
                    text = str(self._current).split("#")[-1] + "  (unknown in Brick 1.4)"
                self.combo.insertItem(1, text, str(self._current))
            index = self.combo.findData(str(self._current))
        self.combo.setCurrentIndex(max(index, 0))
        self.combo.blockSignals(False)
        self._update_info()

    def _update_info(self):
        catalog = load_brick_catalog()
        point = catalog.get(self._current) if self._current is not None and not self._mixed else None
        text = f"{self.combo.count() - 1} matching classes (Brick {catalog.brick_version})"
        if point is not None and point.deprecated:
            text = f"<span style='color:#b36b00'>Deprecated in Brick 1.4" + \
                   (f", use {point.replaced_by}" if point.replaced_by else "") + "</span>"
        elif self._current is not None and not self._mixed and point is None:
            text = "<span style='color:#b36b00'>Class not found in Brick 1.4</span>"
        self.info.setText(text)

    def _on_activated(self, index):
        data = self.combo.itemData(index)
        if data == "mixed":
            return
        value = rdflib.URIRef(data) if data else None
        # typed text that matches no entry: ignore
        if index < 0:
            return
        if value == self._current and not self._mixed:
            return
        self._current, self._mixed = value, False
        self._update_info()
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
        from open223Builder.ontology.datapoint_presets import brick_consistency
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
