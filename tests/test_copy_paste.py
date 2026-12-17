"""
Copy/paste keeps composition (Canvas._copy_selected_items / _paste_items / _paste_relations):
interiors of copied equipment, contains / encloses / location among the copies, mapsTo, own
BACnet reference nodes. Template insertion gives reference nodes fresh IRIs.

Run from the project root:  python -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import types
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtWidgets import QApplication, QMainWindow  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import rdflib  # noqa: E402

from open223Builder.app.persistence import load_from_turtle  # noqa: E402
from open223Builder.app.scene import relations  # noqa: E402
from open223Builder.app.scene.canvas import Canvas  # noqa: E402
from open223Builder.app.scene.commands import AddItemCommand, CommandHistory  # noqa: E402
from open223Builder.app.scene.diagram_scene import DiagramScene  # noqa: E402
from open223Builder.app.scene.items import ConnectableItem, Connection, DomainSpace, PhysicalSpace  # noqa: E402
from open223Builder.core.namespaces import S223  # noqa: E402


def add(scene, item, pos):
    item.setPos(QPointF(*pos))
    scene.command_history.push(AddItemCommand(scene, item))
    return item


class CopyPasteCompositionTest(unittest.TestCase):

    def setUp(self):
        self.scene = DiagramScene()
        self.scene.command_history = CommandHistory()
        self.window = QMainWindow()              # status bar for the copy/paste messages
        self.canvas = Canvas(types.SimpleNamespace(update_properties=lambda s: None), scene=self.scene,
                             page=self.scene.pages.main)
        self.window.setCentralWidget(self.canvas)
        self.ahu = add(self.scene, ConnectableItem(S223.AirHandlingUnit), (500, 500))
        self.ahu.load_default_connection_points()
        self.fan = add(self.scene, ConnectableItem(S223.Fan), (200, 200))
        self.fan.load_default_connection_points()
        self.coil = add(self.scene, ConnectableItem(S223.HeatingCoil), (400, 200))
        self.coil.load_default_connection_points()
        out = next(cp for cp in self.fan.connection_points if cp.type_uri == S223.OutletConnectionPoint
                   and cp.medium == S223['Fluid-Air'])
        inlet = next(cp for cp in self.coil.connection_points if cp.type_uri == S223.InletConnectionPoint
                     and cp.medium == S223['Fluid-Air'])
        self.scene.addItem(Connection(source=out, target=inlet, type_uri=S223.Duct))
        command, _ = relations.move_into_command([self.fan, self.coil], self.ahu, self.scene)
        self.scene.command_history.push(command)

    def _copy_paste(self, items):
        self.scene.clearSelection()
        for item in items:
            item.setSelected(True)
        before = set(self.scene.items())
        self.canvas._copy_selected_items()
        self.canvas._paste_items()
        return [i for i in self.scene.items() if i not in before]

    def test_interior_is_copied_onto_the_copy_sheet(self):
        new = self._copy_paste([self.ahu])
        ahus = [i for i in new if isinstance(i, ConnectableItem) and i.type_uri == S223.AirHandlingUnit]
        self.assertEqual(len(ahus), 1)
        copy = ahus[0]
        inner = relations.children_of(copy, self.scene)
        self.assertEqual({i.type_uri for i in inner}, {S223.Fan, S223.HeatingCoil})
        sheets = self.scene.sheets
        for item in inner:
            self.assertIs(sheets.sheet_of(item), copy)
        self.assertEqual(sum(isinstance(i, Connection) for i in new), 1)
        self.assertCountEqual(relations.children_of(self.ahu, self.scene), [self.fan, self.coil])   # untouched (order free)
        self.scene.command_history.undo()
        self.assertTrue(all(i.scene() is None for i in new if i.parentItem() is None))

    def test_rooms_location_and_enclosed_domain_space(self):
        room = add(self.scene, PhysicalSpace(), (0, 2000))
        ds = add(self.scene, DomainSpace(), (100, 2100))
        self.scene.command_history.push(relations.set_container_command([ds], room, self.scene)[0])
        self.ahu.physical_location_uri = room.inst_uri
        new = self._copy_paste([room, ds])
        new_room = next(i for i in new if isinstance(i, PhysicalSpace))
        new_ds = next(i for i in new if isinstance(i, DomainSpace))
        self.assertEqual(relations.enclosing_rooms(new_ds, self.scene), [new_room])
        self.assertEqual(relations.enclosing_rooms(ds, self.scene), [room])
        new_ahu = next(i for i in self._copy_paste([self.ahu]) if isinstance(i, ConnectableItem)
                       and i.type_uri == S223.AirHandlingUnit)
        self.assertEqual(new_ahu.physical_location_uri, room.inst_uri)      # room not copied: kept


class TemplateReferenceNodeTest(unittest.TestCase):

    def test_inserted_reference_nodes_are_fresh(self):
        ttl = """
@prefix s223: <http://data.ashrae.org/standard223#> .
@prefix bldg: <http://example.org/building#> .
@prefix pts: <http://example.org/points#> .
bldg:fan a s223:Fan ; s223:hasProperty bldg:p .
bldg:p a s223:QuantifiableObservableProperty ; s223:hasExternalReference pts:ai1 .
pts:ai1 a s223:BACnetExternalReference .
"""
        with tempfile.NamedTemporaryFile("w", suffix=".ttl", delete=False) as f:
            f.write(ttl)
        try:
            scene = DiagramScene()
            scene.command_history = CommandHistory()
            for _ in range(2):
                self.assertTrue(load_from_turtle(scene, f.name, remap_uris=True))
        finally:
            os.remove(f.name)
        from open223Builder.app.persistence import scene_to_graph
        g = scene_to_graph(scene)
        nodes = set(g.objects(None, S223.hasExternalReference))
        self.assertEqual(len(nodes), 2)
        self.assertNotIn(rdflib.URIRef("http://example.org/points#ai1"), nodes)


if __name__ == "__main__":
    unittest.main()
