"""
Picking relation targets on the canvas and observation lines (app/scene/relation_picker.py).

Run from the project root:  python -m unittest discover -s tests -v
"""
import contextlib
import io
import os
import sys
import types
import unittest

import rdflib

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt, QPointF, QRectF  # noqa: E402
from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.app.window import DiagramScene, Canvas, scene_to_graph, load_from_turtle, save_to_turtle  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory, AddItemCommand, AddPropertyCommand  # noqa: E402
from open223Builder.app.scene.items import ConnectableItem, PhysicalSpace, port_scene_pos  # noqa: E402
from open223Builder.app.scene import pages as pg  # noqa: E402
from open223Builder.app.scene import relation_picker as rp  # noqa: E402
from open223Builder.app.panels.widgets import RelationRow, RelationListRow, NONE_TEXT  # noqa: E402
from open223Builder.core.namespaces import S223  # noqa: E402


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


class PickerTestBase(unittest.TestCase):

    def setUp(self):
        self.scene = DiagramScene()
        self.scene.command_history = CommandHistory()
        self.history = self.scene.command_history
        self.history.listeners.append(self.scene.pages.refresh)
        self.pages = self.scene.pages
        self.room = self.add(PhysicalSpace(), (50, 600))
        self.room.label = "Office"
        self.sensor = self.add(equipment(S223.TemperatureSensor, "TS"), (200, 200))
        self.fan = self.add(equipment(S223.Fan, "Fan"), (500, 200))
        self.coil = self.add(equipment(S223.HeatingCoil, "Coil"), (900, 200))
        quiet(port(self.fan, "Outlet", "Air").finalize_connection, port(self.coil, "Inlet", "Air"))
        self.duct = port(self.fan, "Outlet", "Air").connected_to
        self.pages.refresh()

    def tearDown(self):
        rp.cancel_pick(self.scene)

    def add(self, item, pos):
        item.setPos(QPointF(*pos))
        self.history.push(AddItemCommand(self.scene, item))
        return item

    def center(self, item):
        return item.sceneBoundingRect().center()


class PickModeTest(PickerTestBase):

    def test_pick_equipment_and_undo(self):
        ended = []
        mode = rp.start_pick(self.scene, [self.sensor], "observation", on_end=lambda: ended.append(1))
        self.assertIs(rp.active_pick(self.scene), mode)
        self.assertTrue(mode.click(self.center(self.fan), 0))
        self.assertEqual(self.sensor.observation_location_uri, self.fan.inst_uri)
        self.assertIsNone(rp.active_pick(self.scene))
        self.assertEqual(ended, [1])
        self.history.undo()
        self.assertIsNone(self.sensor.observation_location_uri)

    def test_pick_connection_point_wins_over_its_equipment(self):
        cp = port(self.fan, "Inlet", "Air")
        mode = rp.start_pick(self.scene, [self.sensor], "observation")
        self.assertTrue(mode.click(port_scene_pos(cp), 0))
        self.assertEqual(self.sensor.observation_location_uri, cp.inst_uri)

    def test_pick_connection_with_tolerance(self):
        point = self.duct.mapToScene(self.duct.path().pointAtPercent(0.5))
        mode = rp.start_pick(self.scene, [self.sensor], "observation")
        _, target = mode.target_at(point + QPointF(0, 3), 4)
        self.assertIs(target, self.duct)

    def test_invalid_targets(self):
        depth = len(self.history.undo_stack)
        mode = rp.start_pick(self.scene, [self.sensor], "observation")
        self.assertFalse(mode.click(self.center(self.sensor), 0))     # itself
        self.assertFalse(mode.click(self.center(self.room), 0))       # rooms are no observation location
        self.assertFalse(mode.click(QPointF(1500, 1500), 0))          # empty canvas
        self.assertIs(rp.active_pick(self.scene), mode)               # still picking
        self.assertEqual(len(self.history.undo_stack), depth)         # nothing pushed

    def test_location_only_rooms(self):
        mode = rp.start_pick(self.scene, [self.sensor, self.fan], "location")
        self.assertFalse(mode.click(self.center(self.coil), 0))
        self.assertTrue(mode.click(self.center(self.room), 0))
        self.assertEqual({self.sensor.physical_location_uri, self.fan.physical_location_uri},
                         {self.room.inst_uri})
        self.history.undo()                                            # one undo step for both
        self.assertIsNone(self.fan.physical_location_uri)
        self.assertIsNone(self.sensor.physical_location_uri)

    def test_cancel(self):
        ended = []
        rp.start_pick(self.scene, [self.sensor], "observation", on_end=lambda: ended.append(1))
        depth = len(self.history.undo_stack)
        rp.cancel_pick(self.scene)
        self.assertIsNone(rp.active_pick(self.scene))
        self.assertEqual(ended, [1])
        self.assertEqual(len(self.history.undo_stack), depth)

    def test_new_pick_ends_running_one(self):
        ended = []
        rp.start_pick(self.scene, [self.sensor], "observation", on_end=lambda: ended.append("obs"))
        mode = rp.start_pick(self.scene, [self.sensor], "location")
        self.assertEqual(ended, ["obs"])
        self.assertIs(rp.active_pick(self.scene), mode)

    def test_proxy_stands_for_its_element(self):
        vent = self.pages.new_page("Ventilation")
        self.history.push(pg.AddPageCommand(self.pages, vent))
        command, new, _ = pg.show_on_page_command(self.scene, [self.fan], vent, vent.origin + QPointF(300, 300))
        self.history.push(command)
        proxy = new[0] if new else self.pages.proxy_on(self.fan, vent)
        mode = rp.start_pick(self.scene, [self.sensor], "observation")
        rect = proxy.mapRectToScene(QRectF(0, 0, proxy.width, proxy.height))
        self.assertTrue(mode.click(rect.center(), 0))
        self.assertEqual(self.sensor.observation_location_uri, self.fan.inst_uri)

    def test_clear_command_and_current_target(self):
        self.history.push(rp.set_relation_command([self.sensor], "observation", self.coil))
        self.assertEqual(rp.current_target([self.sensor], "observation"), (self.coil, False))
        self.assertEqual(rp.current_target([self.sensor, self.fan], "observation"), (None, True))
        self.history.push(rp.set_relation_command([self.sensor], "observation", None))
        self.assertIsNone(self.sensor.observation_location_uri)
        self.assertIsNone(rp.set_relation_command([self.sensor], "observation", None))  # no change

    def test_save_unchanged(self):
        self.history.push(rp.set_relation_command([self.sensor], "observation", self.duct))
        g = quiet(scene_to_graph, self.scene)
        self.assertIn((self.sensor.inst_uri, S223.hasObservationLocation, self.duct.inst_uri), g)


class ObservationLinesTest(PickerTestBase):

    def test_selected_only_unless_toggle(self):
        self.history.push(rp.set_relation_command([self.sensor], "observation", self.fan))
        self.assertEqual(rp.observation_lines(self.scene, only_selected=True), [])
        self.sensor.setSelected(True)
        lines = rp.observation_lines(self.scene, only_selected=True)
        self.assertEqual(len(lines), 1)
        self.assertIs(lines[0].target, self.fan)
        self.assertIsNotNone(lines[0].end)
        self.sensor.setSelected(False)
        self.assertEqual(len(rp.observation_lines(self.scene, only_selected=False)), 1)

    def test_target_on_other_page_gives_tag(self):
        vent = self.pages.new_page("Ventilation")
        self.history.push(pg.AddPageCommand(self.pages, vent))
        far = self.add(equipment(S223.Fan, "Exhaust fan"), (vent.origin.x() + 300, 300))
        self.history.push(rp.set_relation_command([self.sensor], "observation", far))
        lines = rp.observation_lines(self.scene, only_selected=False)
        self.assertEqual(len(lines), 1)
        self.assertIsNone(lines[0].end)
        self.assertIn("Exhaust fan", lines[0].text)
        self.assertIn("Ventilation", lines[0].text)

    def test_paint_smoke(self):
        self.history.push(rp.set_relation_command([self.sensor], "observation", port(self.fan, "Inlet", "Air")))
        self.scene.show_sensor_lines = True
        self.scene.show_actuator_lines = True
        mode = rp.start_pick(self.scene, [self.sensor], "observation")
        mode.hover(self.center(self.coil), 0)
        self.assertIs(mode.hover_target, self.coil)
        image = QImage(1200, 800, QImage.Format_ARGB32)
        painter = QPainter(image)
        self.scene.render(painter, QRectF(0, 0, 1200, 800), QRectF(0, 0, 1200, 800))
        painter.end()


class CanvasAndPanelTest(PickerTestBase):

    def setUp(self):
        super().setUp()
        self.canvas = Canvas(types.SimpleNamespace(update_properties=lambda s: None), scene=self.scene,
                             page=self.pages.main)
        self.canvas.resize(1400, 900)
        self.canvas.show()
        self.canvas.centerOn(QPointF(600, 300))

    def tearDown(self):
        super().tearDown()
        self.canvas.close()

    def view_pos(self, scene_pos):
        return self.canvas.mapFromScene(scene_pos)

    def test_click_on_canvas_and_escape(self):
        rp.start_pick(self.scene, [self.sensor], "observation")
        QTest.mouseClick(self.canvas.viewport(), Qt.LeftButton, Qt.NoModifier, self.view_pos(self.center(self.coil)))
        self.assertEqual(self.sensor.observation_location_uri, self.coil.inst_uri)
        self.assertFalse(self.coil.isSelected())                     # the click did not select
        rp.start_pick(self.scene, [self.sensor], "observation")
        QTest.keyClick(self.canvas, Qt.Key_Escape)
        self.assertIsNone(rp.active_pick(self.scene))
        self.assertEqual(self.sensor.observation_location_uri, self.coil.inst_uri)

    def test_right_click_cancels(self):
        rp.start_pick(self.scene, [self.sensor], "location")
        QTest.mouseClick(self.canvas.viewport(), Qt.RightButton, Qt.NoModifier, self.view_pos(self.center(self.room)))
        self.assertIsNone(rp.active_pick(self.scene))
        self.assertIsNone(self.sensor.physical_location_uri)

    def test_relation_row(self):
        row = RelationRow("observation", lambda: [self.sensor])
        row.refresh()
        self.assertEqual(row.text.text(), NONE_TEXT)
        self.assertFalse(row.clear_button.isEnabled())
        row.pick_button.setChecked(True)
        mode = rp.active_pick(self.scene)
        self.assertIsNotNone(mode)
        self.assertEqual(mode.kind.key, "observation")
        mode.click(self.center(self.fan), 0)
        self.assertFalse(row.pick_button.isChecked())
        row.refresh()
        self.assertIn("Fan", row.text.text())
        row.clear_button.click()
        self.assertIsNone(self.sensor.observation_location_uri)
        row.pick_button.setChecked(True)
        row.pick_button.setChecked(False)                            # toggling off cancels
        self.assertIsNone(rp.active_pick(self.scene))



def prop_data(property_type, label, x=30, y=-30):
    return {'property_type': property_type, 'identifier': label, 'label': label,
            'position_x': x, 'position_y': y, 'anchor_t': 0.5}


class SensorActuatorTest(PickerTestBase):
    """observes / hasReferenceLocation / actuates / actuatedByProperty and the class checks."""

    def setUp(self):
        super().setUp()
        self.actuator = self.add(equipment(S223.Actuator, "ACT"), (200, 400))
        outlet = port(self.fan, "Outlet", "Air")
        self.history.push(AddPropertyCommand(outlet, prop_data(S223.QuantifiableObservableProperty, "T_out")))
        self.temp = outlet.properties[-1]
        self.history.push(AddPropertyCommand(self.fan, prop_data(S223.QuantifiableActuatableProperty, "speed", 30, 60)))
        self.speed = self.fan.properties[-1]
        self.history.push(AddPropertyCommand(self.fan, prop_data(S223.EnumeratedActuatableProperty, "onoff",
                                                                 -30, -30)))
        self.onoff = self.fan.properties[-1]

    def test_classes(self):
        self.assertTrue(rp.is_sensor(self.sensor))
        self.assertFalse(rp.is_sensor(self.fan))
        self.assertTrue(rp.is_actuator(self.actuator))
        self.assertFalse(rp.is_actuator(self.sensor))
        self.assertTrue(rp.applies_to("observation", [self.sensor]))
        self.assertFalse(rp.applies_to("observation", [self.sensor, self.fan]))   # mixed selection
        self.assertTrue(rp.applies_to("location", [self.sensor, self.fan]))
        self.assertTrue(rp.applies_to("actuated_by", [self.actuator]))
        self.assertTrue(rp.applies_to("actuated_by", [self.fan]))     # 223P: any equipment
        self.assertFalse(rp.applies_to("actuates", [self.fan]))
        self.assertIsNone(rp.set_relation_command([self.fan], "observation", self.coil))   # not a sensor

    def test_observes_pick_fills_empty_observation_location(self):
        mode = rp.start_pick(self.scene, [self.sensor], "observes")
        self.assertFalse(mode.click(self.speed.sceneBoundingRect().center(), 0))    # actuatable: refused
        self.assertTrue(mode.click(self.temp.sceneBoundingRect().center(), 0))
        self.assertEqual(self.sensor.observes_uri, self.temp.inst_uri)
        self.assertEqual(self.sensor.observation_location_uri, port(self.fan, "Outlet", "Air").inst_uri)
        self.history.undo()                                             # one undo step
        self.assertIsNone(self.sensor.observes_uri)
        self.assertIsNone(self.sensor.observation_location_uri)

    def test_observes_keeps_existing_observation_location(self):
        self.history.push(rp.set_relation_command([self.sensor], "observation", self.coil))
        self.history.push(rp.set_relation_command([self.sensor], "observes", self.temp))
        self.assertEqual(self.sensor.observation_location_uri, self.coil.inst_uri)

    def test_reference_location(self):
        mode = rp.start_pick(self.scene, [self.sensor], "reference")
        self.assertTrue(mode.click(self.center(self.coil), 0))
        self.assertEqual(self.sensor.reference_location_uri, self.coil.inst_uri)
        self.assertIsNone(self.sensor.observation_location_uri)

    def test_reference_location_sets_delta_quantity(self):
        self.history.push(rp.set_relation_command([self.sensor], "observes", self.temp))
        self.assertFalse(self.temp.delta_quantity)
        self.history.push(rp.set_relation_command([self.sensor], "reference", self.coil))
        self.assertTrue(self.temp.delta_quantity)                        # 223P: both together
        self.history.undo()                                              # one undo step
        self.assertIsNone(self.sensor.reference_location_uri)
        self.assertFalse(self.temp.delta_quantity)
        self.history.redo()
        self.history.push(rp.set_relation_command([self.sensor], "reference", None))   # clearing clears it
        self.assertFalse(self.temp.delta_quantity)

    def test_observes_after_reference_sets_delta_quantity(self):
        self.history.push(rp.set_relation_command([self.sensor], "reference", self.coil))
        self.history.push(rp.set_relation_command([self.sensor], "observes", self.temp))
        self.assertTrue(self.temp.delta_quantity)

    def test_internal_reference(self):
        self.assertTrue(rp.applies_to("internal", [self.speed]))
        self.assertFalse(rp.applies_to("internal", [self.fan]))
        mode = rp.start_pick(self.scene, [self.speed], "internal")
        self.assertFalse(mode.click(self.speed.sceneBoundingRect().center(), 0))     # not itself
        self.assertTrue(mode.click(self.temp.sceneBoundingRect().center(), 0))
        self.assertEqual(self.speed.internal_reference, self.temp.inst_uri)
        g = quiet(scene_to_graph, self.scene)
        self.assertIn((self.speed.inst_uri, S223.hasInternalReference, self.temp.inst_uri), g)
        self.history.undo()
        self.assertIsNone(self.speed.internal_reference)

    def test_actuated_by_on_plain_equipment_is_saved(self):
        # adding an actuatable datapoint to equipment already links it (AddPropertyCommand)
        self.assertIn(self.onoff.inst_uri, self.fan.actuated_by_uris)
        self.assertIsNone(rp.add_target_command([self.fan], "actuated_by", self.onoff))     # no duplicate
        g = quiet(scene_to_graph, self.scene)
        self.assertIn((self.fan.inst_uri, S223.actuatedByProperty, self.onoff.inst_uri), g)

    def test_actuator_relations(self):
        mode = rp.start_pick(self.scene, [self.actuator], "actuates")
        self.assertFalse(mode.click(self.center(self.room), 0))
        self.assertTrue(mode.click(self.center(self.fan), 0))
        self.assertEqual(self.actuator.actuates_uri, self.fan.inst_uri)
        self.history.push(rp.add_target_command([self.actuator], "actuated_by", self.speed))
        self.history.push(rp.add_target_command([self.actuator], "actuated_by", self.onoff))
        self.assertIsNone(rp.add_target_command([self.actuator], "actuated_by", self.speed))   # no duplicate
        self.assertEqual(self.actuator.actuated_by_uris, (self.speed.inst_uri, self.onoff.inst_uri))
        self.history.push(rp.remove_target_command([self.actuator], "actuated_by", self.speed.inst_uri))
        self.assertEqual(self.actuator.actuated_by_uris, (self.onoff.inst_uri,))
        self.history.undo()
        self.assertEqual(len(self.actuator.actuated_by_uris), 2)
        lines = rp.relation_lines(self.scene, ("actuates", "actuated_by"))
        self.assertEqual({l.kind for l in lines}, {"actuates", "actuated_by"})
        self.assertEqual(len(lines), 5)       # actuator: actuates + 2 commanded by; fan: its 2 datapoints

    def _relate_all(self):
        for kind, target in (("observes", self.temp), ("reference", self.coil), ("actuates", self.fan)):
            source = self.actuator if kind == "actuates" else self.sensor
            self.history.push(rp.set_relation_command([source], kind, target))
        self.history.push(rp.add_target_command([self.actuator], "actuated_by", self.speed))

    def test_save_and_load(self):
        import tempfile
        self._relate_all()
        self.history.push(rp.set_relation_command([self.speed], "internal", self.temp))
        g = quiet(scene_to_graph, self.scene)
        s, a = self.sensor.inst_uri, self.actuator.inst_uri
        delta = rdflib.URIRef("http://qudt.org/schema/qudt/isDeltaQuantity")
        self.assertIn((self.temp.inst_uri, delta, rdflib.Literal(True)), g)
        self.assertIn((self.speed.inst_uri, S223.hasInternalReference, self.temp.inst_uri), g)
        for triple in [(s, S223.observes, self.temp.inst_uri), (s, S223.hasReferenceLocation, self.coil.inst_uri),
                       (s, S223.hasObservationLocation, port(self.fan, "Outlet", "Air").inst_uri),
                       (a, S223.actuates, self.fan.inst_uri), (a, S223.actuatedByProperty, self.speed.inst_uri)]:
            self.assertIn(triple, g)
        self.assertEqual(len(list(g.triples((a, S223.actuatedByProperty, None)))), 1)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "m.ttl")
            quiet(save_to_turtle, self.scene, path)
            scene = DiagramScene()
            scene.command_history = CommandHistory()
            quiet(load_from_turtle, scene, path, remap_uris=False)
            g2 = quiet(scene_to_graph, scene)
        for p in (S223.observes, S223.hasReferenceLocation, S223.actuates, S223.actuatedByProperty,
                  S223.hasInternalReference, delta):
            self.assertEqual(set(g.triples((None, p, None))), set(g2.triples((None, p, None))), p)
            self.assertEqual(len(list(g2.triples((None, p, None)))), len(list(g.triples((None, p, None)))))

    def test_template_export_drops_relations_to_items_left_out(self):
        self._relate_all()
        g = quiet(scene_to_graph, self.scene, only_items=[self.sensor, self.actuator])
        for p in (S223.observes, S223.hasReferenceLocation, S223.actuates, S223.actuatedByProperty):
            self.assertEqual(list(g.triples((None, p, None))), [], p)

    def test_copy_relations(self):
        self._relate_all()
        new = ConnectableItem(S223.TemperatureSensor)
        uri_map = {self.temp.inst_uri: "urn:t2"}
        rp.copy_relations(self.sensor, new, uri_map)
        self.assertEqual(str(new.observes_uri), "urn:t2")
        self.assertIsNone(new.reference_location_uri)      # coil not copied
        act = ConnectableItem(S223.Actuator)
        rp.copy_relations(self.actuator, act, {self.speed.inst_uri: "urn:s2"})
        self.assertEqual(act.actuated_by_uris, ("urn:s2",))
        self.assertIsNone(act.actuates_uri)

    def test_list_row(self):
        row = RelationListRow("actuated_by", lambda: [self.actuator])
        row.refresh()
        self.assertEqual(row.rows, [])
        self.history.push(rp.add_target_command([self.actuator], "actuated_by", self.speed))
        row.refresh()
        self.assertEqual(len(row.rows), 1)
        self.assertIn("speed", row.rows[0][1].text())
        row.rows[0][2].click()
        self.assertEqual(self.actuator.actuated_by_uris, ())
        row.pick_button.setChecked(True)
        mode = rp.active_pick(self.scene)
        self.assertTrue(mode.kind.multi)
        mode.click(self.onoff.sceneBoundingRect().center(), 0)
        self.assertEqual(self.actuator.actuated_by_uris, (self.onoff.inst_uri,))
        self.assertFalse(row.pick_button.isChecked())


    def test_panel_rows_per_class(self):
        from PySide6.QtWidgets import QWidget
        from open223Builder.app.panels.widgets import ConnectableProperties
        from open223Builder.app.scene.items import Selection
        host = QWidget()
        panel = ConnectableProperties()
        host.setLayout(panel)
        host.show()

        def visible():
            return {k for k, (label, row) in panel.relation_rows.items() if row.isVisible()}

        panel.update_properties(Selection([self.sensor]))
        self.assertEqual(visible(), {"location", "observation", "reference", "observes", "actuated_by"})
        panel.update_properties(Selection([self.actuator]))
        self.assertEqual(visible(), {"location", "actuates", "actuated_by"})
        panel.update_properties(Selection([self.fan]))
        self.assertEqual(visible(), {"location", "actuated_by"})
        panel.update_properties(Selection([self.fan, self.sensor]))
        self.assertEqual(visible(), {"location", "actuated_by"})
        host.close()

    def test_paste_keeps_relations_inside_the_copy(self):
        self._relate_all()
        from PySide6.QtWidgets import QMainWindow
        window = QMainWindow()      # copy/paste report in the status bar
        canvas = Canvas(types.SimpleNamespace(update_properties=lambda s: None), scene=self.scene,
                        page=self.pages.main)
        window.setCentralWidget(canvas)
        self.scene.clearSelection()
        for item in (self.sensor, self.fan, self.actuator):
            item.setSelected(True)
        quiet(canvas._copy_selected_items)
        before = set(self.scene.items())
        quiet(canvas._paste_items)
        pasted = [i for i in self.scene.items() if i not in before and isinstance(i, ConnectableItem)]
        sensor = next(i for i in pasted if rp.is_sensor(i))
        actuator = next(i for i in pasted if rp.is_actuator(i))
        fan = next(i for i in pasted if i.label == "Fan")
        temp = next(p for cp in fan.connection_points for p in cp.properties if p.label == "T_out")
        speed = next(p for p in fan.properties if p.label == "speed")
        self.assertEqual(sensor.observes_uri, temp.inst_uri)
        self.assertEqual(sensor.observation_location_uri, port(fan, "Outlet", "Air").inst_uri)
        self.assertIsNone(sensor.reference_location_uri)               # coil was not copied
        self.assertEqual(actuator.actuates_uri, fan.inst_uri)
        self.assertEqual(actuator.actuated_by_uris, (speed.inst_uri,))
        window.close()


if __name__ == "__main__":
    unittest.main()
