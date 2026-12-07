"""Port placement: side helpers, snapping when dragging, frame ports, undoable moves."""
import contextlib
import io
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.app.window import DiagramScene, load_from_turtle  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory, MovePortCommand  # noqa: E402
from open223Builder.app.scene.items import (  # noqa: E402
    CanvasProperties, ConnectableItem, port_side, port_on_side, snap_port_position,
)
from open223Builder.app.dialogs.add_dialogs import PortPlacementEditor  # noqa: E402

OFFICE = os.path.join(ROOT, "tests", "data", "office_ahu.ttl")


def load():
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    with contextlib.redirect_stdout(io.StringIO()):
        assert load_from_turtle(scene, OFFICE, remap_uris=False)
    ahu = next(i for i in scene.items() if isinstance(i, ConnectableItem) and "AHU" in (i.label or ""))
    return scene, ahu


class PortPlacementTest(unittest.TestCase):

    def setUp(self):
        self._snap, self._grid = CanvasProperties.enable_grid, CanvasProperties.grid_size
        CanvasProperties.enable_grid, CanvasProperties.grid_size = True, 25

    def tearDown(self):
        CanvasProperties.enable_grid, CanvasProperties.grid_size = self._snap, self._grid

    def test_side_helpers(self):
        self.assertEqual(port_side(0.0, 0.3), ('l', 0.3))
        self.assertEqual(port_side(1.0, 0.7), ('r', 0.7))
        self.assertEqual(port_side(0.4, 0.0), ('t', 0.4))
        self.assertEqual(port_side(0.4, 1.0), ('b', 0.4))
        self.assertEqual(port_side(0.4, 0.5), (None, None))
        for side in 'lrtb':
            self.assertEqual(port_side(*port_on_side(side, 0.25)), (side, 0.25))

    def test_drag_snaps_to_grid_and_border(self):
        scene, ahu = load()
        # near the bottom border (inside the magnet distance) -> on the border, x on the grid
        target = ahu.mapToScene(QPointF(ahu.width * 0.43, ahu.height - 4))
        rx, ry = snap_port_position(ahu, target)
        self.assertEqual(ry, 1.0)
        scene_x = ahu.mapToScene(QPointF(rx * ahu.width, 0)).x()
        self.assertAlmostEqual(scene_x % 25, 0, places=3)
        # far inside -> stays inside, on the grid
        rx, ry = snap_port_position(ahu, ahu.mapToScene(QPointF(ahu.width * 0.5, ahu.height * 0.5)))
        self.assertEqual(port_side(rx, ry), (None, None))
        # outside the element -> clamped onto the border
        rx, ry = snap_port_position(ahu, ahu.mapToScene(QPointF(-80, ahu.height * 0.5)))
        self.assertEqual(rx, 0.0)

    def test_move_port_command_undo(self):
        scene, ahu = load()
        cp = ahu.connection_points[0]
        old = (cp.relative_x, cp.relative_y)
        scene.command_history.push(MovePortCommand(cp, (0.5, 1.0)))
        self.assertEqual((cp.relative_x, cp.relative_y), (0.5, 1.0))
        scene.command_history.undo()
        self.assertEqual((cp.relative_x, cp.relative_y), old)

    def test_frame_position_on_sheet(self):
        scene, ahu = load()
        frame = scene.sheets.frame(ahu)
        rx, ry = scene.sheets.frame_position(ahu, frame.topLeft() + QPointF(-6, 311))
        self.assertEqual(rx, 0.0)
        self.assertAlmostEqual((frame.top() + ry * frame.height()) % 25, 0, places=3)
        rx, ry = scene.sheets.frame_position(ahu, frame.bottomLeft() + QPointF(412, 4))
        self.assertEqual(ry, 1.0)

    def test_placement_editor(self):
        editor = PortPlacementEditor()
        seen = []
        editor.changed.connect(seen.append)
        editor.set_position(1.0, 0.25)
        self.assertEqual(editor.side.currentData(), 'r')
        self.assertEqual(editor.along.value(), 25)
        self.assertFalse(seen)                       # loading emits nothing
        editor.side.setCurrentIndex(editor.side.findData('b'))
        self.assertEqual(seen[-1], (0.25, 1.0))
        editor.side.setCurrentIndex(editor.side.findData(None))
        self.assertEqual(seen[-1], (0.25, 0.5))


if __name__ == "__main__":
    unittest.main()
