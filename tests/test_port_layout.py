"""
Connection points without layout go on the border of their symbol (app/layout/port_layout.py).

Run from the project root:  python -m unittest tests.test_port_layout -v
"""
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

from open223Builder.core.library import port_library  # noqa: E402
from open223Builder.core.namespaces import S223  # noqa: E402
from open223Builder.core.media import media_compatible  # noqa: E402
from open223Builder.app.layout.port_layout import assign_positions, best_permutation  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory  # noqa: E402
from open223Builder.app.scene.items import ConnectableItem  # noqa: E402
from open223Builder.app.layout import auto_layout  # noqa: E402

WATER, AIR, HOT = S223["Fluid-Water"], S223["Fluid-Air"], S223["Water-HotWater"]
SAMPLE = os.path.join(ROOT, "tests", "data", "hvac_mapping_sample.ttl")


def assign(ports, cls=None, **kw):
    return assign_positions(ports, port_library.get(cls, []) if cls else [], media_compatible, **kw)


class AssignTest(unittest.TestCase):

    def test_valves_and_radiator_use_symbol_slots(self):
        self.assertEqual(assign([("I", WATER), ("O", WATER)], S223.TwoWayValve), [(0, 0.5), (1, 0.5)])
        self.assertEqual(assign([("O", WATER), ("I", WATER), ("I", WATER)], S223.ThreeWayValve),
                         [(1, 0.5), (0, 0.5), (0.5, 1)])
        # IFC radiators: two bidirectional water ports -> left and right
        self.assertEqual(sorted(assign([("B", WATER), ("B", WATER)], S223.Radiator)), [(0, 0.5), (1, 0.5)])

    def test_coil_water_ports_at_the_bottom(self):
        result = assign([("B", WATER), ("I", AIR), ("O", AIR), ("B", WATER)], S223.HeatingCoil)
        self.assertEqual(result[1:3], [(0, 0.5), (1, 0.5)])
        self.assertEqual({p[1] for p in (result[0], result[3])}, {1})

    def test_junction_ports_in_the_middle(self):
        self.assertEqual(assign([("B", WATER)] * 3, junction=True), [(0.5, 0.5)] * 3)
        self.assertEqual(assign([("I", WATER), ("O", WATER)], junction=True, fixed=[(0.0, 0.5)]),
                         [(0.5, 0.5)] * 2)

    def test_generic_rule_without_template(self):
        result = assign([("I", AIR), ("O", AIR), ("I", WATER), ("O", WATER), ("B", AIR)])
        self.assertEqual(result[0][0], 0.0)                     # air inlet left
        self.assertEqual(result[1][0], 1.0)                     # air outlet right
        self.assertEqual((result[2][1], result[3][1]), (1.0, 1.0))   # other medium at the bottom
        self.assertEqual(len(set(result)), 5)
        for x, y in result:
            self.assertTrue(x in (0.0, 1.0) or y in (0.0, 1.0))

    def test_fixed_ports_stay_free(self):
        result = assign([("I", WATER)], S223.TwoWayValve, fixed=[(0, 0.5)])
        self.assertNotEqual(result[0], (0, 0.5))

    def test_permutation_faces_partners(self):
        slots = [(0, 0.5), (1, 0.5)]
        identity = lambda p: (p[0] * 100, p[1] * 100)  # noqa: E731
        self.assertEqual(best_permutation(slots, [(500, 50), (-500, 50)], identity), [1, 0])
        self.assertEqual(best_permutation(slots, [(-500, 50), (500, 50)], identity), [0, 1])
        self.assertEqual(best_permutation(slots, [None, None], identity), [0, 1])


class SideHintTest(unittest.TestCase):
    """visu:portSide hints (open223-ifc layout): assign_positions(sides=...)."""

    def test_bidirectional_ports_follow_the_hint(self):
        pos = assign_positions([("B", None), ("B", None)], sides=["t", "b"])
        self.assertEqual(pos[0][1], 0.0)
        self.assertEqual(pos[1][1], 1.0)

    def test_hint_prefers_a_slot_on_that_side(self):
        template = [{"type_uri": S223.BidirectionalConnectionPoint, "position": (0.0, 0.5)},
                    {"type_uri": S223.BidirectionalConnectionPoint, "position": (1.0, 0.5)}]
        pos = assign_positions([("B", None), ("B", None)], template, sides=["r", "l"])
        self.assertEqual(pos, [(1.0, 0.5), (0.0, 0.5)])

    def test_directed_port_keeps_the_symbol_direction(self):
        template = [{"type_uri": S223.InletConnectionPoint, "position": (0.0, 0.5)},
                    {"type_uri": S223.OutletConnectionPoint, "position": (1.0, 0.5)}]
        pos = assign_positions([("I", None), ("O", None)], template, sides=["r", "l"])
        self.assertEqual(pos, [(0.0, 0.5), (1.0, 0.5)])

    def test_directed_port_without_slot_uses_the_hint(self):
        pos = assign_positions([("I", None)], sides=["t"])
        self.assertEqual(pos[0][1], 0.0)

    def test_junction_ignores_hints(self):
        self.assertEqual(assign_positions([("B", None)], junction=True, sides=["l"]), [(0.5, 0.5)])


class RecentreTest(unittest.TestCase):
    """Equipment with visu:width/height (nominal box) keeps the box centre for its real symbol."""

    def test_nominal_box_is_recentred(self):
        import tempfile
        ttl = """@prefix s223: <http://data.ashrae.org/standard223#> .
@prefix visu: <http://example.org/visualization#> .
@prefix bldg: <http://example.org/building#> .
bldg:p a s223:Pump ; visu:positionX 100.0 ; visu:positionY 100.0 ; visu:width 200.0 ; visu:height 200.0 .
bldg:q a s223:Pump ; visu:positionX 100.0 ; visu:positionY 400.0 .
"""
        with tempfile.NamedTemporaryFile("w", suffix=".ttl", delete=False) as fh:
            fh.write(ttl)
        scene = DiagramScene()
        scene.command_history = CommandHistory()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                load_from_turtle(scene, fh.name, remap_uris=False)
        finally:
            os.remove(fh.name)
        items = {str(i.inst_uri).split('#')[-1]: i for i in scene.items() if isinstance(i, ConnectableItem)}
        p, q = items["p"], items["q"]
        rect = p.boundingRect()
        centre = p.pos().x() + rect.width() / 2, p.pos().y() + rect.height() / 2
        self.assertLessEqual(abs(centre[0] - 200), 13)          # within half a grid step
        self.assertLessEqual(abs(centre[1] - 200), 13)
        self.assertEqual(p.pos().x() % 25, 0)
        self.assertEqual((q.pos().x(), q.pos().y()), (100.0, 400.0))   # no nominal box: unchanged


class LoadTest(unittest.TestCase):

    def test_loaded_ports_are_on_the_border(self):
        scene = DiagramScene()
        scene.command_history = CommandHistory()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(load_from_turtle(scene, SAMPLE, remap_uris=False))
        items = [i for i in scene.items() if isinstance(i, ConnectableItem) and i.connection_points]
        self.assertTrue(items)
        for item in items:
            positions = [(cp.relative_x, cp.relative_y) for cp in item.connection_points]
            if not getattr(item, 'is_junction', False):     # junction ports sit in the middle (2026-12-04)
                self.assertNotIn((0.5, 0.5), positions, item.label)
            self.assertTrue(getattr(item, 'auto_ports', False))
        command = auto_layout.arrange_command(scene, "unplaced")
        scene.command_history.push(command)
        before = {cp: (cp.relative_x, cp.relative_y) for i in items for cp in i.connection_points}
        scene.command_history.undo()
        scene.command_history.redo()
        after = {cp: (cp.relative_x, cp.relative_y) for i in items for cp in i.connection_points}
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
