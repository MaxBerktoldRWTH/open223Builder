"""
Diagram pages with proxies (app/scene/pages.py, app/scene/proxies.py, documentation/PAGES_SPEC.md).

Run from the project root:  python -m unittest discover -s tests -v
"""
import contextlib
import io
import os
import sys
import tempfile
import types
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPointF, QRectF  # noqa: E402
from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from rdflib import BNode  # noqa: E402

from open223Builder.app.window import (  # noqa: E402
    DiagramScene, Canvas, scene_to_graph, load_from_turtle, save_to_turtle,
)
from open223Builder.app.scene.commands import CommandHistory, AddItemCommand, CreateSystemCommand  # noqa: E402
from open223Builder.app.scene.items import (  # noqa: E402
    ConnectableItem, Connection, PhysicalSpace, DomainSpace, SystemItem, CanvasProperties,
)
from open223Builder.app.scene import pages as pg  # noqa: E402
from open223Builder.app.scene.proxies import ProxyItem, ProxyConnection, model_item  # noqa: E402
from open223Builder.app.panels.spatial import SpaceBrowser, ELEMENT_MIME  # noqa: E402
from open223Builder.app.export import content_rect  # noqa: E402
from open223Builder.core.namespaces import S223, VISU  # noqa: E402
from open223Builder.core.validation import S223Validator  # noqa: E402


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def equipment(type_uri, label):
    item = ConnectableItem(type_uri)
    quiet(item.load_default_connection_points)
    item.label = label
    return item


def port(item, kind, medium):
    return next(cp for cp in item.connection_points if kind in cp.type_uri and medium in cp.medium)


class _Window(QWidget):
    def __init__(self, scene):
        super().__init__()
        self.canvas = types.SimpleNamespace(scene=scene)


class PagesTestBase(unittest.TestCase):

    def setUp(self):
        self.scene = DiagramScene()
        self.scene.command_history = CommandHistory()
        self.history = self.scene.command_history
        self.history.listeners.append(self.scene.pages.refresh)   # the main window does this
        self.pages = self.scene.pages

    def add(self, item, pos):
        item.setPos(QPointF(*pos))
        self.history.push(AddItemCommand(self.scene, item))
        return item

    def new_page(self, label):
        page = self.pages.new_page(label)
        self.history.push(pg.AddPageCommand(self.pages, page))
        return page

    def show(self, elements, page, pos):
        command, new, existing = pg.show_on_page_command(self.scene, elements, page, page.origin + QPointF(*pos))
        if command is not None:
            self.history.push(command)
        return new, existing

    def plant(self):
        """Pump and heating coil on the main page (hot water connection), page 'Ventilation' with a fan."""
        self.pump = self.add(equipment(S223.Pump, "P1"), (200, 200))
        self.coil = self.add(equipment(S223.HeatingCoil, "Coil"), (600, 200))
        quiet(port(self.pump, "Outlet", "Water").finalize_connection, port(self.coil, "Inlet", "Water"))
        self.water = port(self.pump, "Outlet", "Water").connected_to
        self.vent = self.new_page("Ventilation")
        self.fan = self.add(equipment(S223.Fan, "Fan"), (self.vent.origin.x() + 300, 300))


class PageBasicsTest(PagesTestBase):

    def test_regions(self):
        heating = self.new_page("Heating")
        self.assertEqual(heating.slot, 1)
        self.assertIs(self.pages.page_at(QPointF(500, 500)), self.pages.main)
        self.assertIs(self.pages.page_at(QPointF(-200, 10)), self.pages.main)
        self.assertIs(self.pages.page_at(heating.origin + QPointF(10, 10)), heating)
        self.assertIsNone(self.pages.page_at(QPointF(500, 100500)))       # interior sheet
        self.assertEqual(pg.PAGE_STRIDE % 25, 0)
        self.assertEqual(pg.PAGE_STRIDE % 30, 0)

    def test_add_rename_reorder_delete_undo(self):
        heating = self.new_page("Heating")
        vent = self.new_page("Ventilation")
        self.assertEqual([p.label for p in self.pages.ordered()], ["Main", "Heating", "Ventilation"])
        self.history.push(pg.PageOrderCommand([self.pages.main, vent, heating]))
        self.assertEqual([p.label for p in self.pages.ordered()], ["Main", "Ventilation", "Heating"])
        self.history.undo()
        self.assertEqual([p.label for p in self.pages.ordered()], ["Main", "Heating", "Ventilation"])
        command, hidden = pg.delete_page_command(self.scene, heating)
        self.history.push(command)
        self.assertNotIn(heating, self.pages.pages)
        self.history.undo()
        self.assertIn(heating, self.pages.pages)
        self.history.undo()
        self.history.undo()
        self.assertEqual(self.pages.pages, [self.pages.main])

    def test_main_page_object_survives_clear(self):
        main = self.pages.main
        self.new_page("Heating")
        self.scene.clear()
        self.assertIs(self.pages.main, main)
        self.assertEqual(len(self.pages.pages), 1)


class ProxyTest(PagesTestBase):

    def test_show_on_page_creates_proxy_once(self):
        self.plant()
        new, existing = self.show([self.coil], self.vent, (600, 300))
        self.assertEqual(len(new), 1)
        proxy = new[0]
        self.assertIsInstance(proxy, ProxyItem)
        self.assertIs(model_item(proxy), self.coil)
        self.assertEqual(len(proxy.ports), len(self.coil.connection_points))
        self.assertEqual(self.pages.pages_showing(self.coil), [self.pages.main, self.vent])
        new, existing = self.show([self.coil], self.vent, (100, 100))
        self.assertEqual(new, [])
        self.assertEqual(existing, [proxy])
        self.history.undo()
        self.assertIsNone(self.pages.proxy_on(self.coil, self.vent))

    def test_proxy_is_not_a_model_object(self):
        self.plant()
        self.show([self.coil], self.vent, (600, 300))
        model = S223Validator.strip_layout(scene_to_graph(self.scene))
        coils = [s for s, _, o in model.triples((None, None, S223.HeatingCoil))]
        self.assertEqual(len(coils), 1)

    def test_location_lines_stay_on_their_page(self):
        """Regression: equipment on page 2 with its room on page 1 drew a line across the page regions."""
        lines = []

        class Recorder:
            def setPen(self, *_): pass
            def setBrush(self, *_): pass
            def drawLine(self, a, b): lines.append((a, b))

        room = self.add(PhysicalSpace(), (100, 100))
        vent = self.new_page("Ventilation")
        fan = self.add(equipment(S223.Fan, "Fan"), (vent.origin.x() + 300, 300))
        fan.physical_location_uri = room.inst_uri
        self.scene._draw_location_lines(Recorder())
        self.assertEqual(lines, [])                                   # room only on another page
        new, _ = self.show([room], vent, (100, 100))                  # room proxy on the fan's page
        self.scene._draw_location_lines(Recorder())
        self.assertEqual(len(lines), 1)
        for point in lines[0]:
            self.assertGreater(point.x(), vent.origin.x() - 1000)
        lines.clear()
        room.setVisible(False)                                        # hidden home room: proxy only
        self.scene._draw_location_lines(Recorder())
        self.assertTrue(all(p.x() > vent.origin.x() - 1000 for line in lines for p in line))

    def test_hidden_element_is_moved_not_proxied(self):
        room = self.add(PhysicalSpace(), (100, 100))
        room.setVisible(False)
        vent = self.new_page("Ventilation")
        new, _ = self.show([room], vent, (400, 400))
        self.assertEqual(new, [room])
        self.assertTrue(room.isVisible())
        self.assertIs(self.pages.page_of(room), vent)
        self.history.undo()
        self.assertFalse(room.isVisible())

    def test_system_brings_its_members(self):
        self.plant()
        system = SystemItem(members=[self.pump, self.coil])
        self.history.push(CreateSystemCommand(self.scene, system))
        new, _ = self.show(pg.elements_of([system]), self.vent, (300, 300))
        self.assertEqual({model_item(r) for r in new}, {self.pump, self.coil})

    def test_proxy_connection_and_page_reference(self):
        self.plant()
        self.show([self.pump, self.coil], self.vent, (300, 600))
        proxies = self.pages.connection_proxies(self.water)
        self.assertEqual(len(proxies), 1)
        self.assertIs(proxies[0].page, self.vent)
        self.assertIs(self.pages.drawn_view(self.water), self.pages.main)
        self.assertTrue(proxies[0].path().length() > 0)
        # hide on the page, undo
        self.history.push(pg.ConnectionHiddenOnPageCommand(self.pages, self.water, self.vent, True))
        self.assertEqual(self.pages.connection_proxies(self.water), [])
        self.history.undo()
        self.assertEqual(len(self.pages.connection_proxies(self.water)), 1)

    def test_connection_drawn_from_proxy_port(self):
        self.plant()
        new, _ = self.show([self.coil], self.vent, (600, 300))
        proxy = new[0]
        fan_out = port(self.fan, "Outlet", "Air")
        coil_in = port(self.coil, "Inlet", "Air")
        target = proxy.ports[coil_in]
        quiet(fan_out.finalize_connection, coil_in)          # drawn on the fan's page
        conn = fan_out.connected_to
        self.assertIsNotNone(conn)
        self.assertIs(conn.page, self.vent)
        self.assertIs(self.pages.drawn_view(conn), self.vent)
        self.assertEqual(conn.end_reps, (None, proxy))
        self.assertTrue(conn.isVisible())
        end = conn._points[-1]
        self.assertAlmostEqual(end.x(), target.mapToScene(target.center()).x(), delta=0.5)
        # on the main page, the coil's air inlet points to the fan on the other page
        stubs = [s for s in self.pages.stubs if s[0] is self.pages.main]
        self.assertEqual(len(stubs), 1)
        self.assertIn("Ventilation", stubs[0][4])
        self.assertIn("Fan", stubs[0][4])
        # moving the proxy re-routes the connection
        before = QPointF(conn._points[-1])
        proxy.setPos(proxy.pos() + QPointF(100, 0))
        self.assertNotEqual(conn._points[-1], before)

    def test_proxy_port_drag_connects_real_points(self):
        self.plant()
        new, _ = self.show([self.coil], self.vent, (600, 300))
        proxy = new[0]
        source = proxy.ports[port(self.coil, "Outlet", "Air")]
        fan_in = port(self.fan, "Inlet", "Air")
        quiet(source.finish_connection, fan_in.mapToScene(QPointF(fan_in.pos_x, fan_in.pos_y)))
        conn = fan_in.connected_to
        self.assertIsNotNone(conn)
        self.assertIs(conn.source, port(self.coil, "Outlet", "Air"))
        self.assertIs(conn.page, self.vent)

    def test_delete_on_page_and_from_model(self):
        self.plant()
        new, _ = self.show([self.coil], self.vent, (600, 300))
        proxy = new[0]
        # proxy: removed from its page only
        command, rest = pg.remove_from_page_command(self.scene, [proxy])
        self.assertEqual(rest, [])
        self.history.push(command)
        self.assertIsNone(self.pages.proxy_on(self.coil, self.vent))
        self.assertIs(self.coil.scene(), self.scene)
        self.history.undo()
        # home item shown elsewhere: it takes the proxy's place
        command, rest = pg.remove_from_page_command(self.scene, [self.coil])
        self.history.push(command)
        self.assertIs(self.pages.page_of(self.coil), self.vent)
        self.assertEqual(self.pages.proxies_of(self.coil), [])
        self.assertFalse(self.water.isVisible())         # pump on Main, coil only on Ventilation
        self.history.undo()
        self.assertIs(self.pages.page_of(self.coil), self.pages.main)
        self.assertTrue(self.water.isVisible())
        # an element shown only once is deleted from the model as before
        command, rest = pg.remove_from_page_command(self.scene, [self.pump])
        self.assertIsNone(command)
        self.assertEqual(rest, [self.pump])

    def test_canvas_delete_and_shift_delete(self):
        self.plant()
        new, _ = self.show([self.coil], self.vent, (600, 300))
        proxy = new[0]
        canvas = Canvas(types.SimpleNamespace(update_properties=lambda s: None), scene=self.scene, page=self.vent)
        proxy.setSelected(True)
        canvas._delete_selected_items()
        self.assertIsNone(self.pages.proxy_on(self.coil, self.vent))
        self.assertIs(self.coil.scene(), self.scene)
        self.history.undo()
        proxy.setSelected(True)
        canvas._delete_selected_items(from_model=True)
        self.assertIsNone(self.coil.scene())
        self.assertFalse(proxy.isVisible())              # dormant until undo
        self.history.undo()
        self.assertIs(self.coil.scene(), self.scene)
        self.assertTrue(proxy.isVisible())

    def test_delete_page_rehomes_and_hides(self):
        self.plant()
        self.show([self.coil], self.vent, (600, 300))
        # coil's home moves to Ventilation, then Ventilation is deleted
        self.history.push(pg.remove_from_page_command(self.scene, [self.coil])[0])
        self.show([self.coil], self.pages.main, (600, 200))
        command, hidden = pg.delete_page_command(self.scene, self.vent)
        self.assertEqual(hidden, 1)        # the fan
        self.history.push(command)
        self.assertIs(self.pages.page_of(self.coil), self.pages.main)
        self.assertFalse(self.fan.isVisible())
        self.history.undo()
        self.assertTrue(self.fan.isVisible())
        self.assertIs(self.pages.page_of(self.coil), self.vent)

    def test_move_to_page(self):
        self.plant()
        command = pg.move_to_page_command(self.scene, [self.pump], self.vent)
        self.history.push(command)
        self.assertIs(self.pages.page_of(self.pump), self.vent)
        self.assertEqual(self.pump.pos() - self.vent.origin, QPointF(200, 200))
        self.assertFalse(self.water.isVisible())         # coil stays on Main: page references instead
        self.assertTrue(any("Main" in s[4] for s in self.pages.stubs))
        self.history.undo()
        self.assertTrue(self.water.isVisible())

    def test_part_inside_equipment_on_a_page(self):
        """The heating coil inside the AHU (interior sheet) is drawn on 'Heating' with its water side."""
        ahu = self.add(equipment(S223.AirHandlingUnit, "AHU"), (300, 300))
        sheet = self.scene.sheets.rect(ahu)
        coil = self.add(equipment(S223.HeatingCoil, "Coil"), (sheet.left() + 400, sheet.top() + 300))
        fan = self.add(equipment(S223.Fan, "Fan"), (sheet.left() + 700, sheet.top() + 300))
        ahu.add_item(coil)
        ahu.add_item(fan)
        quiet(port(coil, "Outlet", "Air").finalize_connection, port(fan, "Inlet", "Air"))
        air = port(fan, "Inlet", "Air").connected_to
        heating = self.new_page("Heating")
        pump = self.add(equipment(S223.Pump, "P1"), (heating.origin.x() + 200, 300))
        new, _ = self.show([coil], heating, (600, 300))
        proxy = new[0]
        quiet(port(pump, "Outlet", "Water").finalize_connection, port(coil, "Inlet", "Water"))
        water = port(pump, "Outlet", "Water").connected_to
        self.assertIs(self.pages.drawn_view(water), heating)
        self.assertEqual(water.end_reps, (None, proxy))
        self.assertIs(self.pages.drawn_view(air), ahu)          # stays on the interior sheet
        stub_texts = [s[4] for s in self.pages.stubs if s[0] is heating]
        self.assertTrue(any("inside AHU" in t for t in stub_texts), stub_texts)
        # Delete on the sheet deletes from the model (the sheet item does not move to a page)
        command, rest = pg.remove_from_page_command(self.scene, [coil])
        self.assertIsNone(command)
        self.assertEqual(rest, [coil])

    def test_space_proxy_has_own_size(self):
        room = self.add(PhysicalSpace(), (100, 100))
        vent = self.new_page("Ventilation")
        new, _ = self.show([room], vent, (100, 100))
        proxy = new[0]
        self.assertTrue(proxy.resizable)
        proxy.set_geometry(proxy.pos(), 500, 300)
        self.assertEqual((room.width, room.height), (200, 150))
        self.assertEqual((proxy.width, proxy.height), (500, 300))

    def test_content_rect_per_page(self):
        self.plant()
        self.show([self.coil], self.vent, (600, 300))
        main = content_rect(self.scene)
        vent = content_rect(self.scene, page=self.vent)
        self.assertLess(main.right(), 2000)
        self.assertGreater(vent.left(), self.vent.origin.x())

    def test_paint_pages_with_proxies(self):
        self.plant()
        room = self.add(PhysicalSpace(), (100, 500))
        ds = self.add(DomainSpace(), (150, 550))
        self.show([self.coil, room, ds], self.vent, (600, 300))
        image = QImage(400, 300, QImage.Format_ARGB32)
        for page in self.pages.pages:
            painter = QPainter(image)
            self.scene.render(painter, QRectF(0, 0, 400, 300), page.rect())
            painter.end()


class SaveLoadTest(PagesTestBase):

    def save_and_load(self):
        path = tempfile.mktemp(suffix=".ttl")
        self.assertTrue(quiet(save_to_turtle, self.scene, path))
        scene = DiagramScene()
        scene.command_history = CommandHistory()
        self.assertTrue(quiet(load_from_turtle, scene, path, remap_uris=False))
        os.remove(path)
        return scene

    def test_single_page_files_unchanged(self):
        self.add(equipment(S223.Pump, "P1"), (200, 200))
        g = quiet(scene_to_graph, self.scene)
        self.assertEqual(list(g.triples((None, VISU.pageLabel, None))), [])
        self.assertEqual(list(g.triples((None, VISU.onPage, None))), [])

    def test_round_trip(self):
        self.plant()
        room = self.add(PhysicalSpace(), (100, 500))
        room.label = "R1"
        new, _ = self.show([self.coil, self.pump, room], self.vent, (600, 300))
        room_proxy = next(r for r in new if model_item(r) is room)
        room_proxy.set_geometry(room_proxy.pos(), 400, 250)
        coil_proxy = next(r for r in new if model_item(r) is self.coil)
        coil_proxy.setRotation(90)
        water_proxy = self.pages.connection_proxies(self.water)[0]
        water_proxy.route_mid = self.vent.origin.x() + 700
        water_proxy.update_path()
        quiet(port(self.fan, "Outlet", "Air").finalize_connection, port(self.coil, "Inlet", "Air"))
        self.history.push(pg.AddPageCommand(self.pages, self.pages.new_page("Empty")))
        model_before = S223Validator.strip_layout(quiet(scene_to_graph, self.scene))

        scene = self.save_and_load()
        pages = scene.pages
        self.assertEqual([p.label for p in pages.ordered()], ["Main", "Ventilation", "Empty"])
        vent = pages.ordered()[1]
        by_label = {i.label: i for i in scene.items() if isinstance(i, (ConnectableItem, PhysicalSpace))}
        fan, coil, pump, room2 = by_label["Fan"], by_label["Coil"], by_label["P1"], by_label["R1"]
        self.assertIs(pages.page_of(fan), vent)
        self.assertEqual(fan.pos() - vent.origin, self.fan.pos() - self.vent.origin)
        coil_proxy2 = pages.proxy_on(coil, vent)
        self.assertEqual(coil_proxy2.pos() - vent.origin, coil_proxy.pos() - self.vent.origin)
        self.assertEqual(coil_proxy2.rotation(), 90)
        room_proxy2 = pages.proxy_on(room2, vent)
        self.assertEqual((room_proxy2.width, room_proxy2.height), (400, 250))
        water2 = port(pump, "Outlet", "Water").connected_to
        proxy2 = pages.connection_proxies(water2)[0]
        self.assertAlmostEqual(proxy2.route_mid - vent.origin.x(), 700)
        air = port(fan, "Outlet", "Air").connected_to
        self.assertIs(pages.drawn_view(air), vent)
        self.assertEqual(air.end_reps, (None, coil_proxy2))
        model_after = S223Validator.strip_layout(quiet(scene_to_graph, scene))
        self.assertEqual(len(model_before), len(model_after))
        # layout only: neither page nodes nor representation nodes are left in the model export
        self.assertFalse(any(str(p).startswith(str(VISU)) for _, p, _ in model_after))
        self.assertFalse(any(str(o).startswith(str(VISU) + "page_") for _, _, o in model_after))

    def test_import_ignores_pages(self):
        self.plant()
        self.show([self.coil], self.vent, (600, 300))
        path = tempfile.mktemp(suffix=".ttl")
        quiet(save_to_turtle, self.scene, path)
        scene = DiagramScene()
        scene.command_history = CommandHistory()
        self.assertTrue(quiet(load_from_turtle, scene, path, remap_uris=True))
        os.remove(path)
        self.assertEqual(len(scene.pages.pages), 1)
        self.assertEqual(scene.pages.all_proxies(), [])
        for item in scene.items():
            if isinstance(item, ConnectableItem):
                self.assertIs(scene.pages.page_of(item), scene.pages.main)


class TreeDragTest(PagesTestBase):

    def test_element_mime_and_drop_on_page(self):
        self.plant()
        window = _Window(self.scene)
        browser = SpaceBrowser(window)
        browser.refresh()
        rows = browser._rows[self.coil] + browser._rows[self.pump]
        data = browser.tree.mimeData(rows)
        uris = data.data(ELEMENT_MIME).data().decode().split("\n")
        self.assertEqual(set(uris), {str(self.coil.inst_uri), str(self.pump.inst_uri)})
        message = browser.drop_on_page(uris, self.vent.origin + QPointF(500, 500), self.vent)
        self.assertIn("Ventilation", message)
        self.assertIsNotNone(self.pages.proxy_on(self.coil, self.vent))
        self.assertIsNotNone(self.pages.proxy_on(self.pump, self.vent))
        self.assertEqual(len(self.pages.connection_proxies(self.water)), 1)
        self.history.undo()
        self.assertEqual(self.pages.all_proxies(), [])

    def test_equipment_and_system_sections(self):
        self.plant()
        system = SystemItem(members=[self.pump, self.coil])
        system.label = "Hot water"
        self.history.push(CreateSystemCommand(self.scene, system))
        window = _Window(self.scene)
        browser = SpaceBrowser(window)
        browser.refresh()
        sections = [browser.tree.topLevelItem(i).text(0) for i in range(browser.tree.topLevelItemCount())]
        self.assertIn("Systems", sections)
        self.assertIn("Equipment", sections)
        self.assertIn(system, browser._rows)
        self.assertGreaterEqual(len(browser._rows[self.fan]), 1)


if __name__ == "__main__":
    unittest.main()
