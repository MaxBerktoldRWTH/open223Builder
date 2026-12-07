"""
BACtwin datapoint templates: library, mapping to 223P properties, applying/removing as one undo
step, save/load, 223P validation of the created properties (see core/bactwin.py, app/panels/bactwin_ui.py).

Run from the project root:  python -m unittest discover -s tests -v
"""
import contextlib
import io
import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from rdflib import RDF, RDFS, Literal, URIRef  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.core.namespaces import S223, QUDT, QUDTQK, QUDTU, VISU  # noqa: E402
from open223Builder.core import bactwin  # noqa: E402
from open223Builder.core.catalog import load_catalog  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import AddItemCommand, CommandHistory  # noqa: E402
from open223Builder.app.scene.items import ConnectableItem, Property  # noqa: E402
from open223Builder.app.panels import bactwin_ui  # noqa: E402

PUMP_E1 = "AGG_PPE_E1_AMEV1"
PUMP_ST = "AGG_PPE_ST_AMEV1"


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def new_scene():
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    return scene


def add_equipment(scene, type_uri):
    item = quiet(ConnectableItem, type_uri=type_uri)
    quiet(item.load_default_connection_points)
    scene.command_history.push(AddItemCommand(scene, item))
    return item


def props(item):
    return [p for p in item.properties if p.scene() is not None]


def save_and_reload(scene):
    g = quiet(scene_to_graph, scene)
    with tempfile.NamedTemporaryFile(suffix=".ttl", delete=False) as handle:
        tmp = handle.name
    try:
        g.serialize(destination=tmp, format="turtle")
        reloaded = new_scene()
        assert quiet(load_from_turtle, reloaded, tmp, remap_uris=False)
        return g, reloaded
    finally:
        os.remove(tmp)


class LibraryTest(unittest.TestCase):

    def setUp(self):
        self.lib = bactwin.load_library()

    def test_library_loaded(self):
        self.assertGreater(len(self.lib), 100)
        pump = self.lib.get(PUMP_E1)
        self.assertEqual(pump.s223_classes, ["Pump"])
        types = {d.object_type for d in pump.datapoints}
        self.assertTrue(types <= {"AI", "AO", "AV", "BI", "BO", "BV", "MI", "MO", "MV"})

    def test_pump_e1_matches_amev_table_9(self):
        """Pumpe einstufig: switch command, operating message, fault (+ local override variants)."""
        pump = self.lib.get(PUMP_E1)
        objs = [d.object_template for d in pump.selected()]
        self.assertEqual(objs, ["BO_SB_AMEV1", "BI_BM_AMEV1", "BI_SM_AMEV1", "BI_HD_AMEV1"])
        self.assertEqual(pump.variant_groups, {"2": ["binary", "multi-state"]})
        multi = [d.object_template for d in pump.selected({"2": "multi-state"})]
        self.assertIn("MV_HD_AEM_AMEV1", multi)
        self.assertNotIn("BI_HD_AMEV1", multi)
        none = [d.object_template for d in pump.selected({"2": bactwin.NO_VARIANT})]
        self.assertEqual(none, ["BO_SB_AMEV1", "BI_BM_AMEV1", "BI_SM_AMEV1"])

    def test_semantics(self):
        pump = self.lib.get(PUMP_ST)
        by_obj = {d.object_template: d for d in pump.datapoints}
        self.assertEqual(by_obj["BO_SB_AMEV1"].property_type, "EnumeratedActuatableProperty")
        self.assertEqual(by_obj["BO_SB_AMEV1"].enumeration_kind, "Binary-OnOff")
        self.assertEqual(by_obj["BI_SM_AMEV1"].aspect, "Aspect-Fault")
        self.assertEqual(by_obj["AO_ST_AMEV1"].property_type, "QuantifiableActuatableProperty")
        self.assertEqual(by_obj["AO_ST_AMEV1"].unit, "PERCENT")
        self.assertTrue(by_obj["BI_RVM_AMEV1"].optional)

    def test_templates_for_class_hierarchy(self):
        cat = load_catalog()
        self.assertIn(PUMP_E1, [t.id for t in self.lib.templates_for(S223.Pump, cat)])
        valves = [t.id for t in self.lib.templates_for(S223.TwoWayValve, cat)]
        self.assertTrue(valves and all(t.startswith("AGG_VEN") for t in valves))
        temp = [t.id for t in self.lib.templates_for(S223.TemperatureSensor, cat)]
        self.assertIn("AGG_EF_T_AMEV1", temp[:12])
        self.assertIn("AGG_MFE_TMCD_AMEV1", temp)        # Sensor templates come after
        self.assertEqual(self.lib.templates_for(S223.Pipe, cat), [])

    def test_units_exist_in_qudt(self):
        from open223Builder.core.qudt import load_qudt_index
        index = quiet(load_qudt_index)
        if index is None:
            self.skipTest("no QUDT files")
        units = {d.unit for t in self.lib.templates for d in t.datapoints if d.unit}
        missing = [u for u in units if (QUDTU[u], None, None) not in index]
        self.assertEqual(missing, [])


class ApplyTest(unittest.TestCase):

    def setUp(self):
        self.lib = bactwin.load_library()
        self.scene = new_scene()
        self.pump = add_equipment(self.scene, S223.Pump)

    def test_best_template_and_defaults(self):
        self.assertEqual(bactwin_ui.best_template(self.pump).aggregate, "PPE")
        template = self.lib.get(PUMP_ST)
        cmd = bactwin_ui.apply_defaults_command(self.pump, template)
        self.scene.command_history.push(cmd)
        labels = [p.label for p in props(self.pump)]
        self.assertIn("Switching command", labels)
        self.assertIn("Control signal", labels)
        self.assertNotIn("Repair switch revision message", labels)     # optional
        # applying again changes nothing
        self.assertIsNone(bactwin_ui.apply_defaults_command(self.pump, template))
        # one undo step removes everything
        self.scene.command_history.undo()
        self.assertEqual(props(self.pump), [])
        self.scene.command_history.redo()
        self.assertEqual(len(props(self.pump)), len(labels))
        # best template is now the one in use
        self.assertEqual(bactwin_ui.best_template(self.pump).id, PUMP_ST)

    def test_remove_and_undo(self):
        template = self.lib.get(PUMP_E1)
        keys = bactwin_ui.default_keys(template)
        self.scene.command_history.push(bactwin_ui.add_command([self.pump], template, keys))
        fault_dp = next(d for d in template.datapoints if d.object_template == "BI_SM_AMEV1")
        fault = bactwin_ui.template_properties(self.pump)[template.ref(fault_dp)]
        self.scene.command_history.push(bactwin_ui.remove_command([fault]))
        refs = set(bactwin_ui.template_properties(self.pump))
        self.assertNotIn(template.ref(fault_dp), refs)
        self.assertEqual(len(refs), len(keys) - 1)
        status = {m.datapoint.key: m.status for m in bactwin_ui.match_item(self.pump, template)}
        self.assertEqual(status[fault_dp.key], "missing")
        self.scene.command_history.undo()
        self.assertIn(template.ref(fault_dp), set(bactwin_ui.template_properties(self.pump)))

    def test_several_items(self):
        other = add_equipment(self.scene, S223.Pump)
        template = self.lib.get(PUMP_E1)
        self.scene.command_history.push(
            bactwin_ui.add_command([self.pump, other], template, bactwin_ui.default_keys(template)))
        self.assertEqual(len(props(self.pump)), len(props(other)))
        self.assertNotEqual({p.inst_uri for p in props(self.pump)}, {p.inst_uri for p in props(other)})

    def test_save_load_and_validation(self):
        template = self.lib.get(PUMP_ST)
        keys = [d.key for d in template.selected({"2": "multi-state"})]
        self.scene.command_history.push(bactwin_ui.add_command([self.pump], template, keys))
        g, reloaded = save_and_reload(self.scene)

        # template reference is layout metadata, the multi-state kind is defined in the model
        refs = {str(o) for o in g.objects(None, VISU.template)}
        self.assertEqual(len(refs), len(keys))
        kind = bactwin.BACTWIN["EnumerationKind-MV_HD_ASGM_AMEV1"]
        self.assertIn((kind, RDFS.subClassOf, S223.EnumerationKind), g)
        self.assertEqual(len(list(g.subjects(RDFS.subClassOf, kind))), 3)       # Off, Control Variable, Auto

        pump2 = next(i for i in reloaded.items() if isinstance(i, ConnectableItem))
        self.assertEqual(set(bactwin_ui.template_properties(pump2)), refs)

        from open223Builder.core.validation import S223Validator
        findings = quiet(S223Validator().validate, g)
        prop_uris = {p.inst_uri for p in props(self.pump)} | {kind}
        bad = [f for f in findings if f.focus_node in prop_uris and f.severity == "Violation"]
        self.assertEqual(bad, [], [f.message for f in bad[:3]])

    def test_copy_keeps_template_ref(self):
        template = self.lib.get(PUMP_E1)
        self.scene.command_history.push(
            bactwin_ui.add_command([self.pump], template, bactwin_ui.default_keys(template)))
        data = props(self.pump)[0]
        copy = Property.new(parent=add_equipment(self.scene, S223.Pump),
                            prop_data={**bactwin.property_data(template, template.datapoints[0])})
        self.assertEqual(copy.template_ref, data.template_ref)


class MatchTest(unittest.TestCase):
    """Existing properties (hand-made, point list, older files) are recognized."""

    def setUp(self):
        self.lib = bactwin.load_library()
        self.scene = new_scene()
        self.pump = add_equipment(self.scene, S223.Pump)

    def manual(self, item, **kw):
        data = {'property_type': S223.Property, 'identifier': "P", 'position_x': 0, 'position_y': 0,
                'label': "", 'value': ""}
        data.update(kw)
        prop = Property.new(parent=item, prop_data=data)
        from open223Builder.app.scene.commands import AddPropertyCommand
        self.scene.command_history.push(AddPropertyCommand(item, prop))
        return prop

    def status(self, template, item=None):
        return {m.datapoint.object_template: (m.status, m.prop)
                for m in bactwin_ui.match_item(item or self.pump, template, template.selected())}

    def test_brick_class_identifies_datapoints(self):
        from open223Builder.core.brick import ExternalReference
        from open223Builder.core.namespaces import BRICK
        template = self.lib.get(PUMP_E1)
        run = self.manual(self.pump, property_type=S223.EnumeratedObservableProperty, label="Pump status",
                          brick_class=BRICK.Run_Status,
                          external_reference=ExternalReference(object_identifier="binary-input,4"))
        cmd = self.manual(self.pump, property_type=S223.EnumeratedActuatableProperty, label="pump on",
                          brick_class=BRICK.Pump_Command)
        st = self.status(template)
        self.assertEqual(st["BI_BM_AMEV1"], ("found", run))
        self.assertEqual(st["BO_SB_AMEV1"], ("found", cmd))
        self.assertEqual(st["BI_SM_AMEV1"][0], "missing")
        # adding the defaults only adds what is missing
        self.scene.command_history.push(bactwin_ui.add_command([self.pump], template,
                                                               bactwin_ui.default_keys(template)))
        self.assertEqual(len(props(self.pump)), 4)
        added = [p for p in props(self.pump) if p.template_ref]
        self.assertEqual({str(p.brick_class).rsplit("#", 1)[-1] for p in added},
                         {"Fault_Status", "Manual_Auto_Status"})

    def test_wrong_brick_kind_is_no_match(self):
        from open223Builder.core.namespaces import BRICK
        template = self.lib.get(PUMP_E1)
        self.manual(self.pump, property_type=S223.EnumeratedObservableProperty, brick_class=BRICK.Fault_Status,
                    label="Pump fault")
        st = self.status(template)
        self.assertEqual(st["BI_SM_AMEV1"][0], "found")
        self.assertEqual(st["BO_SB_AMEV1"][0], "missing")    # a Status is never the command
        self.assertEqual(st["BI_BM_AMEV1"][0], "missing")

    def test_boptest_style_valve_without_brick(self):
        """Valve in tests/data/boptest.ttl: opening ratio command, no Brick class."""
        valve = add_equipment(self.scene, S223.Valve)
        cmd = self.manual(valve, property_type=S223.QuantifiableActuatableProperty,
                          quantity_kind=QUDTQK.OpeningRatio, unit=QUDTU.PERCENT)
        st = self.status(self.lib.get("AGG_VEN_ST_AMEV1"), valve)
        self.assertEqual(st["AO_ST_AMEV1"], ("found", cmd))
        self.assertEqual(st["AI_RW_AMEV1"][0], "missing")

    def test_ambiguous_is_possible_and_link(self):
        """Two equal temperature sensors on a heat meter: user confirms with link_command."""
        meter = add_equipment(self.scene, S223.Equipment)
        template = self.lib.get("AGG_WMZ_H_AMEV1")
        t1 = self.manual(meter, property_type=S223.QuantifiableObservableProperty,
                         quantity_kind=QUDTQK.Temperature, unit=QUDTU.DEG_C, label="T1")
        st = [m for m in bactwin_ui.match_item(meter, template) if m.prop is t1]
        self.assertEqual(st[0].status, "possible")
        dp = st[0].datapoint
        self.scene.command_history.push(bactwin_ui.link_command(t1, template, dp))
        self.assertEqual(t1.template_ref, template.ref(dp))
        self.assertIsNotNone(t1.brick_class)
        linked = [m for m in bactwin_ui.match_item(meter, template) if m.prop is t1]
        self.assertEqual(linked[0].status, "linked")
        self.scene.command_history.undo()
        self.assertEqual(t1.template_ref, "")
        self.assertIsNone(t1.brick_class)

    def test_switching_template_keeps_datapoints(self):
        """Datapoints created from E1 count for the speed-controlled pump template too."""
        e1, st = self.lib.get(PUMP_E1), self.lib.get(PUMP_ST)
        self.scene.command_history.push(bactwin_ui.add_command([self.pump], e1, bactwin_ui.default_keys(e1)))
        status = self.status(st)
        self.assertEqual(status["BO_SB_AMEV1"][0], "found")
        self.assertEqual(status["BI_SM_AMEV1"][0], "found")
        self.assertEqual(status["AO_ST_AMEV1"][0], "missing")


class SectionTest(unittest.TestCase):

    def rows(self, section):
        t = section.table
        return [(t.topLevelItem(i).text(0), t.topLevelItem(i).text(1)) for i in range(t.topLevelItemCount())]

    def buttons(self, section, row):
        widget = section.table.itemWidget(section.table.topLevelItem(row), 2)
        return {b.text(): b for b in widget.findChildren(QPushButton)}

    def test_table_shows_status_and_row_buttons(self):
        scene = new_scene()
        pump = add_equipment(scene, S223.Pump)
        section = bactwin_ui.BactwinSection()
        section.set_items([pump])
        template = section.current_template()
        self.assertEqual(template.aggregate, "PPE")
        self.assertTrue(all(status == "missing" for _, status in self.rows(section)))
        self.assertEqual(set(self.buttons(section, 0)), {"Add"})
        # add one row
        self.buttons(section, 0)["Add"].click()
        APP.processEvents()
        self.assertTrue(self.rows(section)[0][1].startswith("✓"))
        self.assertEqual(set(self.buttons(section, 0)), {"Remove"})
        # add all missing, then remove one
        section.add_all_btn.click()
        APP.processEvents()
        self.assertTrue(all(s.startswith("✓") for _, s in self.rows(section)))
        self.buttons(section, 1)["Remove"].click()
        APP.processEvents()
        self.assertEqual(self.rows(section)[1][1], "missing")

    def test_multi_selection_counts(self):
        scene = new_scene()
        a, b = add_equipment(scene, S223.Pump), add_equipment(scene, S223.Pump)
        template = bactwin.load_library().get(PUMP_E1)
        scene.command_history.push(bactwin_ui.add_command([a], template, bactwin_ui.default_keys(template)))
        section = bactwin_ui.BactwinSection()
        section.set_items([a, b])
        self.assertTrue(self.rows(section)[0][1].startswith("1 of 2"))
        self.buttons(section, 0)["Add"].click()
        APP.processEvents()
        self.assertTrue(self.rows(section)[0][1].startswith("2 of 2"))


if __name__ == "__main__":
    unittest.main()
