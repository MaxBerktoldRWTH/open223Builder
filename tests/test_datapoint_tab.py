"""
*Datapoints (n)* tab of the property panel (app/panels/datapoint_tab.py).

Run from the project root:  python -m unittest tests.test_datapoint_tab -v
"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.core.namespaces import BLDG, S223  # noqa: E402
from open223Builder.app.window import DiagramScene, PropertyPanel  # noqa: E402
from open223Builder.app.scene.commands import AddPropertyCommand, CommandHistory  # noqa: E402
from open223Builder.app.scene.items import ConnectableItem, Selection  # noqa: E402
from open223Builder.app.panels import datapoint_tab  # noqa: E402


def prop_data(label):
    return {'label': label, 'property_type': S223.QuantifiableObservableProperty, 'identifier': "T",
            'position_x': 0, 'position_y': 0}


def make_scene():
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    fan = ConnectableItem(type_uri=S223.Fan, inst_uri=BLDG["fan1"])
    fan.label = "Fan 1"
    scene.addItem(fan)
    for label in ("speed", "alarm"):
        scene.command_history.push(AddPropertyCommand(fan, prop_data(label)))
    return scene, fan


class DatapointTabTest(unittest.TestCase):

    def test_rows_owner_first_then_ports(self):
        scene, fan = make_scene()
        rows = datapoint_tab.datapoint_rows(fan)
        self.assertIs(rows[0][0], fan)
        self.assertEqual([p.label for p in rows[0][1]], ["alarm", "speed"])   # sorted by name
        cp = fan.connection_points[0] if fan.connection_points else None
        if cp is not None:
            scene.command_history.push(AddPropertyCommand(cp, prop_data("outlet temp")))
            rows = datapoint_tab.datapoint_rows(fan)
            self.assertEqual(rows[-1][0], cp)
            self.assertEqual(datapoint_tab.count(fan), 3)

    def test_panel_shows_tab_for_one_element(self):
        scene, fan = make_scene()
        panel = PropertyPanel(None)
        panel.update_properties(Selection([fan]))
        self.assertTrue(panel.tabs.isTabVisible(panel.DATAPOINT_TAB))
        self.assertEqual(panel.tabs.tabText(panel.DATAPOINT_TAB), "s223.hasProperty (2)")
        self.assertIs(panel.datapoint_tab.owner, fan)

        # a selected property shows its owner's list, too
        prop = fan.properties[0]
        panel.update_properties(Selection([prop]))
        self.assertIs(panel.datapoint_tab.owner, fan)

        # two elements: no list
        other = ConnectableItem(type_uri=S223.Pump, inst_uri=BLDG["pump1"])
        scene.addItem(other)
        panel.update_properties(Selection([fan, other]))
        self.assertFalse(panel.tabs.isTabVisible(panel.DATAPOINT_TAB))

    def test_select_row_edits_and_delete_is_undoable(self):
        scene, fan = make_scene()
        panel = PropertyPanel(None)
        panel.update_properties(Selection([fan]))
        tab = panel.datapoint_tab
        tab.tree.topLevelItem(0).setSelected(True)
        self.assertEqual([p.label for p in tab.selected_properties()], ["alarm"])
        self.assertEqual(tab.form.selected_items, tab.selected_properties())

        tab._delete()
        self.assertEqual([p.label for p in fan.properties if p.scene() is not None], ["speed"])
        tab._deferred_refresh()
        self.assertEqual(tab.tree.topLevelItemCount(), 1)
        scene.command_history.undo()
        tab._deferred_refresh()
        self.assertEqual(tab.tree.topLevelItemCount(), 2)

    def test_tab_stays_in_front(self):
        scene, fan = make_scene()
        other = ConnectableItem(type_uri=S223.Pump, inst_uri=BLDG["pump1"])
        scene.addItem(other)
        panel = PropertyPanel(None)
        panel.update_properties(Selection([fan]))
        panel.tabs.setCurrentIndex(panel.DATAPOINT_TAB)
        panel.update_properties(Selection([other]))
        self.assertEqual(panel.tabs.currentIndex(), panel.DATAPOINT_TAB)
        self.assertIs(panel.datapoint_tab.owner, other)

    def test_filter_hides_rows(self):
        scene, fan = make_scene()
        tab = datapoint_tab.DatapointTab()
        tab.set_owner(fan)
        tab.filter.setText("spe")
        hidden = [tab.tree.topLevelItem(i).isHidden() for i in range(tab.tree.topLevelItemCount())]
        self.assertEqual(hidden, [True, False])


if __name__ == "__main__":
    unittest.main()
