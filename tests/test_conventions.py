"""
IFC import spec F7, F8, F10: several shapes files, the bundled modeling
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

from open223Builder.core.namespaces import BLDG, FLOW, S223  # noqa: E402
from open223Builder.core import validation  # noqa: E402
from open223Builder.core import pipeline  # noqa: E402
from open223Builder.core.pipeline import (CHECKS, KnowledgeFile, core_pipeline, decode_files,  # noqa: E402
                                         encode_files, uses_all)
from open223Builder.core.validation import (CONVENTIONS_PATH, DEFAULT_SHAPES_PATH, MAIN_LABEL,  # noqa: E402
                                       S223Validator)

SAMPLE = os.path.join(ROOT, "tests", "data", "conventions_sample.ttl")
HVAC = os.path.join(ROOT, "tests", "data", "hvac_mapping_sample.ttl")
HAS_FLOW = os.path.isfile(validation.FLOW_PATH)     # ../open223-flow checked out (or $OPEN223_FLOW_DIR)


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

    def test_current_brick_classes(self):
        old = messages(self.findings, "hsp_old")
        self.assertTrue(any("brick:Zone_Air_Heating_Temperature_Setpoint -> brick:Heating_Zone_Air_Temperature_Setpoint"
                            in m for m in old), old)
        self.assertFalse(any("deprecated" in m for m in messages(self.findings, "hsp")))
        room = messages(self.findings, "room")
        # room setpoints: Min_ / Max_Air_Temperature_Setpoint; Heating_Zone_... (and the deprecated one) flagged
        self.assertTrue(any("hsp is brick:Heating_Zone_Air_Temperature_Setpoint" in m for m in room), room)
        self.assertFalse(any("hsp_min is" in m for m in room), room)

    def test_template_conventions_a1_to_a5(self):
        orphan = messages(self.findings, "orphan")
        self.assertTrue(any("no owner with s223:hasProperty" in m for m in orphan), orphan)
        self.assertTrue(any("without qudt:hasUnit" in m for m in orphan), orphan)
        self.assertTrue(any("observation location" in m for m in messages(self.findings, "sens")))   # A2
        # A3 (223P has a generic Info-level variant without the space exemption; only the convention is checked here)
        conv = lambda focus: [f.message for f in self.findings
                              if f.focus_node == BLDG[focus] and f.source == "Conventions"]
        self.assertTrue(any("actuatedByProperty" in m for m in conv("vc")))
        self.assertFalse(any("actuatedByProperty" in m for m in conv("hsp")))          # point of a space: exempt
        self.assertFalse(any("actuatedByProperty" in m for m in conv("pspeed")))
        self.assertTrue(any("belong to the room's DomainSpace" in m for m in messages(self.findings, "office")))
        self.assertTrue(any("pspeed is brick:Speed_Setpoint" in m for m in messages(self.findings, "p2")))  # A5

    def test_flow_direction(self):
        self.assertTrue(any("upstream connection" in m for m in messages(self.findings, "p")))

    def test_mapping_sample_is_connected(self):
        findings = self.validator.validate(rdflib.Graph().parse(HVAC))
        conv = [f for f in findings if f.source == "Conventions"]
        self.assertFalse([f for f in conv if "air handling unit" in f.message], conv)
        self.assertFalse([f for f in conv if "serve exactly one room" in f.message], conv)

    def test_disabled_source_is_skipped(self):
        validator = S223Validator(files=core_pipeline() + [KnowledgeFile(CONVENTIONS_PATH, uses={2: CHECKS},
                                                                         enabled=False)])
        findings = validator.validate(rdflib.Graph().parse(SAMPLE))
        self.assertTrue({f.source for f in findings} <= {MAIN_LABEL, validation.FLOW_LABEL})
        self.assertTrue(validator.last_passes[1].skipped)                      # nothing checks in pass 2


class HelpersTest(unittest.TestCase):

    @unittest.skipUnless(HAS_FLOW, "../open223-flow not checked out")
    def test_connectivity_inferred_by_shacl_rules(self):
        """223P rules give connectedTo / connected, open223-flow's flow.ttl gives flow:feeds (no Python inference)."""
        validator = S223Validator(extra_shapes=[CONVENTIONS_PATH])
        _findings, _reports, reasoned = validator.validate_and_reason(rdflib.Graph().parse(HVAC))
        self.assertIn((BLDG["158326"], S223.connectedTo, BLDG["238063_junction"]), reasoned)
        self.assertNotIn((BLDG["238063_junction"], S223.connectedTo, BLDG["158326"]), reasoned)
        self.assertIn((BLDG["238063_junction"], S223.connected, BLDG["158326"]), reasoned)
        self.assertIn((BLDG["158326"], FLOW.feeds, BLDG["238063_junction"]), reasoned)
        self.assertIn((BLDG["63301"], FLOW.feeds, BLDG["122_HVAC"]), reasoned)         # outlet -> bidirectional
        self.assertNotIn((BLDG["238063_junction"], FLOW.feeds, BLDG["158326"]), reasoned)

    @unittest.skipUnless(HAS_FLOW, "../open223-flow not checked out")
    def test_flow_rules_run_without_further_shapes(self):
        """The reasoned graph (query panel, export) holds flow:* even when nothing runs in pass 2."""
        _findings, _reports, reasoned = S223Validator().validate_and_reason(rdflib.Graph().parse(HVAC))
        self.assertIn((BLDG["158326"], FLOW.feeds, BLDG["238063_junction"]), reasoned)

    @unittest.skipUnless(HAS_FLOW, "../open223-flow not checked out")
    def test_flow_runs_in_pass_1(self):
        """Default: open223-flow runs with 223P in pass 1; pass 2 is skipped without shapes; flow.ttl results
        get its label; flow:* is in the inferences."""
        validator = S223Validator()
        findings, reports, _reasoned = validator.validate_and_reason(rdflib.Graph().parse(HVAC))
        self.assertIn(validation.FLOW_LABEL, reports)
        self.assertIn(validation.FLOW_LABEL, set(validator._bundles[1].shape_label.values()))
        self.assertTrue(all(f.source in (MAIN_LABEL, validation.FLOW_LABEL) for f in findings))
        first, second = validator.last_passes
        self.assertEqual(first.shapes, [MAIN_LABEL, validation.FLOW_LABEL])
        self.assertGreater(first.inferred, 0)
        self.assertEqual(first.findings, len(findings))
        self.assertTrue(second.skipped and second.seconds is None)
        inferred = validator.inferred_triples(rdflib.Graph().parse(HVAC))
        self.assertIn((BLDG["158326"], FLOW.feeds, BLDG["238063_junction"]), inferred)

    def test_pass_stats_with_further_shapes(self):
        """Pass 2 reports its data (model + inferences) and knowledge (223P hierarchy, flow, Brick / QUDT as used
        terms) with counts, matching the plan of describe_passes; used terms are a small part of Brick / QUDT."""
        validator = S223Validator(extra_shapes=[CONVENTIONS_PATH])
        validator.validate(rdflib.Graph().parse(SAMPLE))
        plan = validation.describe_passes(validator.files)
        first, second = validator.last_passes
        self.assertEqual(second.shapes, ["Conventions"])
        planned = [label for label, _n in plan[1].known if HAS_FLOW or not label.startswith(validation.FLOW_LABEL)]
        self.assertEqual(sorted(label for label, _n in second.known), sorted(planned))   # missing flow: left out
        self.assertEqual([label for label, _n in second.data], [validation.forwarded_label(2)])
        known = dict(second.known)
        self.assertGreater(known["223P (hierarchy)"], 100)
        used_qudt = dict(first.known)["QUDT (used terms)"]
        self.assertLess(used_qudt, len(pipeline.load_graph(pipeline.QUDT_PATH)) / 10)
        self.assertIsNotNone(second.seconds)
        self.assertIn("Pass 2 [Conventions]", validation.format_pass(second))

    def test_prepared_again_only_for_new_terms(self):
        """A pass is prepared again only when the used terms change (e.g. a new unit), not for other edits."""
        validator = S223Validator()
        model = rdflib.Graph().parse(HVAC)
        validator.validate(model)
        self.assertIsNotNone(validator.last_passes[0].prepare_seconds)          # first run: prepared
        model.add((BLDG["moved"], rdflib.RDFS.label, rdflib.Literal("x")))
        validator.validate(model)
        self.assertIsNone(validator.last_passes[0].prepare_seconds)             # same terms: reused
        model.add((BLDG["p_new"], rdflib.URIRef("http://qudt.org/schema/qudt/hasUnit"),
                   rdflib.URIRef("http://qudt.org/vocab/unit/KiloW-HR")))
        validator.validate(model)
        self.assertIsNotNone(validator.last_passes[0].prepare_seconds)          # new unit: prepared again

    def test_pass_turned_off_and_named(self):
        """A pass that is off is skipped completely (nothing runs, nothing inferred); names appear in the stats."""
        passes = [pipeline.PassSetting("223P"), pipeline.PassSetting("Conventions", enabled=False)]
        validator = S223Validator(files=core_pipeline() + [KnowledgeFile(CONVENTIONS_PATH, uses={2: CHECKS})],
                                  passes=passes)
        findings = validator.validate(rdflib.Graph().parse(SAMPLE))
        first, second = validator.last_passes
        self.assertEqual((first.name, second.name), ("Pass 1 · 223P", "Pass 2 · Conventions"))
        self.assertEqual(second.skipped, "turned off")
        self.assertFalse([f for f in findings if f.source == "Conventions"])
        self.assertNotIn("Conventions", validator.running_labels)
        self.assertEqual(pipeline.decode_passes(pipeline.encode_passes(passes)), passes)

    def test_three_passes(self):
        """Any number of passes: pass 3 sees what passes 1 and 2 inferred, but not their knowledge or data."""
        with tempfile.TemporaryDirectory() as folder:
            third = os.path.join(folder, "third.ttl")
            with open(third, "w", encoding="utf-8") as handle:
                handle.write("""@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix s223: <http://data.ashrae.org/standard223#> .
@prefix ex: <http://example.org/third#> .
ex:NoHierarchy a sh:NodeShape ; sh:targetNode s223:Pump ;
    sh:property [ sh:path <http://www.w3.org/2000/01/rdf-schema#subClassOf> ; sh:maxCount 0 ;
                  sh:message "hierarchy leaked into pass 3" ] .
""")
            files = [f for f in core_pipeline() if f.label != "Brick" and f.label != "QUDT"]
            validator = S223Validator(files=files + [KnowledgeFile(CONVENTIONS_PATH, uses={2: CHECKS}),
                                                     KnowledgeFile(third, uses={3: CHECKS})])
            findings = validator.validate(rdflib.Graph().parse(SAMPLE))
            self.assertEqual([p.name for p in validator.last_passes], ["Pass 1", "Pass 2", "Pass 3"])
            self.assertEqual(validator.last_passes[2].data[0][0], validation.forwarded_label(3))
            self.assertFalse([f for f in findings if f.source == "third"])          # pass-2 knowledge not forwarded

    def test_flow_files_referenced_in_open223_flow(self):
        """open223-flow's flow.ttl is used in place (../open223-flow or $OPEN223_FLOW_DIR), no copies."""
        self.assertEqual(os.path.abspath(validation.FLOW_PATH), os.path.join(validation.flow_dir(), "flow.ttl"))
        self.assertFalse(os.path.exists(os.path.join(ROOT, "open223Builder", "data", "flow.ttl")))
        self.assertFalse(os.path.exists(os.path.join(ROOT, "open223Builder", "data", "shapes", "flow_rules.ttl")))

    @unittest.skipUnless(HAS_FLOW, "../open223-flow not checked out")
    def test_flow_knowledge_without_shapes(self):
        """Knowledge 'everything' of flow.ttl: its terms (sub-properties) but none of its rules / checks."""
        vocab = pipeline.knowledge_of(KnowledgeFile(validation.FLOW_PATH), pipeline.KNOWN_ALL)
        self.assertIn((FLOW.feedsAir, rdflib.RDFS.subPropertyOf, FLOW.feeds), vocab)
        self.assertFalse(pipeline.has_shapes(vocab))

    def test_rows_can_be_switched_off(self):
        """open223-flow not checked -> no flow:*; Brick knowledge off -> no Brick classes in the hierarchy."""
        files = validation.apply_without(core_pipeline(), ["flow_rules", "brick"])
        validator = S223Validator(files=files)
        _findings, _reports, reasoned = validator.validate_and_reason(rdflib.Graph().parse(HVAC))
        self.assertFalse(any(p.startswith(str(FLOW)) for p in reasoned.predicates()))
        self.assertFalse(any(str(s).startswith("https://brickschema.org/schema/Brick#")
                             for s in validator._class_hierarchy().subjects()))

    def test_encode_decode(self):
        files = [KnowledgeFile(DEFAULT_SHAPES_PATH, uses={1: CHECKS, 2: pipeline.KNOWN_HIERARCHY}),
                 KnowledgeFile(CONVENTIONS_PATH, uses={3: CHECKS, 1: pipeline.DATA}, enabled=False, label="Conv",
                               color="#123456")]
        decoded = decode_files(encode_files(files))
        self.assertEqual([(f.path, f.uses, f.enabled, f.label, f.color) for f in decoded],
                         [(DEFAULT_SHAPES_PATH, {1: CHECKS, 2: pipeline.KNOWN_HIERARCHY}, True, "223P", ""),
                          (CONVENTIONS_PATH, {1: pipeline.DATA, 3: CHECKS}, False, "Conv", "#123456")])
        with tempfile.TemporaryDirectory() as folder:                       # project rows: relative paths
            model = os.path.join(folder, "m.ttl")
            book = os.path.join(folder, "books", "rows.ttl")
            values = encode_files([KnowledgeFile(book, uses={2: pipeline.DATA})], base=model)
            self.assertIn('"books/rows.ttl"', values[0])
            self.assertEqual(decode_files(values, base=model, project=True)[0].path, os.path.normpath(book))

    def test_intermediate_rows_converted(self):
        """Rows saved by the run / known / data / mode version become uses ("all" = every pass, min. 2)."""
        import json
        values = [json.dumps({"path": DEFAULT_SHAPES_PATH, "run": 1, "known": "2", "data": "", "mode": "hierarchy"}),
                  json.dumps({"path": str(pipeline.QUDT_PATH), "run": 0, "known": "all", "data": "", "mode": "all"}),
                  json.dumps({"path": CONVENTIONS_PATH, "run": 2, "known": "", "data": "1", "mode": "all"})]
        decoded = decode_files(values)
        self.assertEqual([f.uses for f in decoded],
                         [{1: CHECKS, 2: pipeline.KNOWN_HIERARCHY},
                          {1: pipeline.KNOWN_ALL, 2: pipeline.KNOWN_ALL},
                          {1: pipeline.DATA, 2: CHECKS}])

    def test_pass_count_and_labels(self):
        self.assertEqual(pipeline.pass_count([KnowledgeFile("a.ttl", uses={1: CHECKS}),
                                              KnowledgeFile("b.ttl", uses={4: pipeline.DATA})]), 4)
        self.assertEqual(pipeline.pass_count([KnowledgeFile("b.ttl", uses={3: CHECKS}, enabled=False)]), 1)
        self.assertEqual(pipeline.pass_count([KnowledgeFile("b.ttl", uses={3: CHECKS}, enabled=False)],
                                             enabled_only=False), 3)
        self.assertEqual(pipeline.running_labels([KnowledgeFile("x/b.ttl", uses={2: CHECKS}),
                                                  KnowledgeFile("x/a.ttl", uses={1: CHECKS})]), ["a", "b"])
        self.assertTrue(pipeline.has_shapes(pipeline.load_graph(CONVENTIONS_PATH)))
        self.assertFalse(pipeline.has_shapes(pipeline.load_graph(pipeline.QUDT_PATH)))     # QUDT index: no checks

    def test_knowledge_never_runs(self):
        """Knowledge = background: shape triples are stripped, class definitions stay; used terms keep the class
        tree above the used terms."""
        known = pipeline.knowledge_of(KnowledgeFile(DEFAULT_SHAPES_PATH), pipeline.KNOWN_ALL)
        self.assertFalse(pipeline.has_shapes(known))
        self.assertIn((S223.Radiator, rdflib.RDFS.subClassOf, None), known)
        used = pipeline.used_terms(known, pipeline.used_seed(known, {S223.Radiator}))
        self.assertIn((S223.Radiator, rdflib.RDFS.subClassOf, None), used)
        self.assertLess(len(used), len(known) / 10)

    def test_moved_bundled_files_are_relocated(self):
        """Settings saved before the move ontology/ -> data/ still point at the bundled files."""
        old = os.path.join(pipeline.paths.PACKAGE_DIR, "ontology")
        values = encode_files([KnowledgeFile(os.path.join(old, "223p.ttl"), uses={1: CHECKS}),
                               KnowledgeFile(os.path.join(old, "shapes", "conventions_223.ttl"), uses={2: CHECKS})])
        decoded = decode_files(values)
        self.assertEqual([(f.path, f.label) for f in decoded],
                         [(DEFAULT_SHAPES_PATH, MAIN_LABEL), (CONVENTIONS_PATH, "Conventions")])

    def test_legacy_settings_are_migrated(self):
        """Settings before 2026-12-11 (shapes list, ontologies, switched-off built-ins) -> rows; a REQ rules file
        saved in the 223P slot does not replace 223P."""
        folder = tempfile.mkdtemp()
        reqs = os.path.join(folder, "rules", "req.ttl")
        vocab = os.path.join(folder, "vocab.ttl")
        files = pipeline.from_legacy([{"path": reqs, "enabled": True, "color": "#123456"},
                                      {"path": CONVENTIONS_PATH, "enabled": False}],
                                     [{"path": vocab}], ["flow_rules", "qudt"])
        by_path = {f.path: f for f in files}
        self.assertEqual(by_path[DEFAULT_SHAPES_PATH].uses[1], CHECKS)
        self.assertEqual((by_path[reqs].uses, by_path[reqs].color), ({2: CHECKS}, "#123456"))
        self.assertFalse(by_path[CONVENTIONS_PATH].enabled)
        self.assertEqual(by_path[vocab].uses, {1: pipeline.KNOWN_ALL, 2: pipeline.KNOWN_ALL})
        self.assertNotIn(1, by_path[validation.FLOW_PATH].uses)
        self.assertEqual(by_path[pipeline.QUDT_PATH].uses, {1: pipeline.KNOWN_USED})

    def test_saved_pipeline_upgraded(self):
        """App rows of an older version: the defaults get the measured uses (QUDT rows merged into one, Brick keeps
        running where it ran), the user's own rows keep their converted uses."""
        mine = os.path.join(tempfile.mkdtemp(), "mine.ttl")
        old = [KnowledgeFile(DEFAULT_SHAPES_PATH, uses={1: CHECKS, 2: pipeline.KNOWN_HIERARCHY}),
               KnowledgeFile(pipeline.QUDT_PATH, label="QUDT (used terms)", uses={1: pipeline.KNOWN_USED}),
               KnowledgeFile(pipeline.QUDT_PATH, label="QUDT (for Brick)", uses={2: pipeline.KNOWN_ALL},
                             enabled=False),
               KnowledgeFile(pipeline.BRICK_PATH, uses={2: CHECKS}),
               KnowledgeFile(mine, uses={3: CHECKS})]
        new = pipeline.upgrade_pipeline(old, 2)
        by_path = {f.path: f for f in new}
        self.assertEqual(len([f for f in new if f.path == pipeline.QUDT_PATH]), 1)
        self.assertEqual((by_path[pipeline.QUDT_PATH].uses, by_path[pipeline.QUDT_PATH].label),
                         (uses_all(pipeline.KNOWN_USED), "QUDT"))
        self.assertEqual(by_path[pipeline.BRICK_PATH].uses, {1: pipeline.KNOWN_USED, 2: CHECKS})
        self.assertEqual(by_path[mine].uses, {3: CHECKS})
        self.assertEqual(pipeline.upgrade_pipeline(new, pipeline.PIPELINE_VERSION), new)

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
