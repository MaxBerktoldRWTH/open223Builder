"""
Units missing from the bundled QUDT give one clear Warning instead of cryptic 223P violations
(qudt.unknown_terms, S223Validator._unknown_qudt_findings); defaults of the pipeline that a saved pipeline lacks
are appended once (pipeline.missing_defaults, e.g. the Brick row).

Run from the project root:  python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import rdflib  # noqa: E402

from open223Builder.core import qudt as qudtmod  # noqa: E402
from open223Builder.core.namespaces import QUDT  # noqa: E402
from open223Builder.core import pipeline  # noqa: E402
from open223Builder.core.validation import BRICK_PATH, S223Validator  # noqa: E402

UNIT = rdflib.Namespace("http://qudt.org/vocab/unit/")


class Settings(dict):
    def value(self, key, default=None, type=None):
        return self.get(key, default)

    def setValue(self, key, value):
        self[key] = value


class UnknownQUDTTest(unittest.TestCase):

    def test_unknown_terms(self):
        index = qudtmod.load_qudt_index()
        if index is None:
            self.skipTest("no QUDT files in data/qudt")
        model = rdflib.Graph()
        p = rdflib.URIRef("http://example.org/building#p")
        model.add((p, QUDT.hasUnit, UNIT["DEG_C"]))
        model.add((p, QUDT.hasUnit, UNIT["DEG_CELSIUS_TYPO"]))
        self.assertEqual(qudtmod.unknown_terms(model, index), {UNIT["DEG_CELSIUS_TYPO"]})
        self.assertEqual(qudtmod.unknown_terms(model, None), set())

    def test_one_warning_per_use(self):
        model = rdflib.Graph()
        p = rdflib.URIRef("http://example.org/building#p")
        model.add((p, QUDT.hasUnit, UNIT["NOPE"]))
        findings = S223Validator._unknown_qudt_findings(model, {UNIT["NOPE"]})
        self.assertEqual(len(findings), 1)
        self.assertEqual((findings[0].severity, findings[0].focus_node, findings[0].constraint),
                         ("Warning", p, "UnknownQUDTTerm"))


class DefaultsOfferTest(unittest.TestCase):

    def test_missing_default_offered_once(self):
        """A saved pipeline without the Brick row gets it once; removed again by the user, it stays removed."""
        files = [f for f in pipeline.default_pipeline() if f.path != BRICK_PATH]
        new, offered = pipeline.missing_defaults(files, [])
        brick = [f for f in new if f.path == BRICK_PATH]
        self.assertEqual(len(brick), 1)
        self.assertEqual((brick[0].uses, brick[0].label), (pipeline.uses_all(pipeline.KNOWN_USED), "Brick"))
        again, _ = pipeline.missing_defaults(files, offered)
        self.assertEqual(again, [])


if __name__ == "__main__":
    unittest.main()
