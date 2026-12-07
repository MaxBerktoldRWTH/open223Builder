"""Reasoned graph (validation piggyback), SPARQL helpers and the query dock."""

import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import rdflib  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.core.validation import S223Validator, CONVENTIONS_PATH  # noqa: E402
from open223Builder.app.panels import query_panel  # noqa: E402

try:
    import shifty  # noqa: F401
    HAVE_SHIFTY = True
except ImportError:
    HAVE_SHIFTY = False

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLE = os.path.join(ROOT, "tests", "data", "office_ahu.ttl")
S223 = rdflib.Namespace("http://data.ashrae.org/standard223#")
VISU = "http://example.org/visualization#"


@unittest.skipUnless(HAVE_SHIFTY, "pyshifty not installed")
class ReasonedGraphTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.validator = S223Validator(extra_shapes=[CONVENTIONS_PATH])
        cls.model = rdflib.Graph().parse(EXAMPLE)
        cls.findings, _reports, cls.reasoned = cls.validator.validate_and_reason(cls.model)

    def test_findings_unchanged_by_reasoning(self):
        plain = self.validator.validate(self.model)
        self.assertEqual([(f.severity, str(f.focus_node), f.message, f.source) for f in plain],
                         [(f.severity, str(f.focus_node), f.message, f.source) for f in self.findings])

    def test_rules_add_triples_and_layout_is_gone(self):
        asserted = self.validator.strip_layout(self.model)
        self.assertGreater(len(self.reasoned), len(asserted))
        self.assertFalse(any(str(p).startswith(VISU) for p in self.reasoned.predicates()))
        # 223P rules derive connectedTo / cnx, which the builder never writes
        self.assertTrue(any(True for _ in self.reasoned.triples((None, S223.connectedTo, None))))
        self.assertFalse(any(True for _ in self.model.triples((None, S223.cnx, None))))
        self.assertTrue(any(True for _ in self.reasoned.triples((None, S223.cnx, None))))
        # the input graph is left untouched
        self.assertFalse(any(True for _ in self.model.triples((None, S223.connectedTo, None))))

    def test_class_hierarchy_allows_subclass_queries(self):
        columns, rows, truncated = query_panel.run_query(self.reasoned, query_panel.EXAMPLES[0][1])
        self.assertEqual(columns[0], "equipment")
        self.assertGreater(len(rows), 0)
        self.assertFalse(truncated)

    def test_reason_without_validation_matches(self):
        reasoned = self.validator.reason(self.model)
        self.assertEqual(set(reasoned), set(self.reasoned))

    def test_all_examples_run(self):
        for title, text in query_panel.EXAMPLES:
            with self.subTest(title):
                query_panel.run_query(self.reasoned, text)


class QueryHelperTest(unittest.TestCase):
    def setUp(self):
        self.graph = rdflib.Graph()
        self.graph.bind("s223", S223)
        for i in range(5):
            self.graph.add((rdflib.URIRef(f"http://example.org/building#e{i}"), rdflib.RDF.type, S223.Equipment))

    def test_select_ask_construct_and_limit(self):
        columns, rows, truncated = query_panel.run_query(self.graph, "SELECT ?e WHERE { ?e a s223:Equipment }",
                                                         max_rows=3)
        self.assertEqual((columns, len(rows), truncated), (["e"], 3, True))
        _, rows, _ = query_panel.run_query(self.graph, "ASK { ?e a s223:Equipment }")
        self.assertTrue(rows[0][0].toPython())
        columns, rows, _ = query_panel.run_query(self.graph, "CONSTRUCT { ?e a s223:Thing } WHERE { ?e a ?c }")
        self.assertEqual((columns, len(rows)), (["subject", "predicate", "object"], 5))

    def test_term_text(self):
        uri = S223.Equipment
        self.assertEqual(query_panel.term_text(uri, self.graph.namespace_manager), "s223:Equipment")
        self.assertEqual(query_panel.term_text(None), "")
        self.assertEqual(query_panel.term_text(rdflib.Literal(3)), "3")

    def test_panel_outdated_flag_and_query(self):
        panel = query_panel.QueryPanel()
        try:
            panel.set_model_token(1)
            panel.set_graph(self.graph, 1)
            self.assertFalse(panel.is_outdated())
            panel.set_model_token(2)
            self.assertTrue(panel.is_outdated())
            self.assertIn("outdated", panel.graph_label.text())
            panel.editor.setPlainText("SELECT ?e WHERE { ?e a s223:Equipment }")
            panel.run_query()
            deadline = 200
            while panel.table.topLevelItemCount() == 0 and deadline:
                APP.processEvents()
                panel._thread.wait(10)
                deadline -= 1
            self.assertEqual(panel.table.topLevelItemCount(), 5)
        finally:
            panel.shutdown()


if __name__ == "__main__":
    unittest.main()
