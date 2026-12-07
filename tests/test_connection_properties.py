"""Properties on pipes/ducts (s223:hasProperty on a Connection): placement, save/load, undo."""
import contextlib
import io
import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import rdflib  # noqa: E402
from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtWidgets import QApplication, QGraphicsItem  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.core.namespaces import S223, VISU, RDF  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory, AddPropertyCommand, RemoveItemCommand  # noqa: E402
from open223Builder.app.scene.items import Connection, Selection, polyline_point, polyline_fraction  # noqa: E402
from open223Builder.app.panels.points import attach_point  # noqa: E402
from open223Builder.core.brick import read_point_list  # noqa: E402

BOPTEST = os.path.join(ROOT, "tests", "data", "boptest.ttl")
POINT_LIST = os.path.join(ROOT, "tests", "data", "pointlist_sample.ttl")


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def load(path=BOPTEST):
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    assert quiet(load_from_turtle, scene, path, remap_uris=False)
    return scene


def save_reload(graph):
    with tempfile.NamedTemporaryFile(suffix=".ttl", delete=False) as handle:
        tmp = handle.name
    try:
        graph.serialize(destination=tmp, format="turtle")
        return load(tmp)
    finally:
        os.remove(tmp)


def longest_connection(scene):
    def length(c):
        return sum(abs(b.x() - a.x()) + abs(b.y() - a.y()) for a, b in zip(c._points, c._points[1:]))
    return max((i for i in scene.items() if isinstance(i, Connection)), key=length)


PROP = {'property_type': S223.QuantifiableObservableProperty, 'identifier': 'V', 'label': 'flow',
        'position_x': 20, 'position_y': -20, 'anchor_t': 0.4}


class ConnectionPropertyTest(unittest.TestCase):

    def test_polyline_helpers(self):
        pts = [QPointF(0, 0), QPointF(100, 0), QPointF(100, 100)]
        self.assertEqual(polyline_point(pts, 0.25), QPointF(50, 0))
        self.assertEqual(polyline_point(pts, 0.75), QPointF(100, 50))
        self.assertAlmostEqual(polyline_fraction(pts, QPointF(110, 50)), 0.75)

    def test_save_load_round_trip(self):
        scene = load()
        conn = longest_connection(scene)
        scene.command_history.push(AddPropertyCommand(conn, dict(PROP)))
        prop = conn.properties[0]
        offset = conn.property_offset(prop)
        g = quiet(scene_to_graph, scene)
        self.assertIn((conn.inst_uri, S223.hasProperty, prop.inst_uri), g)
        anchor_t = prop.anchor_t                        # 0.4, snapped to the grid along the pipe
        self.assertAlmostEqual(anchor_t, 0.4, delta=0.1)
        self.assertAlmostEqual(float(g.value(prop.inst_uri, VISU.anchor)), anchor_t, places=5)

        reloaded = save_reload(g)
        conn2 = next(i for i in reloaded.items() if isinstance(i, Connection) and i.inst_uri == conn.inst_uri)
        self.assertEqual(len(conn2.properties), 1)
        prop2 = conn2.properties[0]
        self.assertAlmostEqual(prop2.anchor_t, anchor_t, places=5)
        self.assertEqual(conn2.property_offset(prop2), offset)
        self.assertEqual(prop2.label, "flow")

    def test_foreign_file_without_layout_is_not_dropped(self):
        """A property on a pipe from another tool (no visu triples) must survive load + save."""
        scene = load()
        g = quiet(scene_to_graph, scene)
        conn = next(g.subjects(RDF.type, S223.Pipe))
        p = rdflib.URIRef("http://example.org/building#pipeFlow")
        g.add((conn, S223.hasProperty, p))
        g.add((p, RDF.type, S223.QuantifiableObservableProperty))
        reloaded = save_reload(g)
        saved = quiet(scene_to_graph, reloaded)
        self.assertIn((conn, S223.hasProperty, p), saved)

    def test_follows_reroute_and_undo_with_connection(self):
        scene = load()
        conn = longest_connection(scene)
        scene.command_history.push(AddPropertyCommand(conn, dict(PROP)))
        prop = conn.properties[0]
        offset = conn.property_offset(prop)
        conn.set_routing(Connection.ROUTING_STRAIGHT)
        self.assertEqual(conn.property_offset(prop), offset)

        # deleting the equipment removes the pipe and its property; undo restores both
        equipment = conn.source.connectable
        scene.command_history.push(RemoveItemCommand(scene, Selection([equipment])))
        self.assertIsNone(prop.scene())
        g = quiet(scene_to_graph, scene)
        self.assertNotIn(prop.inst_uri, set(g.subjects()))
        scene.command_history.undo()
        self.assertIs(prop.scene(), scene)
        self.assertIs(prop.parentItem(), conn)
        self.assertIn(prop, conn.properties)

    def test_add_property_command_accepts_dialog_data(self):
        """Regression: 'Add Property' passed the dialog dict straight to add_property."""
        scene = load()
        conn = longest_connection(scene)
        equipment = conn.source.connectable
        before = len(equipment.properties)
        scene.command_history.push(AddPropertyCommand(equipment, dict(PROP)))
        self.assertEqual(len(equipment.properties), before + 1)
        scene.command_history.undo()
        self.assertEqual(len(equipment.properties), before)

    def test_point_dropped_on_pipe(self):
        scene = load()
        conn = longest_connection(scene)
        record = read_point_list(POINT_LIST)[0]
        drop = polyline_point(conn._points, 0.6)
        prop, reason = attach_point(scene, record, conn, drop)
        self.assertIsNotNone(prop, reason)
        self.assertIs(prop.parent_item, conn)
        self.assertAlmostEqual(prop.anchor_t, 0.6, delta=0.1)
        g = quiet(scene_to_graph, scene)
        self.assertIn((conn.inst_uri, S223.hasProperty, rdflib.URIRef(record.uri)), g)


class SnapAndLeaderTest(unittest.TestCase):

    def setUp(self):
        from open223Builder.app.scene.items import CanvasProperties
        self.cp = CanvasProperties
        self._snap, self._grid = CanvasProperties.enable_grid, CanvasProperties.grid_size
        CanvasProperties.enable_grid, CanvasProperties.grid_size = True, 25

    def tearDown(self):
        self.cp.enable_grid, self.cp.grid_size = self._snap, self._grid

    def test_snap_along_segments(self):
        from open223Builder.app.scene.items import snap_on_polyline
        pts = [QPointF(0, 7), QPointF(200, 7), QPointF(200, 207)]     # pipe off-grid in y (7)
        p = polyline_point(pts, snap_on_polyline(pts, QPointF(61, 20)))
        self.assertEqual((p.x(), p.y()), (50, 7))                      # x on grid, stays on the pipe
        p = polyline_point(pts, snap_on_polyline(pts, QPointF(190, 140)))
        self.assertEqual((p.x(), p.y()), (200, 150))

    def test_perpendicular_offset(self):
        from open223Builder.app.scene.items import perpendicular_offset, LEADER_MAX
        o = perpendicular_offset(QPointF(37, -32), QPointF(1, 0))      # horizontal pipe, tag above
        self.assertEqual((o.x(), o.y()), (0, -25))
        o = perpendicular_offset(QPointF(-80, 140), QPointF(0, 1))     # vertical pipe, tag left
        self.assertEqual((o.x(), o.y()), (-75, 0))
        o = perpendicular_offset(QPointF(0, 3), QPointF(1, 0))         # at least one grid step
        self.assertEqual((o.x(), o.y()), (0, 25))
        o = perpendicular_offset(QPointF(0, -900), QPointF(1, 0))      # at most LEADER_MAX
        self.assertEqual((o.x(), o.y()), (0, -LEADER_MAX))

    def test_tag_at_90_degrees_on_pipes_only(self):
        from open223Builder.app.scene.items import polyline_direction, LEADER_MAX
        scene = load()
        conn = longest_connection(scene)
        self.assertIn(conn.type_uri, (S223.Pipe, S223.Duct))
        scene.command_history.push(AddPropertyCommand(conn, dict(PROP)))
        prop = conn.properties[0]

        def along(c, p):
            d = polyline_direction(c._points, p.anchor_t)
            o = c.property_offset(p)
            return o.x() * d.x() + o.y() * d.y(), (o.x() ** 2 + o.y() ** 2) ** 0.5

        for proposed in (QPointF(-70, 33), QPointF(12, 90), QPointF(140, -5), QPointF(-400, 0)):
            prop.setPos(conn.anchor_point(prop.anchor_t) + proposed)
            parallel, length = along(conn, prop)
            self.assertAlmostEqual(parallel, 0, places=6)          # perpendicular to the pipe
            self.assertAlmostEqual(length % 25, 0, places=6)
            self.assertLessEqual(length, LEADER_MAX)
        conn.set_routing(Connection.ROUTING_STRAIGHT)              # re-route: still perpendicular
        self.assertAlmostEqual(along(conn, prop)[0], 0, places=6)

        # other connection classes (e.g. s223:Connection): free placement, no 90° rule
        conn.type_uri = S223.Connection
        anchor = conn.anchor_point(prop.anchor_t)
        prop.setPos(anchor + QPointF(50, 50))
        self.assertEqual(conn.property_offset(prop), QPointF(50, 50))



class DrawingOrderTest(unittest.TestCase):

    def test_layers(self):
        from open223Builder.app.scene.items import (
            PhysicalSpace, DomainSpace, ZoneItem, SystemItem, ConnectableItem)
        from open223Builder.app.scene import relations
        scene = load(os.path.join(ROOT, "tests", "data", "office_ahu.ttl"))
        relations.refresh_z_order(scene)

        def z(kind, extra=lambda i: True):
            return [i.zValue() for i in scene.items() if isinstance(i, kind) and extra(i)]
        spaces = z((PhysicalSpace, DomainSpace))
        systems = z(SystemItem, lambda i: not isinstance(i, ZoneItem))
        zones = z(ZoneItem)
        pipes = z(Connection)
        equipment = z(ConnectableItem, lambda i: not isinstance(i, DomainSpace))
        self.assertTrue(spaces and zones and pipes and equipment)
        self.assertLess(max(spaces), min(pipes))
        if systems:
            self.assertLess(max(systems), min(pipes))
        self.assertLess(max(pipes), min(zones))              # zone frames on top of pipes
        self.assertLess(max(zones), min(equipment))

    def test_pipe_ends(self):
        """Pipes stop at the edge of a port circle; at junctions they run into the node."""
        scene = load()
        for conn in (i for i in scene.items() if isinstance(i, Connection)):
            path = conn.path()
            start = QPointF(path.elementAt(0).x, path.elementAt(0).y)
            src = conn.source
            port = src.mapToScene(QPointF(src.pos_x, src.pos_y))
            if src.connectable.is_junction:
                center = src.connectable.mapToScene(src.connectable.boundingRect().center())
                self.assertEqual(start, center)
            else:
                dist = ((start.x() - port.x()) ** 2 + (start.y() - port.y()) ** 2) ** 0.5
                self.assertAlmostEqual(dist, src.default_size, places=3)


class LeaderAndJunctionTest(unittest.TestCase):

    def test_leaders_of_equipment_properties_sit_behind_the_symbol(self):
        from open223Builder.app.scene.items import ConnectableItem, DomainSpace, PropertyLeader
        scene = load()
        props = [p for i in scene.items() if isinstance(i, ConnectableItem) and not isinstance(i, DomainSpace)
                 for p in i.properties]
        self.assertTrue(props)
        for prop in props:
            leader = prop.leader
            self.assertIsInstance(leader, PropertyLeader)
            self.assertTrue(leader.flags() & QGraphicsItem.ItemStacksBehindParent)
            self.assertFalse(leader.boundingRect().isNull())
        # undone/removed property: its leader draws nothing
        prop = props[0]
        scene.command_history.push(RemoveItemCommand(scene, Selection([prop])))
        self.assertTrue(prop.leader.boundingRect().isNull())
        scene.command_history.undo()
        self.assertFalse(prop.leader.boundingRect().isNull())

    def test_junction_medium(self):
        from open223Builder.app.scene.items import ConnectableItem
        scene = load()
        junctions = [i for i in scene.items() if isinstance(i, ConnectableItem) and i.is_junction]
        self.assertTrue(junctions)
        j = junctions[0]
        self.assertIsNotNone(j.junction_medium())
        j.connection_points[0].medium = S223["Fluid-Air"]
        self.assertIsNone(j.junction_medium())          # mixed media: neutral junction

if __name__ == "__main__":
    unittest.main()
