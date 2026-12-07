"""
F2 of documentation/IFC_HVAC_IMPORT_SPEC.md: automatic first layout (app/layout/auto_layout.py).

* algorithm (no Qt): BFS layers with loops, grid multiples, no overlaps;
* scene: sample from the ifcPlus mapping – rooms, equipment in its room, sheets, one undo step.

Run from the project root:  python -m unittest tests.test_auto_layout -v
"""
import contextlib
import io
import os
import sys
import unittest
from collections import defaultdict

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.core.namespaces import BLDG  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory  # noqa: E402
from open223Builder.app.scene.items import DomainSpace  # noqa: E402
from open223Builder.app.layout import auto_layout  # noqa: E402
from open223Builder.app.scene import relations
from open223Builder.app.layout.auto_layout import LayoutInput, compute_layout, layer_nodes  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "data", "hvac_mapping_sample.ttl")


def load(path):
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    with contextlib.redirect_stdout(io.StringIO()):
        assert load_from_turtle(scene, path, remap_uris=False)
    return scene


def by_uri(scene):
    return {getattr(i, 'inst_uri', None): i for i in scene.items() if getattr(i, 'inst_uri', None) is not None}


def overlaps(rects):
    """Number of overlapping pairs (spatial hash, fine for ~1000 boxes)."""
    cells = defaultdict(list)
    for index, r in enumerate(rects):
        cells[(int(r.x() // 400), int(r.y() // 400))].append(index)
    count = 0
    for (cx, cy), members in cells.items():
        near = [j for dx in (-1, 0, 1) for dy in (-1, 0, 1) for j in cells.get((cx + dx, cy + dy), [])]
        for i in members:
            for j in near:
                if j > i and rects[i].adjusted(1, 1, -1, -1).intersects(rects[j].adjusted(1, 1, -1, -1)):
                    count += 1
    return count


def drawn_symbols(scene):
    return [i for i in scene.items()
            if (relations.is_equipment(i) or isinstance(i, DomainSpace)) and i.isVisible()
            and scene.sheets.sheet_of(i) is None]


class AlgorithmTest(unittest.TestCase):

    def test_layers_with_loop(self):
        # pump -> a -> b -> c -> pump (heating loop) plus a branch a -> d
        adjacency = defaultdict(set)
        for x, y in [("pump", "a"), ("a", "b"), ("b", "c"), ("c", "pump"), ("a", "d")]:
            adjacency[x].add(y)
            adjacency[y].add(x)
        layers = layer_nodes(["pump", "a", "b", "c", "d"], adjacency, {}, {"pump"}, {})
        self.assertEqual(layers[0], ["pump"])
        self.assertEqual(sorted(layers[1]), ["a", "c"])
        self.assertEqual(sorted(layers[2]), ["b", "d"])

    def test_sources_from_flow(self):
        adjacency = defaultdict(set)
        for x, y in [("x", "y"), ("y", "z")]:
            adjacency[x].add(y)
            adjacency[y].add(x)
        layers = layer_nodes(["x", "y", "z"], adjacency, {"x": 0, "y": 1, "z": 1}, set(), {})
        self.assertEqual(layers, [["x"], ["y"], ["z"]])

    def test_grid_and_rooms(self):
        inp = LayoutInput(grid=25, origin=(10, 10))
        inp.sizes = {"r1": (200, 150), "r2": (200, 150), "s": (200, 150), "ds1": (150, 100),
                     "rad": (60, 60), "p": (60, 60), "v": (40, 40)}
        inp.storeys = [("s", ["r1", "r2"])]
        inp.room_spaces = {"r1": ["ds1"]}
        inp.room_equipment = {"r1": ["rad"]}
        inp.network, inp.edges = ["p", "v"], [("p", "v")]
        result = compute_layout(inp)
        for x, y in result.positions.values():
            self.assertEqual((x % 25, y % 25), (0, 0))
        rx, ry = result.positions["r1"]
        rw, rh = result.sizes["r1"]
        for inner in ("ds1", "rad"):
            x, y = result.positions[inner]
            w, h = inp.sizes[inner]
            self.assertTrue(rx <= x and x + w <= rx + rw and ry <= y and y + h <= ry + rh, inner)
        sx, sy = result.positions["s"]
        sw, sh = result.sizes["s"]
        self.assertTrue(sx <= rx and rx + rw <= sx + sw and sy <= ry and ry + rh <= sy + sh)
        self.assertGreater(result.positions["p"][0], sx + sw)     # network to the right of the storeys

    def test_junctions_trunk_and_branches(self):
        # pump (port on the right) feeds a header of three tees; radiators below with ports on top,
        # the last tee feeds two radiators (all fixed)
        inp = LayoutInput(grid=25)
        inp.sizes = {n: (50, 50) for n in ("pump", "r1", "r2", "r3", "r4")}
        inp.sizes.update({j: (20, 20) for j in ("j1", "j2", "j3")})
        inp.fixed = {"pump": (0, 0), "r1": (300, 300), "r2": (500, 300), "r3": (700, 300), "r4": (900, 300)}
        inp.obstacles = [(x, y, 50, 50) for x, y in inp.fixed.values()]
        inp.junctions = {"j1", "j2", "j3"}
        inp.network = ["j1", "j2", "j3"]
        inp.edges = [("pump", "j1"), ("j1", "j2"), ("j2", "j3"),
                     ("j1", "r1"), ("j2", "r2"), ("j3", "r3"), ("j3", "r4")]
        inp.port_offsets = {("pump", "j1"): (50, 25)}
        inp.port_offsets.update({(r, j): (25, 0) for r, j in (("r1", "j1"), ("r2", "j2"), ("r3", "j3"), ("r4", "j3"))})
        result = compute_layout(inp)
        centre = {j: (x + 10, y + 10) for j, (x, y) in result.positions.items()}
        # trunk: all tees on one line above the radiators (not through them), each above its radiator
        self.assertEqual({c[1] for c in centre.values()}, {250})
        self.assertEqual([centre[j][0] for j in ("j1", "j2", "j3")], [325, 525, 725])
        for x, y in centre.values():
            self.assertEqual((x % 25, y % 25), (0, 0))              # centres on the grid

    def test_junction_avoids_symbols(self):
        inp = LayoutInput(grid=25)
        inp.sizes = {"a": (50, 50), "b": (50, 50), "c": (50, 50), "j": (20, 20)}
        inp.fixed = {"a": (0, 0), "b": (200, 0), "c": (100, 0)}   # the median point lies inside c
        inp.obstacles = [(x, y, 50, 50) for x, y in inp.fixed.values()]
        inp.junctions, inp.network = {"j"}, ["j"]
        inp.edges = [("a", "j"), ("b", "j"), ("c", "j")]
        x, y = compute_layout(inp).positions["j"]
        self.assertFalse(100 - 20 < x < 150 and 0 - 20 < y < 50)


class SceneLayoutTest(unittest.TestCase):

    def test_sample(self):
        scene = load(SAMPLE)
        items = by_uri(scene)
        command = auto_layout.arrange_command(scene, "unplaced")
        self.assertIsNotNone(command)
        scene.command_history.push(command)
        self.assertEqual(overlaps([i.sceneBoundingRect() for i in drawn_symbols(scene)]), 0)
        room = items[BLDG["121"]]
        radiator = items[BLDG["207722"]]
        self.assertTrue(room.sceneBoundingRect().contains(radiator.sceneBoundingRect()))
        self.assertTrue(room.sceneBoundingRect().contains(items[BLDG["121_HVAC"]].sceneBoundingRect()))
        terminal = items[BLDG["63301"]]
        self.assertTrue(items[BLDG["122"]].sceneBoundingRect().contains(terminal.sceneBoundingRect()))
        fan = items[BLDG["400002"]]
        self.assertIs(scene.sheets.sheet_of(fan), items[BLDG["400001"]])   # AHU part stays on its sheet
        self.assertFalse(items[BLDG["25"]].isVisible())                    # building: tree only
        self.assertTrue(items[BLDG["32"]].isVisible())                     # storey box around its rooms
        # undo restores the start
        scene.command_history.undo()
        self.assertEqual((radiator.pos().x(), radiator.pos().y()), (0.0, 0.0))
        self.assertTrue(items[BLDG["25"]].isVisible())

    def test_all_mode_keeps_working_after_manual_layout(self):
        scene = load(SAMPLE)
        scene.command_history.push(auto_layout.arrange_command(scene, "unplaced"))
        scene.command_history.push(auto_layout.arrange_command(scene, "all"))
        self.assertEqual(overlaps([i.sceneBoundingRect() for i in drawn_symbols(scene)]), 0)


if __name__ == "__main__":
    unittest.main()
