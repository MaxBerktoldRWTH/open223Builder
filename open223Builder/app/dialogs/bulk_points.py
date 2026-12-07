"""
Data points in bulk (spec F6): *Edit → BACnet References in Bulk…*.

* BACtwin: `bactwin_command` adds the default datapoints of one aggregate template to many items
  (scripts/tests; the UI for this is *Add Datapoints to Many Equipment…*, app/dialogs/bulk_datapoints.py).
* BACnet references: give every data point without reference (or all, with overwrite) a BACnet
  reference: device instance, object type from the BACtwin datapoint (else from the 223P property type)
  and instance numbers counted per object type from a start number – one undo step.

`equipment_by_class`, `object_type_for`, `reference_plan` and the command builders have no widgets.
"""
import re
from collections import Counter, defaultdict
from typing import Dict, Iterable, List, Optional, Tuple

from open223Builder.core import bactwin
from open223Builder.core.brick import ExternalReference
from open223Builder.core.namespaces import S223, to_label

BACTWIN_TYPES = {
    "AI": "analog-input", "AO": "analog-output", "AV": "analog-value",
    "BI": "binary-input", "BO": "binary-output", "BV": "binary-value",
    "MI": "multi-state-input", "MO": "multi-state-output", "MV": "multi-state-value",
}


def equipment_by_class(scene, only=None) -> Dict[object, list]:
    """type_uri -> equipment items (sorted by label); `only`: restrict to these items."""
    from open223Builder.app.scene import relations
    out = defaultdict(list)
    for item in (only if only is not None else scene.items()):
        if relations.is_equipment(item) and item.scene() is scene:
            out[item.type_uri].append(item)
    for items in out.values():
        items.sort(key=lambda i: (getattr(i, 'label', "") or "", str(i.inst_uri)))
    return dict(out)


def templates_for_class(type_uri) -> List[bactwin.Template]:
    from open223Builder.core.catalog import load_catalog
    return bactwin.load_library().templates_for(type_uri, load_catalog())


def bactwin_command(items: Iterable, template: bactwin.Template, variants: Optional[Dict[str, str]] = None):
    """Default datapoints of `template` for every item (None: nothing missing)."""
    from open223Builder.app.panels import bactwin_ui
    return bactwin_ui.add_command(list(items), template, bactwin_ui.default_keys(template, variants))


def missing_count(items: Iterable, template: bactwin.Template) -> int:
    from open223Builder.app.panels import bactwin_ui
    keys = set(bactwin_ui.default_keys(template))
    total = 0
    for item in items:
        present = {m.datapoint.key for m in bactwin_ui.match_item(item, template) if m.status in bactwin_ui.PRESENT}
        total += len(keys - present)
    return total


# --- BACnet references --------------------------------------------------------------------------

def _binary(prop) -> bool:
    kind = str(getattr(prop, 'enumeration_kind', "") or "")
    return "Binary" in kind or not kind


def object_type_for(prop) -> str:
    """BACnet object type: from the BACtwin datapoint the property was made from, else from its 223P type."""
    ref = getattr(prop, 'template_ref', "") or ""
    if ref:
        _template, dp = bactwin.load_library().resolve(ref)
        if dp is not None and dp.object_type in BACTWIN_TYPES:
            return BACTWIN_TYPES[dp.object_type]
    name = to_label(getattr(prop, 'property_type', S223.Property)).split('.')[-1]
    setpoint = str(getattr(prop, 'aspect', "") or "").endswith("Aspect-Setpoint")
    if name.startswith("Quantifiable"):
        if "Observable" in name:
            return "analog-input"
        if "Actuatable" in name:
            return "analog-value" if setpoint else "analog-output"
        return "analog-value"
    prefix = "binary" if _binary(prop) else "multi-state"
    if "Observable" in name:
        return f"{prefix}-input"
    if "Actuatable" in name:
        return f"{prefix}-output"
    return f"{prefix}-value"


def _object_name(prop) -> str:
    owner = getattr(prop, 'parent_item', None)
    if owner is not None and hasattr(owner, 'connectable'):      # property of a connection point
        owner = owner.connectable
    parts = [getattr(owner, 'label', "") if owner is not None else "", getattr(prop, 'label', "") or to_label(prop.inst_uri)]
    text = "_".join(p for p in parts if p)
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", text).strip("_")[:120]


def properties_of(items: Iterable) -> list:
    """Properties of the items, of their connection points and of connections among them (in that order)."""
    out = []
    for item in items:
        out.extend(getattr(item, 'properties', []))
        for cp in getattr(item, 'connection_points', []):
            out.extend(getattr(cp, 'properties', []))
    seen, unique = set(), []
    for p in out:
        if id(p) not in seen and p.scene() is not None:
            seen.add(id(p))
            unique.append(p)
    return unique


def reference_plan(props: Iterable, device_instance: int, start: int = 1, overwrite: bool = False,
                   used: Optional[Dict[str, set]] = None) -> List[Tuple[object, ExternalReference]]:
    """
    (property, new reference) for every property that gets one. Instance numbers count per object type
    from `start`, skipping numbers already used on that device (`used`: object type -> instances).
    """
    used = {k: set(v) for k, v in (used or {}).items()}
    counters = Counter()
    plan = []
    for prop in props:
        current = getattr(prop, 'external_reference', None)
        if current is not None and not current.is_empty() and not overwrite:
            continue
        obj_type = object_type_for(prop)
        number = max(start, counters[obj_type])
        while number in used.get(obj_type, set()):
            number += 1
        counters[obj_type] = number + 1
        used.setdefault(obj_type, set()).add(number)
        ref = current.copy() if current is not None and current.protocol == "bacnet" else ExternalReference()
        ref.protocol = "bacnet"
        ref.text = ""
        ref.object_identifier = f"{obj_type},{number}"
        ref.object_name = ref.object_name or _object_name(prop)
        new_device = f"device,{device_instance}"
        if ref.device_identifier != new_device:
            ref.device = None
        ref.device_identifier = new_device
        plan.append((prop, ref))
    return plan


def used_instances(scene, device_instance: int, exclude: Iterable = ()) -> Dict[str, set]:
    """Object instances already taken on a device by properties not in `exclude`."""
    from open223Builder.app.scene.items import Property
    exclude = {id(p) for p in exclude}
    device = f"device,{device_instance}"
    used = defaultdict(set)
    for item in scene.items():
        if isinstance(item, Property) and id(item) not in exclude:
            ref = item.external_reference
            if ref is not None and ref.device_identifier == device and "," in ref.object_identifier:
                obj_type, _, number = ref.object_identifier.partition(",")
                if number.isdigit():
                    used[obj_type].add(int(number))
    return dict(used)


def references_command(plan):
    from open223Builder.app.scene.commands import ChangeAttributeCommand, CompoundCommand
    command = CompoundCommand("BACnet references in bulk")
    for prop, ref in plan:
        command.add_command(ChangeAttributeCommand([prop], 'external_reference', ref))
    return command if command.commands else None


# --- dialog --------------------------------------------------------------------------------------

def bulk_points_dialog(window):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QSpinBox, QTabWidget,
        QVBoxLayout, QWidget
    )
    from open223Builder.app.scene import relations

    scene = window.canvas.scene
    selected = [i for i in scene.selectedItems() if relations.is_equipment(i)]

    dialog = QDialog(window)
    dialog.setWindowTitle("BACnet References in Bulk")
    dialog.resize(560, 360)
    layout = QVBoxLayout(dialog)
    tabs = QTabWidget()
    layout.addWidget(tabs)

    # --- BACnet references (BACtwin datapoints: app/dialogs/bulk_datapoints.py) ---
    page2 = QWidget()
    form2 = QFormLayout(page2)
    scope = QComboBox()
    scope.addItem(f"Selected equipment ({len(selected)})", "selected")
    scope.addItem("All equipment", "all")
    scope.setCurrentIndex(0 if selected else 1)
    device = QSpinBox()
    device.setRange(0, 4194302)
    device.setValue(window.settings.value("points/bulk_device", 1, type=int))
    start = QSpinBox()
    start.setRange(0, 4194302)
    start.setValue(window.settings.value("points/bulk_start", 1, type=int))
    overwrite = QCheckBox("Overwrite existing references")
    info2 = QLabel()
    info2.setWordWrap(True)
    form2.addRow("Data points of:", scope)
    form2.addRow("Device instance:", device)
    form2.addRow("First object instance:", start)
    form2.addRow("", overwrite)
    form2.addRow("", info2)
    tabs.addTab(page2, "BACnet references")
    tabs.tabBar().setVisible(False)

    def plan():
        items = selected if scope.currentData() == "selected" else equipment_items(scene)
        props = properties_of(items)
        return reference_plan(props, device.value(), start.value(), overwrite.isChecked(),
                              used_instances(scene, device.value(), exclude=props))

    def update_info2():
        p = plan()
        types = Counter(ref.object_identifier.split(",")[0] for _, ref in p)
        info2.setText(f"{len(p)} data point(s) get a reference on device,{device.value()}: "
                      + ", ".join(f"{n}× {t}" for t, n in sorted(types.items())) if p else
                      "Nothing to do (all data points have a reference).")

    for w in (scope, device, start):
        (w.currentIndexChanged if isinstance(w, QComboBox) else w.valueChanged).connect(lambda *_: update_info2())
    overwrite.toggled.connect(lambda _: update_info2())
    update_info2()

    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText("Apply")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if dialog.exec() != QDialog.Accepted:
        return
    command = references_command(plan())
    window.settings.setValue("points/bulk_device", device.value())
    window.settings.setValue("points/bulk_start", start.value())
    text = f"BACnet references set: {len(command.commands)}" if command else "Nothing to do"
    if command is not None:
        window.canvas.command_history.push(command)
    window._output_to_status_bar(text)


def equipment_items(scene) -> list:
    from open223Builder.app.scene import relations
    return sorted((i for i in scene.items() if relations.is_equipment(i)),
                  key=lambda i: (getattr(i, 'label', "") or "", str(i.inst_uri)))
