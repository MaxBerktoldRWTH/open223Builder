"""
*IFC Metadata* tab of the property panel (app/panels/ifc_tab.py) and the descriptive IFC attributes on
ref:IFCReference (ifc/reference.py METADATA_PREDICATES): save/load, export filter.

Run from the project root:  python -m unittest tests.test_ifc_metadata -v
"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import rdflib  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.core.namespaces import BLDG, S223  # noqa: E402
from open223Builder.ifc import reference as ifcmod  # noqa: E402
from open223Builder.core import rdf_export  # noqa: E402
from open223Builder.app.window import DiagramScene, PropertyPanel  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory  # noqa: E402
from open223Builder.app.scene.items import ConnectableItem, Selection  # noqa: E402
from open223Builder.app.panels import ifc_tab  # noqa: E402

GID = "1aaaaaaaaaaaaaaaaaaaaa"


def full_reference():
    return ifcmod.IfcReference(global_id=GID, name="Pump:Wilo:5551", project_id="0PROJECT0000000000000a",
                               file_location="test.ifc", ifc_class="IfcPump", predefined_type="CIRCULATOR",
                               long_name="", description="Heating circuit pump", object_type="Wilo Stratos",
                               tag="5551", type_name="Wilo Stratos 25/1-6", container="IfcBuildingStorey EG")


class MetadataRdfTest(unittest.TestCase):

    def test_round_trip(self):
        g = rdflib.Graph()
        pump = BLDG["pump"]
        ref = full_reference()
        ifcmod.write_ifc_reference(g, pump, ref)
        self.assertEqual(ifcmod.read_ifc_reference(g, pump), ref)

    def test_export_filter_removes_metadata(self):
        g = rdflib.Graph()
        ifcmod.write_ifc_reference(g, BLDG["pump"], full_reference())
        rdf_export.strip_ifc(g)
        self.assertEqual(len(g), 0)


class TabTest(unittest.TestCase):

    def setUp(self):
        self.scene = DiagramScene()
        self.scene.command_history = CommandHistory()
        self.pump = ConnectableItem(type_uri=S223.Pump, inst_uri=BLDG["pump"])
        self.other = ConnectableItem(type_uri=S223.Fan, inst_uri=BLDG["fan"])
        self.scene.addItem(self.pump)
        self.scene.addItem(self.other)
        self.panel = PropertyPanel(None)

    def test_hidden_without_reference(self):
        self.panel.update_properties(Selection([self.pump]))
        self.assertFalse(self.panel.tabs.isTabVisible(self.panel.IFC_TAB))

    def test_shows_fields_for_one_element(self):
        self.pump.ifc_reference = full_reference()
        self.panel.update_properties(Selection([self.pump]))
        self.assertTrue(self.panel.tabs.isTabVisible(self.panel.IFC_TAB))
        values = self.panel.ifc_tab.values
        self.assertEqual(values["global_id"].text(), GID)
        self.assertEqual(values["ifc_class"].text(), "IfcPump")
        self.assertEqual(values["predefined_type"].text(), "CIRCULATOR")
        self.assertEqual(values["tag"].text(), "5551")
        self.assertEqual(values["long_name"].text(), ifc_tab.EMPTY)

    def test_hidden_for_multiselection(self):
        self.pump.ifc_reference = full_reference()
        self.panel.update_properties(Selection([self.pump, self.other]))
        self.assertFalse(self.panel.tabs.isTabVisible(self.panel.IFC_TAB))

    def test_stays_in_front_while_clicking_through(self):
        self.pump.ifc_reference = full_reference()
        self.other.ifc_reference = ifcmod.IfcReference(global_id="2" * 22, name="Fan")
        self.panel.update_properties(Selection([self.pump]))
        self.panel.tabs.setCurrentIndex(self.panel.IFC_TAB)
        self.panel.update_properties(Selection([self.other]))
        self.assertEqual(self.panel.tabs.currentIndex(), self.panel.IFC_TAB)
        self.assertEqual(self.panel.ifc_tab.values["name"].text(), "Fan")

    def test_contained_in_below_contains(self):
        form = self.panel.connectable_properties
        row = lambda widget: form.getWidgetPosition(widget)[0]
        self.assertEqual(row(form.part_of), row(form.contains) + 1)
        spaces = self.panel.physical_space_properties
        self.assertEqual(spaces.getWidgetPosition(spaces.container)[0],
                         spaces.getWidgetPosition(spaces.contained)[0] + 1)


if __name__ == "__main__":
    unittest.main()
