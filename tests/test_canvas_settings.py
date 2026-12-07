"""Canvas settings: size and grid size saved with the diagram, undo, grow to content."""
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

from open223Builder.core.namespaces import VISU  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory  # noqa: E402
from open223Builder.app.scene.items import CanvasProperties, PhysicalSpace  # noqa: E402
from open223Builder.app.scene import canvas_settings  # noqa: E402

BOPTEST = os.path.join(ROOT, "tests", "data", "boptest.ttl")


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def new_scene():
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    return scene


class CanvasSettingsTest(unittest.TestCase):

    def setUp(self):
        self._grid = CanvasProperties.grid_size

    def tearDown(self):
        CanvasProperties.grid_size = self._grid

    def test_saved_and_loaded(self):
        scene = new_scene()
        quiet(load_from_turtle, scene, BOPTEST, remap_uris=False)
        scene.command_history.push(canvas_settings.CanvasSettingsCommand(scene, 6000, 4000, 20))
        g = quiet(scene_to_graph, scene)
        self.assertEqual(int(g.value(VISU.canvas, VISU.width)), 6000)
        self.assertEqual(int(g.value(VISU.canvas, VISU.gridSize)), 20)
        with tempfile.NamedTemporaryFile(suffix=".ttl", delete=False) as handle:
            tmp = handle.name
        try:
            g.serialize(destination=tmp, format="turtle")
            other = new_scene()
            quiet(load_from_turtle, other, tmp, remap_uris=False)
            self.assertEqual(other.loaded_canvas, {'width': 6000, 'height': 4000, 'grid_size': 20})
        finally:
            os.remove(tmp)

    def test_undo(self):
        scene = new_scene()
        old = (scene.canvas_width, scene.canvas_height, CanvasProperties.grid_size)
        scene.command_history.push(canvas_settings.CanvasSettingsCommand(scene, 5000, 3000, 50))
        self.assertEqual((scene.canvas_width, scene.canvas_height), (5000, 3000))
        self.assertEqual(scene.sceneRect().width(), 5000)
        scene.command_history.undo()
        self.assertEqual((scene.canvas_width, scene.canvas_height, CanvasProperties.grid_size), old)

    def test_grow_to_content(self):
        scene = new_scene()
        space = PhysicalSpace()
        scene.addItem(space)
        space.setPos(3500, 100)
        self.assertTrue(canvas_settings.grow_to_content(scene))
        self.assertGreaterEqual(scene.canvas_width, 3500 + space.boundingRect().width())
        self.assertFalse(canvas_settings.grow_to_content(scene))   # never shrinks / no change
        w, h = canvas_settings.required_size(scene)
        self.assertLessEqual(w, scene.canvas_width)

    def test_no_canvas_in_selection_export(self):
        scene = new_scene()
        quiet(load_from_turtle, scene, BOPTEST, remap_uris=False)
        some = [i for i in scene.items() if i.parentItem() is None][:1]
        g = quiet(scene_to_graph, scene, only_items=some)
        self.assertIsNone(g.value(VISU.canvas, VISU.width))


if __name__ == "__main__":
    unittest.main()
