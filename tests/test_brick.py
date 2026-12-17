"""
Brick points in 223P models: Brick class per property, structured BACnet references,
point-list import (see core/brick.py, app/panels/points.py).

Run from the project root:  python -m unittest discover -s tests -v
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
from rdflib import RDF, URIRef, Literal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.core.namespaces import S223, QUDT, QUDTQK, QUDTU  # noqa: E402
from open223Builder.core import brick  # noqa: E402
from open223Builder.core.brick import ExternalReference  # noqa: E402
from open223Builder.core.namespaces import BACNET, BRICK, REF  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory  # noqa: E402
from open223Builder.app.scene.items import ConnectableItem, ConnectionPoint, Property, DomainSpace  # noqa: E402
from open223Builder.app.panels.points import attach_point, used_points  # noqa: E402

POINT_LIST = os.path.join(ROOT, "tests", "data", "pointlist_sample.ttl")
BOPTEST = os.path.join(ROOT, "tests", "data", "boptest.ttl")
PT = rdflib.Namespace("urn:example#")


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def load_scene(path):
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    assert quiet(load_from_turtle, scene, path, remap_uris=False)
    return scene


def save_and_reload(scene):
    g = quiet(scene_to_graph, scene)
    with tempfile.NamedTemporaryFile(suffix=".ttl", delete=False) as handle:
        tmp = handle.name
    try:
        g.serialize(destination=tmp, format="turtle")
        return g, load_scene(tmp)
    finally:
        os.remove(tmp)


def first_equipment(scene):
    return next(i for i in scene.items()
                if isinstance(i, ConnectableItem) and not isinstance(i, DomainSpace))


class CatalogTest(unittest.TestCase):

    def test_catalog_loaded(self):
        cat = brick.load_brick_catalog()
        self.assertTrue(cat.brick_version.startswith("1.4"))
        self.assertGreater(len(cat.points), 800)

    def test_candidates_follow_223_property(self):
        cat = brick.load_brick_catalog()
        sensors = cat.candidates(S223.QuantifiableObservableProperty, None, QUDTQK.Temperature,
                                 S223["Water-HotWater"])
        self.assertTrue(sensors)
        self.assertTrue(all(p.kind in ("Sensor", "Status", "Alarm") for p in sensors))
        self.assertIn("Hot_Water", sensors[0].substances)
        self.assertNotIn("Air", {s for p in sensors for s in p.substances})
        setpoints = cat.candidates(S223.QuantifiableActuatableProperty, S223["Aspect-Setpoint"])
        self.assertTrue(all(p.kind == "Setpoint" for p in setpoints))
        commands = cat.candidates(S223.QuantifiableActuatableProperty)
        self.assertIn("Valve_Command", {p.name for p in commands})
        self.assertTrue(all(p.kind == "Command" for p in commands))

    def test_deprecated_kind_from_name(self):
        point = brick.load_brick_catalog().get(BRICK.Supply_Hot_Water_Temperature_Setpoint)
        self.assertEqual(point.kind, "Setpoint")
        self.assertTrue(point.deprecated)

    def test_hierarchy_and_search(self):
        cat = brick.load_brick_catalog()
        self.assertEqual(set(cat.children("Point")),
                         {"Sensor", "Setpoint", "Command", "Status", "Alarm", "Parameter"})
        self.assertIn("Temperature_Sensor", cat.children("Sensor"))
        self.assertIn("Air_Temperature_Sensor", cat.children("Temperature_Sensor"))
        path = cat.ancestors("Air_Temperature_Sensor")
        self.assertEqual(path[0], "Sensor")
        self.assertEqual(path[-1], "Air_Temperature_Sensor")
        hits = [p.name for p in cat.search("supply air temp sensor")]
        self.assertIn("Supply_Air_Temperature_Sensor", hits)
        self.assertTrue(all("Supply" in n and "Air" in n and "Sensor" in n for n in hits))
        self.assertFalse(any(p.deprecated for p in cat.search("temperature")))


class PointListTest(unittest.TestCase):

    def test_read_point_list(self):
        records = {r.name: r for r in brick.read_point_list(POINT_LIST)}
        self.assertEqual(set(records), {"reaTSup_y", "oveMixValSup_u", "oveTSetSup_u"})
        r = records["reaTSup_y"]
        self.assertEqual(r.uri, str(PT.reaTSup_y))
        self.assertEqual(r.brick_class, str(BRICK.Leaving_Hot_Water_Temperature_Sensor))
        self.assertEqual(r.unit, str(QUDTU.K))
        self.assertEqual(r.reference.object_identifier, "analog-input,35")
        self.assertEqual(r.reference.device_identifier, "device,599")
        self.assertEqual(r.reference.device, str(PT["boptest-proxy-device"]))

    def test_attach_point_writes_pattern_and_round_trips(self):
        scene = load_scene(BOPTEST)
        record = {r.name: r for r in brick.read_point_list(POINT_LIST)}["reaTSup_y"]
        target = first_equipment(scene)
        prop, reason = attach_point(scene, record, target)
        self.assertIsNotNone(prop, reason)
        self.assertEqual(prop.property_type, S223.QuantifiableObservableProperty)
        self.assertEqual(prop.quantity_kind, QUDTQK.Temperature)

        g, reloaded = save_and_reload(scene)
        p = PT.reaTSup_y
        self.assertIn((target.inst_uri, S223.hasProperty, p), g)
        self.assertIn((p, RDF.type, S223.QuantifiableObservableProperty), g)
        self.assertIn((p, RDF.type, BRICK.Leaving_Hot_Water_Temperature_Sensor), g)
        self.assertEqual(g.value(p, QUDT.hasUnit), g.value(p, BRICK.hasUnit))
        node = g.value(p, S223.hasExternalReference)
        self.assertNotIsInstance(node, Literal)
        self.assertEqual(node, g.value(p, REF.hasExternalReference))
        self.assertIn((node, RDF.type, S223.BACnetExternalReference), g)
        self.assertIn((node, RDF.type, REF.BACnetReference), g)
        self.assertEqual(str(g.value(node, BACNET["object-identifier"])), "analog-input,35")
        self.assertEqual(g.value(node, BACNET.objectOf), PT["boptest-proxy-device"])

        props = used_points(reloaded)
        self.assertIn(str(p), props)
        loaded = props[str(p)]
        self.assertEqual(loaded.brick_class, BRICK.Leaving_Hot_Water_Temperature_Sensor)
        self.assertEqual(loaded.property_type, S223.QuantifiableObservableProperty)
        self.assertEqual(loaded.external_reference.object_name, "reaTSup_y")
        self.assertEqual(loaded.external_reference.device, str(PT["boptest-proxy-device"]))

    def test_duplicate_and_undo(self):
        scene = load_scene(BOPTEST)
        record = brick.read_point_list(POINT_LIST)[0]
        target = first_equipment(scene)
        prop, _ = attach_point(scene, record, target)
        self.assertIsNotNone(prop)
        again, reason = attach_point(scene, record, target)
        self.assertIsNone(again)
        self.assertIn("already used", reason)
        scene.command_history.undo()
        self.assertNotIn(record.uri, used_points(scene))
        self.assertNotIn(URIRef(record.uri), set(quiet(scene_to_graph, scene).subjects()))
        again, _ = attach_point(scene, record, target)
        self.assertIsNotNone(again)


class ReferenceTest(unittest.TestCase):

    def test_problems(self):
        self.assertFalse(ExternalReference(object_identifier="analog-input,35",
                                           device_identifier="device,599").problems())
        self.assertTrue(ExternalReference(object_identifier="AI35").problems())

    def test_external_reference_shapes(self):
        """No 223P violation on external references for the BOPTEST example (was 60 before)."""
        from open223Builder.core.validation import S223Validator
        scene = load_scene(BOPTEST)
        record = brick.read_point_list(POINT_LIST)[0]
        attach_point(scene, record, first_equipment(scene))
        findings = quiet(S223Validator().validate, quiet(scene_to_graph, scene))
        bad = [f for f in findings if "ExternalReference" in f"{f.message} {f.path} {f.constraint}"]
        self.assertEqual(bad, [], [f.message for f in bad[:3]])


if __name__ == "__main__":
    unittest.main()
