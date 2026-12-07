"""
Editing performance helpers (DEVELOPER_GUIDE section 9 *Performance*): they must give the same
result as the full scans they replace.

- Connection.refresh_path: skips unchanged routes, re-routes after moves/rotations and after any
  direct update_path.
- items.systems_of: registry of systems per scene (no scene.items() scan while dragging).
- export.page_content_rects: one scan for all pages = content_rect per page.
- relations.refresh_z_order: nested rooms above their containers.
- Canvas._attached_connections: connections to re-route while dragging (proxies: their home).

Run from the project root:  python -m unittest tests.test_edit_performance -v
"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.app.window import Canvas  # noqa: E402
from open223Builder.app.scene.commands import CreateSystemCommand, MoveCommand, RotateCommand  # noqa: E402
from open223Builder.app.scene.items import PhysicalSpace, SystemItem, systems_of  # noqa: E402
from open223Builder.app.scene import relations  # noqa: E402
from open223Builder.app.export import content_rect, page_content_rects  # noqa: E402
from open223Builder.core.namespaces import S223  # noqa: E402

from tests.test_pages import PagesTestBase  # noqa: E402


def path_points(conn):
    p = conn.path()
    return [(round(p.elementAt(i).x, 2), round(p.elementAt(i).y, 2)) for i in range(p.elementCount())]


class RefreshPathTest(PagesTestBase):

    def test_unchanged_route_is_skipped(self):
        self.plant()
        self.pages.refresh()
        calls = []
        original = self.water.update_path
        self.water.update_path = lambda *a, **k: (calls.append(1), original(*a, **k))
        self.pages.refresh()
        self.assertEqual(calls, [])                      # nothing changed: no re-route

    def test_moves_and_rotations_are_rerouted(self):
        self.plant()
        before = path_points(self.water)
        start = QPointF(self.coil.pos())
        self.coil.setPos(start + QPointF(0, 300))
        self.history.push(MoveCommand([self.coil], start, QPointF(self.coil.pos())))
        moved = path_points(self.water)
        self.assertNotEqual(moved, before)
        self.history.push(RotateCommand([self.pump], [self.pump.rotation()], [90]))
        rotated = path_points(self.water)
        self.assertNotEqual(rotated, moved)
        for _ in range(2):
            self.history.undo()
        self.assertEqual(path_points(self.water), before)
        self.water.update_path()                         # reference: full re-route
        self.assertEqual(path_points(self.water), before)

    def test_direct_update_invalidates(self):
        self.plant()
        self.pages.refresh()
        self.water.update_path(width=9)                  # e.g. hover highlight
        self.pages.refresh()
        self.assertNotEqual(self.water.pen().widthF(), 9)


class SystemsOfTest(PagesTestBase):

    def test_registry_follows_scene(self):
        self.plant()
        system = SystemItem(members=[self.pump, self.coil])
        self.history.push(CreateSystemCommand(self.scene, system))
        self.assertEqual(systems_of(self.scene, self.pump), [system])
        self.assertEqual(systems_of(self.scene, self.fan), [])
        self.history.undo()
        self.assertEqual(systems_of(self.scene, self.pump), [])
        self.history.redo()
        self.scene.clear()
        self.assertEqual(systems_of(self.scene, self.pump), [])


class ContentRectsTest(PagesTestBase):

    def test_one_scan_equals_per_page(self):
        self.plant()
        self.show([self.coil], self.vent, (600, 300))
        rects = page_content_rects(self.scene)
        for page in self.pages.pages:
            self.assertEqual(rects.get(page), content_rect(self.scene, page=page) or None, page.label)
        self.assertFalse(rects[self.vent].isNull())


class ZOrderTest(PagesTestBase):

    def test_nested_rooms(self):
        building = self.add(PhysicalSpace(), (0, 0))
        storey = self.add(PhysicalSpace(), (50, 50))
        room = self.add(PhysicalSpace(), (100, 100))
        building.add_item(storey)
        storey.add_item(room)
        relations.refresh_z_order(self.scene)
        self.assertLess(building.zValue(), storey.zValue())
        self.assertLess(storey.zValue(), room.zValue())
        self.assertEqual([relations.depth(s, self.scene) for s in (building, storey, room)], [0, 1, 2])


class AttachedConnectionsTest(PagesTestBase):

    def test_home_and_proxy(self):
        self.plant()
        new, _ = self.show([self.coil], self.vent, (600, 300))
        self.assertEqual(Canvas._attached_connections([self.pump]), [self.water])
        self.assertEqual(Canvas._attached_connections(new), [self.water])      # proxy -> home
        self.assertEqual(Canvas._attached_connections([self.fan]), [])


if __name__ == "__main__":
    unittest.main()
