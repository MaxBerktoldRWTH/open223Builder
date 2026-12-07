"""Drawn orientation of connections survives save/load (visu:routeSource).

Bug: the loader derived source/target from CP types (outlet first) or URI order, so a connection
drawn from the inlet (or between bidirectional ports in the other order) came back reversed and
its middle segment handle (routeMid) and property anchors jumped.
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

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.app.window import DiagramScene, load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory  # noqa: E402
from open223Builder.app.scene.items import Connection  # noqa: E402

BOPTEST = os.path.join(ROOT, "tests", "data", "boptest.ttl")


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def load(path):
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    assert quiet(load_from_turtle, scene, path, remap_uris=False)
    return scene


def reload(graph):
    with tempfile.NamedTemporaryFile(suffix=".ttl", delete=False) as handle:
        tmp = handle.name
    try:
        graph.serialize(destination=tmp, format="turtle")
        return load(tmp)
    finally:
        os.remove(tmp)


def connections(scene):
    return {c.inst_uri: c for c in scene.items() if isinstance(c, Connection)}


class RouteOrientationTest(unittest.TestCase):

    def test_reversed_connection_keeps_handle(self):
        scene = load(BOPTEST)
        changed = {}
        for conn in connections(scene).values():
            if conn.routing != Connection.ROUTING_ORTHOGONAL:
                continue
            # as if drawn from the other end, with a moved middle segment
            conn.source, conn.target = conn.target, conn.source
            conn.update_path()
            first_vertical, (mid,) = conn._route.bends
            conn.route_bends = (first_vertical, (mid + 50,))
            conn.update_path()
            changed[conn.inst_uri] = (conn.source.inst_uri, list(conn._points))
        self.assertTrue(changed)

        g = quiet(scene_to_graph, scene)
        loaded = connections(reload(g))
        for uri, (source_uri, points) in changed.items():
            conn = loaded[uri]
            self.assertEqual(conn.source.inst_uri, source_uri)
            self.assertEqual(conn._points, points, uri)

    def test_segment_snaps_to_port_line_and_grid(self):
        from PySide6.QtCore import QPointF
        from open223Builder.app.scene.items import snap_bend, ROUTE_MAGNET, CanvasProperties
        conn = next(c for c in connections(load(BOPTEST)).values()
                    if c.routing == Connection.ROUTING_ORTHOGONAL)
        port = conn._route.ends[0]
        for vertical in (True, False):
            line = port.x() if vertical else port.y()
            near = QPointF(line + ROUTE_MAGNET / 2, line + ROUTE_MAGNET / 2)
            self.assertEqual(snap_bend(near, vertical, conn._route), line)
        grid = CanvasProperties.grid_size
        far = QPointF(-10000.3 * grid, -10000.3 * grid)     # far from both ports
        self.assertEqual(snap_bend(far, True, conn._route) % grid, 0)

    def test_end_legs_are_draggable_and_saved(self):
        from open223Builder.app.scene.items import begin_segment_drag, route_segments
        scene = load(BOPTEST)
        conn = next(c for c in connections(scene).values()
                    if c.routing == Connection.ROUTING_ORTHOGONAL and len(route_segments(c._route)) >= 2)
        conn.route_bends = None
        conn.update_path()
        before = list(conn._points)
        for first in (True, False):                  # first and last leg: adds a value each
            k = 0 if first else len(conn._route.corners) - 2
            bends, index = begin_segment_drag(conn._route, k)
            values = list(bends[1])
            values[index] += 40
            conn.route_bends = (bends[0], tuple(values))
            conn.update_path()
        self.assertEqual(len(conn.route_bends[1]), 3)          # automatic route: 1 value, +2
        self.assertNotEqual(conn._points, before)
        moved = list(conn._points)
        loaded = connections(reload(quiet(scene_to_graph, scene)))[conn.inst_uri]
        self.assertEqual(loaded._points, moved)
        self.assertEqual(loaded.route_bends, conn.route_bends)



if __name__ == "__main__":
    unittest.main()
