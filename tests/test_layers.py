"""Display layers (app/scene/layers.py): view-only filter, never touches the model or visu:hidden."""
import contextlib
import io
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from rdflib.compare import to_isomorphic  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory  # noqa: E402
from open223Builder.app.scene.items import (  # noqa: E402
    Connection, ConnectableItem, DomainSpace, PhysicalSpace, Property, SystemItem, ZoneItem,
)
from open223Builder.app.scene import layers  # noqa: E402

BOPTEST = os.path.join(ROOT, "tests", "data", "boptest.ttl")
OFFICE = os.path.join(ROOT, "tests", "data", "office_ahu.ttl")


def load(path):
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    with contextlib.redirect_stdout(io.StringIO()):
        load_from_turtle(scene, path, remap_uris=False)
    return scene


def graph_text(scene):
    with contextlib.redirect_stdout(io.StringIO()):
        g = scene_to_graph(scene)
    return to_isomorphic(g)


class LayersTest(unittest.TestCase):

    def test_layer_of(self):
        scene = load(OFFICE)
        keys = {layers.layer_of(i) for i in scene.items()}
        for key in ("physical_spaces", "domain_spaces", "equipment", "ducts", "systems", "zones"):
            self.assertIn(key, keys)
        for item in scene.items():
            if isinstance(item, ZoneItem):
                self.assertEqual(layers.layer_of(item), "zones")
            elif isinstance(item, SystemItem):
                self.assertEqual(layers.layer_of(item), "systems")

    def test_hide_and_show_keeps_model(self):
        scene = load(BOPTEST)
        before = graph_text(scene)
        visible_before = {i: i.isVisible() for i in scene.items()}
        layers.apply(scene, layers.LAYER_KEYS)
        for item in scene.items():
            if layers.layer_of(item) is not None:
                self.assertEqual(item.opacity(), 0.0)
                self.assertFalse(layers.shown(item))
        # model visibility (visu:hidden) untouched, saved graph identical
        self.assertEqual({i: i.isVisible() for i in scene.items()}, visible_before)
        self.assertEqual(graph_text(scene), before)
        layers.apply(scene, [])
        self.assertTrue(all(i.opacity() == 1.0 for i in scene.items() if layers.layer_of(i)))

    def test_filtered_items_not_hit_and_deselected(self):
        scene = load(BOPTEST)
        equipment = next(i for i in scene.items()
                         if isinstance(i, ConnectableItem) and not isinstance(i, DomainSpace)
                         and not i.is_junction and i.isVisible())
        equipment.setSelected(True)
        center = equipment.sceneBoundingRect().center()
        self.assertIn(equipment, scene.items(center))
        layers.apply(scene, ["equipment"])
        self.assertFalse(equipment.isSelected())
        self.assertNotIn(equipment, scene.items(center))
        # children (ports, tags) are filtered with their parent
        for child in equipment.childItems():
            self.assertTrue(layers.is_filtered(child))

    def test_only_chosen_layer(self):
        scene = load(BOPTEST)
        layers.apply(scene, ["pipes", "bogus"])
        self.assertEqual(scene.hidden_layers, {"pipes"})
        for item in scene.items():
            if isinstance(item, Connection):
                self.assertEqual(item.opacity() == 0.0, layers.layer_of(item) == "pipes")
            elif isinstance(item, (PhysicalSpace, ConnectableItem, Property)) and layers.layer_of(item) != "pipes":
                self.assertEqual(item.opacity(), 1.0)


if __name__ == "__main__":
    unittest.main()
