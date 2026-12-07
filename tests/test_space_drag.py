"""
Dragging hidden spaces from the space tree onto the canvas (SpaceBrowser.drop_on_canvas, SPACE_MIME).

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
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.app.window import DiagramScene, Canvas  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory, AddItemCommand  # noqa: E402
from open223Builder.app.scene.items import PhysicalSpace, DomainSpace, CanvasProperties  # noqa: E402
from open223Builder.app.panels.spatial import SpaceBrowser, SPACE_MIME  # noqa: E402
from open223Builder.app.scene import relations  # noqa: E402


class _Window(QWidget):
    def __init__(self, scene):
        super().__init__()
        self.canvas = types.SimpleNamespace(scene=scene)


def add(scene, item, pos=(100, 100), visible=True):
    item.setPos(QPointF(*pos))
    item.setVisible(visible)
    scene.command_history.push(AddItemCommand(scene, item))
    return item


class SpaceDragTest(unittest.TestCase):

    def setUp(self):
        self.scene = DiagramScene()
        self.scene.command_history = CommandHistory()
        self.window = _Window(self.scene)
        self.browser = SpaceBrowser(self.window)
        fake_canvas = types.SimpleNamespace(scene=self.scene)
        self.room_at = lambda pos, exclude=None: Canvas.room_at(fake_canvas, pos, exclude)

    def test_mime_only_hidden_spaces(self):
        hidden = add(self.scene, PhysicalSpace(), visible=False)
        shown = add(self.scene, PhysicalSpace(), (600, 600))
        self.browser.refresh()
        rows = self.browser._rows[hidden] + self.browser._rows[shown]
        data = self.browser.tree.mimeData(rows)
        self.assertEqual(data.data(SPACE_MIME).data().decode(), str(hidden.inst_uri))
        self.assertFalse(self.browser.tree.mimeData(self.browser._rows[shown]).hasFormat(SPACE_MIME))

    def test_show_at_drop_position_and_undo(self):
        start = CanvasProperties.snap_to_grid(QPointF(40, 40))  # undo's setPos snaps to the grid
        space = add(self.scene, PhysicalSpace(), (start.x(), start.y()), visible=False)
        message = self.browser.drop_on_canvas([str(space.inst_uri)], QPointF(500, 400), self.room_at)
        self.assertTrue(message)
        self.assertTrue(space.isVisible())
        self.assertEqual(space.pos(), QPointF(500, 400))
        self.scene.command_history.undo()
        self.assertFalse(space.isVisible())
        self.assertEqual(space.pos(), start)

    def test_domain_space_onto_room_replaces_rooms_and_undo_restores_all(self):
        room_a = add(self.scene, PhysicalSpace(), (2000, 1500), visible=False)
        room_b = add(self.scene, PhysicalSpace(), (2000, 1000), visible=False)
        target = add(self.scene, PhysicalSpace(), (100, 100))
        target.width, target.height = 600, 400
        ds = add(self.scene, DomainSpace(), visible=False)
        room_a.encloses_domain_space(ds)
        room_b.encloses_domain_space(ds)
        drop = target.sceneBoundingRect().center() - QPointF(30, 30)

        self.browser.drop_on_canvas([str(ds.inst_uri)], drop, self.room_at)
        self.assertEqual(relations.enclosing_rooms(ds, self.scene), [target])
        self.scene.command_history.undo()
        self.assertCountEqual(relations.enclosing_rooms(ds, self.scene), [room_a, room_b])
        self.assertFalse(ds.isVisible())

    def test_ctrl_adds_room(self):
        room_a = add(self.scene, PhysicalSpace(), (2000, 1500), visible=False)
        target = add(self.scene, PhysicalSpace(), (100, 100))
        target.width, target.height = 600, 400
        ds = add(self.scene, DomainSpace(), visible=False)
        room_a.encloses_domain_space(ds)
        drop = target.sceneBoundingRect().center() - QPointF(30, 30)
        self.browser.drop_on_canvas([str(ds.inst_uri)], drop, self.room_at, add=True)
        self.assertCountEqual(relations.enclosing_rooms(ds, self.scene), [room_a, target])

    def test_physical_space_onto_room_keeps_relations(self):
        target = add(self.scene, PhysicalSpace(), (100, 100))
        target.width, target.height = 600, 400
        space = add(self.scene, PhysicalSpace(), visible=False)
        self.browser.drop_on_canvas([str(space.inst_uri)], QPointF(200, 200), self.room_at)
        self.assertIsNone(relations.container_of(space, self.scene))

    def test_visible_items_are_ignored(self):
        space = add(self.scene, PhysicalSpace(), (40, 40))
        start = QPointF(space.pos())
        self.assertEqual(self.browser.drop_on_canvas([str(space.inst_uri)], QPointF(500, 400), self.room_at), "")
        self.assertEqual(space.pos(), start)


if __name__ == "__main__":
    unittest.main()
