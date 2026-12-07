"""
s223:hasRole on connections (pipes/ducts), connection points and systems: save/load, undo, property
panel. Zones and PhysicalSpaces have no role in 223P.

Run from the project root:  python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(ROOT))

import tempfile  # noqa: E402

from test_composition import APP, new_scene, add, reload, by_uri, quiet  # noqa: E402,F401

from PySide6.QtWidgets import QGraphicsView  # noqa: E402

from open223Builder.core.namespaces import S223  # noqa: E402
from open223Builder.app.window import load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.items import (  # noqa: E402
    ConnectableItem, Connection, DomainSpace, PhysicalSpace, Selection, SystemItem, ZoneItem,
)
from open223Builder.app.panels.widgets import (  # noqa: E402
    ConnectionProperties, ConnectionPointProperties, PhysicalSpaceProperties, SystemProperties,
)

SUPPLY = S223['Role-Supply']
RETURN = S223['Role-Return']


class RoleTest(unittest.TestCase):

    def setUp(self):
        self.scene = new_scene()
        self.view = QGraphicsView(self.scene)  # the existing medium/type slots expect a view
        self.fan = add(self.scene, ConnectableItem(S223.Fan), (200, 200))
        self.fan.load_default_connection_points()
        self.coil = add(self.scene, ConnectableItem(S223.HeatingCoil), (400, 200))
        self.coil.load_default_connection_points()
        self.out = next(cp for cp in self.fan.connection_points
                        if cp.type_uri == S223.OutletConnectionPoint and cp.medium == S223['Fluid-Air'])
        inlet = next(cp for cp in self.coil.connection_points
                     if cp.type_uri == S223.InletConnectionPoint and cp.medium == S223['Fluid-Air'])
        self.duct = Connection(source=self.out, target=inlet, type_uri=S223.Duct)
        self.scene.addItem(self.duct)

    def test_default_is_none(self):
        self.assertIsNone(self.duct.role)
        self.assertIsNone(self.out.role)

    def test_save_and_load(self):
        self.duct.role = SUPPLY
        self.out.role = SUPPLY
        graph, loaded = reload(self.scene)
        self.assertIn((self.duct.inst_uri, S223.hasRole, SUPPLY), graph)
        self.assertIn((self.out.inst_uri, S223.hasRole, SUPPLY), graph)
        self.assertEqual(by_uri(loaded, self.duct.inst_uri).role, SUPPLY)
        self.assertEqual(by_uri(loaded, self.out.inst_uri).role, SUPPLY)

    def test_panel_sets_clears_and_undoes(self):
        panel = ConnectionProperties()
        panel.update_properties(Selection([self.duct]))
        panel.role.setCurrentIndex(panel.role.findData(str(RETURN)))
        self.assertEqual(self.duct.role, RETURN)
        panel.role.setCurrentIndex(0)                      # "(none)" removes the role
        self.assertIsNone(self.duct.role)
        self.scene.command_history.undo()
        self.assertEqual(self.duct.role, RETURN)
        panel.update_properties(Selection([self.duct]))
        self.assertEqual(panel.role.currentData(), str(RETURN))

    def test_supply_and_return_colors(self):
        from open223Builder.core.library import connection_color, medium_library, role_color_library
        medium_color = self.duct.pen().color().getRgb()[:3]
        self.assertEqual(medium_color, medium_library[self.duct.medium]['color'])
        panel = ConnectionProperties()
        panel.update_properties(Selection([self.duct]))
        panel.role.setCurrentIndex(panel.role.findData(str(SUPPLY)))
        self.assertEqual(self.duct.pen().color().getRgb()[:3], role_color_library[('air', SUPPLY)])
        self.scene.command_history.undo()
        self.assertEqual(self.duct.pen().color().getRgb()[:3], medium_color)
        # four distinct colors: pipe/duct x supply/return; kinds of water count as water
        colors = {connection_color(S223['Water-HotWater'], S223.Pipe, SUPPLY),
                  connection_color(S223['Fluid-Water'], S223.Pipe, RETURN),
                  connection_color(S223['Fluid-Air'], S223.Duct, SUPPLY),
                  connection_color(None, S223.Duct, RETURN)}
        self.assertEqual(len(colors), 4)
        # other roles and plain connections keep the medium color
        self.assertEqual(connection_color(S223['Fluid-Water'], S223.Connection, SUPPLY),
                         medium_library[S223['Fluid-Water']]['color'])

    def test_junction_takes_role_color_of_its_pipes(self):
        from test_connection_properties import load
        from open223Builder.core.library import role_color_library
        scene = load()
        junction = next(i for i in scene.items() if isinstance(i, ConnectableItem) and i.is_junction
                        and any(cp.connected_to is not None and cp.connected_to.type_uri == S223.Pipe
                                for cp in i.connection_points))
        pipes = [cp.connected_to for cp in junction.connection_points if cp.connected_to is not None]
        for pipe in pipes:
            pipe.role = None
        self.assertIsNone(junction.junction_role_color())
        for pipe in pipes:
            pipe.role = SUPPLY
        self.assertEqual(junction.junction_role_color(), role_color_library[('water', SUPPLY)])
        pipes[0].role = RETURN                     # supply and return meet: no single role color
        if len(pipes) > 1:
            self.assertIsNone(junction.junction_role_color())

    def test_ports_take_role_color(self):
        from open223Builder.core.library import medium_library, role_color_library
        rgb = lambda cp: cp.brush().color().getRgb()[:3]  # noqa: E731
        medium_color = medium_library[S223['Fluid-Air']]['color']
        self.assertEqual(rgb(self.out), medium_color)
        self.duct.role = RETURN
        self.duct.update_path()                          # pipe/duct role colors both ends
        self.assertEqual(rgb(self.out), role_color_library[('air', RETURN)])
        self.assertEqual(rgb(self.duct.target), role_color_library[('air', RETURN)])
        self.out.role = SUPPLY                           # the port's own role wins
        self.assertEqual(rgb(self.out), role_color_library[('air', SUPPLY)])
        self.out.role = None
        self.duct.role = None
        self.duct.update_path()
        self.assertEqual(rgb(self.out), medium_color)
        # a free water port with its own role
        water = next(cp for cp in self.coil.connection_points
                     if cp.connected_to is None and 'Water' in str(cp.medium))
        water.role = SUPPLY
        self.assertEqual(rgb(water), role_color_library[('water', SUPPLY)])

    def test_maps_to_pair_shares_role_color(self):
        # inner port + container port (s223:mapsTo) are one physical point: both ports and the mapsTo
        # line use the role color of either end; contradicting roles fall back to the medium color
        from open223Builder.core.library import medium_library, role_color_library
        from open223Builder.app.scene.sheets import MapsToLink
        rgb = lambda cp: cp.brush().color().getRgb()[:3]  # noqa: E731
        ahu = add(self.scene, ConnectableItem(S223.AirHandlingUnit), (800, 200))
        ahu.load_default_connection_points()
        outer = next(cp for cp in ahu.connection_points if cp.type_uri == S223.OutletConnectionPoint
                     and cp.medium == S223['Fluid-Air'])
        frame = self.scene.sheets.frame(ahu)                # allocates the interior sheet
        self.fan.setPos(frame.center())
        free = next(cp for cp in self.fan.connection_points if cp is not self.out and cp.connected_to is None
                    and cp.type_uri == S223.OutletConnectionPoint and cp.medium == S223['Fluid-Air']) \
            if any(cp is not self.out and cp.type_uri == S223.OutletConnectionPoint for cp in self.fan.connection_points) \
            else self.out
        free.maps_to = outer
        outer.role = SUPPLY
        self.scene.sync_maps_to_links()
        supply = role_color_library[('air', SUPPLY)]
        self.assertEqual(rgb(free), supply)                 # inner port takes the container port's role
        self.assertEqual(outer.port_color(), supply)
        link = self.scene.__dict__['_maps_to_links'][free]
        self.assertEqual(link.pen().color().getRgb()[:3], supply)
        free.role = RETURN                                  # contradiction -> medium color on both ends
        self.scene.sync_maps_to_links()
        medium = medium_library[S223['Fluid-Air']]['color']
        self.assertEqual(rgb(free), medium)
        self.assertEqual(tuple(outer.port_color()), tuple(medium))
        self.assertEqual(link.pen().color().getRgb()[:3], tuple(medium))
        free.role = None
        free.maps_to = None                                 # mapping removed: own color again
        self.scene.sync_maps_to_links()
        self.assertEqual(rgb(free), medium)
        self.assertEqual(outer.port_color(), supply)
        self.assertFalse([i for i in self.scene.items() if isinstance(i, MapsToLink)])

    def test_connection_point_panel(self):
        panel = ConnectionPointProperties()
        panel.update_properties(Selection([self.out]))
        panel.role.setCurrentIndex(panel.role.findData(str(SUPPLY)))
        self.assertEqual(self.out.role, SUPPLY)


class SystemAndSpaceRoleTest(unittest.TestCase):

    def setUp(self):
        self.scene = new_scene()
        self.view = QGraphicsView(self.scene)
        self.fan = add(self.scene, ConnectableItem(S223.Fan), (200, 200))

    def test_system_panel_sets_role_and_hides_it_for_zones(self):
        system = SystemItem(members=[self.fan])
        self.scene.addItem(system)
        panel = SystemProperties()
        self.assertEqual(panel.role_label.text(), "<b>s223.hasRole:</b>")
        panel.update_properties(Selection([system]))
        self.assertFalse(panel.role.isHidden())
        panel.role.setCurrentIndex(panel.role.findData(str(SUPPLY)))
        self.assertEqual(system.role, SUPPLY)

        domain_space = add(self.scene, DomainSpace(S223.DomainSpace), (500, 500))
        zone = ZoneItem(members=[domain_space], domain=S223['Domain-HVAC'])
        self.scene.addItem(zone)
        panel.update_properties(Selection([zone]))
        self.assertTrue(panel.role.isHidden())
        self.assertTrue(panel.role_label.isHidden())

    def test_physical_space_has_no_role(self):
        space = add(self.scene, PhysicalSpace(), (0, 0))
        self.assertFalse(hasattr(space, 'role'))
        graph, _ = reload(self.scene)
        self.assertIsNone(graph.value(space.inst_uri, S223.hasRole))
        panel = PhysicalSpaceProperties()
        self.assertFalse(hasattr(panel, 'role'))

    def test_role_of_physical_space_in_file_is_dropped(self):
        space = add(self.scene, PhysicalSpace(), (0, 0))
        graph = quiet(scene_to_graph, self.scene)
        graph.add((space.inst_uri, S223.hasRole, SUPPLY))
        with tempfile.NamedTemporaryFile(suffix=".ttl", delete=False) as handle:
            path = handle.name
        try:
            graph.serialize(destination=path, format="turtle")
            loaded = new_scene()
            self.assertTrue(quiet(load_from_turtle, loaded, path, remap_uris=False))
        finally:
            os.remove(path)
        self.assertIsNone(quiet(scene_to_graph, loaded).value(space.inst_uri, S223.hasRole))


class JunctionRoleTest(unittest.TestCase):
    """223P defines s223:hasRole for Equipment, not for Junction (ClosedWorld223Shape)."""

    def setUp(self):
        self.scene = new_scene()
        self.view = QGraphicsView(self.scene)
        self.fan = add(self.scene, ConnectableItem(S223.Fan), (200, 200))
        self.junction = add(self.scene, ConnectableItem(S223.Junction), (400, 200))

    def test_panel_hides_role_for_junctions(self):
        from open223Builder.app.panels.widgets import ConnectableProperties
        self.assertFalse(self.junction.supports_role)
        self.assertTrue(self.fan.supports_role)
        panel = ConnectableProperties()
        panel.update_properties(Selection([self.junction]))
        self.assertTrue(panel.role.isHidden())
        self.assertTrue(panel.role_label.isHidden())
        panel.update_properties(Selection([self.fan]))
        self.assertFalse(panel.role.isHidden())
        panel.role.setCurrentIndex(panel.role.findData(str(SUPPLY)))
        self.assertEqual(self.fan.role, SUPPLY)
        panel.role.setCurrentIndex(0)                      # "(none)" removes the role
        self.assertIsNone(self.fan.role)

    def test_mixed_selection_sets_role_on_equipment_only(self):
        from open223Builder.app.panels.widgets import ConnectableProperties
        panel = ConnectableProperties()
        panel.update_properties(Selection([self.fan, self.junction]))
        self.assertFalse(panel.role.isHidden())
        panel.role.setCurrentIndex(panel.role.findData(str(RETURN)))
        self.assertEqual(self.fan.role, RETURN)
        self.assertIsNone(self.junction.role)

    def test_role_of_junction_not_saved_and_dropped_on_load(self):
        self.junction.role = RETURN                         # e.g. set before this fix or pasted
        graph = quiet(scene_to_graph, self.scene)
        self.assertIsNone(graph.value(self.junction.inst_uri, S223.hasRole))
        graph.add((self.junction.inst_uri, S223.hasRole, RETURN))
        with tempfile.NamedTemporaryFile(suffix=".ttl", delete=False) as handle:
            path = handle.name
        try:
            graph.serialize(destination=path, format="turtle")
            loaded = new_scene()
            self.assertTrue(quiet(load_from_turtle, loaded, path, remap_uris=False))
        finally:
            os.remove(path)
        self.assertIsNone(by_uri(loaded, self.junction.inst_uri).role)


if __name__ == "__main__":
    unittest.main()
