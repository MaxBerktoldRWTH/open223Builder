"""
Polygon outlines of PhysicalSpaces (`PhysicalSpace.outline`, `core/polygon.py`, `visu:outline`):
geometry helpers, save/load, undo, vertex editing, hit tests,
floor plan conversion.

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

from PySide6.QtCore import QPointF, QRectF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.core import polygon  # noqa: E402
from open223Builder.core.namespaces import VISU  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory, AddItemCommand  # noqa: E402
from open223Builder.app.scene.items import PhysicalSpace, CanvasProperties  # noqa: E402
from open223Builder.app.scene import relations  # noqa: E402
from open223Builder.app.layout.plan_layout import _outline_fractions  # noqa: E402

# L-shape: 4 x 4 box without the top-right 2 x 2 quarter (y up, metres)
L_SHAPE = [(0, 0), (4, 0), (4, 2), (2, 2), (2, 4), (0, 4)]
L_FRACTIONS = [(0, 0), (1, 0), (1, 0.5), (0.5, 0.5), (0.5, 1), (0, 1)]


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def new_scene():
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    return scene


def l_room(scene, pos=(100, 100), size=(200, 200)):
    room = PhysicalSpace()
    room.width, room.height = size
    room.outline = list(L_FRACTIONS)
    room.setPos(QPointF(*pos))
    scene.command_history.push(AddItemCommand(scene, room))
    return room


class PolygonHelperTest(unittest.TestCase):

    def test_area_contains_simplify(self):
        self.assertAlmostEqual(polygon.area(L_SHAPE), 12.0)
        self.assertTrue(polygon.contains(L_SHAPE, (1, 3)))
        self.assertFalse(polygon.contains(L_SHAPE, (3, 3)))     # the cut-out quarter
        pts = [(0, 0), (2, 0), (4, 0), (4, 4), (4, 4), (0, 4)]
        self.assertEqual(polygon.simplify(pts), [(0, 0), (4, 0), (4, 4), (0, 4)])

    def test_normalize_and_text(self):
        x, y, w, h, fr = polygon.normalize([(10, 20), (50, 20), (50, 40), (10, 40)])
        self.assertEqual((x, y, w, h, fr), (10, 20, 40, 20, None))      # rectangle -> plain box
        x, y, w, h, fr = polygon.normalize(L_SHAPE)
        self.assertEqual((x, y, w, h), (0, 0, 4, 4))
        self.assertEqual(polygon.from_text(polygon.to_text(fr)), fr)
        self.assertIsNone(polygon.from_text("1 2 3"))


class SpaceOutlineTest(unittest.TestCase):

    def setUp(self):
        self.scene = new_scene()

    def test_save_load_roundtrip(self):
        room = l_room(self.scene)
        plain = PhysicalSpace()
        plain.setPos(QPointF(600, 100))
        self.scene.command_history.push(AddItemCommand(self.scene, plain))
        graph = quiet(scene_to_graph, self.scene)
        self.assertIsNotNone(graph.value(room.inst_uri, VISU.outline))
        self.assertIsNone(graph.value(plain.inst_uri, VISU.outline))
        with tempfile.NamedTemporaryFile(suffix=".ttl", delete=False) as handle:
            path = handle.name
        try:
            graph.serialize(destination=path, format="turtle")
            loaded = new_scene()
            self.assertTrue(quiet(load_from_turtle, loaded, path, remap_uris=False))
        finally:
            os.remove(path)
        again = relations.find_by_uri(loaded, room.inst_uri)
        self.assertEqual(again.outline, L_FRACTIONS)
        self.assertIsNone(relations.find_by_uri(loaded, plain.inst_uri).outline)

    def test_hit_test_follows_polygon(self):
        room = l_room(self.scene)                     # box 100..300; cut-out = x 200..300, y 200..300
        inside = [i for i in self.scene.items(QPointF(150, 250)) if i is room]
        notch = [i for i in self.scene.items(QPointF(260, 260)) if i is room]
        self.assertTrue(inside)
        self.assertFalse(notch)
        self.assertTrue(room.contains_scene_rect(QRectF(110, 210, 30, 30)))
        self.assertFalse(room.contains_scene_rect(QRectF(230, 230, 30, 30)))

    def test_convert_reset_undo(self):
        room = PhysicalSpace()
        room.setPos(QPointF(100, 100))
        self.scene.command_history.push(AddItemCommand(self.scene, room))
        self.scene.command_history.push(room.convert_to_polygon_command())
        self.assertEqual(len(room.outline), 4)
        self.assertIsNone(room.convert_to_polygon_command())
        self.scene.command_history.push(room.reset_to_rectangle_command())
        self.assertIsNone(room.outline)
        self.scene.command_history.undo()
        self.assertEqual(len(room.outline), 4)
        self.scene.command_history.undo()
        self.assertIsNone(room.outline)

    def test_insert_and_remove_vertex(self):
        g = CanvasProperties.grid_size
        room = l_room(self.scene)
        before = room.outline_state()
        # vertex on the bottom edge (y = 300), snapped to the grid
        self.scene.command_history.push(room.insert_vertex_command(QPointF(150 + 0.3 * g, 300)))
        self.assertEqual(len(room.outline), 7)
        self.scene.command_history.push(room.remove_vertex_command(3))
        self.assertEqual(len(room.outline), 6)
        self.scene.command_history.undo()
        self.scene.command_history.undo()
        self.assertEqual(room.outline_state()[3], before[3])

    def test_moving_vertex_changes_box(self):
        room = l_room(self.scene)
        pts = [room.mapToScene(p) for p in room.local_points()]
        pts[1] = QPointF(400, 100)                 # drag the bottom-right... top-right corner outwards
        state = room.state_from_scene_points(pts)
        self.assertEqual((state[0], state[1], state[2]), (QPointF(100, 100), 300, 200))
        room.set_outline_state(*state)
        self.assertEqual(room.scene_polygon()[1], QPointF(400, 100))

    def test_never_fewer_than_three_vertices(self):
        room = PhysicalSpace()
        room.outline = [(0, 0), (1, 0), (0, 1)]
        self.assertIsNone(room.remove_vertex_command(0))


class PlanOutlineTest(unittest.TestCase):

    def test_outline_fractions(self):
        g = 25.0
        to_page = lambda x, y: (100 + x * 50, 100 + (4 - y) * 50)      # 50 px/m, y flipped
        x, y, w, h, fr = _outline_fractions(L_SHAPE, to_page, g)
        self.assertEqual((x, y, w, h), (100, 100, 200, 200))
        self.assertEqual(len(fr), 6)
        self.assertIsNone(_outline_fractions([(0, 0), (4, 0), (4, 4), (0, 4)], to_page, g))
        self.assertIsNone(_outline_fractions(None, to_page, g))


if __name__ == "__main__":
    unittest.main()
