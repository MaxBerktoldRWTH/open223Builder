"""
Datapoint types (core/datapoint_presets.py + .json), the *Add Datapoint* dialog and the Brick
part of the datapoint form in the Inspector (app/dialogs/add_dialogs.py, app/widgets.PropertyProperties).

Run from the project root:  python -m unittest tests.test_datapoint_presets -v
"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import rdflib  # noqa: E402

from open223Builder.core import datapoint_presets as dp  # noqa: E402
from open223Builder.core.brick import load_brick_catalog  # noqa: E402
from open223Builder.core.namespaces import BRICK  # noqa: E402
from open223Builder.core.namespaces import BLDG, S223  # noqa: E402
from open223Builder.app.window import DiagramScene, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import AddPropertyCommand, CommandHistory  # noqa: E402
from open223Builder.app.scene.items import ConnectableItem, ConnectionPoint, Selection  # noqa: E402
from open223Builder.app.dialogs.add_dialogs import AddDatapointDialog  # noqa: E402
from open223Builder.app.panels.widgets import PropertyProperties  # noqa: E402

ONTOLOGY = os.path.join(ROOT, "open223Builder", "data")


def _text(*parts):
    with open(os.path.join(ONTOLOGY, *parts), encoding="utf-8") as f:
        return f.read()


def make_scene():
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    pump = ConnectableItem(type_uri=S223.Pump, inst_uri=BLDG["pump1"])
    pump.label = "P1"
    scene.addItem(pump)
    return scene, pump


class PresetDataTest(unittest.TestCase):
    """Every curated type uses existing terms and is consistent between 223P and Brick."""

    @classmethod
    def setUpClass(cls):
        cls.s223 = _text("223p.ttl")
        cls.units = _text("qudt", "qudt-unit.ttl")
        cls.qks = _text("qudt", "qudt-quantitykind.ttl")
        cls.presets = dp.load_presets()

    def test_ids_unique(self):
        ids = [p.id for p in self.presets]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertGreaterEqual(len(ids), 20)

    def test_terms_exist(self):
        for p in self.presets:
            with self.subTest(p.id):
                for name in (p.property_type, p.aspect, p.medium, p.enumeration_kind, *p.owners):
                    if name:
                        self.assertIn(f"s223:{name} a ", self.s223, name)
                if p.unit:
                    self.assertRegex(self.units, rf"(?m)^unit:{p.unit}\s", p.unit)
                if p.quantity_kind:
                    self.assertRegex(self.qks, rf"(?m)^quantitykind:{p.quantity_kind}\s", p.quantity_kind)
                self.assertEqual(len(p.identifier), 1)

    def test_brick_classes_consistent(self):
        catalog = load_brick_catalog()
        for p in self.presets:
            with self.subTest(p.id):
                point = catalog.get(p.brick_class)
                self.assertIsNotNone(point, p.brick_class)
                self.assertFalse(point.deprecated, p.brick_class)
                u = p.uris()
                state, why = dp.brick_consistency(u['brick_class'], u['property_type'], u['aspect'],
                                                  u['quantity_kind'], u['medium'])
                self.assertEqual(state, "ok", why)

    def test_presets_pass_223p_shapes(self):
        """One property per type on a pump: the 223P SHACL shapes report nothing about them."""
        from open223Builder.core.validation import S223Validator
        scene, pump = make_scene()
        for p in self.presets:
            data = p.property_data()
            data.update(position_x=0, position_y=0, inst_uri=BLDG["dp_" + p.id])
            scene.command_history.push(AddPropertyCommand(pump, data))
        findings = S223Validator().validate(scene_to_graph(scene))
        own = [f for f in findings if f.severity == "Violation"
               and str(f.focus_node).startswith(str(BLDG["dp_"]))]
        self.assertEqual(own, [], "\n".join(f"{f.focus_node}: {f.message}" for f in own))


class RankingTest(unittest.TestCase):

    def test_fitting_types_by_owner_and_medium(self):
        fitting, _ = dp.presets_for(dp.owner_classes(S223.Pump, extra=["Equipment"]))
        ids = [p.id for p in fitting]
        self.assertIn("on_off_command", ids)
        self.assertNotIn("valve_position_command", ids)
        self.assertNotIn("room_air_temperature", ids)

        fitting, _ = dp.presets_for(dp.owner_classes(S223.Pipe, extra=["Connection"]), S223["Water-HotWater"])
        ids = [p.id for p in fitting]
        self.assertIn("water_temperature", ids)
        self.assertNotIn("air_temperature", ids)       # other medium family

    def test_fields_from_brick(self):
        f = dp.fields_from_brick(BRICK.Water_Flow_Sensor)
        self.assertEqual(f['property_type'], S223.QuantifiableObservableProperty)
        self.assertTrue(str(f['quantity_kind']).endswith("VolumeFlowRate"))
        self.assertTrue(str(f['unit']).endswith("M3-PER-HR"))
        self.assertEqual(f['medium'], S223["Fluid-Water"])
        # a more specific medium of the same family stays
        self.assertIsNone(dp.fields_from_brick(BRICK.Water_Flow_Sensor, S223["Water-HotWater"])['medium'])
        f = dp.fields_from_brick(BRICK.Water_Temperature_Setpoint)
        self.assertEqual(f['property_type'], S223.QuantifiableActuatableProperty)
        self.assertEqual(f['aspect'], S223["Aspect-Setpoint"])

    def test_consistency_states(self):
        self.assertEqual(dp.brick_consistency(None)[0], "none")
        self.assertEqual(dp.brick_consistency(BRICK.Not_A_Class)[0], "unknown")
        state, why = dp.brick_consistency(BRICK.Water_Flow_Sensor, S223.QuantifiableActuatableProperty)
        self.assertEqual(state, "mismatch")
        self.assertIn("Sensor", why)


class AddDatapointDialogTest(unittest.TestCase):

    def test_type_fills_all_parts(self):
        scene, pump = make_scene()
        dialog = AddDatapointDialog(pump)
        self.assertEqual(dialog.windowTitle(), "Add Datapoint to P1 (s223.Pump)")
        self.assertTrue(dialog.select_preset("water_flow"))
        data = dialog.get_property_data()
        # combo data come back as str from Qt: the dialog must hand URIRefs to Property.new
        for key in ('property_type', 'unit', 'quantity_kind', 'medium', 'brick_class'):
            self.assertIsInstance(data[key], rdflib.URIRef, key)
        self.assertEqual(data['label'], "Water volume flow")
        self.assertIsNone(data['external_reference'])      # object type alone addresses nothing
        self.assertEqual(dialog.brick_badge.state, "ok")

        dialog.external_reference.object_instance.setValue(3)
        self.assertEqual(dialog.get_property_data()['external_reference'].object_identifier, "analog-input,3")

        scene.command_history.push(AddPropertyCommand(pump, dialog.get_property_data()))
        prop = pump.properties[0]
        self.assertEqual(prop.property_type, S223.QuantifiableObservableProperty)
        self.assertTrue(str(prop.unit).endswith("M3-PER-HR"))
        self.assertEqual(prop.brick_class, BRICK.Water_Flow_Sensor)

    def test_brick_class_as_type_and_badge(self):
        scene, pump = make_scene()
        dialog = AddDatapointDialog(pump)
        self.assertTrue(dialog.select_preset("brick:Leaving_Hot_Water_Temperature_Sensor"))
        data = dialog.get_property_data()
        self.assertTrue(str(data['quantity_kind']).endswith("Temperature"))
        self.assertEqual(dialog.brick_badge.state, "ok")
        # change the 223P class so that it no longer fits: the badge says so
        index = dialog.property_type.findData(str(S223.QuantifiableActuatableProperty))
        dialog.property_type.setCurrentIndex(index)
        self.assertEqual(dialog.brick_badge.state, "mismatch")

    def test_type_tree_search(self):
        from open223Builder.app.panels.brick_widgets import KEY_ROLE, find_item
        scene, pump = make_scene()
        dialog = AddDatapointDialog(pump)
        dialog._apply_search("supply air temperature sensor")
        hit = find_item(dialog.preset, "brick:Supply_Air_Temperature_Sensor")
        self.assertFalse(hit.isHidden())
        self.assertFalse(hit.parent().isHidden())              # ancestor kept as context
        self.assertTrue(find_item(dialog.preset, "brick:Water_Flow_Sensor").isHidden())
        dialog.preset.setCurrentItem(hit)                       # click = choose
        self.assertEqual(dialog.get_property_data()['brick_class'], BRICK.Supply_Air_Temperature_Sensor)
        dialog._apply_search("")
        self.assertFalse(find_item(dialog.preset, "brick:Water_Flow_Sensor").isHidden())

    def test_brick_class_dialog(self):
        from open223Builder.app.panels.brick_widgets import BrickClassDialog
        dialog = BrickClassDialog(BRICK.Water_Flow_Sensor, property_type=str(S223.QuantifiableObservableProperty))
        self.assertEqual(dialog.selected(), BRICK.Water_Flow_Sensor)
        self.assertTrue(dialog.browser.consistent_only.isChecked())
        dialog.browser.search.setText("valve command")
        dialog.browser._apply_filter()
        self.assertEqual(dialog.browser.count.text(), "0 classes")   # commands do not fit an observable
        dialog.browser.consistent_only.setChecked(False)
        self.assertNotEqual(dialog.browser.count.text(), "0 classes")

    def test_port_medium_wins(self):
        scene, pump = make_scene()
        cp = ConnectionPoint(pump, S223["Water-HotWater"], S223.InletConnectionPoint, BLDG["cp1"])
        dialog = AddDatapointDialog(cp)
        self.assertTrue(dialog.select_preset("water_temperature"))
        self.assertEqual(dialog.get_property_data()['medium'], S223["Water-HotWater"])


class InspectorBrickTest(unittest.TestCase):

    def test_badge_identity_and_fill(self):
        scene, pump = make_scene()
        scene.command_history.push(AddPropertyCommand(pump, {
            'label': "flow", 'property_type': S223.Property, 'identifier': "P",
            'position_x': 0, 'position_y': 0, 'brick_class': BRICK.Water_Flow_Sensor}))
        prop = pump.properties[0]
        panel = PropertyProperties()
        panel.update_properties(Selection([prop]))
        self.assertIn("brick:Water_Flow_Sensor", panel.identity.text())
        self.assertIn("s223:Property", panel.identity.text())

        panel.on_fill_from_brick()
        self.assertEqual(prop.property_type, S223.QuantifiableObservableProperty)
        self.assertTrue(str(prop.unit).endswith("M3-PER-HR"))
        self.assertEqual(prop.identifier, "F")
        self.assertEqual(panel.brick_badge.state, "ok")

        scene.command_history.undo()          # one undo step
        self.assertEqual(prop.property_type, S223.Property)
        self.assertIsNone(prop.unit)


if __name__ == "__main__":
    unittest.main()
