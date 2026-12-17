"""
open223-ifc options of the IFC import: ifc/options.py (no Qt), the adapter arguments
(ifc/converter.py), tool_layout_graph and the preview dialog (app/dialogs/hvac_import.py,
app/dialogs/ifc_options_ui.py).

Run from the project root:  python -m unittest tests.test_ifc_options -v
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QFormLayout  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.app.dialogs import hvac_import  # noqa: E402
from open223Builder.ifc import options as ifc_options
from open223Builder.ifc.options import LAYOUT_DEFAULTS, IfcImportOptions  # noqa: E402
from open223Builder.ifc import converter as ifc_converter  # noqa: E402
from open223Builder.core.namespaces import BLDG  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "data", "hvac_mapping_sample.ttl")
HG_IFC = os.environ.get("OPEN223_TEST_IFC") or os.path.join(ROOT, "tests", "data", "HG.ifc")  # not published: building model of the E.ON ERC main building


class FakeSettings:
    def __init__(self):
        self.data = {}

    def value(self, key, default=None):
        return self.data.get(key, default)

    def setValue(self, key, value):
        self.data[key] = value


class OptionsTest(unittest.TestCase):

    def test_defaults_and_json_round_trip(self):
        o = IfcImportOptions()
        self.assertEqual(o.profile_list(["naming-de-en"]), ["naming-de-en"])     # None = package default
        o = IfcImportOptions(profiles=[], rules_files=["/x/my.yaml"], ontology="/x/223p.ttl",
                             layout={"snap": False, "spacing": 5, "on_no_spot": "park"},
                             separate_networks=True, route_runs=False)
        back = IfcImportOptions.from_json(o.to_json())
        self.assertEqual(back.to_dict(), o.to_dict())
        self.assertEqual(back.profile_list(["naming-de-en"]), ["/x/my.yaml"])    # [] = base rules only
        self.assertEqual(back.convert_args(), {"profiles": ["/x/my.yaml"], "ontology": "/x/223p.ttl"})
        self.assertEqual(back.layout["spacing"], 5.0)

    def test_broken_settings_fall_back_to_defaults(self):
        self.assertEqual(IfcImportOptions.from_json("{not json").to_dict(), IfcImportOptions().to_dict())
        o = IfcImportOptions.from_dict({"profiles": "x", "layout": {"snap": None, "search_radius": "abc",
                                                                    "on_no_spot": "nonsense", "bogus": 1}})
        self.assertIsNone(o.profiles)
        self.assertEqual(o.layout, LAYOUT_DEFAULTS)

    def test_conversion_key_ignores_layout(self):
        a = IfcImportOptions()
        b = IfcImportOptions(layout={"snap": False}, separate_networks=True)
        self.assertEqual(a.conversion_key(["p"]), b.conversion_key(["p"]))
        self.assertEqual(a.conversion_key(["p"]), IfcImportOptions(profiles=["p"]).conversion_key(["p"]))
        self.assertNotEqual(a.conversion_key(["p"]), IfcImportOptions(profiles=[]).conversion_key(["p"]))

    def test_layout_overrides(self):
        o = IfcImportOptions(layout={"box_scale": 1.5}, separate_networks=True, route_runs=False)
        v = o.layout_overrides()
        self.assertEqual(v["box_scale"], 1.5)
        self.assertTrue(v["networks"])
        self.assertFalse(v["route_runs"])
        self.assertNotIn("grid", v)                  # always the canvas grid
        self.assertEqual(o.layout_summary(),
                         "air / hydraulics separated; routes not along IFC runs; changed: box scale")
        self.assertEqual(IfcImportOptions(layout={"box_scale": 1.5}).layout_summary(), "changed: box scale")
        self.assertEqual(IfcImportOptions().layout_summary(), "defaults")

    def test_settings(self):
        s = FakeSettings()
        self.assertEqual(ifc_options.load_options(s).to_dict(), IfcImportOptions().to_dict())
        ifc_options.save_options(s, IfcImportOptions(profiles=[], route_runs=False))
        loaded = ifc_options.load_options(s)
        self.assertEqual(loaded.profiles, [])
        self.assertFalse(loaded.route_runs)

    def test_layout_yaml_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "layout.yaml")
            o = IfcImportOptions(layout={"snap": False, "page_size": 6000, "boxes": "boxes.yaml"},
                                 separate_networks=True)
            ifc_options.save_layout_yaml(path, o, grid=25)
            data = ifc_options.load_layout_yaml(path)
            self.assertEqual(data["ignored"], ["grid"])
            self.assertFalse(data["layout"]["snap"])
            self.assertEqual(data["layout"]["page_size"], 6000.0)
            self.assertEqual(data["layout"]["boxes"], os.path.join(tmp, "boxes.yaml"))   # relative to the file
            self.assertTrue(data["separate_networks"])
            with open(path, "a", encoding="utf-8") as fh:
                fh.write("unknown_key: 1\n")
            with self.assertRaises(ValueError):
                ifc_options.load_layout_yaml(path)


@unittest.skipUnless(ifc_converter.available(), "open223-ifc not installed (pip install open223-ifc)")
class AdapterTest(unittest.TestCase):

    def test_profiles_and_ontology_are_passed(self):
        captured = {}

        def fake_convert(path, **kwargs):
            captured.update(kwargs)
            return None, None
        pkg = ifc_converter._package()
        with mock.patch.object(pkg, "convert", fake_convert):
            ifc_converter.convert("x.ifc")
            self.assertNotIn("profiles", captured)                  # package default
            ifc_converter.convert("x.ifc", profiles=[], ontology=SAMPLE)
        self.assertEqual(captured["profiles"], [])
        self.assertEqual(captured["vocabulary"], SAMPLE)
        self.assertEqual(captured["base_iri"], str(BLDG))

    def test_missing_ontology(self):
        from open223Builder.ifc.reference import IfcImportError
        with self.assertRaises(IfcImportError):
            ifc_converter.convert("x.ifc", ontology="/does/not/exist.ttl")

    def test_profiles_and_layout_check(self):
        self.assertTrue(set(ifc_converter.default_profiles()) <= set(ifc_converter.available_profiles()))
        ifc_converter.check_layout_options(grid=25, **IfcImportOptions().layout_overrides())
        with self.assertRaises(ValueError):
            ifc_converter.check_layout_options(grid=25, box_scale=0)

    def test_read_preview_uses_the_options(self):
        captured = {}

        def fake_convert(path, **kwargs):
            captured.update(kwargs)
            import rdflib
            return rdflib.Graph().parse(SAMPLE), None
        with mock.patch.object(ifc_converter, "convert", fake_convert):
            preview = hvac_import.read_preview("model.ifc", IfcImportOptions(profiles=[], rules_files=["r.yaml"]))
        self.assertEqual(captured, {"profiles": ["r.yaml"], "ontology": None})
        self.assertTrue(preview.from_ifc)

    def test_tool_layout_graph_passes_the_layout_settings(self):
        captured = {}

        def fake_layout(graph, report, plan, **options):
            captured.update(options)
            import rdflib
            return rdflib.Graph(), None
        preview = hvac_import.read_preview(SAMPLE)
        overrides = IfcImportOptions(layout={"snap": False}, separate_networks=False).layout_overrides()
        with mock.patch.object(ifc_converter, "plan_layout", fake_layout), \
                mock.patch.object(ifc_converter, "read_plan", lambda path: None):
            hvac_import.tool_layout_graph(preview, preview.graph, separate_networks=True, route_runs=True,
                                          grid=50, layout_options=overrides)
        self.assertFalse(captured["snap"])
        self.assertEqual(captured["grid"], 50)
        self.assertTrue(captured["networks"])                         # the explicit arguments win
        self.assertNotIn("spacing", captured)                         # None = not given


@unittest.skipUnless(ifc_converter.available(), "open223-ifc not installed (pip install open223-ifc)")
class DialogTest(unittest.TestCase):

    def ifc_dialog(self, options=None):
        preview = hvac_import.read_preview(SAMPLE)
        preview.from_ifc = True                                       # as if converted from an .ifc
        return hvac_import._make_dialog_class()(preview, set(), options=options)

    def test_turtle_input_has_no_open223_ifc_options(self):
        dialog = hvac_import._make_dialog_class()(hvac_import.read_preview(SAMPLE), set())
        self.assertIsNone(dialog.conversion_panel)
        self.assertIsNone(dialog.layout_panel)

    def test_changed_conversion_options_need_reconvert(self):
        dialog = self.ifc_dialog()
        self.assertFalse(dialog.conversion_pending())
        self.assertTrue(dialog.import_button.isEnabled())
        panel = dialog.conversion_panel
        default = next(i for i in range(panel.list.count())
                       if panel.list.item(i).data(Qt.UserRole) in ifc_converter.default_profiles())
        panel.list.item(default).setCheckState(Qt.Unchecked)
        self.assertTrue(dialog.conversion_pending())
        self.assertFalse(dialog.import_button.isEnabled())
        self.assertEqual(dialog.options().profiles, [])
        dialog.reconvert_button.click()
        self.assertEqual(dialog.result(), hvac_import.RECONVERT)
        panel.list.item(default).setCheckState(Qt.Checked)              # back to what the preview used
        self.assertFalse(dialog.conversion_pending())

    def test_options_survive_a_reconvert(self):
        options = IfcImportOptions(layout={"snap": False, "on_no_spot": "park"}, separate_networks=True)
        dialog = self.ifc_dialog(options)
        back = dialog.options()
        self.assertFalse(back.layout["snap"])
        self.assertEqual(back.layout["on_no_spot"], "park")
        self.assertTrue(back.separate_networks)
        self.assertIn("snap", dialog.layout_box.button.text())

    def test_page_options_are_part_of_the_floor_plan_settings(self):
        dialog = self.ifc_dialog()
        for check in (dialog.separate_check, dialog.route_check):
            self.assertIs(check.parentWidget(), dialog.layout_panel)
        self.assertIs(dialog.layout_panel.form.itemAt(0, QFormLayout.ItemRole.SpanningRole).widget(),
                      dialog.separate_check)
        dialog.separate_check.setChecked(True)
        self.assertIn("air / hydraulics separated", dialog.layout_box.button.text())
        turtle = hvac_import._make_dialog_class()(hvac_import.read_preview(SAMPLE), set())
        self.assertIs(turtle.separate_check.parentWidget(), turtle)       # no open223-ifc panel: stays

    def test_layout_settings_follow_the_layout_mode(self):
        dialog = self.ifc_dialog()
        dialog.layout_combo.setCurrentIndex(dialog.layout_combo.findData("auto"))
        self.assertFalse(dialog.layout_box.isEnabled())
        dialog.layout_combo.setCurrentIndex(dialog.layout_combo.findData("plan"))
        self.assertTrue(dialog.layout_box.isEnabled())

    def test_invalid_layout_settings_block_the_import(self):
        dialog = self.ifc_dialog()
        dialog.layout_panel.boxes.setText("/does/not/exist.yaml")
        with mock.patch("PySide6.QtWidgets.QMessageBox.warning") as warn:
            dialog.accept()
        warn.assert_called_once()
        self.assertNotEqual(dialog.result(), 1)


@unittest.skipUnless(ifc_converter.available() and os.path.isfile(HG_IFC), "needs open223-ifc + ifcopenshell")
class ConversionProfilesTest(unittest.TestCase):

    def test_base_rules_only_converts(self):
        try:
            import ifcopenshell  # noqa: F401
        except ImportError:
            self.skipTest("ifcopenshell not installed")
        preview = hvac_import.read_preview(HG_IFC, IfcImportOptions(profiles=[]))
        self.assertTrue(preview.from_ifc)
        self.assertGreater(preview.counts()["equipment"], 0)


if __name__ == "__main__":
    unittest.main()
