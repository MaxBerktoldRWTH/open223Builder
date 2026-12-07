"""
PySide6 ownership: items added to the scene must survive after the last Python reference is gone.

PySide6 keeps no Python reference for QGraphicsScene.addItem; a later parentItem() call on a child
could then create a new, Python-owned wrapper of the parent that deleted the item when dropped
(hidden spaces vanished after the first repaint). DiagramScene keeps its top-level items alive.

Run from the project root:  python -m unittest tests.test_qt_ownership -v
"""
import contextlib
import gc
import io
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication, QGraphicsRectItem  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.app.window import DiagramScene, load_from_turtle  # noqa: E402
from open223Builder.app.scene.items import PhysicalSpace  # noqa: E402


def touch_parents(scene):
    for item in scene.items():
        item.parentItem()


class OwnershipTest(unittest.TestCase):

    def test_items_without_python_reference_survive(self):
        scene = DiagramScene()

        def add():
            parent = QGraphicsRectItem()
            QGraphicsRectItem(parent)
            scene.addItem(parent)
        add()
        add()
        for _ in range(3):
            touch_parents(scene)
            gc.collect()
        self.assertEqual(len(scene.items()), 4)

    def test_removed_items_are_released(self):
        scene = DiagramScene()
        item = QGraphicsRectItem()
        scene.addItem(item)
        scene.removeItem(item)
        self.assertNotIn(item, scene._python_items)
        scene.addItem(item)
        scene.clear()
        self.assertFalse(scene._python_items)

    def test_hidden_spaces_survive_loading(self):
        scene = DiagramScene()
        with contextlib.redirect_stdout(io.StringIO()):
            load_from_turtle(scene, os.path.join(ROOT, "tests", "data", "office_ahu.ttl"),
                             remap_uris=False)
        touch_parents(scene)
        gc.collect()
        spaces = [i for i in scene.items() if isinstance(i, PhysicalSpace)]
        self.assertEqual(len(spaces), 7)
        self.assertEqual(sum(not s.isVisible() for s in spaces), 4)


if __name__ == "__main__":
    unittest.main()
