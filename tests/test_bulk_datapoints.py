"""
*Add Datapoints to Many Equipment…* (app/dialogs/bulk_datapoints.py): targets, BACtwin + example specs,
preview states, one undo step, dialog smoke test.

Run from the project root:  python -m unittest tests.test_bulk_datapoints -v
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
from open223Builder.core import bactwin  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import AddPropertyCommand, CommandHistory  # noqa: E402
from open223Builder.app.scene.items import ConnectableItem  # noqa: E402
from open223Builder.app.panels.bactwin_ui import default_keys, item_properties  # noqa: E402
from open223Builder.app.dialogs import bulk_datapoints as bd  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "data", "hvac_mapping_sample.ttl")


def load():
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    with contextlib.redirect_stdout(io.StringIO()):
        assert load_from_turtle(scene, SAMPLE, remap_uris=False)
    return scene


def add(scene, type_uri, name, n):
    out = []
    for i in range(n):
        item = ConnectableItem(type_uri=type_uri, inst_uri=BLDG[f"{name}_{i}"])
        item.label = f"{name}{i}"
        scene.addItem(item)
        out.append(item)
    return out


def pump_template():
    from open223Builder.core.catalog import load_catalog
    return bactwin.load_library().templates_for(S223.Pump, load_catalog())[0]


class TargetTest(unittest.TestCase):

    def test_class_tree_counts_and_subclasses(self):
        scene = load()
        add(scene, S223.Pump, "pump", 3)
        items = bd.equipment(scene)
        parent, own, total = bd.class_tree(items)
        self.assertEqual(own["Pump"], 4)                     # 3 + the one in the sample
        self.assertGreaterEqual(total["Equipment"], total["Pump"])
        self.assertIsNone(parent["Equipment"])
        self.assertEqual(len(bd.targets(items, "Pump")), 4)
        sensors = bd.targets(items, "Sensor", include_subclasses=True)
        self.assertTrue(sensors and all("Sensor" in str(s.type_uri) for s in sensors))
        self.assertEqual(bd.targets(items, "Sensor", include_subclasses=False), [])


class BactwinBulkTest(unittest.TestCase):

    def test_only_missing_added_one_undo_step(self):
        scene = load()
        pumps = add(scene, S223.Pump, "pump", 3)
        template = pump_template()
        keys = default_keys(template)
        # one pump already has the datapoints
        cmd = bd.apply_command([pumps[0]], bd.bactwin_specs(template, keys),
                               bd.plan([pumps[0]], bd.bactwin_specs(template, keys)))
        scene.command_history.push(cmd)
        before = len(item_properties(pumps[0]))

        specs = bd.bactwin_specs(template, keys)
        states = bd.plan(pumps, specs)
        self.assertTrue(all(states[(0, s.key)] == bd.PRESENT for s in specs))
        self.assertTrue(all(states[(1, s.key)] == bd.ADD for s in specs))
        n, m = bd.summary(states)
        self.assertEqual((n, m), (2 * len(specs), 2))

        scene.command_history.push(bd.apply_command(pumps, specs, states))
        self.assertEqual(len(item_properties(pumps[0])), before)
        self.assertEqual(len(item_properties(pumps[2])), len(specs))
        self.assertIsNone(bd.apply_command(pumps, specs, bd.plan(pumps, specs)))   # nothing twice
        scene.command_history.undo()
        self.assertEqual(item_properties(pumps[2]), [])

    def test_skip_and_possible_toggle(self):
        self.assertEqual(bd.toggled(bd.ADD, bd.ADD), bd.SKIP)
        self.assertEqual(bd.toggled(bd.SKIP, bd.ADD), bd.ADD)
        self.assertEqual(bd.toggled(bd.POSSIBLE, bd.POSSIBLE), bd.ADD)
        self.assertEqual(bd.toggled(bd.PRESENT, bd.PRESENT), bd.PRESENT)


class ExampleBulkTest(unittest.TestCase):

    def _example(self, scene, fan):
        data = {'property_type': S223.QuantifiableObservableProperty, 'identifier': "S", 'label': "speed feedback",
                'unit': None, 'quantity_kind': None, 'position_x': 0, 'position_y': 0,
                'brick_class': None}
        scene.command_history.push(AddPropertyCommand(fan, data))
        return fan.properties[-1]

    def test_copy_from_example(self):
        scene = load()
        fans = add(scene, S223.Fan, "fan", 3)
        prop = self._example(scene, fans[0])
        prop.comment = "set up by hand"
        specs = bd.example_specs([prop])
        states = bd.plan(fans, specs)
        self.assertEqual(states[(0, specs[0].key)], bd.PRESENT)
        self.assertEqual(states[(1, specs[0].key)], bd.ADD)
        scene.command_history.push(bd.apply_command(fans, specs, states))
        copy = fans[2].properties[0]
        self.assertEqual(copy.label, "speed feedback")
        self.assertEqual(copy.comment, "set up by hand")
        self.assertNotEqual(copy.inst_uri, prop.inst_uri)
        self.assertIsNone(copy.external_reference)
        # second run finds the copies
        again = bd.plan(fans, specs)
        self.assertTrue(all(v == bd.PRESENT for v in again.values()))

    def test_example_made_from_bactwin_replaces_template_row(self):
        scene = load()
        pumps = add(scene, S223.Pump, "pump", 2)
        template = pump_template()
        keys = default_keys(template)[:1]
        bt = bd.bactwin_specs(template, keys)
        scene.command_history.push(bd.apply_command([pumps[0]], bt, bd.plan([pumps[0]], bt)))
        ex = bd.example_specs(item_properties(pumps[0]))
        combined = bd.combine(bt, ex)
        self.assertEqual([s.source for s in combined], ["Example"])
        states = bd.plan(pumps, combined)
        self.assertEqual(states[(0, combined[0].key)], bd.PRESENT)
        self.assertEqual(states[(1, combined[0].key)], bd.ADD)

    def test_port_datapoint_goes_to_matching_port(self):
        scene = load()
        pumps = add(scene, S223.Pump, "pump", 2)
        with contextlib.redirect_stdout(io.StringIO()):
            for pump in pumps:
                pump.load_default_connection_points()
        cp = pumps[0].connection_points[-1]
        data = {'property_type': S223.QuantifiableObservableProperty, 'identifier': "T",
                'label': "port temperature", 'position_x': 5, 'position_y': 5}
        scene.command_history.push(AddPropertyCommand(cp, data))
        specs = bd.example_specs([cp.properties[-1]])
        target_cp = bd.matching_port(cp, pumps[1])
        self.assertIsNotNone(target_cp)
        self.assertEqual(target_cp.type_uri, cp.type_uri)
        scene.command_history.push(bd.apply_command(pumps, specs, bd.plan(pumps, specs)))
        self.assertEqual([p.label for p in target_cp.properties], ["port temperature"])
        self.assertIn("port temperature", scene_to_graph(scene).serialize(format="turtle"))


class OtherElementsTest(unittest.TestCase):
    """Not only equipment: DomainSpaces (grouped by domain) and pipes/ducts."""

    def setUp(self):
        self.scene = DiagramScene()
        self.scene.command_history = CommandHistory()
        with contextlib.redirect_stdout(io.StringIO()):
            assert load_from_turtle(self.scene, os.path.join(ROOT, "tests", "data", "boptest.ttl"),
                                    remap_uris=False)
        self.items = bd.elements(self.scene)

    def _copy_first_to_all(self, key):
        group = bd.targets(self.items, key)
        self.assertGreater(len(group), 1, key)
        data = {'property_type': S223.QuantifiableObservableProperty, 'identifier': "T",
                'label': "bulk test value", 'position_x': 0, 'position_y': 0}
        self.scene.command_history.push(AddPropertyCommand(group[0], data))
        specs = bd.example_specs([group[0].properties[-1]])
        states = bd.plan(group, specs)
        self.scene.command_history.push(bd.apply_command(group, specs, states))
        for item in group:
            self.assertEqual(sum(p.label == "bulk test value" for p in item.properties), 1, item.label)
        return group

    def test_tree_has_spaces_and_connections(self):
        from open223Builder.app.scene.items import Connection, DomainSpace, PhysicalSpace
        parent, own, total = bd.class_tree(self.items)
        self.assertFalse(any(isinstance(i, PhysicalSpace) for i in self.items))
        if any(isinstance(i, DomainSpace) for i in self.items):
            self.assertIn("DomainSpace", parent)
            self.assertTrue(any(k.startswith("DomainSpace (") and parent[k] == "DomainSpace" for k in parent))
        if any(isinstance(i, Connection) for i in self.items):
            self.assertIsNone(parent["Connection"])
            self.assertEqual(total["Connection"], sum(isinstance(i, Connection) for i in self.items))
        self.assertIsNone(bd.template_class("DomainSpace (HVAC)"))
        self.assertEqual(bd.template_class("Pump"), S223.Pump)

    def test_domain_spaces(self):
        from open223Builder.app.scene.items import DomainSpace
        if sum(isinstance(i, DomainSpace) for i in self.items) < 2:
            self.skipTest("example has fewer than two DomainSpaces")
        self._copy_first_to_all("DomainSpace")

    def test_pipes_and_ducts(self):
        from open223Builder.app.scene.items import Connection
        group = self._copy_first_to_all("Connection")
        tags = [p for p in group[1].properties if p.label == "bulk test value"]
        self.assertAlmostEqual(tags[0].anchor_t, 0.5, delta=0.5)
        self.assertTrue(all(isinstance(i, Connection) for i in group))
        self.scene.command_history.undo()
        self.assertEqual(sum(p.label == "bulk test value" for p in group[1].properties), 0)


class DialogSmokeTest(unittest.TestCase):

    def test_dialog_builds_preview(self):
        from open223Builder.app.window import DiagramApplication
        window = DiagramApplication()
        try:
            scene = window.canvas.scene
            add(scene, S223.Pump, "pump", 3)
            window._bulk_dialog_no_exec = True
            dialog = bd.bulk_datapoints_dialog(window)
            dialog._recompute()
            state = dialog._state
            self.assertEqual(len(state['items']), 3)
            self.assertTrue(state['specs'])                  # first Pump template, defaults ticked
            n, m = bd.summary(state['decisions'])
            self.assertEqual(m, 3)
            dialog.close()
        finally:
            window.is_modified = lambda: False
            window.close()


if __name__ == "__main__":
    unittest.main()
