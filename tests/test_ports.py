"""Ports of containers on interior sheets: deleting a port, undo, mapsTo routing."""
import contextlib
import io
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication, QGraphicsItem  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.core.namespaces import S223  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory, RemoveItemCommand  # noqa: E402
from open223Builder.app.scene.items import ConnectableItem, ConnectionPoint, Selection  # noqa: E402
from open223Builder.app.scene.sheets import maps_to_route  # noqa: E402

OFFICE = os.path.join(ROOT, "tests", "data", "office_ahu.ttl")


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def load():
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    assert quiet(load_from_turtle, scene, OFFICE, remap_uris=False)
    ahu = next(i for i in scene.items() if isinstance(i, ConnectableItem) and "AHU" in (i.label or ""))
    return scene, ahu


class PortTest(unittest.TestCase):

    def test_deleted_port_leaves_sheet_and_file(self):
        scene, ahu = load()
        before = list(ahu.connection_points)
        port = before[1]
        inner = [cp for cp in scene.items() if isinstance(cp, ConnectionPoint) and cp.maps_to is port]
        self.assertTrue(inner)
        scene.command_history.push(RemoveItemCommand(scene, Selection([port])))
        self.assertNotIn(port, ahu.connection_points)
        self.assertNotIn(port, [cp for cp, _ in scene.sheets.port_points(ahu)])
        g = quiet(scene_to_graph, scene)
        self.assertNotIn((ahu.inst_uri, S223.hasConnectionPoint, port.inst_uri), g)
        self.assertFalse(list(g.triples((None, S223.mapsTo, port.inst_uri))))
        self.assertIsNone(maps_to_route(scene.sheets, inner[0]))

        scene.command_history.undo()
        self.assertEqual(ahu.connection_points, before)          # same order as before
        self.assertIs(inner[0].maps_to, port)
        g = quiet(scene_to_graph, scene)
        self.assertIn((inner[0].inst_uri, S223.mapsTo, port.inst_uri), g)

    def test_delete_and_restore_container(self):
        scene, ahu = load()
        before = list(ahu.connection_points)
        scene.command_history.push(RemoveItemCommand(scene, Selection([ahu])))
        scene.command_history.undo()
        self.assertEqual(ahu.connection_points, before)
        self.assertTrue(all(cp.scene() is scene for cp in before))

    def test_maps_to_lines_are_items_and_deletable(self):
        from open223Builder.app.scene.sheets import MapsToLink
        from open223Builder.app.scene.commands import ChangeAttributeCommand
        scene, ahu = load()
        scene.sheets.rect(ahu)
        scene.sync_maps_to_links()
        links = [i for i in scene.items() if isinstance(i, MapsToLink)]
        self.assertTrue(links)
        self.assertTrue(links[0].flags() & QGraphicsItem.ItemIsSelectable)
        cp = links[0].cp
        # deleting a line = clearing the relation (what Canvas._delete_selected_items pushes)
        scene.command_history.push(ChangeAttributeCommand([cp], 'maps_to', None))
        scene.sync_maps_to_links()
        self.assertNotIn(cp, [l.cp for l in scene.items() if isinstance(l, MapsToLink)])
        g = quiet(scene_to_graph, scene)
        self.assertFalse(list(g.triples((cp.inst_uri, S223.mapsTo, None))))
        self.assertFalse([t for t in g if 'MapsToLink' in str(t)])
        scene.command_history.undo()
        scene.sync_maps_to_links()
        self.assertIn(cp, [l.cp for l in scene.items() if isinstance(l, MapsToLink)])
        scene.clear()     # must not keep references to deleted links
        self.assertFalse(scene._maps_to_links)

    def test_maps_to_route_is_orthogonal(self):
        scene, ahu = load()
        scene.sheets.rect(ahu)       # allocate the sheet (positions are relative to it)
        mapped = [cp for cp in scene.items() if isinstance(cp, ConnectionPoint) and cp.maps_to is not None
                  and cp.maps_to.connectable is ahu]
        self.assertTrue(mapped)
        for cp in mapped:
            route = maps_to_route(scene.sheets, cp)
            if route is None:          # inner item not on the sheet in this layout
                continue
            points, direction = route
            for p, q in zip(points, points[1:]):
                self.assertTrue(abs(p.x() - q.x()) < 0.01 or abs(p.y() - q.y()) < 0.01)
            expected = {S223.InletConnectionPoint: -1, S223.OutletConnectionPoint: 1}.get(cp.type_uri, 0)
            self.assertEqual(direction, expected)


if __name__ == "__main__":
    unittest.main()
