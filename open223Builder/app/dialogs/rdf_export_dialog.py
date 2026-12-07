"""
*File -> Export -> RDF Model with Options...* dialog. The export itself is open223Builder/core/rdf_export.py;
this only edits an ExportOptions (remembered in QSettings "export/rdf_options").
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QPushButton, QRadioButton, QTableWidget, QTableWidgetItem, QVBoxLayout
)

from open223Builder.core import rdf_export
from open223Builder.core.rdf_export import ExportOptions, FORMATS, ONTOLOGIES, PRESETS

SETTINGS_KEY = "export/rdf_options"
CUSTOM = "Custom"
STANDARD_NAMESPACES = ("rdf", "rdfs", "owl", "xsd", "s223", "qudt", "unit", "quantitykind", "brick", "ref",
                       "bacnet", "ifc", "sh")


def load_options(settings) -> ExportOptions:
    return ExportOptions.from_json(settings.value(SETTINGS_KEY, "", type=str))


def save_options(settings, options: ExportOptions):
    settings.setValue(SETTINGS_KEY, options.to_json())


class RdfExportDialog(QDialog):
    """`namespaces`: prefix -> IRI used by the model (rdf_export.used_namespaces); `report_sources`: labels
    of the enabled shapes files; `has_selection`: enables *Selected elements only*."""

    def __init__(self, options: ExportOptions, namespaces: dict, report_sources: str = "",
                 has_selection: bool = False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export RDF Model")
        self._loading = False
        self.namespaces = namespaces

        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Preset:"))
        self.preset = QComboBox()
        self.preset.addItem(CUSTOM)
        self.preset.addItems(list(PRESETS))
        self.preset.activated.connect(self._apply_preset)
        top.addWidget(self.preset, 1)
        top.addSpacing(16)
        self.scope_all = QRadioButton("Whole model")
        self.scope_selection = QRadioButton("Selected elements only")
        self.scope_selection.setEnabled(has_selection)
        self.scope_selection.setToolTip("Selected elements (a selected container takes its interior along); "
                                        "relations to elements outside the selection are dropped")
        top.addWidget(self.scope_all)
        top.addWidget(self.scope_selection)
        layout.addLayout(top)

        grid = QGridLayout()
        layout.addLayout(grid)

        # --- content
        content = QGroupBox("Content")
        c = QVBoxLayout(content)
        self.layout_box = QCheckBox("Visualization / layout (visu: positions, routes, pages)")
        self.layout_box.setToolTip("Needed to reopen the diagram in open223 Builder; other tools ignore it")
        self.ifc_box = QCheckBox("IFC references and ifcOWL classes (ref:IFCReference, ifc:*)")
        self.brick_box = QCheckBox("Brick point classes and units (brick:*)")
        self.brick_box.setToolTip("rdf:type brick:… and brick:hasUnit on properties; BACnet references stay")
        self.points_box = QCheckBox("Link Brick points to their equipment (brick:hasPoint / isPointOf)")
        self.points_box.setToolTip("Adds brick:hasPoint / brick:isPointOf between each Brick-typed datapoint and its "
                                   "owner (a port's datapoint: the port's equipment), so tools that only read "
                                   "Brick find the points without the Brick-223P alignment")
        self.brick_box.toggled.connect(self.points_box.setEnabled)
        self.reason_box = QCheckBox("Reason before export (add 223P rule inferences)")
        self.reason_box.setToolTip("Adds what the 223P SHACL rules derive: cnx, connected/connectedTo, "
                                   "hasMedium, inverse relations, …")
        self.hierarchy_box = QCheckBox("Class hierarchy of the classes used (rdfs:subClassOf)")
        for box in (self.layout_box, self.ifc_box, self.brick_box, self.points_box, self.reason_box,
                    self.hierarchy_box):
            c.addWidget(box)
            box.toggled.connect(self._changed)
        self.points_box.setStyleSheet("QCheckBox { margin-left: 18px; }")     # sub-option of Brick
        grid.addWidget(content, 0, 0)

        # --- ontologies
        onto = QGroupBox("Ontologies")
        o = QVBoxLayout(onto)
        self.onto_mode = QComboBox()
        self.onto_mode.addItem("Not included", "none")
        self.onto_mode.addItem("Referenced (owl:imports in the header)", "imports")
        self.onto_mode.addItem("Inlined (copied into the file)", "inline")
        self.onto_mode.currentIndexChanged.connect(self._changed)
        o.addWidget(self.onto_mode)
        self.onto_boxes = {}
        row = QHBoxLayout()
        for key, (label, _imports, files) in ONTOLOGIES.items():
            box = QCheckBox(label + (" (used units only when inlined)" if files is None else ""))
            box.toggled.connect(self._changed)
            self.onto_boxes[key] = box
            row.addWidget(box)
        o.addLayout(row)
        grid.addWidget(onto, 1, 0)

        # --- output
        output = QGroupBox("Output")
        f = QFormLayout(output)
        self.format = QComboBox()
        for key, (label, _fmt, _ext) in FORMATS.items():
            self.format.addItem(label, key)
        self.format.currentIndexChanged.connect(self._changed)
        f.addRow("Format:", self.format)
        self.skolem_box = QCheckBox("Replace blank nodes by IRIs (skolemize)")
        self.skolem_box.setToolTip("Stable, linkable IRIs for BACnet / IFC reference nodes "
                                   "(<authority>/.well-known/genid/open223/…)")
        self.skolem_box.toggled.connect(self._changed)
        f.addRow(self.skolem_box)
        self.report_box = QCheckBox("Also write the validation report (<name>_report.ttl)")
        if report_sources:
            self.report_box.setToolTip(f"sh:ValidationReport of: {report_sources}")
        self.report_box.toggled.connect(self._changed)
        f.addRow(self.report_box)
        grid.addWidget(output, 2, 0)

        # --- namespaces
        ns = QGroupBox("Namespaces")
        n = QVBoxLayout(ns)
        hint = QLabel("Edit a prefix or IRI to rename it in the exported file (the project file is not changed). "
                      "Typically: replace <i>http://example.org/building#</i> by your project IRI.")
        hint.setWordWrap(True)
        n.addWidget(hint)
        self.ns_table = QTableWidget(0, 2)
        self.ns_table.setHorizontalHeaderLabels(["Prefix", "Namespace IRI"])
        self.ns_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.ns_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.ns_table.verticalHeader().setVisible(False)
        n.addWidget(self.ns_table)
        reset = QPushButton("Reset Namespaces")
        reset.clicked.connect(lambda: self._fill_namespaces(ExportOptions()))
        n.addWidget(reset, 0, Qt.AlignRight)
        grid.addWidget(ns, 0, 1, 2, 1)

        # --- header
        header = QGroupBox("Ontology header (owl:Ontology)")
        header.setCheckable(True)
        self.header_group = header
        header.toggled.connect(self._changed)
        h = QFormLayout(header)
        self.iri_edit = QLineEdit()
        self.iri_edit.setPlaceholderText("default: building namespace without # or /")
        self.label_edit = QLineEdit()
        self.version_edit = QLineEdit()
        self.comment_edit = QLineEdit()
        h.addRow("IRI:", self.iri_edit)
        h.addRow("Label:", self.label_edit)
        h.addRow("Version:", self.version_edit)
        h.addRow("Comment:", self.comment_edit)
        h.addRow(QLabel("<small>dcterms:created and owl:imports are added automatically.</small>"))
        grid.addWidget(header, 2, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Export…")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.set_options(options)
        self.resize(1000, 560)

    # --- options <-> widgets -----------------------------------------------------------

    def set_options(self, options: ExportOptions):
        self._loading = True
        self.layout_box.setChecked(options.layout)
        self.ifc_box.setChecked(options.ifc)
        self.brick_box.setChecked(options.brick)
        self.points_box.setChecked(options.brick_points)
        self.points_box.setEnabled(options.brick)
        self.reason_box.setChecked(options.reason)
        self.hierarchy_box.setChecked(options.hierarchy)
        self.onto_mode.setCurrentIndex(max(0, self.onto_mode.findData(options.ontology_mode)))
        for key, box in self.onto_boxes.items():
            box.setChecked(bool(options.ontologies.get(key)))
        self.format.setCurrentIndex(max(0, self.format.findData(options.fmt)))
        self.skolem_box.setChecked(options.skolemize)
        self.report_box.setChecked(options.report)
        self.header_group.setChecked(options.header)
        self.iri_edit.setText(options.ontology_iri)
        self.label_edit.setText(options.label)
        self.version_edit.setText(options.version)
        self.comment_edit.setText(options.comment)
        (self.scope_selection if options.selection_only and self.scope_selection.isEnabled()
         else self.scope_all).setChecked(True)
        self._fill_namespaces(options)
        self._loading = False
        self._changed()
        self.preset.setCurrentIndex(max(0, self.preset.findText(self._matching_preset())))

    def _fill_namespaces(self, options: ExportOptions):
        self.ns_table.setRowCount(0)
        for prefix, iri in self.namespaces.items():
            row = self.ns_table.rowCount()
            self.ns_table.insertRow(row)
            p = QTableWidgetItem(options.prefixes.get(iri, prefix))
            p.setData(Qt.UserRole, (prefix, iri))
            i = QTableWidgetItem(options.namespace_map.get(iri, iri))
            if prefix in STANDARD_NAMESPACES:
                i.setToolTip("Standard vocabulary – renaming it makes the file unreadable for other tools")
            self.ns_table.setItem(row, 0, p)
            self.ns_table.setItem(row, 1, i)

    def options(self) -> ExportOptions:
        prefixes, namespace_map = {}, {}
        for row in range(self.ns_table.rowCount()):
            prefix, iri = self.ns_table.item(row, 0).data(Qt.UserRole)
            new_prefix = self.ns_table.item(row, 0).text().strip()
            new_iri = self.ns_table.item(row, 1).text().strip()
            if new_prefix and new_prefix != prefix:
                prefixes[iri] = new_prefix
            if new_iri and new_iri != iri:
                namespace_map[iri] = new_iri
        return ExportOptions(
            layout=self.layout_box.isChecked(), ifc=self.ifc_box.isChecked(), brick=self.brick_box.isChecked(),
            brick_points=self.points_box.isChecked(),
            reason=self.reason_box.isChecked(), hierarchy=self.hierarchy_box.isChecked(),
            ontology_mode=self.onto_mode.currentData(),
            ontologies={k: b.isChecked() for k, b in self.onto_boxes.items()},
            namespace_map=namespace_map, prefixes=prefixes,
            header=self.header_group.isChecked(), ontology_iri=self.iri_edit.text().strip(),
            label=self.label_edit.text().strip(), version=self.version_edit.text().strip(),
            comment=self.comment_edit.text().strip(),
            skolemize=self.skolem_box.isChecked(), fmt=self.format.currentData(),
            report=self.report_box.isChecked(), selection_only=self.scope_selection.isChecked())

    # --- presets -----------------------------------------------------------------------

    def _apply_preset(self, index):
        name = self.preset.itemText(index)
        if name == CUSTOM:
            return
        options = rdf_export.apply_preset(self.options(), name)
        self.set_options(options)
        self.preset.setCurrentIndex(index)

    def _matching_preset(self) -> str:
        current = self.options()
        for name, values in PRESETS.items():
            if all(getattr(current, k) == v for k, v in values.items()):
                return name
        return CUSTOM

    def _changed(self, *_):
        if self._loading:
            return
        mode = self.onto_mode.currentData()
        for box in self.onto_boxes.values():
            box.setEnabled(mode != "none")
        if mode == "imports" and not self.header_group.isChecked():
            self.header_group.setToolTip("owl:imports needs a header; it is added anyway")
        self.preset.setCurrentIndex(max(0, self.preset.findText(self._matching_preset())))
