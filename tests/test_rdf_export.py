"""RDF export with options (open223Builder/core/rdf_export.py) and its dialog."""

import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import rdflib  # noqa: E402
from rdflib import OWL, RDF, RDFS, BNode, Literal, URIRef  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.core import rdf_export  # noqa: E402
from open223Builder.core.rdf_export import ExportOptions, build_export_graph  # noqa: E402
from open223Builder.ifc import reference as ifcmod  # noqa: E402
from open223Builder.app.dialogs.rdf_export_dialog import RdfExportDialog  # noqa: E402

try:
    import shifty  # noqa: F401
    HAVE_SHIFTY = True
except ImportError:
    HAVE_SHIFTY = False

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLE = os.path.join(ROOT, "tests", "data", "office_ahu.ttl")
REF = rdflib.Namespace("https://brickschema.org/schema/Brick/ref#")
S223 = rdflib.Namespace("http://data.ashrae.org/standard223#")
BLDG = rdflib.Namespace("http://example.org/building#")
BRICK = rdflib.Namespace("https://brickschema.org/schema/Brick#")
VISU = "http://example.org/visualization#"


def sample_graph():
    g = rdflib.Graph().parse(EXAMPLE)
    g.bind("brick", BRICK)
    pump, prop = BLDG.pumpX, BLDG.propX
    g.add((pump, RDF.type, S223.Pump))
    ifcmod.write_ifc_reference(g, pump, ifcmod.IfcReference(global_id="0" * 22, name="P1", ifc_class="IfcPump",
                                                            predefined_type="CIRCULATOR", project_id="proj"))
    g.add((prop, RDF.type, S223.QuantifiableObservableProperty))
    g.add((prop, RDF.type, BRICK.Temperature_Sensor))
    g.add((prop, BRICK.hasUnit, URIRef("http://qudt.org/vocab/unit/DEG_C")))
    g.add((pump, S223.hasProperty, prop))
    return g


def has(graph, prefix):
    return any(str(term).startswith(prefix) for t in graph for term in t if isinstance(term, URIRef))


class FilterTest(unittest.TestCase):
    def setUp(self):
        self.graph = sample_graph()

    def test_default_drops_layout_only(self):
        out, info = build_export_graph(self.graph, ExportOptions())
        self.assertFalse(any(str(p).startswith(VISU) for p in out.predicates()))
        self.assertTrue(has(out, rdf_export.IFC_NS))
        self.assertIn((BLDG.propX, RDF.type, BRICK.Temperature_Sensor), out)
        self.assertEqual(info["inferred"], 0)

    def test_layout_kept(self):
        out, _ = build_export_graph(self.graph, ExportOptions(layout=True, brick_points=False))
        self.assertEqual(len(out), len(self.graph))

    def test_brick_points_by_default(self):
        self.assertTrue(ExportOptions().brick_points)
        out, info = build_export_graph(self.graph, ExportOptions())
        self.assertIn((BLDG.pumpX, BRICK.hasPoint, BLDG.propX), out)
        self.assertIn((BLDG.propX, BRICK.isPointOf, BLDG.pumpX), out)
        self.assertEqual(info["brick_points"], 2)
        off, _ = build_export_graph(self.graph, ExportOptions(brick_points=False))
        self.assertNotIn((BLDG.pumpX, BRICK.hasPoint, BLDG.propX), off)
        no_brick, _ = build_export_graph(self.graph, ExportOptions(brick=False))
        self.assertFalse(has(no_brick, rdf_export.BRICK_NS))

    def test_brick_points_port_property_belongs_to_equipment(self):
        cp, prop = BLDG.pumpX_out, BLDG.propCP
        self.graph.add((BLDG.pumpX, S223.hasConnectionPoint, cp))
        self.graph.add((cp, RDF.type, S223.OutletConnectionPoint))
        self.graph.add((cp, S223.hasProperty, prop))
        self.graph.add((prop, RDF.type, BRICK.Discharge_Water_Temperature_Sensor))
        self.graph.add((BLDG.pumpX, S223.hasProperty, BLDG.plain))          # no Brick type: no point
        self.graph.add((BLDG.plain, RDF.type, S223.QuantifiableObservableProperty))
        out, _ = build_export_graph(self.graph, ExportOptions())
        self.assertIn((prop, BRICK.isPointOf, BLDG.pumpX), out)
        self.assertNotIn((prop, BRICK.isPointOf, cp), out)
        self.assertNotIn((BLDG.plain, BRICK.isPointOf, BLDG.pumpX), out)

    def test_strip_ifc(self):
        out, _ = build_export_graph(self.graph, ExportOptions(ifc=False))
        self.assertFalse(has(out, rdf_export.IFC_NS))
        self.assertFalse(any(True for _ in out.subjects(RDF.type, REF.IFCReference)))
        self.assertFalse(any(True for _ in out.subjects(RDF.type, REF.ifcProject)))
        self.assertIn((BLDG.pumpX, RDF.type, S223.Pump), out)

    def test_strip_brick_keeps_223(self):
        out, _ = build_export_graph(self.graph, ExportOptions(brick=False))
        self.assertFalse(has(out, rdf_export.BRICK_NS))
        self.assertIn((BLDG.propX, RDF.type, S223.QuantifiableObservableProperty), out)

    def test_namespace_rename_and_prefix(self):
        new = "https://w3id.org/project/hg#"
        options = ExportOptions(namespace_map={str(BLDG): new}, prefixes={str(BLDG): "hg"}, header=True)
        out, info = build_export_graph(self.graph, options)
        self.assertFalse(has(out, str(BLDG)))
        self.assertIn((URIRef(new + "pumpX"), RDF.type, S223.Pump), out)
        self.assertEqual(dict(out.namespaces()).get("hg"), URIRef(new))
        self.assertEqual(info["ontology_iri"], "https://w3id.org/project/hg")

    def test_header_and_imports(self):
        options = ExportOptions(ontology_mode="imports", label="HG", version="2")
        out, info = build_export_graph(self.graph, options)
        iri = URIRef(info["ontology_iri"])
        self.assertIn((iri, RDF.type, OWL.Ontology), out)
        self.assertIn((iri, RDFS.label, Literal("HG")), out)
        imports = set(out.objects(iri, OWL.imports))
        self.assertIn(URIRef("http://data.ashrae.org/standard223/1.0/model/all"), imports)
        self.assertNotIn(URIRef("https://brickschema.org/schema/1.4/Brick"), imports)   # Brick off by default

    def test_skolemize(self):
        out, _ = build_export_graph(self.graph, ExportOptions(skolemize=True))
        self.assertFalse(any(isinstance(term, BNode) for t in out for term in t))
        self.assertTrue(has(out, "http://example.org/.well-known/genid/open223/"))

    def test_options_json_roundtrip_and_presets(self):
        options = rdf_export.apply_preset(ExportOptions(), "For other tools (reasoned, imports)")
        options.namespace_map = {str(BLDG): "urn:x#"}
        self.assertEqual(ExportOptions.from_json(options.to_json()), options)
        self.assertEqual(ExportOptions.from_json("garbage"), ExportOptions())
        self.assertEqual(ExportOptions.from_json('{"layout": true, "unknown": 1}').layout, True)

    def test_all_formats_write(self):
        with tempfile.TemporaryDirectory() as folder:
            for key in rdf_export.FORMATS:
                options = ExportOptions(fmt=key)
                path = rdf_export.export_path(os.path.join(folder, "model"), options)
                rdf_export.write_export(self.graph, options, path)
                self.assertTrue(os.path.getsize(path) > 0, key)


@unittest.skipUnless(HAVE_SHIFTY, "pyshifty not installed")
class ReasonedExportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from open223Builder.core.validation import S223Validator
        cls.validator = S223Validator()
        cls.graph = rdflib.Graph().parse(EXAMPLE)

    def test_reason_adds_inferences(self):
        out, info = build_export_graph(self.graph, ExportOptions(reason=True), self.validator)
        self.assertGreater(info["inferred"], 0)
        self.assertTrue(any(True for _ in out.triples((None, S223.connectedTo, None))))
        self.assertFalse(any(True for _ in self.graph.triples((None, S223.connectedTo, None))))

    def test_hierarchy_only_for_used_classes(self):
        out, _ = build_export_graph(self.graph, ExportOptions(hierarchy=True), self.validator)
        subclass = set(out.subject_objects(RDFS.subClassOf))
        self.assertTrue(subclass)
        self.assertLess(len(subclass), len(self.validator._class_hierarchy()))

    def test_inline_qudt_and_223p(self):
        options = ExportOptions(ontology_mode="inline", ontologies={"223p": True, "qudt": True, "brick": False})
        out, _ = build_export_graph(self.graph, options, self.validator)
        self.assertTrue(any(True for _ in out.triples((S223.Equipment, RDFS.subClassOf, None))))
        self.assertGreater(len(out), 5000)        # whole 223P file inlined

    def test_report_written(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "m.ttl")
            info = rdf_export.write_export(self.graph, ExportOptions(report=True), path, self.validator)
            self.assertTrue(os.path.isfile(info["report_path"]))


class DialogTest(unittest.TestCase):
    def test_options_roundtrip_through_widgets(self):
        graph = sample_graph()
        namespaces = rdf_export.used_namespaces(graph)
        self.assertIn("bldg", namespaces)
        options = ExportOptions(layout=True, reason=True, ontology_mode="inline", fmt="json-ld", header=True,
                                label="X", namespace_map={str(BLDG): "urn:hg#"}, prefixes={str(BLDG): "hg"})
        dialog = RdfExportDialog(options, namespaces)
        self.assertEqual(dialog.options(), options)

    def test_preset_selection(self):
        dialog = RdfExportDialog(ExportOptions(), {})
        index = dialog.preset.findText("Full project (re-openable)")
        dialog._apply_preset(index)
        self.assertTrue(dialog.options().layout)
        self.assertEqual(dialog.preset.currentText(), "Full project (re-openable)")
        dialog.reason_box.setChecked(True)
        self.assertEqual(dialog.preset.currentText(), "Custom")


if __name__ == "__main__":
    unittest.main()
