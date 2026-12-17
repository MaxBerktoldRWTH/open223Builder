"""Saving validation findings: core.validation.write_findings / findings_report (.ttl, .csv, .md)."""
import csv
import os
import tempfile
import unittest

import rdflib
from rdflib.namespace import SH

from open223Builder.core.namespaces import BLDG, S223
from open223Builder.core.validation import MAIN_LABEL, Finding, findings_report, write_findings


def _findings():
    return [
        Finding(severity="Violation", focus_node=BLDG["fan1"], message="needs an inlet | really",
                path=S223.hasConnectionPoint, constraint="MinCountConstraintComponent"),
        Finding(severity="Warning", focus_node=BLDG["p1"], message="unknown unit", value=rdflib.URIRef(
            "http://qudt.org/vocab/unit/FOO"), constraint="UnknownQUDTTerm", source="Conventions"),
    ]


class ValidationReportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def path(self, name):
        return os.path.join(self.tmp.name, name)

    def test_turtle_report_round_trips(self):
        write_findings(_findings(), self.path("r.ttl"))
        g = rdflib.Graph().parse(self.path("r.ttl"))
        report = next(g.subjects(rdflib.RDF.type, SH.ValidationReport))
        self.assertEqual(g.value(report, SH.conforms).toPython(), False)
        results = list(g.objects(report, SH.result))
        self.assertEqual(len(results), 2)
        self.assertEqual({g.value(r, SH.focusNode) for r in results}, {BLDG["fan1"], BLDG["p1"]})
        self.assertIn((None, SH.sourceConstraintComponent, SH.MinCountConstraintComponent), g)

    def test_conforms_without_violations(self):
        g = findings_report([f for f in _findings() if f.severity != "Violation"])
        self.assertIn((None, SH.conforms, rdflib.Literal(True)), g)

    def test_csv_and_markdown(self):
        write_findings(_findings(), self.path("r.csv"), element_name=lambda f: f"name-{f.focus_node.split('#')[-1]}")
        with open(self.path("r.csv"), encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[0][:3], ["Severity", "Source", "Element"])
        self.assertEqual(rows[1][:3], ["Violation", MAIN_LABEL, "name-fan1"])
        write_findings(_findings(), self.path("r.md"), title="model.ttl")
        text = open(self.path("r.md"), encoding="utf-8").read()
        self.assertIn("# Validation report – model.ttl", text)
        self.assertIn("needs an inlet \\| really", text)

    def test_unknown_extension(self):
        with self.assertRaises(ValueError):
            write_findings(_findings(), self.path("r.txt"))


if __name__ == "__main__":
    unittest.main()
