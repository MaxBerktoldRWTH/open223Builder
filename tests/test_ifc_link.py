"""
IFC references on equipment and connections (spec F3 of documentation/IFC_HVAC_IMPORT_SPEC.md):

* save/load of ConnectableItem/Connection.ifc_reference, dcterms:identifier → reference;
* `app/ifc_link.items_by_global_id` (used by *Edit → Find Element…*).

Run from the project root:  python -m unittest tests.test_ifc_link -v
"""
import contextlib
import io
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.core.namespaces import BLDG  # noqa: E402
from open223Builder.ifc import reference as ifcmod  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory  # noqa: E402
from open223Builder.app.scene import ifc_link  # noqa: E402

SAMPLE = os.path.join(ROOT, "tests", "data", "hvac_mapping_sample.ttl")


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def load(path):
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    assert quiet(load_from_turtle, scene, path, remap_uris=False)
    return scene


def by_uri(scene):
    return {getattr(i, 'inst_uri', None): i for i in scene.items() if getattr(i, 'inst_uri', None) is not None}


class ReferenceSaveLoadTest(unittest.TestCase):

    def test_identifier_becomes_reference_and_round_trips(self):
        scene = load(SAMPLE)
        pump = by_uri(scene)[BLDG["158326"]]
        self.assertIsNotNone(pump.ifc_reference)
        self.assertEqual(pump.ifc_reference.global_id, "2XyZ$abcdefghijklmnopq")
        saved = quiet(scene_to_graph, scene)
        self.assertEqual(ifcmod.read_ifc_reference(saved, BLDG["158326"]).global_id, "2XyZ$abcdefghijklmnopq")

    def test_items_by_global_id(self):
        scene = load(SAMPLE)
        pump = by_uri(scene)[BLDG["158326"]]
        self.assertIs(ifc_link.items_by_global_id(scene)["2XyZ$abcdefghijklmnopq"], pump)


if __name__ == "__main__":
    unittest.main()
