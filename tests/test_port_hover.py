"""
Port highlighting (app/scene/items.py, app/scene/proxies.py): connected ports do not grow on hover; while a
connection is drawn, only ports it could be connected to grow under the mouse.

Run from the project root:  python -m unittest discover -s tests -v
"""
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

from open223Builder.app.window import DiagramScene  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory, AddItemCommand  # noqa: E402
from open223Builder.app.scene.items import ConnectableItem, highlight_drag_target  # noqa: E402
from open223Builder.core.namespaces import S223  # noqa: E402


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def port(item, kind, medium):
    return next(cp for cp in item.connection_points if kind in cp.type_uri and medium in cp.medium)


def radius(cp):
    return cp.rect().width() / 2


def center(cp):
    return cp.mapToScene(QPointF(cp.pos_x, cp.pos_y))


class PortHighlightTest(unittest.TestCase):

    def setUp(self):
        self.scene = DiagramScene()
        self.scene.command_history = CommandHistory()
        self.pump = self.add(S223.Pump, (200, 200))
        self.coil = self.add(S223.HeatingCoil, (600, 200))
        self.coil2 = self.add(S223.HeatingCoil, (600, 600))
        self.out = port(self.pump, "Outlet", "Water")
        self.inlet = port(self.coil, "Inlet", "Water")

    def add(self, type_uri, pos):
        item = ConnectableItem(type_uri)
        quiet(item.load_default_connection_points)
        item.setPos(QPointF(*pos))
        self.scene.command_history.push(AddItemCommand(self.scene, item))
        return item

    def test_hover_free_and_connected(self):
        self.inlet.hoverEnterEvent(None)
        self.assertEqual(radius(self.inlet), self.inlet.hover_size)
        self.inlet.hoverLeaveEvent(None)
        quiet(self.out.finalize_connection, self.inlet)
        self.assertIsNotNone(self.inlet.connected_to)
        self.inlet.hoverEnterEvent(None)
        self.assertEqual(radius(self.inlet), self.inlet.default_size)

    def test_drag_highlights_only_valid_targets(self):
        outlet2 = port(self.coil, "Outlet", "Water")       # outlet -> outlet: not allowed
        self.assertTrue(self.out.can_connect_to(self.inlet))
        self.assertFalse(self.out.can_connect_to(outlet2))
        target = highlight_drag_target(self.out, center(outlet2), None)
        self.assertIsNone(target)
        self.assertEqual(radius(outlet2), outlet2.default_size)
        target = highlight_drag_target(self.out, center(self.inlet), target)
        self.assertIs(target, self.inlet)
        self.assertEqual(radius(self.inlet), self.inlet.hover_size)
        target = highlight_drag_target(self.out, QPointF(5, 5), target)   # moved away
        self.assertIsNone(target)
        self.assertEqual(radius(self.inlet), self.inlet.default_size)

    def test_connected_port_is_no_target(self):
        quiet(self.out.finalize_connection, self.inlet)
        pump2 = self.add(S223.Pump, (200, 600))
        out2 = port(pump2, "Outlet", "Water")
        self.assertIsNone(highlight_drag_target(out2, center(self.inlet), None))
        self.assertEqual(radius(self.inlet), self.inlet.default_size)
        inlet2 = port(self.coil2, "Inlet", "Water")
        self.assertIs(highlight_drag_target(out2, center(inlet2), None), inlet2)


if __name__ == "__main__":
    unittest.main()
