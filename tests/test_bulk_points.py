"""
F6 of documentation/IFC_HVAC_IMPORT_SPEC.md: data points in bulk (app/dialogs/bulk_points.py).

Run from the project root:  python -m unittest tests.test_bulk_points -v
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

from open223Builder.core.namespaces import BLDG, S223  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory  # noqa: E402
from open223Builder.app.scene.items import ConnectableItem, Property  # noqa: E402
from open223Builder.app.dialogs import bulk_points  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "data", "hvac_mapping_sample.ttl")


def load():
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    with contextlib.redirect_stdout(io.StringIO()):
        assert load_from_turtle(scene, SAMPLE, remap_uris=False)
    return scene


def add_pumps(scene, n=3):
    pumps = []
    for i in range(n):
        pump = ConnectableItem(type_uri=S223.Pump, inst_uri=BLDG[f"extra_pump_{i}"])
        pump.label = f"P{i}"
        scene.addItem(pump)
        pumps.append(pump)
    return pumps


class BactwinBulkTest(unittest.TestCase):

    def test_all_pumps_one_undo_step(self):
        scene = load()
        add_pumps(scene)
        groups = bulk_points.equipment_by_class(scene)
        pumps = groups[S223.Pump]
        self.assertEqual(len(pumps), 4)
        template = bulk_points.templates_for_class(S223.Pump)[0]
        missing = bulk_points.missing_count(pumps, template)
        self.assertGreater(missing, 0)
        command = bulk_points.bactwin_command(pumps, template)
        scene.command_history.push(command)
        self.assertEqual(bulk_points.missing_count(pumps, template), 0)
        self.assertTrue(all(p.properties for p in pumps))
        self.assertIsNone(bulk_points.bactwin_command(pumps, template))   # nothing added twice
        scene.command_history.undo()
        self.assertEqual(bulk_points.missing_count(pumps, template), missing)


class BacnetBulkTest(unittest.TestCase):

    def test_object_types_and_numbering(self):
        scene = load()
        pumps = add_pumps(scene, 2)
        template = bulk_points.templates_for_class(S223.Pump)[0]
        scene.command_history.push(bulk_points.bactwin_command(pumps, template))
        props = bulk_points.properties_of(pumps)
        plan = bulk_points.reference_plan(props, device_instance=1001, start=10)
        self.assertEqual(len(plan), len(props))
        ids = [ref.object_identifier for _, ref in plan]
        self.assertEqual(len(ids), len(set(ids)))                       # unique per device
        for prop, ref in plan:
            obj_type, number = ref.object_identifier.split(",")
            self.assertEqual(obj_type, bulk_points.object_type_for(prop))
            self.assertGreaterEqual(int(number), 10)
            self.assertEqual(ref.device_identifier, "device,1001")
            self.assertTrue(ref.object_name.startswith(prop.parent_item.label))
        scene.command_history.push(bulk_points.references_command(plan))
        self.assertTrue(all(p.external_reference is not None for p in props))
        # second run: nothing without reference left; with overwrite the numbers stay unique
        self.assertEqual(bulk_points.reference_plan(props, 1001, 10), [])
        used = bulk_points.used_instances(scene, 1001, exclude=props[:1])
        again = bulk_points.reference_plan(props[:1], 1001, 10, overwrite=True, used=used)
        taken = {r.object_identifier for _, r in plan[1:]}
        self.assertNotIn(again[0][1].object_identifier, taken)
        saved = scene_to_graph(scene)
        self.assertTrue(any("device,1001" in str(o) for o in saved.objects()))
        scene.command_history.undo()
        self.assertTrue(all(p.external_reference is None for p in props))

    def test_type_from_223_property(self):
        scene = load()
        sensor_value = next(i for i in scene.items() if isinstance(i, Property) and i.inst_uri == BLDG["309382_value"])
        self.assertEqual(bulk_points.object_type_for(sensor_value), "analog-input")
        heating = next(i for i in scene.items() if isinstance(i, Property) and i.inst_uri == BLDG["121_HVAC_heating"])
        self.assertEqual(bulk_points.object_type_for(heating), "binary-value")


if __name__ == "__main__":
    unittest.main()
