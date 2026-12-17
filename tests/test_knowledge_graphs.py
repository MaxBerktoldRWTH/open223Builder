"""
Knowledge graphs (core/pipeline.py, core/validation.py, app/dialogs/knowledge_ui.py): shapes of a pass see its data
rows, their rules run together across files, findings outside the model carry a label and linked model nodes, rows
saved in the app settings or the project (visu:knowledgeFile), the Knowledge Graphs window.

Run from the project root:  python -m unittest tests.test_knowledge_graphs -v
"""
import contextlib
import io
import json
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

from open223Builder.core import pipeline, validation  # noqa: E402
from open223Builder.core.namespaces import BLDG  # noqa: E402
from open223Builder.core.pipeline import KnowledgeFile, ProjectPipeline, decode_files, encode_files  # noqa: E402
from open223Builder.core.validation import MAIN_LABEL, S223Validator  # noqa: E402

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

    def setUp(self):
        pipeline.MTIME_TTL = 0.0        # a DiagramApplication built by an earlier test module sets 5 s
        pipeline.forget_mtimes()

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
        problems = [f for f in findings if "Could not load data file" in f.message]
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
        files = [KnowledgeFile(CHECKS, uses={2: pipeline.CHECKS}, label="Room book", color="#1f8a70", enabled=False)]
        decoded = decode_files(encode_files(files))
        self.assertEqual([(f.path, f.label, f.color, f.enabled, f.uses) for f in decoded],
                         [(CHECKS, "Room book", "#1f8a70", False, {2: pipeline.CHECKS})])



class SettingsAndPathsTest(unittest.TestCase):

    def test_default_pipeline_and_req_offered_once(self):
        """Fresh settings: default pipeline incl. REQ vocabulary (data of pass 2) and REQ rules (pass 2, off).
        Removed by the user, REQ rules are not offered again; old settings are migrated once."""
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
                files = knowledge_ui.load_pipeline(settings)
                rules = [f for f in files if f.path == os.path.join(req, "rules", "req.ttl")]
                vocab = [f for f in files if f.path == os.path.join(req, "vocabulary", "req.ttl")]
                self.assertEqual([(f.uses, f.enabled, f.label) for f in rules],
                                 [({2: pipeline.CHECKS}, False, validation.REQ_SHAPES_LABEL)])
                self.assertEqual([f.uses for f in vocab], [pipeline.uses_all(pipeline.KNOWN_ALL)])
                knowledge_ui.save_pipeline(settings, [f for f in files if f not in rules])
                again = knowledge_ui.load_pipeline(settings)
                self.assertFalse([f for f in again if f.path == rules[0].path])     # removed stays removed

                legacy = QSettings(os.path.join(folder, "legacy.ini"), QSettings.IniFormat)
                legacy.setValue(knowledge_ui.LEGACY_SHAPES_KEY, [
                    json.dumps({"path": validation.DEFAULT_SHAPES_PATH, "enabled": True}),
                    json.dumps({"path": CHECKS, "enabled": True, "color": "#123456"})])
                migrated = knowledge_ui.load_pipeline(legacy)
                checks = [f for f in migrated if f.path == CHECKS]
                self.assertEqual([(f.uses, f.color) for f in checks], [({2: pipeline.CHECKS}, "#123456")])
                self.assertIsNotNone(legacy.value(knowledge_ui.PIPELINE_KEY))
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

    def test_project_rows_saved_with_the_model(self):
        """Project rows go into the model file (relative paths, visu:knowledgeFile) with the override flag; older
        files with visu:instanceFile are read as data of pass 2."""
        from open223Builder.app.window import DiagramScene, load_from_turtle, save_to_turtle
        from open223Builder.core.namespaces import VISU as V
        with tempfile.TemporaryDirectory() as folder:
            book = os.path.join(folder, "books", "roombook.ttl")
            os.makedirs(os.path.dirname(book))
            shutil.copy(ROWS, book)
            scene = DiagramScene()
            scene.project_pipeline = ProjectPipeline((KnowledgeFile(book, uses={2: pipeline.DATA}, project=True),
                                                      KnowledgeFile(CHECKS, uses={3: pipeline.CHECKS}, project=True)),
                                                     override=True, passes=(pipeline.PassSetting("A"),
                                                                            pipeline.PassSetting("", False)))
            path = os.path.join(folder, "model.ttl")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(save_to_turtle(scene, path))
            g = rdflib.Graph().parse(path)
            stored = sorted(str(o) for o in g.objects(V.canvas, V.knowledgeFile))
            self.assertTrue(any('"books/roombook.ttl"' in v for v in stored), stored)
            loaded = DiagramScene()
            with contextlib.redirect_stdout(io.StringIO()):
                load_from_turtle(loaded, path, remap_uris=False)
            project = loaded.loaded_project_pipeline
            self.assertTrue(project.override)
            self.assertEqual(list(project.passes), [pipeline.PassSetting("A"), pipeline.PassSetting("", False)])
            self.assertEqual(sorted((f.path, f.uses) for f in project.files),
                             sorted([(os.path.normpath(book), {2: pipeline.DATA}),
                                     (os.path.normpath(CHECKS), {3: pipeline.CHECKS})], key=lambda t: t[0]))

            g.remove((None, V.knowledgeFile, None))                       # older file: visu:instanceFile
            g.add((V.canvas, V.instanceFile, rdflib.Literal("books/roombook.ttl")))
            g.serialize(destination=path, format="turtle")
            with contextlib.redirect_stdout(io.StringIO()):
                load_from_turtle(loaded, path, remap_uris=False)
            self.assertEqual([(f.path, f.uses) for f in loaded.loaded_project_pipeline.files],
                             [(os.path.normpath(book), pipeline.uses_all(pipeline.DATA))])

    def test_dialog_values(self):
        """Matrix window: cells per pass, new files filled from their content, Checks greyed out without shapes,
        + Pass copies knowledge / data, removing a pass shifts the later ones."""
        from open223Builder.app.dialogs import knowledge_ui
        files = [KnowledgeFile(validation.DEFAULT_SHAPES_PATH, uses={1: pipeline.CHECKS}),
                 KnowledgeFile(CHECKS, uses={2: pipeline.CHECKS}, color="#123456"),
                 KnowledgeFile(VOCAB, uses=pipeline.uses_all(pipeline.KNOWN_ALL)),
                 KnowledgeFile(ROWS, uses={2: pipeline.DATA}, project=True)]
        dialog = knowledge_ui.KnowledgeGraphsDialog(files, model_path=os.path.join(DATA, "m.ttl"))
        table = dialog.table
        table.add_paths([LINK, CHECKS])          # CHECKS already listed
        table.tree.topLevelItem(3).setText(0, "Room book")
        values = dialog.values()
        self.assertEqual([os.path.basename(f.path) for f in values['files']],
                         ["223p.ttl", "rows_checks.ttl", "rows_vocab.ttl", "rows.ttl", "rows_link.ttl"])
        link = values['files'][4]
        self.assertEqual(link.uses, {2: pipeline.CHECKS})                # shapes file -> checks in the last pass
        self.assertTrue(link.color and link.color != "#123456")        # new file gets a palette colour
        self.assertEqual([(f.label, f.project) for f in values['files'] if f.path == ROWS], [("Room book", True)])
        self.assertIn("shapes", table.tree.topLevelItem(1).text(table.COL_STATUS))
        cell = lambda i, n: table.tree.itemWidget(table.tree.topLevelItem(i), table.col(n))
        checks_item = lambda i: cell(i, 1).model().item(knowledge_ui.USE_ORDER.index(pipeline.CHECKS))
        self.assertTrue(checks_item(1).isEnabled())                    # rows_checks: shapes -> can be checks
        self.assertFalse(checks_item(2).isEnabled())                   # rows_vocab: no shapes
        table.add_pass()
        files3 = dialog.values()['files']
        self.assertEqual(files3[2].uses, pipeline.uses_all(pipeline.KNOWN_ALL, 3))     # knowledge copied
        self.assertEqual(files3[1].uses, {2: pipeline.CHECKS})                         # checks not copied
        table.remove_pass(1)
        files2 = dialog.values()['files']
        self.assertEqual(files2[1].uses, {1: pipeline.CHECKS})                         # pass 2 -> pass 1
        self.assertIn("Pass 1", table.tree.headerItem().text(table.col(1)))
        table.rename_pass(1, "Checks")                                  # names and on / off per pass
        table.set_pass_enabled(2, False)
        self.assertEqual(dialog.values()['passes'], [pipeline.PassSetting("Checks"), pipeline.PassSetting("", False)])
        self.assertIn("Pass 1 · Checks", table.tree.headerItem().text(table.col(1)))
        self.assertIn("turned off", table.tree.headerItem().text(table.col(2)))
        table.tree.setCurrentItem(table.tree.topLevelItem(4))           # row order: rows_link up
        table.move_row(-1)
        self.assertEqual(os.path.basename(dialog.values()['files'][3].path), "rows_link.ttl")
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
        for path in (*shapes_files, validation.FLOW_PATH):    # req.ttl needs open223-flow (../open223-flow/flow.ttl)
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
