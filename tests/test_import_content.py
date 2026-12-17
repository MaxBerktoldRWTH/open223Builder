"""
*Content* options of the IFC import (ifc/content.py): graph filters on HG.ifc (needs open223-ifc +
ifcopenshell) and on the Turtle sample, the scene import, option persistence and the dialog panel.

Run from the project root:  python -m unittest tests.test_import_content -v
"""
import contextlib
import io
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from rdflib import RDF  # noqa: E402

from open223Builder.app.dialogs import hvac_import  # noqa: E402
from open223Builder.ifc import content as import_content
from open223Builder.ifc.content import ContentOptions  # noqa: E402
from open223Builder.ifc.options import IfcImportOptions  # noqa: E402
from open223Builder.ifc import converter as ifc_converter  # noqa: E402
from open223Builder.core.namespaces import IFCOWL  # noqa: E402
from open223Builder.core.namespaces import S223  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "data", "hvac_mapping_sample.ttl")
HG_IFC = os.environ.get("OPEN223_TEST_IFC") or os.path.join(ROOT, "tests", "data", "HG.ifc")  # not published: building model of the E.ON ERC main building


def _have_ifc() -> bool:
    try:
        import ifcopenshell  # noqa: F401
    except ImportError:
        return False
    return ifc_converter.available() and os.path.isfile(HG_IFC)


def subjects(g, cls):
    return set(g.subjects(RDF.type, cls))


def owner(g, cp):
    return g.value(cp, S223.isConnectionPointOf) or next(g.subjects(S223.hasConnectionPoint, cp), None)


class Integrity:
    """Checks every filtered graph must pass."""

    def check(self, g):
        for conn in subjects(g, S223.Pipe) | subjects(g, S223.Duct) | subjects(g, S223.Connection):
            cps = list(g.objects(conn, S223.connectsAt))
            self.assertEqual(len(cps), 2, conn)
            for cp in cps:
                self.assertIn((cp, RDF.type, None), g, cp)
                self.assertIsNotNone(owner(g, cp), cp)
        for s, o in g.subject_objects(S223.hasProperty):
            self.assertIn((o, RDF.type, None), g)
        for s, o in g.subject_objects(S223.observes):
            self.assertIn((o, RDF.type, None), g)


@unittest.skipUnless(_have_ifc(), "needs open223-ifc, ifcopenshell and tests/data/HG.ifc")
class HgFilterTest(unittest.TestCase, Integrity):

    @classmethod
    def setUpClass(cls):
        cls.preview = hvac_import.read_preview(HG_IFC)
        cls.graph = cls.preview.graph

    def run_filter(self, **kwargs):
        result = import_content.apply(self.preview, self.graph, ContentOptions(**kwargs))
        self.check(result.graph)
        return result

    def test_default_is_unchanged(self):
        self.assertIs(import_content.apply(self.preview, self.graph, ContentOptions()).graph, self.graph)
        self.assertIs(import_content.apply(self.preview, self.graph, ContentOptions(ifc_metadata=False)).graph,
                      self.graph)

    def test_only_sensor_values(self):
        r = self.run_filter(properties="sensor_values")
        g = r.graph
        observed = set(g.objects(None, S223.observes))
        self.assertTrue(observed)
        self.assertEqual(set(g.objects(None, S223.hasProperty)) - observed, set())
        self.assertFalse(list(g.subject_objects(S223.actuatedByProperty)))
        self.assertEqual(len(observed), len(set(self.graph.objects(None, S223.observes))))
        self.assertGreater(r.left_out["datapoints"], 0)

    def test_no_properties(self):
        g = self.run_filter(properties="none").graph
        self.assertFalse(list(g.subject_objects(S223.hasProperty)))
        self.assertFalse(list(g.subject_objects(S223.observes)))

    def test_no_domain_spaces(self):
        r = self.run_filter(domain_spaces=False)
        g = r.graph
        self.assertFalse(subjects(g, S223.DomainSpace))
        self.assertFalse(subjects(g, S223.Zone))                       # need DomainSpaces
        for radiator in subjects(g, S223.Radiator):                    # 223P requires the air port
            air = [cp for cp in g.objects(radiator, S223.hasConnectionPoint)
                   if (cp, RDF.type, S223.BidirectionalConnectionPoint) in g]
            self.assertTrue(air, radiator)
        self.assertGreater(r.kept_ports, 0)
        for cp in g.subjects(RDF.type, None):                          # no other loose ex-room port
            if str(cp).endswith("_air") and not list(g.objects(cp, S223.connectsThrough)):
                self.assertIn((owner(g, cp), RDF.type, S223.Radiator), g, cp)
        sensors = subjects(g, S223.ConcentrationSensor)
        self.assertTrue(sensors)
        for s in sensors:                                              # property moved to the room
            prop = g.value(s, S223.observes)
            self.assertIsNotNone(prop, s)
            host = next(g.subjects(S223.hasProperty, prop))
            self.assertIn((host, RDF.type, S223.PhysicalSpace), g)
            self.assertIsNone(g.value(s, S223.hasObservationLocation))
        self.assertGreater(r.moved_properties, 0)

    def test_no_room_air_links(self):
        g = self.run_filter(room_air=False).graph
        domains = subjects(g, S223.DomainSpace)
        self.assertEqual(len(domains), len(subjects(self.graph, S223.DomainSpace)))
        for ds in domains:
            for cp in g.objects(ds, S223.hasConnectionPoint):
                self.assertFalse(list(g.objects(cp, S223.connectsThrough)), cp)

    def test_no_systems_no_zones(self):
        g = self.run_filter(systems=False, zones=False).graph
        self.assertFalse(subjects(g, S223.System))
        self.assertFalse(subjects(g, S223.Zone))
        self.assertEqual(len(subjects(g, S223.Pump)), len(subjects(self.graph, S223.Pump)))

    def test_storeys_without_rooms(self):
        g = self.run_filter(spatial="storeys").graph
        spaces = subjects(g, S223.PhysicalSpace)
        self.assertTrue(spaces)
        self.assertFalse([s for s in spaces if (s, RDF.type, IFCOWL.IfcSpace) in g])
        self.assertFalse(subjects(g, S223.DomainSpace))
        for radiator in subjects(g, S223.Radiator):
            self.assertIn((g.value(radiator, S223.hasPhysicalLocation), RDF.type, IFCOWL.IfcBuildingStorey), g)

    def test_no_spaces(self):
        g = self.run_filter(spatial="none").graph
        self.assertFalse(subjects(g, S223.PhysicalSpace))
        self.assertFalse(list(g.subject_objects(S223.hasPhysicalLocation)))

    def test_no_unconnected_equipment(self):
        r = self.run_filter(unconnected=False)
        g = r.graph
        loose = import_content._unconnected(g, self.preview.elements, None)
        self.assertEqual(loose, set())

    def test_water_only(self):
        g = self.run_filter(network="water").graph
        self.assertFalse(subjects(g, S223.Duct))
        self.assertEqual(len(subjects(g, S223.Pipe)), len(subjects(self.graph, S223.Pipe)))
        self.assertTrue(subjects(g, S223.AirHandlingUnit))             # on both networks

    def test_air_only(self):
        g = self.run_filter(network="air").graph
        self.assertFalse(subjects(g, S223.Pipe))
        self.assertFalse(subjects(g, S223.Pump))
        self.assertTrue(subjects(g, S223.Duct))

    def test_everything_off(self):
        self.run_filter(properties="none", domain_spaces=False, zones=False, systems=False, spatial="none",
                        unconnected=False, network="water")


class SampleTest(unittest.TestCase, Integrity):
    """Turtle input: the same filters, and the import into a scene."""

    @classmethod
    def setUpClass(cls):
        cls.preview = hvac_import.read_preview(SAMPLE)

    def test_filters_on_turtle(self):
        for kwargs in ({"properties": "sensor_values"}, {"domain_spaces": False}, {"room_air": False},
                       {"systems": False}, {"spatial": "storeys"}, {"spatial": "none"}, {"unconnected": False},
                       {"network": "air"}, {"network": "water"}):
            with self.subTest(**kwargs):
                self.check(import_content.apply(self.preview, self.preview.graph, ContentOptions(**kwargs)).graph)

    def test_import_into_scene(self):
        from open223Builder.app.scene.commands import CommandHistory
        from open223Builder.app.scene.items import DomainSpace
        from open223Builder.app.window import DiagramScene
        scene = DiagramScene()
        scene.command_history = CommandHistory()
        with contextlib.redirect_stdout(io.StringIO()):
            result = hvac_import.build_import(scene, self.preview, (), None,
                                              content=ContentOptions(domain_spaces=False, systems=False,
                                                                     ifc_metadata=False))
        scene.command_history.push(result.command)
        self.assertFalse([i for i in scene.items() if isinstance(i, DomainSpace)])
        self.assertFalse([i for i in scene.items() if getattr(i, 'ifc_reference', None) is not None])
        self.assertIn("domain spaces", result.content_summary)


class OptionsTest(unittest.TestCase):

    def test_round_trip_and_summary(self):
        content = ContentOptions(properties="sensor_values", domain_spaces=False, network="air",
                                 ifc_metadata=False)
        opts = IfcImportOptions(content=content)
        back = IfcImportOptions.from_json(opts.to_json())
        self.assertEqual(back.content, content)
        self.assertEqual(IfcImportOptions.from_json("{}").content, ContentOptions())
        self.assertEqual(ContentOptions.from_dict({"properties": "bogus", "zones": 0}),
                         ContentOptions(zones=False))
        self.assertEqual(ContentOptions().summary(), "everything")
        self.assertIn("air network only", content.summary())

    def test_dialog_panel(self):
        preview = hvac_import.read_preview(SAMPLE)
        opts = IfcImportOptions(content=ContentOptions(zones=False))
        dialog = hvac_import._make_dialog_class()(preview, set(), options=opts)
        self.assertFalse(dialog.options().content.zones)
        dialog.content_panel.domain_spaces.setChecked(False)
        self.assertFalse(dialog.content_panel.room_air.isEnabled())
        dialog.content_panel.properties.setCurrentIndex(dialog.content_panel.properties.findData("none"))
        content = dialog.options().content
        self.assertEqual((content.domain_spaces, content.properties), (False, "none"))
        self.assertIn("no datapoints", dialog.content_box.button.text())
        dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()
