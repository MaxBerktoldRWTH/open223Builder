"""
BuildingMOTIF templates -> builder templates (open223Builder/core/motif_templates.py,
tools/import_motif_templates.py, insertion with a first layout in DiagramApplication.insert_file).

Run from the project root:  python -m unittest tests.test_motif_templates -v
"""
import contextlib
import io
import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import rdflib  # noqa: E402
import rdflib.compare  # noqa: E402
from rdflib import RDF  # noqa: E402

try:
    import yaml  # noqa: F401
    HAVE_YAML = True
except ImportError:
    HAVE_YAML = False

from open223Builder.core import motif_templates as mt  # noqa: E402
from open223Builder.core.namespaces import BLDG, S223  # noqa: E402

NREL = os.path.join(ROOT, "tools", "motif_sources", "nrel-223p")
GENERATED = os.path.join(ROOT, "examples", "templates", "nrel")

SAMPLE = """
inlet:
  body: >
    @prefix P: <urn:___param___#> .
    @prefix s223: <http://data.ashrae.org/standard223#> .
    P:name a s223:InletConnectionPoint ; s223:hasMedium s223:Fluid-Air ; s223:mapsTo P:mapsto .
    P:mapsto a s223:InletConnectionPoint .
  optional: ["mapsto"]
outlet:
  body: >
    @prefix P: <urn:___param___#> .
    @prefix s223: <http://data.ashrae.org/standard223#> .
    P:name a s223:OutletConnectionPoint ; s223:hasMedium s223:Fluid-Air .
box:
  body: >
    @prefix P: <urn:___param___#> .
    @prefix s223: <http://data.ashrae.org/standard223#> .
    P:name a s223:Damper ; s223:hasConnectionPoint P:in, P:out .
  dependencies:
    - template: inlet
      args: {"name": "in"}
    - template: outlet
      args: {"name": "out"}
unit:
  body: >
    @prefix P: <urn:___param___#> .
    @prefix s223: <http://data.ashrae.org/standard223#> .
    P:name a s223:AirHandlingUnit ; s223:contains P:d1 ; s223:hasConnectionPoint P:port .
  dependencies:
    - template: box
      args: {"name": "d1", "in-mapsto": "port"}
    - template: inlet
      args: {"name": "port"}
loop-a:
  body: >
    @prefix P: <urn:___param___#> .
    @prefix s223: <http://data.ashrae.org/standard223#> .
    P:name a s223:Fan .
  dependencies:
    - template: loop-b
      args: {"name": "x"}
loop-b:
  body: >
    @prefix P: <urn:___param___#> .
    @prefix s223: <http://data.ashrae.org/standard223#> .
    P:name a s223:Fan .
  dependencies:
    - template: loop-a
      args: {"name": "y"}
sensor:
  body: >
    @prefix P: <urn:___param___#> .
    @prefix s223: <http://data.ashrae.org/standard223#> .
    P:name a s223:Sensor ; s223:hasObservationLocation P:where .
"""


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


@unittest.skipUnless(HAVE_YAML, "PyYAML not installed")
class InlineTest(unittest.TestCase):
    def setUp(self):
        self.lib = mt.TemplateLibrary()
        self.lib.add_yaml(SAMPLE, "sample.yml")

    def test_dependency_parameters_get_prefix(self):
        params = self.lib.inline("box").parameters
        self.assertEqual(params, {"name", "in", "out", "in-mapsto"})
        self.assertEqual(self.lib.inline("box").optional, {"in-mapsto"})

    def test_binding_a_prefixed_parameter(self):
        unit = self.lib.inline("unit")
        # box's in-mapsto is bound to the unit's port -> not optional any more, same node
        self.assertIn("d1-in", unit.parameters)
        self.assertNotIn("d1-in-mapsto", unit.parameters)
        self.assertIn((mt.PARAM["d1-in"], S223.mapsTo, mt.PARAM["port"]), unit.body)
        self.assertEqual(unit.optional, {"port-mapsto"})

    def test_optional_parameters_are_dropped(self):
        g = mt.evaluate(self.lib.inline("box"))
        self.assertIn((BLDG["box-in"], RDF.type, S223.InletConnectionPoint), g)
        self.assertFalse(any(S223.mapsTo == p for _, p, _ in g))
        g = mt.evaluate(self.lib.inline("box"), include=["in-mapsto"])
        self.assertIn((BLDG["box-in"], S223.mapsTo, BLDG["box-in-mapsto"]), g)

    def test_labels(self):
        g = mt.evaluate(self.lib.inline("box"))
        self.assertEqual(str(g.value(BLDG["box"], rdflib.RDFS.label)), "box")
        self.assertEqual(str(g.value(BLDG["box-in"], rdflib.RDFS.label)), "in")

    def test_cycle_and_missing_template(self):
        with self.assertRaises(mt.TemplateError):
            self.lib.inline("loop-a")
        self.lib.add_yaml("""
broken:
  body: >
    @prefix P: <urn:___param___#> .
    P:name a <urn:x> .
  dependencies:
    - template: nowhere
      args: {"name": "z"}
""")
        with self.assertRaises(mt.TemplateError):
            self.lib.inline("broken")

    def test_untyped_parameters_make_a_building_block(self):
        self.assertEqual(mt.untyped_parameters(self.lib.inline("sensor")), ["where"])
        result = mt.convert_template(self.lib, "sensor", mt.load_ontology())
        self.assertFalse(result.exportable)
        self.assertTrue(mt.convert_template(self.lib, "box", mt.load_ontology()).exportable)
        self.assertFalse(mt.convert_template(self.lib, "inlet", mt.load_ontology()).exportable)


class MigrationTest(unittest.TestCase):
    PREFIX = """
        @prefix s223: <http://data.ashrae.org/standard223#> .
        @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
        @prefix bldg: <http://example.org/building#> .
    """

    @classmethod
    def setUpClass(cls):
        cls.onto = mt.load_ontology()

    def run_rules(self, ttl):
        g = rdflib.Graph().parse(data=self.PREFIX + ttl, format="turtle")
        return g, mt.migrate(g, self.onto)

    def test_cnx_becomes_asserted_relations(self):
        g, _ = self.run_rules("""
            bldg:f a s223:Fan ; s223:cnx bldg:o .
            bldg:o a s223:OutletConnectionPoint .
            bldg:i a s223:InletConnectionPoint ; s223:cnx bldg:d .
            bldg:d a s223:Duct ; s223:cnx bldg:o .
        """)
        self.assertNotIn((None, S223.cnx, None), g)
        self.assertIn((BLDG.f, S223.hasConnectionPoint, BLDG.o), g)
        self.assertIn((BLDG.o, S223.isConnectionPointOf, BLDG.f), g)
        self.assertIn((BLDG.d, S223.connectsAt, BLDG.o), g)
        self.assertIn((BLDG.d, S223.connectsAt, BLDG.i), g)
        self.assertIn((BLDG.i, S223.connectsThrough, BLDG.d), g)

    def test_classes_and_enumerations(self):
        g, changes = self.run_rules("""
            s223:MyCoil rdfs:subClassOf s223:Coil .
            bldg:c a s223:MyCoil .
            bldg:u a s223:UnitHeater, s223:Equipment .
            bldg:m a s223:ElectricMeter .
            bldg:h a s223:HeatExchanger ; s223:hasConnectionPoint bldg:w .
            bldg:w a s223:InletConnectionPoint ; s223:hasMedium s223:Fluid-Water .
            bldg:p a s223:EnumeratedObservableProperty ; s223:hasEnumerationKind s223:EnumerationKind-RunStatus .
        """)
        self.assertEqual(set(g.objects(BLDG.c, RDF.type)), {S223.Coil})
        self.assertEqual(set(g.objects(BLDG.u, RDF.type)), {S223.Equipment})
        self.assertEqual(set(g.objects(BLDG.m, RDF.type)), {S223.Equipment})
        self.assertEqual(set(g.objects(BLDG.h, RDF.type)), {S223.HydronicHeatExchanger})
        self.assertEqual(g.value(BLDG.p, S223.hasEnumerationKind), S223["Binary-OnOff"])
        self.assertNotIn((S223.MyCoil, None, None), g)            # ontology triples removed
        self.assertTrue(any(c.kind == "check" for c in changes))   # BTU meter etc. need a look

    def test_systems_sensors_and_typos(self):
        g, changes = self.run_rules("""
            bldg:s a s223:System ; s223:contains bldg:f .
            bldg:f a s223:Fan .
            bldg:x a s223:DifferentialSensor ; s223:hasObservationLocationHigh bldg:a ;
                s223:hasObservationLocationLow bldg:b .
            bldg:a s223:maspTo bldg:b .
        """)
        self.assertIn((BLDG.s, S223.hasMember, BLDG.f), g)
        self.assertNotIn((BLDG.s, S223.contains, BLDG.f), g)
        self.assertEqual(list(g.objects(BLDG.x, S223.hasObservationLocation)), [BLDG.a])
        self.assertIn((BLDG.a, S223.mapsTo, BLDG.b), g)
        self.assertFalse(any(not str(t).startswith(str(S223)) or t in self.onto
                             for t in [S223.maspTo] if (None, t, None) in g))

    def test_nothing_silent(self):
        _, changes = self.run_rules("bldg:z a s223:Gizmo .")
        self.assertTrue(any("Gizmo" in c.text for c in changes))


@unittest.skipUnless(HAVE_YAML, "PyYAML not installed")
class NrelLibraryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lib = mt.TemplateLibrary.load(NREL)
        cls.results = mt.convert_library(cls.lib)

    def test_whole_library_converts(self):
        self.assertEqual(len(self.results), 72)
        self.assertFalse([r.name for r in self.results if r.error])
        self.assertEqual(sum(r.exportable for r in self.results), 35)
        self.assertFalse(self.lib.warnings)

    def test_no_unknown_terms_left(self):
        for r in self.results:
            if r.exportable:
                self.assertFalse([c.text for c in r.changes if c.text.startswith("unknown 223P term")], r.name)

    def test_generated_files_are_current(self):
        for r in self.results:
            if not r.exportable:
                continue
            path = os.path.join(GENERATED, f"{mt.slug(r.name)}.ttl")
            self.assertTrue(os.path.isfile(path), f"run tools/import_motif_templates.py ({r.name})")
            expected = rdflib.Graph().parse(data=mt.to_turtle(r), format="turtle")
            actual = rdflib.Graph().parse(path, format="turtle")
            self.assertTrue(rdflib.compare.isomorphic(expected, actual),
                            f"{r.name}: generated file outdated, rerun tools/import_motif_templates.py")

    def test_fan_validates_without_violations(self):
        try:
            from open223Builder.core.validation import S223Validator
            import shifty  # noqa: F401
        except ImportError:
            self.skipTest("pyshifty not installed")
        fan = next(r for r in self.results if r.name == "fan")
        findings = S223Validator().validate(fan.graph)
        self.assertEqual([f.message for f in findings if f.severity == "Violation"], [])

    def test_tool_writes_report(self):
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import import_motif_templates as tool
        with tempfile.TemporaryDirectory() as out:
            self.assertEqual(quiet(tool.main, [NREL, "-o", out, "--no-validate"]), 0)
            self.assertEqual(len([f for f in os.listdir(out) if f.endswith(".ttl")]), 35)
            with open(os.path.join(out, "REPORT.md"), encoding="utf-8") as f:
                self.assertIn("Building blocks", f.read())


class InsertTest(unittest.TestCase):
    """Generated templates are inserted with a first layout, as one undo step."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_insert_lays_out_and_undoes(self):
        from open223Builder.app.window import DiagramApplication
        from open223Builder.app.scene.items import ConnectableItem, Connection
        window = DiagramApplication()
        try:
            scene = window.canvas.scene
            path = os.path.join(GENERATED, "makeup-air-unit.ttl")
            items = quiet(window.insert_file, path)
            self.assertTrue(items)
            equipment = [i for i in scene.items() if isinstance(i, ConnectableItem)]
            self.assertEqual(len(equipment), 18)
            self.assertEqual(sum(isinstance(i, Connection) for i in scene.items()), 7)
            positions = [(round(e.scenePos().x()), round(e.scenePos().y())) for e in equipment]
            self.assertGreater(len(set(positions)), len(positions) * 0.9, "items stacked on one spot")
            self.assertFalse([i for i in scene.unplaced_items if i in equipment])
            window.canvas.command_history.undo()
            self.assertFalse([i for i in scene.items() if isinstance(i, ConnectableItem)])
        finally:
            window.close()


if __name__ == "__main__":
    unittest.main()
