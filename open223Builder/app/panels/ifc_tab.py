"""
*IFC Metadata* tab of the property panel: the IFC origin of the one selected element (equipment,
room, pipe/duct) – read-only, from its `ontology.ifc.IfcReference`.

The tab is shown only if exactly one selected element carries a reference. It keeps the 223P tabs
free of non-223P data. Fields not stored in the model (files imported before 2026-12-05) stay empty
until the IFC file is imported again.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QFormLayout, QLabel, QPushButton, QVBoxLayout, QWidget)

from open223Builder.app.scene.items import Connection, ConnectableItem, PhysicalSpace

EMPTY = "–"

# (attribute of IfcReference or callable, row label, tooltip)
ROWS = (
    ("ifc_class", "IFC class", "IFC entity, written as rdf:type ifc:<class> (ifcOWL IFC4)"),
    ("predefined_type", "PredefinedType", "Occurrence value, else the type object's (NOTDEFINED/USERDEFINED omitted)"),
    ("object_type", "ObjectType", "IfcObject.ObjectType (user-defined type, Revit: family:type)"),
    ("type_name", "Type object", "Name of the IfcTypeObject assigned by IfcRelDefinesByType"),
    ("global_id", "GlobalId", "IfcRoot.GlobalId (ref:ifcGlobalID)"),
    ("name", "Name", "IfcRoot.Name (ref:ifcName)"),
    ("long_name", "LongName", "IfcSpatialElement.LongName (rooms, storeys)"),
    ("description", "Description", "IfcRoot.Description"),
    ("tag", "Tag", "IfcElement.Tag (Revit: element id)"),
    ("container", "Spatial container", "IfcRelContainedInSpatialStructure or IfcRelAggregates parent"),
    ("file_location", "File", "IFC file the element was imported or linked from"),
    ("project_id", "Project GlobalId", "GlobalId of the IfcProject (ref:ifcProjectID)"),
)


def metadata_owner(selected_items):
    """The one selected element with an IFC reference, else None."""
    owners = [i for i in selected_items
              if isinstance(i, (ConnectableItem, PhysicalSpace, Connection))
              and getattr(i, 'ifc_reference', None) is not None]
    return owners[0] if len(owners) == 1 and len(selected_items) == 1 else None


def rows_for(ref):
    """[(label, value)] for an IfcReference; empty values as EMPTY."""
    return [(label, getattr(ref, attr, "") or EMPTY) for attr, label, _ in ROWS]


class IfcMetadataTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.owner = None
        layout = QVBoxLayout(self)
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.values = {}
        for attr, label, tooltip in ROWS:
            value = QLabel(EMPTY)
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            value.setToolTip(tooltip)
            caption = QLabel(f"<b>{label}:</b>")
            caption.setToolTip(tooltip)
            self.form.addRow(caption, value)
            self.values[attr] = value
        layout.addLayout(self.form)

        self.copy_button = QPushButton("Copy GlobalId")
        self.copy_button.clicked.connect(self._copy_global_id)
        layout.addWidget(self.copy_button)

        self.hint = QLabel("Empty fields: not set in the IFC file, or the model was imported before they "
                           "were stored – import the IFC file again to fill them.")
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color: gray;")
        layout.addWidget(self.hint)
        layout.addStretch(1)

    def set_owner(self, item):
        self.owner = item
        self.refresh()

    def refresh(self):
        ref = getattr(self.owner, 'ifc_reference', None) if self.owner is not None else None
        for attr, value in self.values.items():
            value.setText((getattr(ref, attr, "") or EMPTY) if ref is not None else EMPTY)
        self.copy_button.setEnabled(ref is not None)

    def _copy_global_id(self):
        ref = getattr(self.owner, 'ifc_reference', None)
        if ref is not None:
            QApplication.clipboard().setText(ref.global_id)
