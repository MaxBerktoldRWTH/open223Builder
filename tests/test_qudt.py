"""
QUDT support of the validation (open223Builder/core/qudt.py).

Run from the project root:  python -m unittest tests.test_qudt -v
"""
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import rdflib  # noqa: E402

from open223Builder.core import qudt as qudtmod  # noqa: E402
from open223Builder.core.validation import S223Validator  # noqa: E402

VOCAB = """
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix qudt: <http://qudt.org/schema/qudt/> .
@prefix qkdv: <http://qudt.org/vocab/dimensionvector/> .
@prefix quantitykind: <http://qudt.org/vocab/quantitykind/> .
@prefix unit: <http://qudt.org/vocab/unit/> .
qudt:DerivedUnit rdfs:subClassOf qudt:Unit .
unit:K a qudt:Unit ; rdfs:label "Kelvin" ;
    qudt:hasDimensionVector qkdv:A0E0L0I0M0H1T0D0 ; qudt:hasQuantityKind quantitykind:Temperature .
unit:W a qudt:DerivedUnit ; qudt:hasDimensionVector qkdv:A0E0L2I0M1H0T-3D0 ;
    qudt:hasQuantityKind quantitykind:Power .
quantitykind:Temperature a qudt:QuantityKind ; qudt:hasDimensionVector qkdv:A0E0L0I0M0H1T0D0 .
quantitykind:Power a qudt:QuantityKind ; qudt:hasDimensionVector qkdv:A0E0L2I0M1H0T-3D0 .
"""

MODEL = """
@prefix s223: <http://data.ashrae.org/standard223#> .
@prefix qudt: <http://qudt.org/schema/qudt/> .
@prefix quantitykind: <http://qudt.org/vocab/quantitykind/> .
@prefix unit: <http://qudt.org/vocab/unit/> .
@prefix ex: <http://example.org/> .
ex:room a s223:DomainSpace ; s223:hasDomain s223:Domain-HVAC ; s223:hasProperty ex:T .
ex:T a s223:QuantifiableProperty ; qudt:hasUnit unit:K ; qudt:hasQuantityKind quantitykind:Temperature .
"""


def qudt_findings(findings):
    return [f for f in findings if f.severity == "Violation"
            and ("`Unit`" in f.message or "`QuantityKind`" in f.message)]


class QudtTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.vocab_dir = os.path.join(cls.tmp.name, "qudt")
        os.makedirs(cls.vocab_dir)
        with open(os.path.join(cls.vocab_dir, "vocab.ttl"), "w", encoding="utf-8") as f:
            f.write(VOCAB)
        cls.model = rdflib.Graph().parse(data=MODEL, format="turtle")

    @classmethod
    def tearDownClass(cls):
        qudtmod.load_qudt_index.cache_clear()
        cls.tmp.cleanup()

    def test_index_keeps_types_dimensions_and_hierarchy(self):
        index = qudtmod._build_index(qudtmod.qudt_files(self.vocab_dir))
        U, QK = rdflib.Namespace("http://qudt.org/vocab/unit/"), rdflib.Namespace("http://qudt.org/vocab/quantitykind/")
        self.assertIn((U.W, rdflib.RDF.type, qudtmod.QUDT.DerivedUnit), index)   # subclass of qudt:Unit
        self.assertIn((U.K, qudtmod.QUDT.hasQuantityKind, QK.Temperature), index)
        self.assertNotIn((U.K, rdflib.RDFS.label, rdflib.Literal("Kelvin")), index)  # labels are not needed

    def test_context_contains_only_referenced_terms(self):
        index = qudtmod._build_index(qudtmod.qudt_files(self.vocab_dir))
        context = qudtmod.context_for(self.model, index)
        subjects = {str(s) for s in context.subjects() if "vocab" in str(s)}
        self.assertEqual(subjects, {"http://qudt.org/vocab/unit/K", "http://qudt.org/vocab/quantitykind/Temperature"})

    def test_validation_without_and_with_qudt(self):
        without = S223Validator(qudt_dir=os.path.join(self.tmp.name, "missing"))
        self.assertEqual(len(qudt_findings(without.validate(self.model))), 2)
        with_qudt = S223Validator(qudt_dir=self.vocab_dir)
        self.assertEqual(qudt_findings(with_qudt.validate(self.model)), [])


if __name__ == "__main__":
    unittest.main()
