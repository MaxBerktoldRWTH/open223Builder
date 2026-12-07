"""
Arrow keys move the selected items on the canvas (Canvas._nudge_selection).

Run from the project root:  python -m unittest discover -s tests -v
"""
import contextlib
import io
import os
import sys
import types
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.app.window import DiagramScene, Canvas  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory, AddItemCommand  # noqa: E402
from open223Builder.app.scene.items import ConnectableItem, PhysicalSpace, CanvasProperties, Connection  # noqa: E402
from open223Builder.core.namespaces import S223  # noqa: E402


def key(canvas, k, modifiers=Qt.NoModifier, repeat=False, release=True):
    APP.sendEvent(canvas, QKeyEvent(QEvent.KeyPress, k, modifiers, "", repeat))
    if release:
        APP.sendEvent(canvas, QKeyEvent(QEvent.KeyRelease, k, modifiers, "", repeat))


class ArrowKeyMoveTest(unittest.TestCase):

    def setUp(self):
        self._grid = (CanvasProperties.enable_grid, CanvasProperties.grid_size)
        CanvasProperties.enable_grid, CanvasProperties.grid_size = True, 25
        self.scene = DiagramScene()
        self.scene.command_history = CommandHistory()
        self.history = self.scene.command_history
        self.history.listeners.append(self.scene.pages.refresh)
        self.canvas = Canvas(types.SimpleNamespace(update_properties=lambda s: None), scene=self.scene,
                             page=self.scene.pages.main)
        with contextlib.redirect_stdout(io.StringIO()):
            self.item = ConnectableItem(S223.Fan)
            self.item.load_default_connection_points()
        self.item.setPos(QPointF(500, 500))
        self.history.push(AddItemCommand(self.scene, self.item))
        self.start = QPointF(self.item.pos())

    def tearDown(self):
        CanvasProperties.enable_grid, CanvasProperties.grid_size = self._grid

    def test_nothing_selected_does_not_move(self):
        depth = len(self.history.undo_stack)
        key(self.canvas, Qt.Key_Right)
        self.assertEqual(self.item.pos(), self.start)
        self.assertEqual(len(self.history.undo_stack), depth)

    def test_one_grid_step_and_undo(self):
        self.item.setSelected(True)
        key(self.canvas, Qt.Key_Right)
        self.assertEqual(self.item.pos(), self.start + QPointF(25, 0))
        key(self.canvas, Qt.Key_Up, Qt.ShiftModifier)
        self.assertEqual(self.item.pos(), self.start + QPointF(25, -125))
        self.history.undo()
        self.assertEqual(self.item.pos(), self.start + QPointF(25, 0))
        self.history.undo()
        self.assertEqual(self.item.pos(), self.start)

    def test_held_key_is_one_undo_step(self):
        self.item.setSelected(True)
        depth = len(self.history.undo_stack)
        key(self.canvas, Qt.Key_Down, release=False)
        for _ in range(3):      # auto-repeat: press + release with isAutoRepeat
            key(self.canvas, Qt.Key_Down, repeat=True)
        APP.sendEvent(self.canvas, QKeyEvent(QEvent.KeyRelease, Qt.Key_Down, Qt.NoModifier))
        self.assertEqual(self.item.pos(), self.start + QPointF(0, 100))
        self.assertEqual(len(self.history.undo_stack), depth + 1)
        self.history.undo()
        self.assertEqual(self.item.pos(), self.start)

    def test_without_snapping_one_pixel(self):
        CanvasProperties.enable_grid = False
        self.item.setSelected(True)
        key(self.canvas, Qt.Key_Left)
        self.assertEqual(self.item.pos(), self.start - QPointF(1, 0))

    def test_room_carries_its_content(self):
        room = PhysicalSpace()
        room.setPos(QPointF(400, 400))
        room.width, room.height = 600, 600
        self.history.push(AddItemCommand(self.scene, room))
        self.scene.clearSelection()
        room.setSelected(True)
        room_start = QPointF(room.pos())
        key(self.canvas, Qt.Key_Right)
        self.assertEqual(room.pos(), room_start + QPointF(25, 0))
        self.assertEqual(self.item.pos(), self.start + QPointF(25, 0))

    def test_manual_route_moves_with_both_ends(self):
        """Bends are scene coordinates: a manual route between two moved items moves along (one undo)."""
        with contextlib.redirect_stdout(io.StringIO()):
            other = ConnectableItem(S223.Fan)
            other.load_default_connection_points()
        other.setPos(QPointF(800, 500))
        self.history.push(AddItemCommand(self.scene, other))
        out = next(cp for cp in self.item.connection_points if cp.type_uri == S223.OutletConnectionPoint)
        inlet = next(cp for cp in other.connection_points if cp.type_uri == S223.InletConnectionPoint)
        conn = Connection(source=out, target=inlet, type_uri=S223.Duct)
        self.scene.addItem(conn)
        conn.route_bends = (True, (650.0,))
        self.item.setSelected(True)
        other.setSelected(True)
        key(self.canvas, Qt.Key_Right)
        self.assertEqual(conn.route_bends, (True, (675.0,)))
        self.history.undo()
        self.assertEqual(conn.route_bends, (True, (650.0,)))
        # only one end moved: the route keeps its bends
        self.scene.clearSelection()
        self.item.setSelected(True)
        key(self.canvas, Qt.Key_Down)
        self.assertEqual(conn.route_bends, (True, (650.0,)))

    def test_interior_view_keeps_items_on_the_sheet(self):
        ahu = ConnectableItem(S223.AirHandlingUnit)
        ahu.setPos(QPointF(100, 100))
        self.history.push(AddItemCommand(self.scene, ahu))
        sheets = self.scene.sheets
        interior = Canvas(types.SimpleNamespace(update_properties=lambda s: None), scene=self.scene,
                          sheet_owner=ahu)
        top, bottom = sheets.band(ahu)
        self.item.setPos(QPointF(400, bottom - 200))
        self.assertIs(sheets.sheet_of(self.item), ahu)
        self.scene.clearSelection()
        self.item.setSelected(True)
        for _ in range(20):
            key(interior, Qt.Key_Down, Qt.ShiftModifier)
        self.assertIs(sheets.sheet_of(self.item), ahu)
        self.assertLessEqual(self.item.sceneBoundingRect().bottom(), bottom)


if __name__ == "__main__":
    unittest.main()
