"""
Direct IFC -> 223 conversion (open223-ifc via ifc/converter.py) and the IFC path of File → Import IFC…
Uses HG.ifc (E.ON ERC main building, Revit IFC4X3; not in the public repository – put it in tests/data/ or set
$OPEN223_TEST_IFC); skipped without it or without open223-ifc / ifcopenshell (extra [test]).

Run from the project root:  python -m unittest tests.test_ifc_hvac -v
"""
import contextlib
import io
import os
import sys
import unittest
from collections import Counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import rdflib  # noqa: E402
from rdflib import RDF, RDFS  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.core.namespaces import S223  # noqa: E402
from open223Builder.ifc import reference as ifcmod  # noqa: E402
from open223Builder.app.window import DiagramScene, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory  # noqa: E402
from open223Builder.app.scene.items import PhysicalSpace  # noqa: E402

HG_IFC = os.environ.get("OPEN223_TEST_IFC") or os.path.join(ROOT, "tests", "data", "HG.ifc")  # not published: building model of the E.ON ERC main building


def _ifc_tools_available() -> bool:
    """open223-ifc (the converter) and ifcopenshell (used here to build small IFC files)."""
    try:
        import ifcopenshell  # noqa: F401
        import open223_ifc  # noqa: F401
        return True
    except ImportError:
        return False


IFC_TOOLS = _ifc_tools_available()
AVAILABLE = IFC_TOOLS and os.path.isfile(HG_IFC)


def s223_type(g, node):
    """The 223P class of a node (IFC elements also carry their ifcOWL class as rdf:type)."""
    types = [t for t in g.objects(node, RDF.type) if str(t).startswith(str(S223))]
    return types[0] if types else None


def new_scene():
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    return scene


@unittest.skipUnless(AVAILABLE, "needs open223-ifc, ifcopenshell and tests/data/HG.ifc")
class ConvertTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from open223Builder.ifc import converter as ifc_hvac
        cls.graph, cls.report = ifc_hvac.convert(HG_IFC)

    def types(self):
        return Counter(o for o in self.graph.objects(None, RDF.type))

    def test_counts(self):
        types = self.types()
        self.assertEqual(types[S223.PhysicalSpace], 82)          # site, building, 7 storeys, 73 spaces
        self.assertEqual(types[S223.DomainSpace], 73)
        self.assertEqual(types[S223.Pump], 7)
        self.assertEqual(types[S223.AirHandlingUnit], 2)
        self.assertEqual(types[S223.Radiator], 73)
        self.assertGreater(types[S223.Pipe], 300)
        self.assertGreater(types[S223.Duct], 200)
        self.assertGreater(types[S223.Junction], 100)
        self.assertEqual(self.report.unmapped.get("IfcAirTerminal"), 149)
        self.assertEqual(types[S223.TerminalUnit], 62)      # every IfcAirTerminalBox (names are not interpreted)

    def test_connections_have_two_points(self):
        g = self.graph
        for conn in set(g.subjects(RDF.type, S223.Pipe)) | set(g.subjects(RDF.type, S223.Duct)):
            cps = list(g.objects(conn, S223.connectsAt))
            self.assertEqual(len(cps), 2, conn)
            for cp in cps:
                self.assertIsNotNone(g.value(cp, S223.isConnectionPointOf), cp)

    def test_rooms_radiators_sensors(self):
        g = self.graph
        for radiator in g.subjects(RDF.type, S223.Radiator):
            room = g.value(radiator, S223.hasPhysicalLocation)
            self.assertEqual(s223_type(g, room), S223.PhysicalSpace)
            self.assertEqual(g.value(radiator, S223.hasRole), S223["Role-Heating"])
        for junction in g.subjects(RDF.type, S223.Junction):
            self.assertIsNone(g.value(junction, S223.hasPhysicalLocation))   # 223P: equipment only
        room_sensors = [s for s in g.subjects(RDF.type, S223.ConcentrationSensor)]
        self.assertEqual(len(room_sensors), 60)
        for s in room_sensors:
            target = g.value(s, S223.hasObservationLocation)
            self.assertEqual(s223_type(g, target), S223.DomainSpace)
            self.assertIn((target, S223.hasProperty, g.value(s, S223.observes)), g)

    def test_ahu_parts_and_boundary_ports(self):
        g = self.graph
        for ahu in g.subjects(RDF.type, S223.AirHandlingUnit):
            parts = list(g.objects(ahu, S223.contains))
            self.assertGreaterEqual(len(parts), 4)
            ext = list(g.objects(ahu, S223.hasConnectionPoint))
            self.assertTrue(ext)
            for cp in ext:
                self.assertTrue(str(cp).endswith("_ext"))
                self.assertIsNotNone(next(g.subjects(S223.mapsTo, cp), None))

    def test_bad_data_is_reported_not_repaired(self):
        # HG.ifc joins some element pairs twice (AHU exhaust branches) and has open duct ends: the
        # converter names them in "IFC data" warnings and converts the file as it is
        issues = {i.title: i for i in self.report.issues}
        twice = issues["Elements connected more than once"]
        self.assertTrue(any(gid == "3JPtvf5hr7dQFa5c$8Klug" for case in twice.cases for *_, gid in case))
        self.assertTrue(all(len(case) == 2 for case in twice.cases))
        self.assertIn("Open pipe/duct ends", issues)
        self.assertIn("3JPtvf5hr7dQFa5c$8Klug", twice.text())
        self.assertTrue(any(w.startswith("IFC data: ") for w in self.report.warnings))   # one-line summary
        self.assertGreater(self.report.dead_ends, 0)

    def test_ifc_owl_types(self):
        # every element keeps its IFC class (ifcOWL) next to the 223P class, + PredefinedType if defined
        IFC = ifcmod.IFCOWL
        g = self.graph
        terminals = set(g.subjects(RDF.type, IFC.IfcAirTerminal))
        self.assertEqual(len(terminals), 149)
        for t in terminals:
            self.assertIn((t, RDF.type, S223.Equipment), g)
            self.assertIsNone(g.value(t, IFC.predefinedType))       # NOTDEFINED in HG.ifc
        radiator = next(g.subjects(RDF.type, S223.Radiator))
        self.assertIn((radiator, RDF.type, IFC.IfcSpaceHeater), g)
        self.assertEqual(g.value(radiator, IFC.predefinedType), IFC.RADIATOR)
        ref = ifcmod.read_ifc_reference(g, radiator)
        self.assertEqual((ref.ifc_class, ref.predefined_type), ("IfcSpaceHeater", "RADIATOR"))
        self.assertTrue(set(g.subjects(RDF.type, IFC.IfcSpace)))

    def test_global_ids(self):
        g = self.graph
        pump = next(g.subjects(RDF.type, S223.Pump))
        ref = ifcmod.read_ifc_reference(g, pump)
        self.assertEqual(str(pump).split('#')[-1], ref.global_id)
        self.assertEqual(ref.file_location, "HG.ifc")
        self.assertTrue(ref.project_id)

    def test_commands_from_predefined_type(self):
        # HG.ifc has no IfcActuator and no ValveOperation pset: REGULATING (72) and MIXING (4) valves are
        # controlled by their PredefinedType; CHECK / NOTDEFINED valves get nothing (names are not read)
        g = self.graph
        self.assertFalse(list(g.subjects(RDF.type, S223.Actuator)))
        commands = list(g.subjects(RDF.type, S223.QuantifiableActuatableProperty))
        self.assertEqual(len(commands), 76)
        for prop in commands:
            owner = next(g.subjects(S223.hasProperty, prop))
            self.assertIn(s223_type(g, owner), (S223.TwoWayValve, S223.ThreeWayValve))


def make_actuator_ifc(path):
    """Small IFC4 file: valves, a damper and actuators linked by IfcRelFlowControlElements."""
    import ifcopenshell
    import ifcopenshell.api.pset
    import ifcopenshell.api.root
    import ifcopenshell.api.type
    f = ifcopenshell.file(schema="IFC4")

    def entity(cls, gid, name, predefined_type=None):
        e = ifcopenshell.api.root.create_entity(f, ifc_class=cls, name=name, predefined_type=predefined_type)
        e.GlobalId = gid
        return e

    entity("IfcProject", "0Prj000000000000000001", "Actuators")
    valve = entity("IfcValve", "0Vlv000000000000000001", "Regulating valve", "REGULATING")
    diverting = entity("IfcValve", "0Vlv000000000000000002", "Valve by type", "NOTDEFINED")
    vtype = entity("IfcValveType", "0VTy000000000000000001", "Diverting type", "DIVERTING")
    ifcopenshell.api.type.assign_type(f, related_objects=[diverting], relating_type=vtype)
    entity("IfcValve", "0Vlv000000000000000003", "Motorised check valve", "CHECK")
    by_pset = entity("IfcValve", "0Vlv000000000000000004", "Plain valve", "ISOLATING")
    pset = ifcopenshell.api.pset.add_pset(f, product=by_pset, name="Pset_ValveTypeCommon")
    ifcopenshell.api.pset.edit_pset(f, pset=pset, properties={"ValveOperation": "MOTORIZED"})
    damper = entity("IfcDamper", "0Dmp000000000000000001", "Control damper", "CONTROLDAMPER")
    electric = entity("IfcActuator", "0Act000000000000000001", "Valve drive", "ELECTRICACTUATOR")
    pneumatic = entity("IfcActuator", "0Act000000000000000002", "Damper drive", "PNEUMATICACTUATOR")
    hand = entity("IfcActuator", "0Act000000000000000003", "Hand wheel", "HANDOPERATEDACTUATOR")
    entity("IfcActuator", "0Act000000000000000004", "Loose drive", "NOTDEFINED")
    for flow, control in ((valve, electric), (damper, pneumatic), (valve, hand)):
        f.create_entity("IfcRelFlowControlElements", GlobalId=ifcopenshell.guid.new(),
                        RelatedControlElements=[control], RelatingFlowElement=flow)
    f.write(path)


@unittest.skipUnless(IFC_TOOLS, "needs open223-ifc and ifcopenshell")
class ActuatorTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        import tempfile
        from open223Builder.ifc import converter as ifc_hvac
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "actuators.ifc")
            make_actuator_ifc(path)
            cls.graph, cls.report = ifc_hvac.convert(path)

    def node(self, gid):
        from open223Builder.core.namespaces import BLDG
        return BLDG[gid]

    def test_actuators(self):
        g = self.graph
        actuators = set(g.subjects(RDF.type, S223.Actuator))
        self.assertEqual(actuators, {self.node("0Act000000000000000001"), self.node("0Act000000000000000002"),
                                     self.node("0Act000000000000000004")})        # hand wheel skipped
        for actuator, target in (("0Act000000000000000001", "0Vlv000000000000000001"),
                                 ("0Act000000000000000002", "0Dmp000000000000000001")):
            a, t = self.node(actuator), self.node(target)
            self.assertEqual(g.value(a, S223.actuates), t)
            prop = g.value(a, S223.actuatedByProperty)
            self.assertEqual(prop, self.node(target + "_command"))
            self.assertIn((t, S223.hasProperty, prop), g)
            self.assertEqual(s223_type(g, prop), S223.QuantifiableActuatableProperty)
        loose = self.node("0Act000000000000000004")
        self.assertIsNone(g.value(loose, S223.actuates))
        self.assertIn((loose, S223.hasProperty, g.value(loose, S223.actuatedByProperty)), g)
        warnings = " ".join(self.report.warnings)
        self.assertIn("1 hand-operated", warnings)
        self.assertIn("1 actuator(s) not linked", warnings)
        self.assertIn("1 actuator(s) without electric", warnings)

    def test_motorized_valves_and_type_predefined(self):
        g = self.graph
        self.assertEqual(s223_type(g, self.node("0Vlv000000000000000002")), S223.ThreeWayValve)
        self.assertIsNotNone(g.value(self.node("0Vlv000000000000000004"), S223.hasProperty))   # pset
        self.assertIsNone(g.value(self.node("0Vlv000000000000000003"), S223.hasProperty))      # check valve
        self.assertIsNotNone(g.value(self.node("0Vlv000000000000000002"), S223.hasProperty))   # DIVERTING by type
        self.assertEqual(len(list(g.subjects(RDF.type, S223.QuantifiableActuatableProperty))), 5)


def make_terminal_box_ifc(path):
    """Small IFC4 file: air terminal boxes (plain, dual duct, with damper part, named like a tee)."""
    import ifcopenshell
    import ifcopenshell.api.aggregate
    import ifcopenshell.api.root
    import ifcopenshell.api.system
    f = ifcopenshell.file(schema="IFC4")

    def entity(cls, gid, name, predefined_type=None):
        e = ifcopenshell.api.root.create_entity(f, ifc_class=cls, name=name, predefined_type=predefined_type)
        e.GlobalId = gid
        return e

    def ports(element, *directions):
        for d in directions:
            p = ifcopenshell.api.system.add_port(f, element=element)
            p.FlowDirection, p.PredefinedType, p.SystemType = d, "DUCT", "VENTILATION"

    entity("IfcProject", "0Prj000000000000000001", "Boxes")
    ports(entity("IfcAirTerminalBox", "0Box000000000000000001", "VAV box", "VARIABLEFLOWPRESSUREDEPENDANT"),
          "SINK", "SOURCE")
    ports(entity("IfcAirTerminalBox", "0Box000000000000000002", "Dual duct box"), "SINK", "SINK", "SOURCE")
    with_damper = entity("IfcAirTerminalBox", "0Box000000000000000003", "VAV with damper")
    ports(with_damper, "SINK", "SOURCE")
    damper = entity("IfcDamper", "0Dmp000000000000000001", "VAV damper", "CONTROLDAMPER")
    ifcopenshell.api.aggregate.assign_object(f, products=[damper], relating_object=with_damper)
    ports(entity("IfcAirTerminalBox", "0Box000000000000000004", "T-Stück rechteck gerade TG:Standard:1"),
          "SINK", "SOURCE", "SOURCE")
    f.write(path)


@unittest.skipUnless(IFC_TOOLS, "needs open223-ifc and ifcopenshell")
class TerminalBoxTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        import tempfile
        from open223Builder.ifc import converter as ifc_hvac
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "boxes.ifc")
            make_terminal_box_ifc(path)
            cls.graph, cls.report = ifc_hvac.convert(path)

    def type_of(self, gid):
        from open223Builder.core.namespaces import BLDG
        return s223_type(self.graph, BLDG[gid])

    def test_box_classes(self):
        from open223Builder.core.namespaces import BLDG
        self.assertEqual(self.type_of("0Box000000000000000001"), S223.TerminalUnit)
        self.assertEqual(self.type_of("0Box000000000000000002"), S223.DualDuctTerminal)
        self.assertEqual(self.type_of("0Box000000000000000003"), S223.SingleDuctTerminal)
        self.assertIn((BLDG["0Box000000000000000003"], S223.contains, BLDG["0Dmp000000000000000001"]), self.graph)

    def test_names_are_not_interpreted(self):
        self.assertEqual(self.type_of("0Box000000000000000004"), S223.TerminalUnit)   # "T-Stück": still a box


@unittest.skipUnless(IFC_TOOLS, "needs open223-ifc and ifcopenshell")
class ClassMappingTest(unittest.TestCase):
    """IFC class + PredefinedType -> 223P class (EQUIPMENT_CLASSES), names never matter."""
    CASES = [  # (IFC class, PredefinedType, name, expected 223P class)
        ("IfcCooledBeam", "ACTIVE", "Beam", "ChilledBeam"),
        ("IfcUnitaryControlElement", "THERMOSTAT", "Room unit", "Thermostat"),
        ("IfcController", "PROGRAMMABLE", "DDC", "Controller"),
        ("IfcHumidifier", "STEAMINJECTION", "Hum", "SteamInjector"),   # open223-ifc (223P 2026-10-06)
        ("IfcAirToAirHeatRecovery", "ROTARYWHEEL", "Wheel", "AirHeatExchanger"),
        ("IfcCoil", "HYDRONICCOIL", "Heating coil", "Coil"),        # may heat or cool
        ("IfcValve", "FAUCET", "Tap", "Faucet"),
        ("IfcSensor", "MOVEMENTSENSOR", "PIR", "OccupantMotionSensor"),
        ("IfcSensor", "COSENSOR", "CO", "ConcentrationSensor"),
        ("IfcUnitaryEquipment", "ROOFTOPUNIT", "Air handler", "Equipment"),   # no clear 223P class
    ]

    @classmethod
    def setUpClass(cls):
        import tempfile
        import ifcopenshell
        import ifcopenshell.api.root
        from open223Builder.ifc import converter as ifc_hvac
        f = ifcopenshell.file(schema="IFC4")
        ifcopenshell.api.root.create_entity(f, ifc_class="IfcProject", name="Mapping")
        cls.gids = []
        for i, (ifc_cls, ptype, name, _) in enumerate(cls.CASES):
            e = ifcopenshell.api.root.create_entity(f, ifc_class=ifc_cls, name=name, predefined_type=ptype)
            e.GlobalId = f"0Map{i:018d}"
            cls.gids.append(e.GlobalId)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "mapping.ifc")
            f.write(path)
            cls.graph, cls.report = ifc_hvac.convert(path)

    def test_classes(self):
        from open223Builder.core.namespaces import BLDG
        g = self.graph
        for gid, (ifc_cls, ptype, _, expected) in zip(self.gids, self.CASES):
            self.assertEqual(s223_type(g, BLDG[gid]), S223[expected], f"{ifc_cls}.{ptype}")
        self.assertEqual(g.value(BLDG[self.gids[0]], S223.hasRole), S223["Role-Cooling"])
        co = g.value(BLDG[self.gids[8]], S223.observes)
        self.assertEqual(g.value(co, S223.ofSubstance), S223["Constituent-CO"])


@unittest.skipUnless(AVAILABLE, "needs open223-ifc, ifcopenshell and tests/data/HG.ifc")
class ImportIfcTest(unittest.TestCase):

    def test_import_layout_undo_and_second_import(self):
        from open223Builder.app.dialogs import hvac_import
        scene = new_scene()
        preview = hvac_import.read_preview(HG_IFC)
        self.assertTrue(preview.from_ifc)
        result = hvac_import.build_import(scene, preview)
        scene.command_history.push(result.command)
        self.assertGreater(len(result.items), 1500)
        self.assertLessEqual(result.not_drawn, 2)
        saved = scene_to_graph(scene)
        self.assertGreater(len(list(saved.subjects(RDF.type, S223.Pipe))), 300)
        # ifcOWL class + PredefinedType survive the canvas (written back from IfcReference)
        self.assertEqual(len(set(saved.subjects(RDF.type, ifcmod.IFCOWL.IfcAirTerminal))), 149)
        radiator = next(saved.subjects(RDF.type, S223.Radiator))
        self.assertEqual(saved.value(radiator, ifcmod.IFCOWL.predefinedType), ifcmod.IFCOWL.RADIATOR)
        again = hvac_import.build_import(scene, hvac_import.read_preview(HG_IFC))
        self.assertGreater(again.skipped_existing, 500)
        scene.command_history.push(again.command)
        scene.command_history.undo()
        scene.command_history.undo()
        self.assertFalse([i for i in scene.items() if getattr(i, 'inst_uri', None) is not None])

    def test_floor_plan_layout(self):
        from open223Builder.app.dialogs import hvac_import
        from open223Builder.app.scene import relations
        from open223Builder.app.scene.items import ConnectableItem
        from open223Builder.ifc.converter import read_plan
        from open223Builder.app.layout.plan_layout import _global_id, default_scale
        scene = new_scene()
        with contextlib.redirect_stdout(io.StringIO()):
            result = hvac_import.build_import(scene, hvac_import.read_preview(HG_IFC), layout="plan")
        # .ifc + floor plan: model + open223-ifc layout loaded like File → Open (no undo step)
        self.assertIsNone(result.command)
        pages = scene.pages
        labels = [p.label for p in pages.ordered()]
        # the empty main page of the new scene is used for the first storey
        self.assertEqual(labels, ["Basement Hydraulik", "Ground", "First Floor", "Roof"])
        self.assertTrue(pages.main.label == "Basement Hydraulik")
        self.assertEqual(result.plan_pages, 4)
        plan = read_plan(HG_IFC)
        storey_name = {s.global_id: s.name for s in plan.storeys}
        scale = default_scale(plan)
        far = 0
        for page in pages.ordered():
            drawn = [i for i in pages.items_on(page) if isinstance(i, ConnectableItem)]
            self.assertTrue(drawn, page.label)
            rects = [i.sceneBoundingRect().adjusted(1, 1, -1, -1) for i in drawn]
            self.assertFalse([(a, b) for a in range(len(rects)) for b in range(a + 1, len(rects))
                              if rects[a].intersects(rects[b])], page.label)
            for item in drawn:
                e = plan.elements.get(_global_id(item))
                if e is None or not relations.is_equipment(item):
                    continue
                self.assertEqual(storey_name[e.storey], page.label)
                # near its IFC position (relative to the first storey page; all share one origin)
                c = item.sceneBoundingRect().center()
                x = c.x() - page.origin.x()
                if abs(x - (4 * 25 + (e.x - plan.bounds()[0]) * scale)) > 300:
                    far += 1
        self.assertLess(far, 20)
        # pipes / ducts along their IFC runs; ports on the side the tool hinted (unless the symbol's
        # inlet / outlet slot decides)
        from open223Builder.app.scene.items import Connection, ConnectionPoint
        from open223Builder.app.layout.port_layout import _side, kind_of
        self.assertGreater(result.routed, 300)
        self.assertGreater(sum(1 for c in scene.items() if isinstance(c, Connection) and c.route_bends), 300)
        hinted = [cp for cp in scene.items() if isinstance(cp, ConnectionPoint) and getattr(cp, 'side_hint', None)]
        self.assertGreater(len(hinted), 500)
        self.assertFalse([cp for cp in hinted if kind_of(cp.type_uri) == 'B'
                          and _side((cp.relative_x, cp.relative_y)) != cp.side_hint])

    def test_floor_plan_without_routes(self):
        from open223Builder.app.dialogs import hvac_import
        from open223Builder.app.scene.items import Connection
        scene = new_scene()
        with contextlib.redirect_stdout(io.StringIO()):
            result = hvac_import.build_import(scene, hvac_import.read_preview(HG_IFC), layout="plan",
                                              route_runs=False)
        self.assertEqual(result.routed, 0)
        self.assertEqual(result.plan_pages, 4)

    def test_floor_plan_separate_networks(self):
        from open223Builder.app.dialogs import hvac_import
        from open223Builder.app.scene.items import Connection
        from open223Builder.app.scene.proxies import ProxyItem
        scene = new_scene()
        with contextlib.redirect_stdout(io.StringIO()):
            result = hvac_import.build_import(scene, hvac_import.read_preview(HG_IFC), layout="plan",
                                              separate_networks=True)
        self.assertIsNone(result.command)
        pages = scene.pages
        pages.refresh()
        labels = [p.label for p in pages.ordered()]
        self.assertEqual(labels, ["Basement Hydraulik – Air", "Basement Hydraulik – Hydraulics",
                                  "Ground – Air", "Ground – Hydraulics", "First Floor – Air",
                                  "First Floor – Hydraulics", "Roof – Air"])
        self.assertEqual(result.plan_pages, 7)
        self.assertGreater(result.proxies, 100)                  # rooms and DomainSpaces on both pages
        for page in pages.ordered():
            drawn = [c.type_uri.split('#')[-1] for c in scene.items()
                     if isinstance(c, Connection) and pages.drawn_view(c) is page]
            wrong = "Pipe" if page.label.endswith("Air") else "Duct"
            self.assertNotIn(wrong, drawn, page.label)
            homes = [i for i in pages.items_on(page) if not isinstance(i, ProxyItem)]
            self.assertTrue(homes or page.label.endswith("Hydraulics"), page.label)
        # radiators only on hydraulics pages
        for item in scene.items():
            if getattr(item, 'type_uri', '').endswith("#Radiator"):
                self.assertTrue(pages.page_of(item).label.endswith("Hydraulics"))
                self.assertFalse(pages.proxies_of(item))


def make_zone_ifc(path):
    """Small IFC4 file: storey with three spaces; zone A (spaces 1, 2), zone B (zone A + space 3), empty zone C."""
    import ifcopenshell
    import ifcopenshell.api.aggregate
    import ifcopenshell.api.root
    f = ifcopenshell.file(schema="IFC4")

    def entity(cls, gid, name, long_name=None):
        e = ifcopenshell.api.root.create_entity(f, ifc_class=cls, name=name)
        e.GlobalId = gid
        if long_name is not None:
            e.LongName = long_name
        return e

    def group(zone, objects):
        f.create_entity("IfcRelAssignsToGroup", GlobalId=ifcopenshell.guid.new(),
                        RelatedObjects=objects, RelatingGroup=zone)

    entity("IfcProject", "0Prj000000000000000002", "Zones")
    building = entity("IfcBuilding", "0Bld000000000000000001", "Building")
    storey = entity("IfcBuildingStorey", "0Sty000000000000000001", "Ground")
    spaces = [entity("IfcSpace", f"0Spc00000000000000000{i}", f"0.0{i}") for i in (1, 2, 3)]
    ifcopenshell.api.aggregate.assign_object(f, products=[storey], relating_object=building)
    ifcopenshell.api.aggregate.assign_object(f, products=spaces, relating_object=storey)
    zone_a = entity("IfcZone", "0Zon000000000000000001", "Z1", "Offices west")
    zone_b = entity("IfcZone", "0Zon000000000000000002", "Z2")
    zone_c = entity("IfcZone", "0Zon000000000000000003", "Z3")
    group(zone_a, spaces[:2])
    group(zone_b, [zone_a, spaces[2]])
    group(zone_c, [storey])                  # no IfcSpace: skipped
    f.write(path)


@unittest.skipUnless(IFC_TOOLS, "needs open223-ifc and ifcopenshell")
class ZoneTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        import tempfile
        from open223Builder.ifc import converter as ifc_hvac
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "zones.ifc")
            make_zone_ifc(path)
            cls.graph, cls.report = ifc_hvac.convert(path)

    @staticmethod
    def node(gid, suffix=""):
        from open223Builder.core.namespaces import BLDG
        return BLDG[gid + suffix]

    def ds(self, i):
        return self.node(f"0Spc00000000000000000{i}", "_HVAC")

    def test_zones(self):
        g = self.graph
        zone_a, zone_b = self.node("0Zon000000000000000001"), self.node("0Zon000000000000000002")
        self.assertEqual(set(g.subjects(RDF.type, S223.Zone)), {zone_a, zone_b})
        self.assertFalse(set(g.subjects(RDF.type, S223.System)))         # IfcZone is no s223:System
        self.assertEqual(set(g.objects(zone_a, S223.hasDomainSpace)), {self.ds(1), self.ds(2)})
        self.assertEqual(set(g.objects(zone_b, S223.hasDomainSpace)), {self.ds(1), self.ds(2), self.ds(3)})
        self.assertEqual(g.value(zone_a, S223.hasDomain), S223["Domain-HVAC"])
        self.assertEqual(str(g.value(zone_a, RDFS.label)), "Z1 Offices west")
        self.assertEqual(self.report.counts["zones"], 2)
        self.assertIn("1 IfcZone(s) without IfcSpace", " ".join(self.report.warnings))

    def test_import_and_left_out_rooms(self):
        from open223Builder.app.dialogs import hvac_import
        from open223Builder.app.scene.items import ZoneItem
        preview = hvac_import.preview_from_graph(self.graph, "zones.ifc")
        rooms = [self.node(f"0Spc00000000000000000{i}") for i in (1, 2)]
        drop = hvac_import.dependents(preview, rooms)
        self.assertIn(self.node("0Zon000000000000000001"), drop)         # all its rooms left out
        self.assertNotIn(self.node("0Zon000000000000000002"), drop)      # space 3 stays
        scene = new_scene()
        with contextlib.redirect_stdout(io.StringIO()):
            result = hvac_import.build_import(scene, preview, layout=False)
        scene.command_history.push(result.command)
        zones = {z.inst_uri: z for z in scene.items() if isinstance(z, ZoneItem)}
        self.assertEqual(len(zones), 2)
        self.assertEqual(len(zones[self.node("0Zon000000000000000002")].members), 3)
        saved = scene_to_graph(scene)
        self.assertEqual(len(set(saved.objects(self.node("0Zon000000000000000001"), S223.hasDomainSpace))), 2)
        with contextlib.redirect_stdout(io.StringIO()):     # a second import adds no zone twice
            again = hvac_import.build_import(scene, hvac_import.preview_from_graph(self.graph, "zones.ifc"),
                                             layout=False)
        scene.command_history.push(again.command)
        self.assertEqual(len([z for z in scene.items() if isinstance(z, ZoneItem)]), 2)


if __name__ == "__main__":
    unittest.main()
