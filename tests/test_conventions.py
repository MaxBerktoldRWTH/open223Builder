"""
F7, F8, F10 of documentation/IFC_HVAC_IMPORT_SPEC.md: several shapes files, the bundled modeling
conventions (ontology/shapes/conventions_223.ttl) and the validation CLI.

Run from the project root:  python -m unittest tests.test_conventions -v
"""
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
from rdflib.namespace import SH  # noqa: E402

from open223Builder.core.namespaces import BLDG, S223  # noqa: E402
from open223Builder.core import validation  # noqa: E402
from open223Builder.core.validation import (CONVENTIONS_PATH, DEFAULT_SHAPES_PATH, MAIN_LABEL, S223Validator,  # noqa: E402
                                       ShapesSource, decode_sources, encode_sources, infer_connectivity)

SAMPLE = os.path.join(ROOT, "tests", "data", "conventions_sample.ttl")
HVAC = os.path.join(ROOT, "tests", "data", "hvac_mapping_sample.ttl")


def messages(findings, focus):
    return [f.message for f in findings if f.focus_node == BLDG[focus]]


class ConventionsTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.validator = S223Validator(extra_shapes=[CONVENTIONS_PATH])
        cls.findings = cls.validator.validate(rdflib.Graph().parse(SAMPLE))

    def test_sources_are_labelled(self):
        sources = {f.source for f in self.findings}
        self.assertIn(MAIN_LABEL, sources)
        self.assertIn("Conventions", sources)

    def test_duct_connectivity(self):
        self.assertTrue(any("supply at least one terminal unit" in m for m in messages(self.findings, "ahu")))
        self.assertTrue(any("serve exactly one room" in m for m in messages(self.findings, "tu")))

    def test_points_with_brick_subclasses(self):
        valve = messages(self.findings, "v")
        # Valve_Position_Command counts as Valve_Command (Brick hierarchy in the data graph)
        self.assertTrue(any("1 command(s), 0 position sensor(s)" in m for m in valve), valve)
        pump = messages(self.findings, "p")
        self.assertFalse(any("Start_Stop_Command" in m for m in pump))       # present
        self.assertTrue(any("Speed_Sensor" in m for m in pump))
        self.assertTrue(any("external reference" in m for m in messages(self.findings, "vc")))

    def test_flow_direction(self):
        self.assertTrue(any("upstream connection" in m for m in messages(self.findings, "p")))

    def test_mapping_sample_is_connected(self):
        findings = self.validator.validate(rdflib.Graph().parse(HVAC))
        conv = [f for f in findings if f.source == "Conventions"]
        self.assertFalse([f for f in conv if "air handling unit" in f.message], conv)
        self.assertFalse([f for f in conv if "serve exactly one room" in f.message], conv)

    def test_disabled_source_is_skipped(self):
        validator = S223Validator()
        validator.set_sources([ShapesSource(DEFAULT_SHAPES_PATH), ShapesSource(CONVENTIONS_PATH, enabled=False)])
        findings = validator.validate(rdflib.Graph().parse(SAMPLE))
        self.assertEqual({f.source for f in findings}, {MAIN_LABEL})


class HelpersTest(unittest.TestCase):

    def test_infer_connectivity(self):
        g = rdflib.Graph().parse(HVAC)
        inferred = set(infer_connectivity(g))
        self.assertIn((BLDG["158326"], S223.connectedTo, BLDG["238063_junction"]), inferred)
        self.assertNotIn((BLDG["238063_junction"], S223.connectedTo, BLDG["158326"]), inferred)
        self.assertIn((BLDG["63301"], S223.connectedTo, BLDG["122_HVAC"]), inferred)    # outlet -> bidirectional
        self.assertIn((BLDG["238063_junction"], S223.connected, BLDG["158326"]), inferred)

    def test_encode_decode(self):
        sources = [ShapesSource(DEFAULT_SHAPES_PATH), ShapesSource(CONVENTIONS_PATH, enabled=False)]
        decoded = decode_sources(encode_sources(sources))
        self.assertEqual([(s.path, s.enabled, s.label) for s in decoded],
                         [(DEFAULT_SHAPES_PATH, True, "223P"), (CONVENTIONS_PATH, False, "Conventions")])

    def test_moved_bundled_files_are_relocated(self):
        """Settings saved before the move ontology/ -> data/ still point at 223P (else REQ rules took its slot)."""
        old = os.path.join(validation.paths.PACKAGE_DIR, "ontology")
        req = os.path.join(tempfile.mkdtemp(), "requirements_223p.ttl")
        open(req, "w").close()
        values = encode_sources([ShapesSource(os.path.join(old, "223p.ttl")),
                                 ShapesSource(os.path.join(old, "shapes", "conventions_223.ttl")),
                                 ShapesSource(req, enabled=False)])
        decoded = decode_sources(values)
        self.assertEqual([(s.path, s.label) for s in decoded[:2]],
                         [(DEFAULT_SHAPES_PATH, MAIN_LABEL), (CONVENTIONS_PATH, "Conventions")])

    def test_req_rules_in_223p_slot_are_repaired(self):
        """Settings saved while 223P was missing start with a REQ rules file: 223P goes back in front."""
        from open223Builder.app.dialogs import shapes_ui

        class Settings(dict):
            def value(self, key, default=None, type=None):
                return self.get(key, default)

            def setValue(self, key, value):
                self[key] = value

        folder = tempfile.mkdtemp()
        link, reqs = os.path.join(folder, "link_223p.ttl"), os.path.join(folder, "requirements_223p.ttl")
        for path in (link, reqs):
            open(path, "w").close()
        settings = Settings({shapes_ui.KEY: encode_sources([ShapesSource(link), ShapesSource(reqs)])})
        sources = shapes_ui.load_sources(settings)
        self.assertEqual([s.path for s in sources], [DEFAULT_SHAPES_PATH, CONVENTIONS_PATH, link, reqs])
        self.assertEqual(sources[0].label, MAIN_LABEL)
        self.assertEqual(decode_sources(settings[shapes_ui.KEY])[0].path, DEFAULT_SHAPES_PATH)   # saved

    def test_cli_and_report(self):
        with tempfile.TemporaryDirectory() as folder:
            report = os.path.join(folder, "report.ttl")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                code = validation.main([SAMPLE, "--conventions", "--no-223p", "--report", report, "--quiet"])
            self.assertEqual(code, 1)                                   # violations -> exit code 1
            self.assertIn("Conventions", out.getvalue())
            g = rdflib.Graph().parse(report)
            results = list(g.subjects(SH.resultSeverity, None))
            self.assertTrue(results)
            self.assertTrue(all("Conventions" in str(g.value(r, rdflib.RDFS.comment)) for r in results))


if __name__ == "__main__":
    unittest.main()
