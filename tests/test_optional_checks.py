"""
Slow 223P checks that can be switched off (core/validation.py OPTIONAL_CHECKS: medium compatibility, closed world
s223 / QUDT) and the file-date cache of the pipeline (pipeline.MTIME_TTL).

Run from the project root:  python -m unittest tests.test_optional_checks -v
"""
import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import rdflib  # noqa: E402
from rdflib.namespace import SH  # noqa: E402

from open223Builder.core import pipeline, validation  # noqa: E402
from open223Builder.core.validation import OPTIONAL_CHECK_KEYS, S223Validator  # noqa: E402

# a connection point with water whose datapoint is about air (medium check) and an s223 relation the class does
# not define (closed world s223)
MODEL = """
@prefix s223: <http://data.ashrae.org/standard223#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix bldg: <http://example.org/building#> .
bldg:eq a s223:Equipment ; rdfs:label "Fan" ; s223:hasConnectionPoint bldg:cp .
bldg:cp a s223:InletConnectionPoint ; rdfs:label "in" ; s223:isConnectionPointOf bldg:eq ;
    s223:hasMedium s223:Fluid-Water ; s223:hasProperty bldg:t ; s223:encloses bldg:room .
bldg:t a s223:QuantifiableObservableProperty ; rdfs:label "T" ; s223:ofMedium s223:Fluid-Air .
bldg:room a s223:PhysicalSpace ; rdfs:label "Room" .
"""

MEDIUM = "is associated with `Property`"
CLOSED_WORLD = "is not defined for instance"


def model():
    return rdflib.Graph().parse(data=MODEL, format="turtle")


def messages(findings):
    return {(str(f.focus_node), f.message) for f in findings}


class OptionalChecksTest(unittest.TestCase):

    def test_shapes_are_found_in_223p(self):
        shapes, _nodes = validation._named_shapes(validation.load_graph(validation.DEFAULT_SHAPES_PATH), "t")
        self.assertEqual(len(validation.optional_check_nodes(shapes, "medium")), 4)
        self.assertEqual(validation.deactivate_checks(shapes, OPTIONAL_CHECK_KEYS), 6)
        self.assertEqual(len(set(shapes.subjects(SH.deactivated, None))), 6)
        # the cached file graph is not touched
        self.assertNotIn((None, SH.deactivated, None), validation.load_graph(validation.DEFAULT_SHAPES_PATH))

    def test_skipped_checks_drop_only_their_findings(self):
        v = S223Validator()
        full = messages(v.validate(model()))
        self.assertTrue(any(MEDIUM in m for _n, m in full), full)
        self.assertTrue(any(CLOSED_WORLD in m for _n, m in full), full)

        v.set_skipped_checks(OPTIONAL_CHECK_KEYS)
        fast = messages(v.validate(model()))
        self.assertLess(fast, full)
        self.assertTrue(all(MEDIUM in m or CLOSED_WORLD in m for _n, m in full - fast), full - fast)

        v.set_skipped_checks(["medium"])
        partly = messages(v.validate(model()))
        self.assertFalse(any(MEDIUM in m for _n, m in partly))
        self.assertTrue(any(CLOSED_WORLD in m for _n, m in partly))

        v.set_skipped_checks([])          # prepared again with every check
        self.assertEqual(messages(v.validate(model())), full)

    def test_unknown_keys_are_ignored(self):
        v = S223Validator(skipped_checks=["medium"])
        v.set_skipped_checks(["medium", "nonsense"])
        self.assertEqual(v.skipped_checks, frozenset({"medium"}))

    def test_cli_skip_check(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "m.ttl")
            model().serialize(path, format="turtle")
            import contextlib
            import io
            with contextlib.redirect_stdout(io.StringIO()) as out:
                validation.main([path, "--skip-check", *OPTIONAL_CHECK_KEYS])
            self.assertNotIn(MEDIUM, out.getvalue())
            self.assertNotIn(CLOSED_WORLD, out.getvalue())


class MtimeCacheTest(unittest.TestCase):

    def setUp(self):
        self.tearDown()                 # a DiagramApplication built by an earlier test module sets 5 s

    def tearDown(self):
        pipeline.MTIME_TTL = 0.0
        pipeline.forget_mtimes()

    def test_file_dates_reused_until_forgotten(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.ttl")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("")
            first = pipeline.mtime(path)
            later = time.time() + 50
            os.utime(path, (later, later))
            self.assertAlmostEqual(pipeline.mtime(path), later, places=3)         # default: always asks the disk

            pipeline.MTIME_TTL = 60.0
            self.assertAlmostEqual(pipeline.mtime(path), later, places=3)
            os.utime(path, (first, first))
            self.assertAlmostEqual(pipeline.mtime(path), later, places=3)         # reused
            pipeline.forget_mtimes()
            self.assertAlmostEqual(pipeline.mtime(path), first, places=3)


class DialogTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_checkboxes(self):
        from open223Builder.app.dialogs.shapes_ui import ValidationSettingsDialog
        dialog = ValidationSettingsDialog(["223P"], live=True, markers=True, show_info=False,
                                          skipped_checks=["medium"])
        self.assertEqual(set(dialog.checks), set(OPTIONAL_CHECK_KEYS))
        self.assertFalse(dialog.checks["medium"].isChecked())
        self.assertEqual(dialog.values()["skipped_checks"], ["medium"])
        dialog.checks["closed_world_qudt"].setChecked(False)
        dialog.checks["medium"].setChecked(True)
        self.assertEqual(dialog.values()["skipped_checks"], ["closed_world_qudt"])


if __name__ == "__main__":
    unittest.main()
