"""
Layout-only commands (commands.layout_only): moves, rotation, routes etc. skip the model refresh
of DiagramApplication._on_history_changed; anything touching the 223P model does not.

Run from the project root:  python -m unittest discover -s tests -v
"""
import os
import sys
import types
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.app.scene.commands import (  # noqa: E402
    ChangeAttributeCommand, CommandHistory, CompoundCommand, MoveItemsCommand, layout_only,
)
from open223Builder.app.scene.items import PhysicalSpace  # noqa: E402


class LayoutOnlyTest(unittest.TestCase):

    def test_classification(self):
        room = PhysicalSpace()
        move = MoveItemsCommand([room], [QPointF(0, 0)], [QPointF(50, 0)])
        label = ChangeAttributeCommand([room], 'label', "Room 1")
        self.assertTrue(layout_only(move))
        self.assertFalse(layout_only(label))
        connection = types.SimpleNamespace(routing="orthogonal")      # any item with the attribute
        self.assertTrue(layout_only(ChangeAttributeCommand([connection], 'routing', "straight")))
        both = CompoundCommand()
        both.add_command(move)
        both.add_command(label)
        self.assertFalse(layout_only(both))
        self.assertFalse(layout_only(CompoundCommand()))
        self.assertFalse(layout_only(None))

    def test_history_reports_last_command(self):
        history = CommandHistory()
        room = PhysicalSpace()
        move = MoveItemsCommand([room], [QPointF(0, 0)], [QPointF(50, 0)])
        seen = []
        history.listeners.append(lambda: seen.append(history.last_command))
        history.push(move)
        history.undo()
        history.clear()
        self.assertEqual(seen, [move, move, None])


if __name__ == "__main__":
    unittest.main()
