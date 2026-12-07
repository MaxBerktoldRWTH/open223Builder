"""
Datapoints dock (app/panels/datapoints.py): collecting all properties, grouping by owner / location / system,
filters, selection sync.

Run from the project root:  python -m unittest discover -s tests -v
"""
import contextlib
import io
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

from open223Builder.core.namespaces import S223, QUDTQK, QUDTU  # noqa: E402
from open223Builder.core.brick import ExternalReference  # noqa: E402
from open223Builder.core.namespaces import BRICK  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory, AddItemCommand, RemoveItemCommand  # noqa: E402
from open223Builder.app.scene.items import (  # noqa: E402
    PhysicalSpace, DomainSpace, ConnectableItem, ConnectionPoint, Property, SystemItem, Selection,
)
from open223Builder.app.panels import datapoints as dp  # noqa: E402

BOPTEST = os.path.join(ROOT, "tests", "data", "boptest.ttl")


def add(scene, item, pos=(100, 100), visible=True):
    item.setPos(QPointF(*pos))
    item.setVisible(visible)
    scene.command_history.push(AddItemCommand(scene, item))
    return item


def prop(parent, label, ptype=S223.QuantifiableObservableProperty, **extra):
    data = {'property_type': ptype, 'identifier': 'T', 'position_x': 20, 'position_y': -20, 'label': label}
    data.update(extra)
    return Property.new(parent=parent, prop_data=data)


class _Window(QWidget):
    def __init__(self, scene):
        super().__init__()
        self.canvas = types.SimpleNamespace(scene=scene)
        self.revealed = []

    def reveal_item(self, item):
        self.revealed.append(item)


def top_labels(tree):
    """Labels of the top-level rows without the '  (n)' count of group rows."""
    return [tree.topLevelItem(i).text(0).split("  (")[0] for i in range(tree.topLevelItemCount())]


class DatapointModelTest(unittest.TestCase):
    """Room 'Plant room' > AHU (in system 'Supply') contains Fan; a hidden DomainSpace with a property."""

    def setUp(self):
        s = self.scene = DiagramScene()
        s.command_history = CommandHistory()
        self.building = add(s, PhysicalSpace(), (1500, 1000), visible=False)
        self.building.label = "Building"
        self.room = add(s, PhysicalSpace(), (1600, 1100), visible=False)
        self.room.label = "Plant room"
        self.building.contained_items.add(self.room)
        self.ahu = add(s, ConnectableItem(S223.AirHandlingUnit), (300, 300))
        self.ahu.label = "AHU"
        self.ahu.physical_location_uri = self.room.inst_uri
        self.fan = add(s, ConnectableItem(S223.Fan), (600, 300))
        self.fan.label = "Fan"
        self.ahu.contained_items.add(self.fan)
        self.cp = ConnectionPoint(self.fan, S223['Fluid-Air'], S223.OutletConnectionPoint, position=(1, 0.5))
        self.cp.label = "out"
        self.ds = add(s, DomainSpace(), (900, 900), visible=False)
        self.ds.label = "Office HVAC"
        self.room.enclosed_domain_spaces.add(self.ds.inst_uri)

        self.p_ahu = prop(self.ahu, "AHU status", S223.EnumeratedObservableProperty)
        self.p_speed = prop(self.fan, "Fan speed cmd", S223.QuantifiableActuatableProperty,
                            quantity_kind=QUDTQK.AngularVelocity, unit=QUDTU['REV-PER-MIN'],
                            external_reference=ExternalReference(protocol="bacnet", object_name="fanSpd"))
        self.p_temp = prop(self.cp, "Supply air temp", quantity_kind=QUDTQK.Temperature, unit=QUDTU.DEG_C,
                           brick_class=BRICK.Supply_Air_Temperature_Sensor)
        self.p_room = prop(self.ds, "Room temp", quantity_kind=QUDTQK.Temperature, unit=QUDTU.DEG_C,
                           medium=S223['Fluid-Air'])
        self.system = SystemItem([self.ahu])
        self.system.label = "Supply"
        s.addItem(self.system)

        self.window = _Window(s)
        self.browser = dp.DatapointBrowser(self.window)
        self.browser.refresh()

    # --- pure functions ------------------------------------------------------------------------

    def test_collect_all_properties_incl_hidden(self):
        found = dp.collect_datapoints(self.scene)
        self.assertEqual(set(found), {self.p_ahu, self.p_speed, self.p_temp, self.p_room})

    def test_info(self):
        info = dp.datapoint_info(self.p_temp)
        self.assertEqual(info.kinds, [dp.KIND_OBSERVABLE, dp.KIND_QUANTIFIABLE])
        self.assertEqual(info.medium, str(S223['Fluid-Air']))           # inherited from the CP
        self.assertEqual(info.owner, "Fan / out")
        self.assertIn("supply_air_temperature_sensor", info.search_text)
        self.assertEqual(dp.datapoint_info(self.p_ahu).kinds, [dp.KIND_OBSERVABLE, dp.KIND_ENUMERABLE])
        self.assertEqual(dp.datapoint_info(self.p_speed).reference, "fanSpd")

    def test_filters(self):
        infos = {i.name: i for i in map(dp.datapoint_info, dp.collect_datapoints(self.scene))}

        def names(**kw):
            return {n for n, i in infos.items() if dp.matches(i, dp.Filters(**kw))}

        self.assertEqual(names(text="temp"), {"Supply air temp", "Room temp"})
        self.assertEqual(names(text="fan temp"), {"Supply air temp"})          # all words, owner included
        self.assertEqual(names(text="FANSPD"), {"Fan speed cmd"})
        self.assertEqual(names(kind=dp.KIND_ACTUATABLE), {"Fan speed cmd"})
        self.assertEqual(names(reference=dp.WITH), {"Fan speed cmd"})
        self.assertEqual(len(names(reference=dp.WITHOUT)), 3)
        self.assertEqual(names(brick_class=dp.WITH), {"Supply air temp"})
        self.assertEqual(names(quantity_kind=str(QUDTQK.Temperature)), {"Supply air temp", "Room temp"})
        self.assertEqual(names(quantity_kind=dp.WITHOUT), {"AHU status"})
        self.assertEqual(names(medium=str(S223['Fluid-Air'])), {"Supply air temp", "Room temp"})
        self.assertFalse(dp.Filters().active())

    def test_group_paths(self):
        def path(p, grouping):
            return [[n[1] for n in pth] for pth in dp.group_paths(p, grouping, self.scene)]

        self.assertEqual(path(self.p_temp, dp.GROUP_OWNER), [["AHU", "Fan", "out"]])
        self.assertEqual(path(self.p_room, dp.GROUP_OWNER), [["Office HVAC"]])
        # the fan has no location of its own: it inherits the room of the AHU containing it
        self.assertEqual(path(self.p_speed, dp.GROUP_LOCATION), [["Building", "Plant room", "AHU", "Fan"]])
        self.assertEqual(path(self.p_room, dp.GROUP_LOCATION), [["Building", "Plant room", "Office HVAC"]])
        self.assertEqual(path(self.p_speed, dp.GROUP_SYSTEM), [["Supply", "AHU", "Fan"]])
        self.assertEqual(path(self.p_room, dp.GROUP_SYSTEM), [["No system", "Office HVAC"]])
        self.assertEqual(path(self.p_ahu, dp.GROUP_FLAT), [[]])

    # --- widget --------------------------------------------------------------------------------

    def test_tree_groupings(self):
        tree = self.browser.tree
        self.assertEqual(sorted(top_labels(tree)), ["AHU", "Office HVAC"])
        self.browser.set_grouping(dp.GROUP_LOCATION)
        self.assertEqual(top_labels(tree), ["Building"])
        self.browser.set_grouping(dp.GROUP_SYSTEM)
        self.assertEqual(sorted(top_labels(tree)), ["No system", "Supply"])
        self.browser.set_grouping(dp.GROUP_FLAT)
        self.assertEqual(tree.topLevelItemCount(), 4)
        self.assertEqual(self.browser.info.text(), "4 datapoints")

    def test_filter_widgets(self):
        b = self.browser
        b.search.setText("temp")
        self.assertEqual(b.info.text(), "2 of 4 datapoints")
        self.assertEqual(set(b._rows), {str(self.p_temp.inst_uri), str(self.p_room.inst_uri)})
        b.search.clear()
        b.medium_combo.setCurrentIndex(b.medium_combo.findData(str(S223['Fluid-Air'])))
        b.kind_combo.setCurrentIndex(b.kind_combo.findData(dp.KIND_OBSERVABLE))
        self.assertEqual(set(b.visible_properties()), {self.p_temp, self.p_room})
        b.reference_combo.setCurrentIndex(b.reference_combo.findData(dp.WITH))
        self.assertEqual(b.visible_properties(), [])
        b.reset_filters()
        self.assertEqual(len(b.visible_properties()), 4)

    def test_filter_survives_refresh_and_tsv(self):
        b = self.browser
        b.qk_combo.setCurrentIndex(b.qk_combo.findData(str(QUDTQK.Temperature)))
        b.refresh()
        self.assertEqual(b.qk_combo.currentData(), str(QUDTQK.Temperature))
        lines = b.table_text().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith("Datapoint\tIRI\tOwner"))

    def test_refresh_after_delete_and_undo(self):
        history = self.scene.command_history
        history.push(RemoveItemCommand(self.scene, Selection([self.fan])))
        self.browser.refresh()
        self.assertEqual(len(self.browser._infos), 2)
        history.undo()
        self.browser.refresh()
        self.assertEqual(len(self.browser._infos), 4)

    def test_selection_sync(self):
        b = self.browser
        b.set_grouping(dp.GROUP_FLAT)
        row = b._rows[str(self.p_speed.inst_uri)][0]
        row.setSelected(True)
        self.assertEqual(self.scene.selectedItems(), [self.p_speed])
        self.scene.clearSelection()
        self.p_temp.setSelected(True)
        b.sync_from_scene()
        self.assertEqual(b.selected_properties(), [self.p_temp])
        b._on_double_click(b._rows[str(self.p_room.inst_uri)][0], 0)
        self.assertEqual(self.window.revealed, [self.p_room])

    def test_clear(self):
        self.browser.clear()
        self.assertEqual(self.browser.tree.topLevelItemCount(), 0)
        self.assertEqual(self.browser._props, {})


class BoptestDatapointsTest(unittest.TestCase):

    def test_example_lists_every_property(self):
        scene = DiagramScene()
        scene.command_history = CommandHistory()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(load_from_turtle(scene, BOPTEST, remap_uris=False))
        browser = dp.DatapointBrowser(_Window(scene))
        browser.refresh()
        count = sum(1 for i in scene.items() if isinstance(i, Property))
        self.assertGreater(count, 0)
        self.assertEqual(len(browser._infos), count)
        for key, _label in dp.GROUPINGS:
            browser.set_grouping(key)
            self.assertEqual(set(browser._rows), {i.uri for i in browser._infos})


if __name__ == "__main__":
    unittest.main()
