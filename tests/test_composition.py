"""
Composition tests: contains / encloses / location / mapsTo without Qt nesting, interior sheets,
hidden spaces, save/load of all of it, undo/redo.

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

from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.core.namespaces import S223, VISU  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory, AddItemCommand, CompoundCommand, RemoveItemCommand  # noqa: E402
from open223Builder.app.scene.items import (  # noqa: E402
    PhysicalSpace, DomainSpace, ConnectableItem, ConnectionPoint, Connection, Selection,
)
from open223Builder.app.scene import relations  # noqa: E402


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def new_scene():
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    return scene


def add(scene, item, pos=(100, 100)):
    item.setPos(QPointF(*pos))
    scene.command_history.push(AddItemCommand(scene, item))
    return item


def reload(scene):
    graph = quiet(scene_to_graph, scene)
    with tempfile.NamedTemporaryFile(suffix=".ttl", delete=False) as handle:
        path = handle.name
    try:
        graph.serialize(destination=path, format="turtle")
        loaded = new_scene()
        assert quiet(load_from_turtle, loaded, path, remap_uris=False)
    finally:
        os.remove(path)
    return graph, loaded


def by_uri(scene, uri):
    return relations.find_by_uri(scene, uri)


class SpatialRelationsTest(unittest.TestCase):

    def setUp(self):
        self.scene = new_scene()
        self.floor = add(self.scene, PhysicalSpace(), (0, 0))
        self.floor.label = "Floor 1"
        self.room = add(self.scene, PhysicalSpace(), (1000, 1000))  # drawn far away from the floor
        self.room.label = "Room 01"
        self.ds = add(self.scene, DomainSpace(), (2000, 200))  # not inside the room box
        self.ds.label = "Room 01 HVAC"
        self.ds.domain = S223['Domain-HVAC']

    def test_relations_do_not_nest_items(self):
        history = self.scene.command_history
        cmd, _ = relations.set_container_command([self.room], self.floor, self.scene)
        history.push(cmd)
        cmd, _ = relations.set_container_command([self.ds], self.room, self.scene)
        history.push(cmd)
        self.assertIs(relations.container_of(self.room), self.floor)
        self.assertIs(relations.container_of(self.ds), self.room)
        self.assertIsNone(self.room.parentItem())
        self.assertIsNone(self.ds.parentItem())
        self.assertEqual(self.ds.pos(), QPointF(2000, 200))  # layout untouched

        history.undo()
        self.assertIsNone(relations.container_of(self.ds))
        history.redo()
        self.assertIs(relations.container_of(self.ds), self.room)

    def test_cycles_are_refused(self):
        self.scene.command_history.push(relations.set_container_command([self.room], self.floor, self.scene)[0])
        command, reason = relations.set_container_command([self.floor], self.room, self.scene)
        self.assertIsNone(command)
        self.assertIn("cycle", reason)

    def test_one_room_per_domain_space(self):
        other = add(self.scene, PhysicalSpace(), (500, 500))
        self.scene.command_history.push(relations.set_container_command([self.ds], self.room, self.scene)[0])
        self.scene.command_history.push(relations.set_container_command([self.ds], other, self.scene)[0])
        self.assertEqual(relations.containers_of(self.ds), [other])

    def test_several_rooms_enclose_one_domain_space(self):
        """223P: encloses has no max count, e.g. one HVAC DomainSpace over an open-plan area."""
        other = add(self.scene, PhysicalSpace(), (500, 500))
        history = self.scene.command_history
        history.push(relations.set_container_command([self.ds], self.room, self.scene)[0])
        history.push(relations.add_room_command([self.ds], other, self.scene))
        self.assertEqual(set(relations.enclosing_rooms(self.ds)), {self.room, other})
        graph, loaded = reload(self.scene)
        self.assertIn((self.room.inst_uri, S223.encloses, self.ds.inst_uri), graph)
        self.assertIn((other.inst_uri, S223.encloses, self.ds.inst_uri), graph)
        self.assertEqual(len(relations.enclosing_rooms(by_uri(loaded, self.ds.inst_uri))), 2)
        history.push(relations.remove_room_command([self.ds], self.room))
        self.assertEqual(relations.enclosing_rooms(self.ds), [other])
        history.undo()
        self.assertEqual(len(relations.enclosing_rooms(self.ds)), 2)

    def test_hidden_spaces_and_relations_round_trip(self):
        history = self.scene.command_history
        history.push(relations.set_container_command([self.room], self.floor, self.scene)[0])
        history.push(relations.set_container_command([self.ds], self.room, self.scene)[0])
        self.room.setVisible(False)
        graph, loaded = reload(self.scene)
        self.assertIn((self.floor.inst_uri, S223.contains, self.room.inst_uri), graph)
        self.assertIn((self.room.inst_uri, S223.encloses, self.ds.inst_uri), graph)
        room = by_uri(loaded, self.room.inst_uri)
        self.assertFalse(room.isVisible())
        self.assertIs(relations.container_of(room), by_uri(loaded, self.floor.inst_uri))
        self.assertEqual(by_uri(loaded, self.ds.inst_uri).pos(), QPointF(2000, 200))

    def test_deleting_and_undo_keeps_relations(self):
        history = self.scene.command_history
        history.push(relations.set_container_command([self.ds], self.room, self.scene)[0])
        history.push(RemoveItemCommand(self.scene, Selection([self.ds])))
        graph = quiet(scene_to_graph, self.scene)
        self.assertNotIn((self.room.inst_uri, S223.encloses, self.ds.inst_uri), graph)
        history.undo()
        self.assertIs(relations.container_of(self.ds), self.room)

    def test_location(self):
        radiator = add(self.scene, ConnectableItem(S223.Radiator), (300, 300))
        self.scene.command_history.push(relations.set_location_command([radiator], self.room))
        self.assertIs(relations.location_of(radiator), self.room)
        self.assertEqual(relations.located_equipment(self.room), [radiator])
        graph, loaded = reload(self.scene)
        self.assertIn((radiator.inst_uri, S223.hasPhysicalLocation, self.room.inst_uri), graph)


class EquipmentCompositionTest(unittest.TestCase):

    def setUp(self):
        self.scene = new_scene()
        self.ahu = add(self.scene, ConnectableItem(S223.AirHandlingUnit), (500, 500))
        self.ahu.label = "AHU"
        self.ahu.load_default_connection_points()
        self.fan = add(self.scene, ConnectableItem(S223.Fan), (200, 200))
        self.fan.label = "Fan"
        self.fan.load_default_connection_points()
        self.coil = add(self.scene, ConnectableItem(S223.HeatingCoil), (400, 200))
        self.coil.label = "Coil"
        self.coil.load_default_connection_points()

    def _connect(self, a: ConnectableItem, b: ConnectableItem):
        out = next(cp for cp in a.connection_points if cp.type_uri == S223.OutletConnectionPoint and
                   cp.connected_to is None and cp.medium == S223['Fluid-Air'])
        inlet = next(cp for cp in b.connection_points if cp.type_uri == S223.InletConnectionPoint and
                     cp.connected_to is None and cp.medium == S223['Fluid-Air'])
        connection = Connection(source=out, target=inlet, type_uri=S223.Duct)
        self.scene.addItem(connection)
        return connection

    def test_move_into_places_items_on_sheet(self):
        connection = self._connect(self.fan, self.coil)
        command, reason = relations.move_into_command([self.fan, self.coil], self.ahu, self.scene)
        self.assertIsNotNone(command, reason)
        self.scene.command_history.push(command)
        sheets = self.scene.sheets
        self.assertIs(sheets.sheet_of(self.fan), self.ahu)
        self.assertIs(sheets.sheet_of(self.coil), self.ahu)
        self.assertIs(sheets.sheet_of(connection), self.ahu)
        self.assertEqual(set(relations.children_of(self.ahu)), {self.fan, self.coil})

        self.scene.command_history.undo()
        self.assertIsNone(sheets.sheet_of(self.fan))
        self.assertEqual(relations.children_of(self.ahu), [])

    def test_move_into_refuses_external_connections(self):
        other = add(self.scene, ConnectableItem(S223.Fan), (800, 200))
        other.load_default_connection_points()
        self._connect(self.coil, other)
        command, reason = relations.move_into_command([self.coil], self.ahu, self.scene)
        self.assertIsNone(command)
        self.assertIn("connected", reason)

    def test_maps_to_and_sheet_layout_round_trip(self):
        connection = self._connect(self.fan, self.coil)
        connection.route_mid = None
        self.scene.command_history.push(relations.move_into_command([self.fan, self.coil], self.ahu, self.scene)[0])
        inner = next(cp for cp in self.fan.connection_points if cp.type_uri == S223.InletConnectionPoint)
        outer = next(cp for cp in self.ahu.connection_points if cp.type_uri == S223.InletConnectionPoint
                     and inner.can_map_to(cp))
        self.assertTrue(inner.map_to(outer))
        fan_offset = self.fan.pos() - self.scene.sheets.rect(self.ahu).topLeft()

        graph, loaded = reload(self.scene)
        self.assertIn((inner.inst_uri, S223.mapsTo, outer.inst_uri), graph)
        self.assertIn((self.fan.inst_uri, VISU.onSheet, self.ahu.inst_uri), graph)
        self.assertIn((self.ahu.inst_uri, S223.contains, self.fan.inst_uri), graph)

        ahu, fan = by_uri(loaded, self.ahu.inst_uri), by_uri(loaded, self.fan.inst_uri)
        self.assertIs(loaded.sheets.sheet_of(fan), ahu)
        self.assertEqual(fan.pos() - loaded.sheets.rect(ahu).topLeft(), fan_offset)
        self.assertIsNotNone(by_uri(loaded, inner.inst_uri).maps_to)
        self.assertEqual(by_uri(loaded, inner.inst_uri).maps_to.inst_uri, outer.inst_uri)

    def test_maps_to_needs_matching_direction(self):
        inner = next(cp for cp in self.fan.connection_points if cp.type_uri == S223.InletConnectionPoint)
        outlet = next(cp for cp in self.ahu.connection_points if cp.type_uri == S223.OutletConnectionPoint)
        self.assertFalse(inner.can_map_to(outlet))

    def test_template_export_takes_interior_along(self):
        self.scene.command_history.push(relations.move_into_command([self.fan], self.ahu, self.scene)[0])
        graph = quiet(scene_to_graph, self.scene, only_items=[self.ahu])
        self.assertIn((self.ahu.inst_uri, S223.contains, self.fan.inst_uri), graph)
        self.assertNotIn((self.coil.inst_uri, None, None), graph)

    def test_selection_without_container_has_no_dangling_on_sheet(self):
        self.scene.command_history.push(relations.move_into_command([self.fan], self.ahu, self.scene)[0])
        graph = quiet(scene_to_graph, self.scene, only_items=[self.fan])
        self.assertNotIn((self.fan.inst_uri, VISU.onSheet, None), graph)
        x = float(graph.value(self.fan.inst_uri, VISU.positionX))
        y = float(graph.value(self.fan.inst_uri, VISU.positionY))
        rel = self.fan.pos() - self.scene.sheets.rect(self.ahu).topLeft()
        self.assertEqual((x, y), (rel.x(), rel.y()))      # sheet-relative, not at y = 100000+

    def test_items_beyond_the_default_sheet_stay_on_it(self):
        sheets = self.scene.sheets
        self.scene.command_history.push(relations.move_into_command([self.fan], self.ahu, self.scene)[0])
        paper = sheets.rect(self.ahu)
        self.fan.setPos(QPointF(paper.right() + 500, paper.bottom() + 800))
        self.assertIs(sheets.sheet_of(self.fan), self.ahu)
        sheets.refresh(self.scene)
        self.assertTrue(sheets.paper(self.ahu).contains(self.fan.sceneBoundingRect()))
        graph, loaded = reload(self.scene)
        self.assertIs(loaded.sheets.sheet_of(by_uri(loaded, self.fan.inst_uri)), by_uri(loaded, self.ahu.inst_uri))

    def test_move_into_large_selection_stays_on_sheet(self):
        sheets = self.scene.sheets
        parts = []
        for i in range(12):        # a tall column: does not fit the default 900 px sheet
            part = add(self.scene, ConnectableItem(S223.Fan), (2000, 200 + i * 150))
            parts.append(part)
        command, reason = relations.move_into_command(parts, self.ahu, self.scene)
        self.assertIsNotNone(command, reason)
        self.scene.command_history.push(command)
        for part in parts:
            self.assertIs(sheets.sheet_of(part), self.ahu)

    def test_move_out_goes_to_the_sheet_the_owner_is_drawn_on(self):
        sheets = self.scene.sheets
        self.scene.command_history.push(relations.move_into_command([self.coil], self.ahu, self.scene)[0])
        self.scene.command_history.push(relations.move_into_command([self.fan], self.coil, self.scene)[0])
        self.assertIs(sheets.sheet_of(self.fan), self.coil)
        # coil drawn near the right edge of the AHU sheet: the fan lands right of it, still on that sheet
        self.coil.setPos(sheets.frame(self.ahu).topRight() + QPointF(-100, 200))
        command, reason = relations.move_out_command([self.fan], self.scene)
        self.assertIsNotNone(command, reason)
        self.scene.command_history.push(command)
        self.assertIs(sheets.sheet_of(self.fan), self.ahu)
        self.assertEqual(relations.container_of(self.fan), self.ahu)

        # model container and drawing disagree: the drawing decides (here: main diagram -> no container)
        other = add(self.scene, ConnectableItem(S223.Fan), (900, 200))
        self.scene.command_history.push(relations.move_into_command([other], self.fan, self.scene)[0])
        self.fan.setPos(QPointF(300, 300))          # fan drawn on the main diagram, still contained by AHU
        command, reason = relations.move_out_command([other], self.scene)
        self.assertIsNotNone(command, reason)
        self.scene.command_history.push(command)
        self.assertIsNone(sheets.sheet_of(other))
        self.assertIsNone(relations.container_of(other))


class ContainsCycleOnLoadTest(unittest.TestCase):

    def test_cycle_in_file_is_dropped(self):
        scene = new_scene()
        a = add(scene, PhysicalSpace(), (0, 0))
        b = add(scene, PhysicalSpace(), (500, 0))
        graph = quiet(scene_to_graph, scene)
        graph.add((a.inst_uri, S223.contains, b.inst_uri))
        graph.add((b.inst_uri, S223.contains, a.inst_uri))
        with tempfile.NamedTemporaryFile(suffix=".ttl", delete=False) as handle:
            path = handle.name
        try:
            graph.serialize(destination=path, format="turtle")
            loaded = new_scene()
            quiet(load_from_turtle, loaded, path, remap_uris=False)
        finally:
            os.remove(path)
        la, lb = by_uri(loaded, a.inst_uri), by_uri(loaded, b.inst_uri)
        self.assertEqual(len(la.contained_items) + len(lb.contained_items), 1)
        self.assertNotIn(la, relations.descendants(la, loaded))


if __name__ == "__main__":
    unittest.main()
