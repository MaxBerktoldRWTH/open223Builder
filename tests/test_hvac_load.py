"""
F1 of documentation/IFC_HVAC_IMPORT_SPEC.md: open 223 models made by other tools (ifcPlus mapping)
that have no layout. Checks, generically for any such file:

* every 223 triple of the input survives open → save, except the derived relations that are
  dropped on purpose (model_io.DERIVED_RELATIONS) – unknown things are passed through unchanged;
* a second load/save gives the same graph;
* IRIs are kept, items without layout are reported, flow hints are kept.

Input: tests/data/hvac_mapping_sample.ttl (all patterns of the mapping output, small).

Run from the project root:  python -m unittest tests.test_hvac_load -v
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
from rdflib.compare import to_isomorphic, graph_diff  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.core.namespaces import S223, BLDG, RDFS  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory  # noqa: E402
from open223Builder.app.scene.items import (  # noqa: E402
    ConnectableItem, DomainSpace, PhysicalSpace, Connection, Property, SystemItem)
from open223Builder.core import model_io  # noqa: E402

from open223Builder.core.namespaces import DCTERMS  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "data", "hvac_mapping_sample.ttl")


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def load(path):
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    assert quiet(load_from_turtle, scene, path, remap_uris=False), f"could not load {path}"
    return scene


def model_triples(graph):
    """
    223 content: no layout triples, no derived relations, no empty labels. Simple literals are
    compared as xsd:string (the same in RDF 1.1; the builder writes labels with the datatype).
    """
    out = set()
    for s, p, o in graph:
        if model_io.is_layout(p) or p in model_io.DERIVED_RELATIONS:
            continue
        if p == RDFS.label and str(o) == "":
            continue      # an empty label carries no information and is not written
        if isinstance(o, rdflib.Literal) and o.datatype is None and not o.language:
            o = rdflib.Literal(str(o), datatype=rdflib.XSD.string)
        out.add((s, p, o))
    return out


def lost_triples(path, scene=None):
    original = rdflib.Graph().parse(path, format="turtle")
    scene = scene or load(path)
    saved = quiet(scene_to_graph, scene)
    return model_triples(original) - model_triples(saved), saved


def round_trip_twice(scene):
    first = quiet(scene_to_graph, scene)
    with tempfile.NamedTemporaryFile(suffix=".ttl", delete=False) as handle:
        tmp = handle.name
    try:
        first.serialize(destination=tmp, format="turtle")
        second = quiet(scene_to_graph, load(tmp))
    finally:
        os.remove(tmp)
    return first, second


def by_uri(scene):
    return {getattr(i, 'inst_uri', None): i for i in scene.items() if getattr(i, 'inst_uri', None) is not None}


class HvacSampleLoadTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.scene = load(SAMPLE)
        cls.items = by_uri(cls.scene)

    def test_no_model_triple_lost(self):
        lost, _ = lost_triples(SAMPLE, self.scene)
        self.assertFalse(lost, f"{len(lost)} triple(s) lost, e.g. {sorted(lost)[:8]}")

    def test_stable_second_round_trip(self):
        first, second = round_trip_twice(self.scene)
        iso1, iso2 = to_isomorphic(first), to_isomorphic(second)
        if iso1 != iso2:
            _, only1, only2 = graph_diff(iso1, iso2)
            self.fail(f"graph changed\nonly in 1st: {sorted(only1)[:8]}\nonly in 2nd: {sorted(only2)[:8]}")

    def test_iris_kept_and_items_created(self):
        self.assertIsInstance(self.items.get(BLDG["121"]), PhysicalSpace)
        self.assertIsInstance(self.items.get(BLDG["121_HVAC"]), DomainSpace)
        self.assertIsInstance(self.items.get(BLDG["158326"]), ConnectableItem)          # pump
        self.assertIsInstance(self.items.get(BLDG["238063_junction"]), ConnectableItem)
        self.assertIsInstance(self.items.get(BLDG["351570_to_j"]), Connection)
        self.assertIsInstance(self.items.get(BLDG["63301_air_to_space"]), Connection)  # outlet ↔ bidirectional
        self.assertIsInstance(self.items.get(BLDG["400003_ext_to_63301"]), Connection)
        self.assertIsInstance(self.items.get(BLDG["409538"]), SystemItem)
        self.assertNotIn(BLDG["158748"], self.items)                                   # untyped: not drawn

    def test_derived_relations_not_written(self):
        saved = quiet(scene_to_graph, self.scene)
        for p in model_io.DERIVED_RELATIONS:
            self.assertFalse(list(saved.triples((None, p, None))), f"{p} written")

    def test_flow_hints_and_direction(self):
        self.assertEqual(self.scene.flow_hints[BLDG["351570_to_j"]], (BLDG["158326"], BLDG["238063_junction"]))
        conn = self.items[BLDG["63301_air_to_space"]]
        self.assertEqual(conn.source.inst_uri, BLDG["63301_air"])     # outlet side is the source

    def test_unplaced_and_report(self):
        report = self.scene.load_report
        self.assertGreater(report['unplaced'], 0)
        self.assertEqual(len(self.scene.unplaced_items), report['unplaced'])
        self.assertIn(str(BLDG["158748"]), report['not_drawn_examples'])
        self.assertGreater(report['derived_dropped'], 0)

    def test_unknown_triples_passed_through(self):
        saved = quiet(scene_to_graph, self.scene)
        self.assertIn((BLDG["158326"], DCTERMS.identifier, rdflib.Literal("2XyZ$abcdefghijklmnopq")), saved)
        self.assertIn((BLDG["327043_value"], S223.ofSubstance, S223["Constituent-CO2"]), saved)
        self.assertIn((BLDG["409538"], S223.hasMember, BLDG["158748"]), saved)          # link to undrawable
        self.assertIn((BLDG["158748"], S223.hasConnectionPoint, BLDG["351597"]), saved)

    def test_property_values_and_medium(self):
        saved = quiet(scene_to_graph, self.scene)
        self.assertIn((BLDG["121_HVAC_heating"], S223.hasValue, rdflib.Literal(True)), saved)
        self.assertIn((BLDG["121_HVAC_setpoint"], S223.hasValue,
                       rdflib.Literal("294.15", datatype=rdflib.XSD.double)), saved)
        self.assertIn((BLDG["309382_value"], S223.ofMedium, S223["Fluid-Air"]), saved)
        prop = self.items[BLDG["121_HVAC_setpoint"]]
        self.assertIsInstance(prop, Property)

    def test_deleted_item_drops_its_pass_through(self):
        scene = load(SAMPLE)
        system = by_uri(scene)[BLDG["409538"]]
        scene.removeItem(system)
        saved = quiet(scene_to_graph, scene)
        self.assertNotIn((BLDG["409538"], S223.hasMember, BLDG["158748"]), saved)
        pump = by_uri(scene)[BLDG["158326"]]
        for cp in list(pump.connection_points):
            for item in scene.items():
                if isinstance(item, Connection) and cp in (item.source, item.target):
                    scene.removeItem(item)
        scene.removeItem(pump)
        saved = quiet(scene_to_graph, scene)
        self.assertNotIn((BLDG["158326"], DCTERMS.identifier, rdflib.Literal("2XyZ$abcdefghijklmnopq")), saved)


if __name__ == "__main__":
    unittest.main()
