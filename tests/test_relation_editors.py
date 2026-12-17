"""
Inspector editors for relations that used to be load/save only:

* s223:pairedConnectionPoint – relations.set_pairing_command keeps the pairing symmetric (old partners on
  both sides are unpaired), undo restores every touched point; ConnectionPointProperties combo.
* s223:hasEnumerationKind – PropertyProperties combo (ChangeAttributeCommand), undo.
* several s223:hasRole per element – `extra_roles` next to the primary `role`: save/load round trip,
  copy/paste, ExtraRolesRow add/remove + undo.

Run from the project root:  python -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import types
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(ROOT))

from test_composition import APP, new_scene, add, reload, by_uri  # noqa: E402,F401

from PySide6.QtWidgets import QGraphicsView, QMainWindow  # noqa: E402

from open223Builder.core.namespaces import S223  # noqa: E402
from open223Builder.app.persistence import load_from_turtle, scene_to_graph, split_roles  # noqa: E402
from open223Builder.app.scene import relations  # noqa: E402
from open223Builder.app.scene.canvas import Canvas  # noqa: E402
from open223Builder.app.scene.commands import AddPropertyCommand  # noqa: E402
from open223Builder.app.scene.items import (  # noqa: E402
    ConnectableItem, Connection, ConnectionPoint, Property, Selection, SystemItem,
)
from open223Builder.app.panels.widgets import (  # noqa: E402
    ConnectableProperties, ConnectionPointProperties, PropertyProperties,
)

AIR = S223['Fluid-Air']
WATER = S223['Fluid-Water']
SUPPLY = S223['Role-Supply']
HEATING = S223['Role-Heating']
COOLING = S223['Role-Cooling']


def port(owner, type_uri, medium, position):
    return ConnectionPoint(connectable=owner, medium=medium, type_uri=type_uri, position=position)


class PairingTest(unittest.TestCase):

    def setUp(self):
        self.scene = new_scene()
        self.view = QGraphicsView(self.scene)
        self.history = self.scene.command_history
        self.hx = add(self.scene, ConnectableItem(S223.HeatingCoil), (300, 300))
        self.a_in = port(self.hx, S223.InletConnectionPoint, AIR, (0.0, 0.25))
        self.a_out = port(self.hx, S223.OutletConnectionPoint, AIR, (1.0, 0.25))
        self.b_in = port(self.hx, S223.InletConnectionPoint, AIR, (1.0, 0.75))
        self.b_out = port(self.hx, S223.OutletConnectionPoint, AIR, (0.0, 0.75))
        self.w_out = port(self.hx, S223.OutletConnectionPoint, WATER, (0.5, 1.0))
        other = add(self.scene, ConnectableItem(S223.Fan), (600, 300))
        self.foreign = port(other, S223.OutletConnectionPoint, AIR, (1.0, 0.5))

    def pair(self, cp, partner):
        command = relations.set_pairing_command(cp, partner)
        self.assertIsNotNone(command)
        self.history.push(command)

    def assertPaired(self, a, b):
        self.assertIs(a.paired_with, b)
        self.assertIs(b.paired_with, a)

    def test_candidates_follow_223p(self):
        candidates = relations.pairing_candidates(self.a_in)
        self.assertIn(self.a_out, candidates)
        self.assertIn(self.b_out, candidates)
        self.assertNotIn(self.b_in, candidates)          # inlet <-> inlet is not allowed
        self.assertNotIn(self.a_in, candidates)
        self.assertNotIn(self.w_out, candidates)         # other medium
        self.assertNotIn(self.foreign, candidates)       # other equipment

    def test_set_replace_clear_and_undo_are_symmetric(self):
        self.pair(self.a_in, self.a_out)
        self.assertPaired(self.a_in, self.a_out)
        self.pair(self.b_in, self.b_out)
        self.pair(self.a_in, self.b_out)                  # both old partners lose their pairing
        self.assertPaired(self.a_in, self.b_out)
        self.assertIsNone(self.a_out.paired_with)
        self.assertIsNone(self.b_in.paired_with)
        self.history.undo()
        self.assertPaired(self.a_in, self.a_out)
        self.assertPaired(self.b_in, self.b_out)
        self.history.redo()
        self.assertPaired(self.a_in, self.b_out)
        self.pair(self.b_out, None)                       # clear from the other side
        self.assertIsNone(self.a_in.paired_with)
        self.assertIsNone(self.b_out.paired_with)
        self.history.undo()
        self.assertPaired(self.a_in, self.b_out)
        self.assertIsNone(relations.set_pairing_command(self.a_in, self.b_out))   # no change

    def test_saved_in_both_directions(self):
        self.pair(self.a_in, self.a_out)
        graph, loaded = reload(self.scene)
        self.assertIn((self.a_in.inst_uri, S223.pairedConnectionPoint, self.a_out.inst_uri), graph)
        self.assertIn((self.a_out.inst_uri, S223.pairedConnectionPoint, self.a_in.inst_uri), graph)
        self.assertIs(by_uri(loaded, self.a_in.inst_uri).paired_with, by_uri(loaded, self.a_out.inst_uri))

    def test_inspector_combo(self):
        panel = ConnectionPointProperties()
        panel.update_properties(Selection([self.a_in]))
        self.assertTrue(panel.paired.isEnabled())
        self.assertIsNone(panel.paired.currentData())
        index = next(i for i in range(panel.paired.count()) if panel.paired.itemData(i) is self.b_out)
        panel.paired.setCurrentIndex(index)
        self.assertPaired(self.a_in, self.b_out)
        panel.update_properties(Selection([self.a_in]))
        self.assertIs(panel.paired.currentData(), self.b_out)
        panel.paired.setCurrentIndex(0)                   # '— none —'
        self.assertIsNone(self.b_out.paired_with)
        self.history.undo()
        self.assertPaired(self.a_in, self.b_out)
        panel.update_properties(Selection([self.a_in, self.a_out]))
        self.assertFalse(panel.paired.isEnabled())       # multiselection: read only


class EnumerationKindTest(unittest.TestCase):

    def setUp(self):
        self.scene = new_scene()
        self.view = QGraphicsView(self.scene)
        self.fan = add(self.scene, ConnectableItem(S223.Fan), (200, 200))
        data = {'property_type': S223.EnumeratedObservableProperty, 'identifier': "S",
                'position_x': 20, 'position_y': -20, 'enumeration_kind': S223['Binary-OnOff']}
        command = AddPropertyCommand(self.fan, data)
        self.scene.command_history.push(command)
        self.prop = command.property
        plain = AddPropertyCommand(self.fan, {'property_type': S223.QuantifiableObservableProperty,
                                              'identifier': "T", 'position_x': 40, 'position_y': -20})
        self.scene.command_history.push(plain)
        self.plain = plain.property

    def test_change_and_undo(self):
        panel = PropertyProperties()
        panel.update_properties(Selection([self.prop]))
        self.assertTrue(panel.enumeration_kind.isEnabled())
        self.assertEqual(panel.enumeration_kind.currentData(), str(S223['Binary-OnOff']))
        panel.enumeration_kind.setCurrentIndex(panel.enumeration_kind.findData(str(S223['Binary-Logical'])))
        self.assertEqual(self.prop.enumeration_kind, S223['Binary-Logical'])
        graph, _ = reload(self.scene)
        self.assertIn((self.prop.inst_uri, S223.hasEnumerationKind, S223['Binary-Logical']), graph)
        self.scene.command_history.undo()
        self.assertEqual(self.prop.enumeration_kind, S223['Binary-OnOff'])
        self.scene.command_history.redo()
        self.assertEqual(self.prop.enumeration_kind, S223['Binary-Logical'])
        panel.enumeration_kind.setCurrentIndex(0)         # '— none —'
        self.assertIsNone(self.prop.enumeration_kind)

    def test_not_editable_for_quantifiable_datapoints(self):
        panel = PropertyProperties()
        panel.update_properties(Selection([self.plain]))
        self.assertFalse(panel.enumeration_kind.isEnabled())


class ExtraRolesTest(unittest.TestCase):

    def setUp(self):
        self.scene = new_scene()
        self.view = QGraphicsView(self.scene)
        self.fan = add(self.scene, ConnectableItem(S223.Fan), (200, 200))
        self.fan.load_default_connection_points()
        self.coil = add(self.scene, ConnectableItem(S223.HeatingCoil), (400, 200))
        self.coil.load_default_connection_points()
        self.out = next(cp for cp in self.fan.connection_points
                        if cp.type_uri == S223.OutletConnectionPoint and cp.medium == AIR)
        inlet = next(cp for cp in self.coil.connection_points
                     if cp.type_uri == S223.InletConnectionPoint and cp.medium == AIR)
        self.duct = Connection(source=self.out, target=inlet, type_uri=S223.Duct)
        self.scene.addItem(self.duct)
        self.system = SystemItem(members=[self.fan])
        self.scene.addItem(self.system)
        for item in (self.coil, self.out, self.duct, self.system):
            item.role = SUPPLY
            item.extra_roles = [HEATING, COOLING]

    def test_defaults(self):
        self.assertEqual(self.fan.extra_roles, [])
        self.assertEqual(ConnectableItem(S223.Fan).extra_roles, [])

    def test_primary_role_on_load(self):
        self.assertEqual(split_roles([HEATING, SUPPLY, COOLING]), (SUPPLY, [COOLING, HEATING]))
        self.assertEqual(split_roles([HEATING, COOLING]), (COOLING, [HEATING]))
        self.assertEqual(split_roles([]), (None, []))

    def test_save_and_load_all_roles(self):
        graph, loaded = reload(self.scene)
        for item in (self.coil, self.out, self.duct, self.system):
            self.assertEqual(set(graph.objects(item.inst_uri, S223.hasRole)), {SUPPLY, HEATING, COOLING})
            copy = by_uri(loaded, item.inst_uri)
            self.assertEqual(copy.role, SUPPLY)            # supply/return stays primary (colors)
            self.assertEqual(sorted(copy.extra_roles, key=str), sorted([HEATING, COOLING], key=str))

    def test_roles_of_properties_in_files_are_kept(self):
        command = AddPropertyCommand(self.fan, {'property_type': S223.QuantifiableObservableProperty,
                                                'identifier': "T", 'position_x': 20, 'position_y': -20})
        self.scene.command_history.push(command)
        graph = scene_to_graph(self.scene)
        graph.add((command.property.inst_uri, S223.hasRole, HEATING))
        graph.add((command.property.inst_uri, S223.hasRole, COOLING))
        with tempfile.NamedTemporaryFile(suffix=".ttl", delete=False) as handle:
            path = handle.name
        try:
            graph.serialize(destination=path, format="turtle")
            loaded = new_scene()
            self.assertTrue(load_from_turtle(loaded, path, remap_uris=False))
        finally:
            os.remove(path)
        again = scene_to_graph(loaded)
        self.assertEqual(set(again.objects(command.property.inst_uri, S223.hasRole)), {HEATING, COOLING})

    def test_copy_paste_keeps_extra_roles(self):
        window = QMainWindow()                             # status bar for the copy/paste messages
        canvas = Canvas(types.SimpleNamespace(update_properties=lambda s: None), scene=self.scene,
                        page=self.scene.pages.main)
        window.setCentralWidget(canvas)
        self.scene.clearSelection()
        for item in (self.fan, self.coil, self.duct):
            item.setSelected(True)
        before = set(self.scene.items())
        canvas._copy_selected_items()
        canvas._paste_items()
        new = [i for i in self.scene.items() if i not in before]
        coil = next(i for i in new if isinstance(i, ConnectableItem) and i.type_uri == S223.HeatingCoil)
        self.assertEqual(coil.extra_roles, [HEATING, COOLING])
        self.assertIsNot(coil.extra_roles, self.coil.extra_roles)
        duct = next(i for i in new if isinstance(i, Connection))
        self.assertEqual((duct.role, duct.extra_roles), (SUPPLY, [HEATING, COOLING]))
        port_copy = duct.source if duct.source.connectable.type_uri == S223.Fan else duct.target
        self.assertEqual((port_copy.role, port_copy.extra_roles), (SUPPLY, [HEATING, COOLING]))

    def test_inspector_row_adds_removes_and_undoes(self):
        panel = ConnectableProperties()
        panel.update_properties(Selection([self.fan]))
        self.assertFalse(panel.extra_roles.isHidden())
        panel.extra_roles.add_role(HEATING)
        self.assertEqual(self.fan.extra_roles, [HEATING])
        panel.extra_roles.add_role(HEATING)              # already there: no second entry
        self.assertEqual(self.fan.extra_roles, [HEATING])
        self.assertEqual([r for r, _, _ in panel.extra_roles.rows], [HEATING])
        panel.extra_roles.remove_role(HEATING)
        self.assertEqual(self.fan.extra_roles, [])
        self.scene.command_history.undo()
        self.assertEqual(self.fan.extra_roles, [HEATING])
        self.scene.command_history.undo()
        self.assertEqual(self.fan.extra_roles, [])
        junction = add(self.scene, ConnectableItem(S223.Junction), (600, 200))
        panel.update_properties(Selection([junction]))
        self.assertTrue(panel.extra_roles.isHidden())     # 223P: no role for junctions


if __name__ == "__main__":
    unittest.main()
