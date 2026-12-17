"""
IFC import spec F4: File → Import IFC… (app/dialogs/hvac_import.py).

Run from the project root:  python -m unittest tests.test_hvac_import -v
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

from open223Builder.core.namespaces import BLDG  # noqa: E402
from open223Builder.ifc.reference import IfcReference  # noqa: E402
from open223Builder.app.window import DiagramScene, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory  # noqa: E402
from open223Builder.app.scene.items import PhysicalSpace, DomainSpace  # noqa: E402
from open223Builder.app.dialogs import hvac_import  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "data", "hvac_mapping_sample.ttl")


def new_scene():
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    return scene


def by_uri(scene):
    return {getattr(i, 'inst_uri', None): i for i in scene.items() if getattr(i, 'inst_uri', None) is not None}


def do_import(scene, preview, excluded=(), ifc_path=None):
    result = hvac_import.build_import(scene, preview, excluded, ifc_path)
    scene.command_history.push(result.command)
    return result


class PreviewTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.preview = hvac_import.read_preview(SAMPLE)

    def test_classification(self):
        el = self.preview.elements
        self.assertEqual(el[BLDG["158326"]].kind, "equipment")
        self.assertEqual(el[BLDG["121"]].kind, "space")
        self.assertEqual(el[BLDG["121_HVAC"]].kind, "domain")
        self.assertEqual(el[BLDG["351570_to_j"]].kind, "connection")
        self.assertEqual(el[BLDG["409538"]].kind, "system")
        self.assertIn(BLDG["158748"], self.preview.not_drawable)

    def test_rooms_and_storeys(self):
        el = self.preview.elements
        self.assertEqual(el[BLDG["207722"]].room, BLDG["121"])        # hasPhysicalLocation
        self.assertEqual(el[BLDG["309382"]].room, BLDG["121"])        # sensor observing the DomainSpace
        self.assertEqual(el[BLDG["63301"]].room, BLDG["122"])
        self.assertEqual(el[BLDG["207722"]].storey, BLDG["32"])
        self.assertEqual(el[BLDG["400002"]].container, BLDG["400001"])
        self.assertIn(BLDG["409538"], el[BLDG["158326"]].systems)

    def test_dependents(self):
        drop = hvac_import.dependents(self.preview, {BLDG["158326"]})
        self.assertIn(BLDG["351570"], drop)              # its connection point
        self.assertIn(BLDG["351570_to_j"], drop)         # the pipe at that point
        self.assertNotIn(BLDG["238063_junction"], drop)
        drop = hvac_import.dependents(self.preview, {BLDG["121"]})
        self.assertIn(BLDG["121_HVAC"], drop)            # DomainSpace of the left-out room
        self.assertIn(BLDG["121_HVAC_setpoint"], drop)   # and its properties
        drop = hvac_import.dependents(self.preview, {BLDG["400001"]})
        self.assertIn(BLDG["400002"], drop)              # contained fan goes with the AHU


NETWORK_SAMPLE = """
@prefix s223: <http://data.ashrae.org/standard223#> .
@prefix bldg: <http://example.org/building#> .
bldg:room a s223:PhysicalSpace ; s223:encloses bldg:ds .
bldg:ds a s223:DomainSpace ; s223:hasConnectionPoint bldg:ds_in .
bldg:ds_in a s223:InletConnectionPoint ; s223:ofMedium s223:Fluid-Air .
bldg:rad a s223:Radiator ; s223:hasConnectionPoint bldg:rad_w, bldg:rad_a .
bldg:rad_w a s223:InletConnectionPoint ; s223:ofMedium s223:Water-HotWater .
bldg:rad_a a s223:OutletConnectionPoint ; s223:ofMedium s223:Fluid-Air .
bldg:valve a s223:TwoWayValve ; s223:hasConnectionPoint bldg:v_out .
bldg:v_out a s223:OutletConnectionPoint ; s223:ofMedium s223:Water-HotWater .
bldg:pipe a s223:Pipe ; s223:connectsAt bldg:v_out, bldg:rad_w .
bldg:air a s223:Connection ; s223:connectsAt bldg:rad_a, bldg:ds_in .
bldg:diffuser a s223:Equipment ; s223:hasConnectionPoint bldg:d_out .
bldg:d_out a s223:OutletConnectionPoint ; s223:ofMedium s223:Fluid-Air .
bldg:ahu a s223:AirHandlingUnit ; s223:hasConnectionPoint bldg:ahu_a, bldg:ahu_w .
bldg:ahu_a a s223:OutletConnectionPoint ; s223:ofMedium s223:Fluid-Air .
bldg:ahu_w a s223:InletConnectionPoint ; s223:ofMedium s223:Water-ChilledWater .
bldg:duct a s223:Duct ; s223:connectsAt bldg:ahu_a, bldg:d_in .
bldg:diffuser s223:hasConnectionPoint bldg:d_in .
bldg:d_in a s223:InletConnectionPoint ; s223:ofMedium s223:Fluid-Air .
bldg:pump a s223:Pump ; s223:hasConnectionPoint bldg:p_out .
bldg:p_out a s223:OutletConnectionPoint ; s223:ofMedium s223:Water-ChilledWater .
bldg:chw a s223:Pipe ; s223:connectsAt bldg:p_out, bldg:ahu_w .
bldg:loose a s223:Fan ; s223:hasConnectionPoint bldg:f_out .
bldg:f_out a s223:OutletConnectionPoint ; s223:ofMedium s223:Fluid-Air .
bldg:sensor_pipe a s223:TemperatureSensor ; s223:hasObservationLocation bldg:valve .
bldg:sensor_room a s223:TemperatureSensor ; s223:hasObservationLocation bldg:ds .
"""


class NetworkTest(unittest.TestCase):

    def test_networks_of(self):
        import rdflib
        g = rdflib.Graph()
        g.parse(data=NETWORK_SAMPLE, format="turtle")
        nets = hvac_import.networks_of(hvac_import.preview_from_graph(g, "sample.ttl"))
        self.assertEqual(nets[BLDG["rad"]], {"water"})          # air port only leads to the room
        self.assertEqual(nets[BLDG["valve"]], {"water"})
        self.assertEqual(nets[BLDG["diffuser"]], {"air"})
        self.assertEqual(nets[BLDG["ahu"]], {"air", "water"})   # duct and pipe connected
        self.assertEqual(nets[BLDG["loose"]], {"air"})          # no connection: its port media
        self.assertEqual(nets[BLDG["sensor_pipe"]], {"water"})  # follows its observation location
        self.assertNotIn(BLDG["sensor_room"], nets)              # room sensor: all networks
        self.assertNotIn(BLDG["room"], nets)

    def test_medium(self):
        S = "http://data.ashrae.org/standard223#"
        self.assertEqual(hvac_import.network_of_medium(rdflib_uri(S + "Water-GlycolSolution")), "water")
        self.assertEqual(hvac_import.network_of_medium(rdflib_uri(S + "Refrigerant-R-410A")), "water")
        self.assertEqual(hvac_import.network_of_medium(rdflib_uri(S + "Fluid-Air")), "air")
        self.assertIsNone(hvac_import.network_of_medium(rdflib_uri(S + "Electricity-AC")))
        self.assertIsNone(hvac_import.network_of_medium(None))


def rdflib_uri(text):
    from rdflib import URIRef
    return URIRef(text)


class ImportTest(unittest.TestCase):

    def test_import_keeps_iris_and_is_one_undo_step(self):
        scene = new_scene()
        result = do_import(scene, hvac_import.read_preview(SAMPLE))
        items = by_uri(scene)
        self.assertIn(BLDG["158326"], items)
        self.assertIn(BLDG["121_HVAC"], items)
        self.assertNotEqual((items[BLDG["207722"]].pos().x(), items[BLDG["207722"]].pos().y()), (0.0, 0.0))
        self.assertGreater(len(result.items), 10)
        scene.command_history.undo()
        self.assertFalse([i for i in scene.items() if getattr(i, 'inst_uri', None) == BLDG["158326"]])
        scene.command_history.redo()
        self.assertIn(BLDG["158326"], by_uri(scene))

    def test_excluded_elements_are_left_out(self):
        scene = new_scene()
        do_import(scene, hvac_import.read_preview(SAMPLE), excluded={BLDG["158326"], BLDG["122"], BLDG["63301"]})
        items = by_uri(scene)
        self.assertNotIn(BLDG["158326"], items)
        self.assertNotIn(BLDG["351570_to_j"], items)
        self.assertNotIn(BLDG["122_HVAC"], items)
        self.assertIn(BLDG["207722"], items)
        saved = scene_to_graph(scene)
        self.assertFalse(list(saved.triples((BLDG["158326"], None, None))))

    def test_second_import_skips_existing_and_reuses_rooms(self):
        scene = new_scene()
        do_import(scene, hvac_import.read_preview(SAMPLE))
        count = len(scene.items())
        result = do_import(scene, hvac_import.read_preview(SAMPLE))
        self.assertGreater(result.skipped_existing, 0)
        self.assertGreater(result.reused_rooms, 0)
        self.assertEqual(len([i for i in scene.items() if getattr(i, 'inst_uri', None) == BLDG["121"]]), 1)
        self.assertLessEqual(len(scene.items()), count + 2)

    def test_room_from_spatial_import_is_reused_by_iri(self):
        scene = new_scene()
        room = PhysicalSpace(inst_uri=BLDG["121"])
        room.label = "Office"
        room.ifc_reference = IfcReference(global_id="15F17UGbz3AwBWtTNEyQkQ")
        scene.addItem(room)
        do_import(scene, hvac_import.read_preview(SAMPLE))
        rooms = [i for i in scene.items() if isinstance(i, PhysicalSpace) and i.inst_uri == BLDG["121"]]
        self.assertEqual(rooms, [room])
        self.assertIn(BLDG["121_HVAC"], room.enclosed_domain_spaces)
        ds = by_uri(scene)[BLDG["121_HVAC"]]
        self.assertIsInstance(ds, DomainSpace)
        storey = by_uri(scene)[BLDG["32"]]
        self.assertIn(room, storey.contained_items)


class DialogTest(unittest.TestCase):

    def test_separate_networks_only_with_floor_plan(self):
        dialog = hvac_import._make_dialog_class()(hvac_import.read_preview(SAMPLE), set())
        self.assertFalse(dialog.separate_networks())             # off by default
        dialog.separate_check.setChecked(True)
        self.assertTrue(dialog.separate_networks())
        dialog.layout_combo.setCurrentIndex(dialog.layout_combo.findData("auto"))
        self.assertFalse(dialog.separate_networks())

    def test_guess_ifc(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            ifc = os.path.join(folder, "HG.ifc")
            open(ifc, "w").close()
            self.assertEqual(hvac_import.guess_ifc(os.path.join(folder, "HG_223.ttl")), ifc)


if __name__ == "__main__":
    unittest.main()
