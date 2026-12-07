"""
Knowledge graphs (core/validation.py, app/dialogs/knowledge_ui.py): further shapes see ontologies + instance files, their
rules run together across files, findings outside the model carry a label and linked model nodes, colours per
shapes file, instance files saved per project (visu:instanceFile), the Knowledge Graphs window.

Run from the project root:  python -m unittest tests.test_knowledge_graphs -v
"""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import rdflib  # noqa: E402

from open223Builder.core import validation  # noqa: E402
from open223Builder.core.namespaces import BLDG, VISU  # noqa: E402
from open223Builder.core.validation import (INSTANCE, MAIN_LABEL, ONTOLOGY, S223Validator, ShapesSource,  # noqa: E402
                                       decode_sources, encode_sources)

DATA = os.path.join(ROOT, "tests", "data", "knowledge")
VOCAB = os.path.join(DATA, "rows_vocab.ttl")
ROWS = os.path.join(DATA, "rows.ttl")
LINK = os.path.join(DATA, "rows_link.ttl")
CHECKS = os.path.join(DATA, "rows_checks.ttl")
EX = rdflib.Namespace("http://example.org/kgtest#")

MODEL = """
@prefix s223: <http://data.ashrae.org/standard223#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix bldg: <http://example.org/building#> .
bldg:r1 a s223:PhysicalSpace ; rdfs:label "101" .
bldg:r2 a s223:PhysicalSpace ; rdfs:label "102" .
"""


def model():
    return rdflib.Graph().parse(data=MODEL, format="turtle")


def validator(shapes=(LINK, CHECKS), ontologies=(VOCAB,), instances=(ROWS,)):
    return S223Validator(extra_shapes=shapes, ontologies=ontologies, instances=instances)


class ValidatorTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.findings, _reports, cls.reasoned = validator()._validate(model(), reason=True)

    def of(self, source):
        return [f for f in self.findings if f.source == source]

    def test_rules_of_one_file_feed_the_checks_of_another(self):
        unmatched = [f for f in self.of("rows_checks") if "matches no room" in f.message]
        # row999 matches no room; row101 is linked by rows_link.ttl (subclass target via the ontology)
        self.assertEqual([f.focus_node for f in unmatched], [EX.row999])

    def test_outside_focus_has_label_and_linked_room(self):
        notes = {f.focus_node: f for f in self.of("rows_checks") if "no note" in f.message}
        self.assertEqual(set(notes), {EX.row101, EX.row999})
        self.assertEqual(notes[EX.row101].focus_label, "Row 101")
        self.assertEqual(notes[EX.row101].linked, (BLDG.r1,))
        self.assertEqual(notes[EX.row999].linked, ())

    def test_223p_sees_the_model_only(self):
        main = [f for f in self.findings if f.source == MAIN_LABEL]
        self.assertFalse([f for f in main if str(f.focus_node).startswith(str(EX))])

    def test_reasoned_graph_has_instances_and_rule_inferences(self):
        self.assertIn((BLDG.r1, EX.hasRow, EX.row101), self.reasoned)
        self.assertIn((EX.row999, EX.number, rdflib.Literal("999")), self.reasoned)

    def test_without_instances_nothing_is_checked(self):
        findings = validator(instances=()).validate(model())
        self.assertFalse([f for f in findings if f.source == "rows_checks"])

    def test_unreadable_file_becomes_a_warning(self):
        findings = validator(instances=(os.path.join(DATA, "missing.ttl"),)).validate(model())
        problems = [f for f in findings if "Could not load instance file" in f.message]
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0].severity, "Warning")

    def test_changed_files_are_reread(self):
        with tempfile.TemporaryDirectory() as folder:
            rows = os.path.join(folder, "rows.ttl")
            shutil.copy(ROWS, rows)
            v = validator(instances=(rows,))
            first = [f for f in v.validate(model()) if "matches no room" in f.message]
            self.assertEqual(len(first), 1)
            with open(rows, "a", encoding="utf-8") as handle:
                handle.write('\nex:row102 a ex:Row ; ex:number "102" .\n'
                             'ex:row777 a ex:Row ; ex:number "777" .\n')
            os.utime(rows, (time.time() + 5, time.time() + 5))
            second = [f for f in v.validate(model()) if "matches no room" in f.message]
            self.assertEqual({f.focus_node for f in second}, {EX.row999, EX.row777})

    def test_cli_options(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            with tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, "m.ttl")
                model().serialize(destination=path, format="turtle")
                code = validation.main([path, "--shapes", LINK, CHECKS, "--ontology", VOCAB,
                                        "--instances", ROWS, "--no-223p"])
        self.assertEqual(code, 1)
        self.assertIn("'Row 999': Row matches no room.", out.getvalue())


class EncodingTest(unittest.TestCase):

    def test_color_and_label_round_trip(self):
        sources = [ShapesSource(CHECKS, label="Room book", color="#1f8a70", enabled=False)]
        decoded = decode_sources(encode_sources(sources))
        self.assertEqual([(s.path, s.label, s.color, s.enabled) for s in decoded],
                         [(CHECKS, "Room book", "#1f8a70", False)])



class SettingsAndPathsTest(unittest.TestCase):

    def test_ontology_defaults_and_req_shapes_offered_once(self):
        from PySide6.QtCore import QSettings
        from open223Builder.app.dialogs import knowledge_ui
        with tempfile.TemporaryDirectory() as folder:
            req = os.path.join(folder, "REQ")
            for rel in validation.REQ_ONTOLOGIES + validation.REQ_SHAPES:
                os.makedirs(os.path.dirname(os.path.join(req, rel)), exist_ok=True)
                open(os.path.join(req, rel), "w").close()
            old = os.environ.get("REQ_DIR")
            os.environ["REQ_DIR"] = req
            try:
                settings = QSettings(os.path.join(folder, "s.ini"), QSettings.IniFormat)
                ontologies = knowledge_ui.load_ontologies(settings)
                self.assertEqual([os.path.basename(s.path) for s in ontologies], ["req.ttl"])
                shapes = knowledge_ui.offer_req_shapes(settings, [ShapesSource(validation.DEFAULT_SHAPES_PATH)])
                self.assertEqual([(os.path.basename(s.path), s.enabled) for s in shapes[1:]],
                                 [("link_223p.ttl", False), ("requirements_223p.ttl", False)])
                again = knowledge_ui.offer_req_shapes(settings, [ShapesSource(validation.DEFAULT_SHAPES_PATH)])
                self.assertEqual(len(again), 1)       # offered only once (the user may remove them)

                # older settings (flag only, req_rules.ttl offered and since removed from REQ): the stale entry
                # is dropped, only the new file is offered
                settings = QSettings(os.path.join(folder, "legacy.ini"), QSettings.IniFormat)
                settings.setValue(knowledge_ui.REQ_SHAPES_KEY, True)
                stale = ShapesSource(os.path.join(req, "rules", "req_rules.ttl"), enabled=True)
                shapes = knowledge_ui.offer_req_shapes(
                    settings, [ShapesSource(validation.DEFAULT_SHAPES_PATH), stale,
                               ShapesSource(os.path.join(req, "rules", "link_223p.ttl"), enabled=True)])
                self.assertEqual([(os.path.basename(s.path), s.enabled) for s in shapes[1:]],
                                 [("link_223p.ttl", True), ("requirements_223p.ttl", False)])
            finally:
                if old is None:
                    os.environ.pop("REQ_DIR", None)
                else:
                    os.environ["REQ_DIR"] = old

    def test_relative_instance_paths(self):
        from open223Builder.app.dialogs import knowledge_ui
        with tempfile.TemporaryDirectory() as folder:
            model_path = os.path.join(folder, "project", "model.ttl")
            book = os.path.join(folder, "books", "roombook.ttl")
            stored = knowledge_ui.relative_instance_path(book, model_path)
            self.assertEqual(stored, "../books/roombook.ttl")
            self.assertEqual(knowledge_ui.resolve_instance_path(stored, model_path), os.path.normpath(book))


class WindowTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_instance_files_saved_with_the_model(self):
        from open223Builder.app.window import DiagramScene, load_from_turtle, save_to_turtle
        with tempfile.TemporaryDirectory() as folder:
            book = os.path.join(folder, "books", "roombook.ttl")
            os.makedirs(os.path.dirname(book))
            shutil.copy(ROWS, book)
            scene = DiagramScene()
            scene.instance_files = [book]
            path = os.path.join(folder, "model.ttl")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(save_to_turtle(scene, path))
            stored = list(rdflib.Graph().parse(path).objects(VISU.canvas, VISU.instanceFile))
            self.assertEqual([str(o) for o in stored], ["books/roombook.ttl"])
            loaded = DiagramScene()
            with contextlib.redirect_stdout(io.StringIO()):
                load_from_turtle(loaded, path, remap_uris=False)
            self.assertEqual(loaded.loaded_instance_files, [os.path.normpath(book)])

    def test_dialog_values(self):
        from open223Builder.app.dialogs import knowledge_ui
        shapes = [ShapesSource(validation.DEFAULT_SHAPES_PATH), ShapesSource(CHECKS, color="#123456")]
        dialog = knowledge_ui.KnowledgeGraphsDialog(shapes, [ShapesSource(VOCAB, kind=ONTOLOGY)],
                                                    [ShapesSource(ROWS, kind=INSTANCE)])
        dialog.shapes.add_paths([LINK, CHECKS])          # CHECKS already listed
        dialog.instances.tree.topLevelItem(0).setText(0, "Room book")
        values = dialog.values()
        self.assertEqual([os.path.basename(s.path) for s in values['shapes']],
                         ["223p.ttl", "rows_checks.ttl", "rows_link.ttl"])
        self.assertEqual(values['shapes'][1].color, "#123456")
        self.assertTrue(values['shapes'][2].color)                   # new file gets a palette colour
        self.assertNotEqual(values['shapes'][2].color, "#123456")
        self.assertEqual([s.label for s in values['instances']], ["Room book"])
        # the built-in rows (223P, Brick, QUDT) are not returned as ontologies
        self.assertEqual([os.path.basename(s.path) for s in values['ontologies']], ["rows_vocab.ttl"])
        self.assertIn("shapes", dialog.shapes.tree.topLevelItem(1).text(2))     # status column
        dialog.deleteLater()


@unittest.skipUnless(validation.req_dir() and validation.req_files(validation.REQ_SHAPES),
                     "REQ project not found ($REQ_DIR or ../REQ)")
class ReqExampleTest(unittest.TestCase):
    """REQ's own example (tools/check_example.py 223p) through the builder's validator."""

    def test_same_findings_as_check_example(self):
        """Builder (Brick hierarchy, no rec_rooms.ttl) == plain pyshifty run of REQ's current files the way
        check_example.py does it (rec_rooms.ttl in the data graph)."""
        import shifty
        from rdflib.namespace import SH
        root = validation.req_dir()
        model_path = os.path.join(root, "examples", "models", "model_223p.ttl")
        book = os.path.join(root, "examples", "roombook_example.ttl")
        shapes_files = validation.req_files(validation.REQ_SHAPES)

        data = rdflib.Graph()
        for path in (model_path, book, *validation.req_files(("vocabulary/req.ttl", "vocabulary/rec_rooms.ttl"))):
            data.parse(path)
        shapes = rdflib.Graph()
        for path in shapes_files:
            shapes.parse(path)
        _ok, report, _text = shifty.PreparedValidator(shapes).validate(data)
        expected = sorted((str(report.value(r, SH.resultSeverity)).split("#")[-1], str(report.value(r, SH.focusNode)),
                           str(report.value(r, SH.resultMessage))) for r in report.subjects(SH.resultSeverity, None))

        v = S223Validator(extra_shapes=shapes_files, ontologies=validation.req_files(validation.REQ_ONTOLOGIES),
                          instances=[book])
        findings, _reports, reasoned = v._validate(rdflib.Graph().parse(model_path), reason=True)
        got = sorted((f.severity, str(f.focus_node), f.message) for f in findings if f.source != MAIN_LABEL)
        self.assertEqual(got, expected)
        self.assertTrue(any("matches no room" in m for _s, _f, m in got))
        req_ns = rdflib.Namespace("http://example.org/req#")
        self.assertEqual(len(set(reasoned.subject_objects(req_ns.hasRequirements))), 3)


if __name__ == "__main__":
    unittest.main()
