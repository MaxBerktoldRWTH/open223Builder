"""
SHACL validation of open223Builder models with a pipeline of passes (core/pipeline.py: knowledge files × passes).

Uses pyshifty (import name ``shifty``), a Rust-based SHACL engine that is roughly 30-80x faster than pyshacl on 223
models. This module has no Qt dependency so it can be used from scripts and tests as well.

Pass n = ONE prepared validator: the shapes of the rows with *checks* in pass n (rules run together, sh:order across
files) + the *knowledge* of pass n (shapes graph, shape triples stripped). It validates in place, with
graph_mode="union" (focus nodes from the data, evaluation on data ∪ shapes – that is how knowledge is seen), the
model + the inferences of the earlier passes + the *data* rows of pass n. Only the new triples (inferences) go on.
No triples are inferred in Python. Knowledge "used terms" is cut to what the model, data, inferences so far and the
pass's checks refer to (pipeline.used_seed / used_terms); a pass is prepared again only when that set of terms
changes (e.g. a new unit), otherwise the prepared validator is reused. Findings carry the label of the row whose
shape produced them (sh:sourceShape -> row; blank-node shapes renamed by `_named_shapes`). Edited in *Validate →
Knowledge Graphs…* (app/dialogs/knowledge_ui.py), default = `pipeline.default_pipeline()`. Slow 223P checks
(OPTIONAL_CHECKS: medium compatibility, closed world s223 / QUDT) can be switched off (`skipped_checks`,
`sh:deactivated` in the merged copy).

Measurements 2026-12-11 (see pipeline.py): 223P + open223-flow in one pass 4.1 s -> 3.3 s (nist-bdg1-1); knowledge
in the shapes graph = same findings as in the data, pass 2 2–8x faster; Brick + QUDT as used terms = same findings
as complete, ~800 instead of ~33,500 knowledge triples in pass 1, no slower than before.
"""

import logging
import os
import time
from dataclasses import dataclass, field, replace
from typing import Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote

import rdflib
from rdflib.collection import Collection
from rdflib.namespace import RDFS, SH

from open223Builder.core.namespaces import S223, to_label
from open223Builder.core import qudt as qudtmod
from open223Builder.core import pipeline
from open223Builder.core.pipeline import (  # noqa: F401  (re-exported for the app, tools and tests)
    BRICK_LABEL, BRICK_PATH, CHECKS, CONVENTIONS_LABEL, CONVENTIONS_PATH, DATA, DEFAULT_SHAPES_PATH, FLOW_LABEL,
    FLOW_PATH, KNOWLEDGE, KNOWN_ALL, KNOWN_HIERARCHY, KNOWN_USED, MAIN_LABEL, QUDT_PATH, REQ_ONTOLOGIES,
    REQ_REMOVED_SHAPES, REQ_SHAPES, REQ_SHAPES_LABEL, SHAPES_DIR, SHORT, USES, KnowledgeFile, core_pipeline,
    decode_files, default_pipeline, encode_files, flow_dir, label_for, load_graph, pass_count, relocate_bundled,
    req_dir, req_files, running_labels, uses_all)

log = logging.getLogger(__name__)

SEVERITY_ORDER = {"Violation": 0, "Warning": 1, "Info": 2}

# CLI --without: switch parts of the default rows off
WITHOUT_KEYS = ("flow_rules", "flow_vocab", "brick", "qudt")


@dataclass(frozen=True)
class OptionalCheck:
    """A slow 223P check that can be switched off (Validation Settings; QSettings `validation/skipped_checks`)."""
    key: str
    label: str
    description: str


# Measured 2026-12-11 (pyshifty 0.7, 223P pass): together ~55 % of the engine time, e.g. nist-bdg1-1 2.2 s -> 0.96 s,
# boptest 0.88 s -> 0.41 s, same findings on both models. Switched off by adding `sh:deactivated true` to the merged
# checks of a pass (deactivate_checks), so the standard file itself is never changed.
OPTIONAL_CHECKS = (
    OptionalCheck("medium", "Medium compatibility (s223:Concept)",
                  "hasMedium of an element vs. ofMedium of its datapoints (four SPARQL cases on every node)"),
    OptionalCheck("closed_world_223", "Closed world: s223 relations (ClosedWorld223Shape)",
                  "every s223 relation of a node must be defined for its class; mainly finds problems in "
                  "imported models"),
    OptionalCheck("closed_world_qudt", "Closed world: QUDT relations (ClosedWorldQUDTShape)",
                  "the same for qudt: relations"),
)
OPTIONAL_CHECK_KEYS = tuple(c.key for c in OPTIONAL_CHECKS)


def optional_check_nodes(graph: rdflib.Graph, key: str) -> set:
    """Shape nodes of an optional check in a (merged) shapes graph; empty when the graph does not have it."""
    if key == "medium":
        return {p for p in graph.objects(S223.Concept, SH.property) if (p, SH.path, S223.hasMedium) in graph}
    node = {"closed_world_223": S223.ClosedWorld223Shape, "closed_world_qudt": S223.ClosedWorldQUDTShape}.get(key)
    return {node} if node is not None and (node, None, None) in graph else set()


def deactivate_checks(graph: rdflib.Graph, keys: Iterable[str]) -> int:
    """Adds `sh:deactivated true` to the shapes of the optional checks `keys`; returns the number of shapes."""
    nodes = set()
    for key in keys:
        nodes |= optional_check_nodes(graph, key)
    for node in nodes:
        graph.add((node, SH.deactivated, rdflib.Literal(True)))
    return len(nodes)

# name of a focus node outside the model (first match wins); req:roomNumber names room-book rows
LABEL_PREDICATES = (rdflib.URIRef("http://example.org/req#roomNumber"), RDFS.label,
                    rdflib.URIRef("http://www.w3.org/2004/02/skos/core#prefLabel"))


@dataclass
class Finding:
    severity: str                       # "Violation", "Warning" or "Info"
    focus_node: rdflib.term.Node
    message: str
    path: Optional[rdflib.term.Node] = None
    value: Optional[rdflib.term.Node] = None
    constraint: Optional[str] = None
    source: str = MAIN_LABEL            # label of the row whose shape produced the finding
    focus_label: str = ""               # rdfs:label of a focus node outside the model (e.g. a room-book row)
    linked: Tuple = ()                  # model nodes pointing to such a focus node (e.g. the linked room)

    @property
    def path_label(self) -> str:
        return to_label(self.path) if isinstance(self.path, rdflib.URIRef) else ""


def describe_source(f: KnowledgeFile) -> dict:
    """Status of a knowledge file for the UI: {'ok', 'message', 'triples', 'shapes', 'rules', 'classes',
    'runnable', 'modified'}; runnable = it has shapes / rules (pipeline.has_shapes), else it cannot be checks."""
    info = {"ok": False, "message": "", "triples": 0, "shapes": 0, "rules": 0, "classes": 0, "runnable": False,
            "modified": pipeline.mtime(f.path)}
    if not os.path.exists(f.path):
        info["message"] = "File not found"
        return info
    try:
        graph = load_graph(f.path)
    except Exception as e:      # parse errors
        info["message"] = f"Cannot read: {_first_line(e)}"
        return info
    info["ok"] = True
    info["triples"] = len(graph)
    info["shapes"] = len(set(graph.subjects(rdflib.RDF.type, SH.NodeShape)) |
                         set(graph.subjects(rdflib.RDF.type, SH.PropertyShape)))
    info["rules"] = sum(1 for _ in graph.triples((None, SH.rule, None)))
    info["classes"] = len(set(graph.subjects(RDFS.subClassOf, None)))
    info["runnable"] = pipeline.has_shapes(graph)
    parts = [f"{info['shapes']:,} shapes"] if info["shapes"] else []
    parts += [f"{info['rules']:,} rules"] if info["rules"] else []
    parts += [f"{info['classes']:,} classes"] if info["classes"] and not parts else []
    info["message"] = ", ".join(parts) if parts else f"{info['triples']:,} triples"
    return info


def apply_without(files: List[KnowledgeFile], keys: Iterable[str]) -> List[KnowledgeFile]:
    """CLI --without on the default rows: flow_rules (open223-flow not checked), flow_vocab (its knowledge not
    used), brick (Brick knowledge not used), qudt (QUDT known in pass 1 only)."""
    keys, out = set(keys), []
    flow, brick, qudt = map(pipeline._norm, (FLOW_PATH, BRICK_PATH, QUDT_PATH))
    for f in files:
        f = replace(f, uses=dict(f.uses))
        if f.key == flow and "flow_rules" in keys:
            f.uses = {n: u for n, u in f.uses.items() if u != CHECKS}
        if f.key == flow and "flow_vocab" in keys:
            f.uses = {n: u for n, u in f.uses.items() if u not in KNOWLEDGE}
        if f.key == brick and "brick" in keys:
            f.uses = {n: u for n, u in f.uses.items() if u not in KNOWLEDGE}
        if f.key == qudt and "qudt" in keys:
            f.uses = {n: u for n, u in f.uses.items() if n == 1}
        out.append(f)
    return out


_SHAPE_VALUED = (SH.property, SH.node, SH.qualifiedValueShape, SH["not"])
_SHAPE_LISTS = (SH["or"], SH["and"], SH.xone)


def _named_shapes(graph: rdflib.Graph, index):
    """
    Copy of a shapes graph whose blank-node shapes (property shapes, nested shapes) get IRIs, so that the
    sh:sourceShape of a result in a merged run still says which row it came from. Paths and RDF lists stay
    blank nodes (an IRI there would change their meaning). Returns (graph, set of shape nodes).
    """
    shapes = set(graph.subjects(rdflib.RDF.type, SH.NodeShape)) | set(graph.subjects(rdflib.RDF.type, SH.PropertyShape))
    shapes |= set(graph.subjects(SH.path, None))
    for predicate in _SHAPE_VALUED:
        shapes |= set(graph.objects(None, predicate))
    for predicate in _SHAPE_LISTS:
        for head in graph.objects(None, predicate):
            shapes |= set(Collection(graph, head))
    rename = {b: rdflib.URIRef(f"urn:open223builder:shape:{index}:{b}") for b in shapes if isinstance(b, rdflib.BNode)}
    out = rdflib.Graph()
    for prefix, namespace in graph.namespaces():
        out.bind(prefix, namespace, override=False)
    for triple in graph:
        out.add(tuple(rename.get(term, term) for term in triple))
    return out, {rename.get(s, s) for s in shapes}


# --- passes -------------------------------------------------------------------------------------------------------

def pass_name(n: int) -> str:
    return f"Pass {n}"


def forwarded_label(n: int) -> str:
    """Data label of what pass n gets from the passes before."""
    if n == 1:
        return "Model (without layout)"
    return "Model + inferences of pass 1" if n == 2 else f"Model + inferences of passes 1–{n - 1}"


def use_label(f: KnowledgeFile, use: str) -> str:
    """'QUDT (used terms)' – label of a knowledge input in PassStats."""
    return f"{f.label} ({SHORT[use]})"


@dataclass
class PassStats:
    """One validation pass: what runs (checks labels), what it validates (data) and what it knows (knowledge) – and,
    after a run, how long it took and what it added. data / known = [(label, triples or None)]; describe_passes()
    gives the plan (counts None), S223Validator.last_passes the same with the numbers of the last run."""
    name: str                           # pipeline.pass_title: "Pass 2" or "Pass 2 · REQ"
    shapes: List[str]
    data: List[Tuple[str, Optional[int]]]
    known: List[Tuple[str, Optional[int]]] = field(default_factory=list)
    skipped: str = ""                   # reason when the pass does not run
    seconds: Optional[float] = None
    prepare_seconds: Optional[float] = None   # set when the pass had to be prepared (first run, new terms)
    inferred: Optional[int] = None      # triples the pass added (go on to the next pass)
    findings: Optional[int] = None
    number: int = 0                     # pass number (1, 2, …)


def describe_passes(files: Iterable[KnowledgeFile], passes: Iterable[pipeline.PassSetting] = ()) -> List[PassStats]:
    """The passes these rows and pass settings give (no numbers). Used by the Knowledge Graphs window."""
    files, passes = list(files), list(passes or [])
    out = []
    for n in range(1, max(pass_count(files), len(passes)) + 1):
        shapes = list(dict.fromkeys(f.label for f in files if f.runs_in(n)))
        data = [(forwarded_label(n), None)] + [(f.label, None) for f in files if f.use(n) == DATA]
        known = [(use_label(f, f.use(n)), None) for f in files if f.use(n) in KNOWLEDGE]
        skipped = "turned off" if not pipeline.pass_setting(passes, n).enabled else ("" if shapes else "no checks")
        out.append(PassStats(pipeline.pass_title(passes, n), shapes, data, known, skipped=skipped, number=n))
    return out


def format_pass(p: PassStats) -> str:
    """One line: 'Pass 1 [223P, open223-flow]: 0.41 s, 3,260 data + 802 knowledge triples, +812 inferred, 6 finding(s)'."""
    head = f"{p.name} [{', '.join(p.shapes) or '–'}]"
    if p.skipped or p.seconds is None:
        return f"{head}: {p.skipped or 'not run yet'}"
    data = sum(n or 0 for _label, n in p.data)
    known = sum(n or 0 for _label, n in p.known)
    prepared = f" (+{p.prepare_seconds:.2f} s prepare)" if p.prepare_seconds else ""
    return (f"{head}: {p.seconds:.2f} s{prepared}, {data:,} data + {known:,} knowledge triples, "
            f"+{p.inferred:,} inferred, {p.findings} finding(s)")


@dataclass
class _PassBundle:
    """One pass, model-independent part (S223Validator._bundle): merged checks, static knowledge, data rows."""
    key: tuple
    shapes: rdflib.Graph                # merged checks shapes (blank-node shapes renamed)
    shape_terms: frozenset              # IRIs of the checks (for used terms)
    shape_label: Dict                   # shape node -> row label
    labels: List[str]                   # labels of the rows that run (report per label)
    known: rdflib.Graph                 # hierarchy / everything knowledge
    known_parts: List[Tuple[str, int]]
    used_rows: List[Tuple[KnowledgeFile, rdflib.Graph]]   # used-terms rows + their source (shapes stripped)
    data: rdflib.Graph                  # data rows
    data_parts: List[Tuple[str, int]]
    problems: List[Finding]             # rows left out (unreadable / not preparable)
    fallback: str                       # label for results whose shape is unknown
    graphs: list = field(default_factory=list)   # [(row, (renamed graph, shape nodes))] of the checks
    n: int = 0                          # pass number
    prepared: object = None             # shifty.PreparedValidator for prepared_key
    prepared_key: tuple = None          # used-terms seeds the prepared validator was built with
    broken: bool = False                # the checks cannot be prepared together

    def label_of(self, report: rdflib.Graph):
        return lambda result: self.shape_label.get(report.value(result, SH.sourceShape), self.fallback)


def _first_line(error) -> str:
    """First line of an exception message (type name if the message is empty), max. 200 characters."""
    return (str(error).splitlines() or [type(error).__name__])[0][:200]


def _report_node(label: str) -> rdflib.URIRef:
    """Report subject per source label; quoted because labels may contain spaces."""
    return rdflib.URIRef("urn:open223builder:report:" + quote(label, safe=""))


def _split_report(report: rdflib.Graph, label_of, labels) -> Dict[str, rdflib.Graph]:
    """One sh:ValidationReport graph per source label from the report of a merged run (results + the blank
    nodes they use); labels without results get a conforming report."""
    out = {}
    for label in labels:
        g = out[label] = rdflib.Graph()
        g.add((_report_node(label), rdflib.RDF.type, SH.ValidationReport))
    for result in report.subjects(SH.resultSeverity, None):
        label = label_of(result)
        g = out.setdefault(label, rdflib.Graph())
        g.add((_report_node(label), SH.result, result))
        todo, seen = [result], set()
        while todo:
            node = todo.pop()
            if node in seen:
                continue
            seen.add(node)
            for _s, p, o in report.triples((node, None, None)):
                g.add((node, p, o))
                if isinstance(o, rdflib.BNode):
                    todo.append(o)
    for label, g in out.items():
        node = _report_node(label)
        g.add((node, rdflib.RDF.type, SH.ValidationReport))
        g.add((node, SH.conforms, rdflib.Literal((node, SH.result, None) not in g)))
    return out


class S223Validator:
    """
    Runs the pipeline `files` (list of pipeline.KnowledgeFile) on any number of graphs. Default (no `files`):
    pipeline.core_pipeline() with `shapes_path` as 223P, + `extra_shapes` (checks in pass 2), `ontologies`
    (knowledge "everything" in passes 1–2) and `instances` (data in passes 1–2).
    """

    def __init__(self, shapes_path: str = DEFAULT_SHAPES_PATH, qudt_dir: str = QUDT_PATH,
                 extra_shapes: Iterable[str] = (), ontologies: Iterable[str] = (), instances: Iterable[str] = (),
                 files: Optional[Iterable[KnowledgeFile]] = None,
                 passes: Optional[Iterable[pipeline.PassSetting]] = None,
                 skipped_checks: Iterable[str] = ()):
        if files is None:
            files = []
            for f in core_pipeline():
                if f.key == pipeline._norm(DEFAULT_SHAPES_PATH):
                    f = replace(f, path=shapes_path, label=MAIN_LABEL)
                elif f.key == pipeline._norm(QUDT_PATH):
                    f = replace(f, path=qudt_dir)
                files.append(f)
            files += [KnowledgeFile(p, uses={2: CHECKS}) for p in extra_shapes]
            files += [KnowledgeFile(p, uses=uses_all(KNOWN_ALL)) for p in ontologies]
            files += [KnowledgeFile(p, uses=uses_all(DATA), project=True) for p in instances]
        self.files: List[KnowledgeFile] = [replace(f, uses=dict(f.uses)) for f in files]
        self.passes: List[pipeline.PassSetting] = [replace(p) for p in passes or []]   # names, on / off
        self.skipped_checks: frozenset = frozenset(skipped_checks)    # OPTIONAL_CHECKS keys that are off
        self._bundles: Dict[int, _PassBundle] = {}
        self.last_passes: List[PassStats] = []   # numbers of the last run (Knowledge Graphs window, CLI)

    # --- rows ---------------------------------------------------------------------------------------------------

    def set_files(self, files: Iterable[KnowledgeFile], passes: Optional[Iterable[pipeline.PassSetting]] = None):
        """Replace the pipeline (copies the rows; prepared passes are rebuilt only where something changed) and – if
        given – the pass settings (names, on / off)."""
        self.files = [replace(f, uses=dict(f.uses)) for f in files]
        if passes is not None:
            self.passes = [replace(p) for p in passes]

    def set_skipped_checks(self, keys: Iterable[str]):
        """OPTIONAL_CHECKS keys to switch off (the passes are prepared again on the next run)."""
        self.skipped_checks = frozenset(k for k in keys if k in OPTIONAL_CHECK_KEYS)

    def pass_on(self, n: int) -> bool:
        return pipeline.pass_setting(self.passes, n).enabled

    @property
    def running_labels(self) -> List[str]:
        return running_labels(self._active_files())

    def _active_files(self) -> List[KnowledgeFile]:
        """Rows without the uses in passes that are turned off."""
        return [replace(f, uses={n: u for n, u in f.uses.items() if self.pass_on(n)}) for f in self.files]

    def source_colors(self) -> Dict[str, str]:
        """label -> colour of the rows that run as checks and have one."""
        return {f.label: f.color for f in self._active_files() if f.enabled and CHECKS in f.uses.values() and f.color}

    def _qudt_index(self) -> Optional[rdflib.Graph]:
        """Reduced QUDT index of the first enabled QUDT folder row (for the unknown-unit warning), or None."""
        for f in self.files:
            if f.enabled and f.uses and os.path.isdir(f.path) and pipeline._is_qudt_folder(f.path):
                try:
                    return load_graph(f.path)
                except Exception:
                    return None
        return None

    def _class_hierarchy(self) -> rdflib.Graph:
        """Hierarchy of every enabled row used as knowledge somewhere (e.g. for the RDF export)."""
        out = rdflib.Graph()
        for f in self.files:
            if f.enabled and any(u in KNOWLEDGE for u in f.uses.values()):
                try:
                    out += pipeline.knowledge_of(f, KNOWN_HIERARCHY)
                except Exception:
                    pass
        return out

    # --- preparation --------------------------------------------------------------------------------------------

    @staticmethod
    def _shifty():
        try:
            import shifty
        except ImportError as e:
            raise ImportError("Validation needs the 'pyshifty' package (pip install pyshifty[rdflib]).") from e
        return shifty

    @staticmethod
    def _file_problem(f: KnowledgeFile, error, what: str) -> Finding:
        reason = "file not found" if isinstance(error, FileNotFoundError) or not os.path.exists(f.path) \
            else _first_line(error)
        return Finding(severity="Warning", focus_node=rdflib.URIRef("file:///" + f.path.replace("\\", "/").lstrip("/")),
                       message=f"Could not load {what} '{f.label}': {reason}", source=f.label, focus_label=f.path)

    def _bundle(self, n: int) -> _PassBundle:
        """Pass n without the model-dependent part: merged checks (a file that cannot be read or prepared is left out
        and reported), hierarchy / everything knowledge, data rows, sources of the used-terms rows. Cached."""
        rows = [(f, f.use(n)) for f in self.files if f.use(n)]
        key = (tuple((f.key, use, f.label, pipeline.mtime(f.path)) for f, use in rows),
               tuple(sorted(self.skipped_checks)))
        cached = self._bundles.get(n)
        if cached is not None and cached.key == key:
            return cached
        problems, graphs = [], []
        for i, (f, use) in enumerate(rows):
            if use != CHECKS:
                continue
            try:
                graphs.append((f, _named_shapes(load_graph(f.path), f"{n}.{i}")))
            except Exception as e:
                problems.append(self._file_problem(f, e, "checks file"))
        known, known_parts, used_rows, data, data_parts = rdflib.Graph(), [], [], rdflib.Graph(), []
        for f, use in rows:
            if use == CHECKS:
                continue
            try:
                if use == DATA:
                    g = pipeline.data_of(f)
                    data += g
                    data_parts.append((f.label, len(g)))
                elif use == KNOWN_USED:
                    used_rows.append((f, pipeline.knowledge_of(f, use)))
                else:
                    g = pipeline.knowledge_of(f, use)
                    known += g
                    known_parts.append((use_label(f, use), len(g)))
            except Exception as e:
                problems.append(self._file_problem(f, e, "data file" if use == DATA else "knowledge file"))
        bundle = _PassBundle(key, rdflib.Graph(), frozenset(), {}, [], known, known_parts, used_rows, data, data_parts,
                             problems, MAIN_LABEL, graphs=graphs, n=n)
        self._set_checks(bundle, n, graphs, self.skipped_checks)
        self._bundles[n] = bundle
        return bundle

    @staticmethod
    def _set_checks(bundle: _PassBundle, n: int, graphs, skipped=()):
        """Merged shapes, labels and shape -> label map of the checks `graphs` of a pass; the optional checks in
        `skipped` are deactivated in the merged copy (the cached file graphs stay untouched)."""
        bundle.shapes, bundle.shape_label = rdflib.Graph(), {}
        for f, (renamed, nodes) in graphs:
            bundle.shapes += renamed
            for node in nodes:
                bundle.shape_label[node] = f.label
        deactivate_checks(bundle.shapes, skipped)
        bundle.shape_terms = frozenset(pipeline.iris_of(bundle.shapes))
        bundle.labels = list(dict.fromkeys(f.label for f, _ in graphs))
        bundle.fallback = bundle.labels[0] if len(bundle.labels) == 1 else (pass_name(n) if bundle.labels else MAIN_LABEL)

    def _usable_checks(self, graphs, problems, first_error):
        """After a failed merge: the checks graphs that prepare alone (the others are reported).
        Returns ([(row, (graph, nodes))], broken)."""
        shifty = self._shifty()
        used = []
        for f, item in graphs:
            try:
                shifty.PreparedValidator(item[0])
                used.append((f, item))
            except Exception as e:
                problems.append(self._file_problem(f, e, "checks file"))
        if len(used) == len(graphs):
            problems.append(Finding(severity="Warning", focus_node=rdflib.URIRef("urn:open223builder:pipeline"),
                                    message=f"Could not prepare the checks of a pass together: {_first_line(first_error)}",
                                    source="Pipeline"))
            return [], True
        return used, False

    def _prepared_for(self, bundle: _PassBundle, terms) -> Tuple[object, List[Tuple[str, int]], rdflib.Graph, float]:
        """Prepared validator of a pass for these terms: checks + static knowledge + used-terms extracts. Prepared
        again only when the used-terms seeds change. Returns (prepared, used parts, used knowledge, prepare seconds)."""
        seeds = tuple(pipeline.used_seed(source, terms) for _f, source in bundle.used_rows)
        extracts = [pipeline.used_terms(source, seed) for (_f, source), seed in zip(bundle.used_rows, seeds)]
        parts = [(use_label(f, KNOWN_USED), len(g)) for (f, _s), g in zip(bundle.used_rows, extracts)]
        used = rdflib.Graph()
        for g in extracts:
            used += g
        if bundle.prepared_key == seeds and (bundle.prepared is not None or bundle.broken):
            return bundle.prepared, parts, used, 0.0
        start = time.perf_counter()

        def build():
            shapes = rdflib.Graph()
            shapes += bundle.shapes
            shapes += bundle.known
            shapes += used
            return self._shifty().PreparedValidator(shapes)

        try:
            bundle.prepared = build()
        except Exception as e:            # a broken checks file: leave it out (reported), keep the others
            graphs, bundle.broken = self._usable_checks(bundle.graphs, bundle.problems, e)
            self._set_checks(bundle, bundle.n, graphs, self.skipped_checks)
            bundle.prepared = build() if graphs and not bundle.broken else None
        bundle.prepared_key = seeds
        return bundle.prepared, parts, used, time.perf_counter() - start

    def _prepare(self):
        """Prepare every pass for an empty model (warm-up before the first run)."""
        for n in range(1, pass_count(self.files) + 1):
            if not self.pass_on(n):
                continue
            bundle = self._bundle(n)
            if bundle.labels:
                self._prepared_for(bundle, bundle.shape_terms | pipeline.iris_of(bundle.data))

    # --- running ------------------------------------------------------------------------------------------------

    @staticmethod
    def strip_layout(graph: rdflib.Graph) -> rdflib.Graph:
        """Return a copy of the graph without the VISU layout triples."""
        from open223Builder.core.namespaces import VISU
        model = rdflib.Graph()
        visu_ns = str(VISU)
        for s, p, o in graph:
            if not str(p).startswith(visu_ns):
                model.add((s, p, o))
        return model

    def validate(self, graph: rdflib.Graph) -> List[Finding]:
        findings, _ = self.validate_with_reports(graph)
        return findings

    def validate_with_reports(self, graph: rdflib.Graph):
        """Findings of all passes + {row label: sh:ValidationReport graph}."""
        findings, reports, _reasoned, _inferred = self._run(graph, reason=False)
        return findings, reports

    def validate_and_reason(self, graph: rdflib.Graph):
        """Like validate_with_reports, but also returns the reasoned graph: model (without layout) + every triple
        the passes inferred + the data and knowledge of all passes."""
        findings, reports, reasoned, _inferred = self._run(graph, reason=True)
        return findings, reports, reasoned

    def _validate(self, graph: rdflib.Graph, reason: bool):
        findings, reports, reasoned, _inferred = self._run(graph, reason)
        return findings, reports, reasoned

    def inferred_triples(self, graph: rdflib.Graph) -> rdflib.Graph:
        """Only what the rules of all passes derive from `graph` (no model, no data, no knowledge)."""
        return self._run(graph, reason=False)[3]

    def reason(self, graph: rdflib.Graph) -> rdflib.Graph:
        """Reasoned graph only (see validate_and_reason)."""
        return self._run(graph, reason=True)[2]

    def _run(self, graph: rdflib.Graph, reason: bool):
        """All passes in order; returns (findings, reports, reasoned graph or None, inferred triples)."""
        forwarded = self.strip_layout(graph)            # model + inferences so far (starts as the model: one copy)
        for prefix, namespace in graph.namespaces():
            forwarded.bind(prefix, namespace, override=False)
        inferred = rdflib.Graph()                       # collected per pass (no model diff at the end)
        knowledge = rdflib.Graph() if reason else None  # data + knowledge of all passes (reasoned graph)
        model_subjects = set(forwarded.subjects())
        unknown = qudtmod.unknown_terms(forwarded, self._qudt_index())
        unknown_findings = self._unknown_qudt_findings(forwarded, unknown)   # before the passes add inferences
        findings, reports, passes = [], {}, []
        for n in range(1, pass_count(self.files) + 1):
            if not self.pass_on(n):
                passes.append(PassStats(pipeline.pass_title(self.passes, n), [], [], skipped="turned off", number=n))
                continue
            bundle = self._bundle(n)
            findings.extend(p for p in bundle.problems if p not in findings)   # a broken file: one warning, not one per pass
            stats = PassStats(pipeline.pass_title(self.passes, n), list(bundle.labels),
                              [(forwarded_label(n), len(forwarded))] + list(bundle.data_parts), number=n)
            if bundle.labels:
                terms = pipeline.iris_of(forwarded, bundle.data) | bundle.shape_terms
                prepared, used_parts, used, prepare_seconds = self._prepared_for(bundle, terms)
            if not bundle.labels or prepared is None:
                stats.known = list(bundle.known_parts) + [(use_label(f, KNOWN_USED), None) for f, _ in bundle.used_rows]
                stats.skipped = "could not be prepared (see the findings)" if bundle.broken else "no checks"
                if knowledge is not None:
                    knowledge += bundle.data
                    knowledge += bundle.known
                passes.append(stats)
                continue
            stats.known = list(bundle.known_parts) + used_parts
            data = rdflib.Graph()
            data += forwarded
            data += bundle.data
            before = set(data)
            start = time.perf_counter()
            _conforms, report, _text = prepared.validate(data, graph_mode="union", in_place=True)
            new = [t for t in data if t not in before]
            for t in new:
                forwarded.add(t)
                inferred.add(t)
            if knowledge is not None:
                knowledge += bundle.data
                knowledge += bundle.known
                knowledge += used
            label_of = bundle.label_of(report)
            pass_findings = [f for f in self._findings_of(report, label_of) if f.value not in unknown]
            for finding in pass_findings:
                self._describe_outside(finding, data, model_subjects)
            findings.extend(pass_findings)
            reports.update(_split_report(report, label_of, bundle.labels))
            stats.seconds, stats.inferred, stats.findings = time.perf_counter() - start, len(new), len(pass_findings)
            stats.prepare_seconds = prepare_seconds or None
            passes.append(stats)
        findings.extend(unknown_findings)
        if passes and unknown_findings:
            passes[0].findings = (passes[0].findings or 0) + len(unknown_findings)
        self.last_passes = passes
        reasoned = None
        if reason:
            reasoned = forwarded
            reasoned += knowledge
        findings.sort(key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), str(f.focus_node), f.message))
        return findings, reports, reasoned, inferred

    @staticmethod
    def _findings_of(report: rdflib.Graph, label_of) -> List[Finding]:
        out = []
        for result in report.subjects(SH.resultSeverity, None):
            constraint = report.value(result, SH.sourceConstraintComponent)
            out.append(Finding(
                severity=str(report.value(result, SH.resultSeverity)).split("#")[-1],
                focus_node=report.value(result, SH.focusNode),
                message=str(report.value(result, SH.resultMessage) or ""),
                path=report.value(result, SH.resultPath),
                value=report.value(result, SH.value),
                constraint=str(constraint).split("#")[-1] if constraint else None,
                source=label_of(result),
            ))
        return out

    @staticmethod
    def _unknown_qudt_findings(model: rdflib.Graph, unknown) -> List[Finding]:
        """One clear Warning per use of a unit / quantity kind that the QUDT row does not define (misspelt, or
        newer than data/qudt). The sh:class / dimension findings for such a value are dropped in _run – they only
        repeat this with a less helpful message."""
        out = []
        for predicate in qudtmod.REFERENCES:
            for subject, term in model.subject_objects(predicate):
                if term in unknown:
                    out.append(Finding(
                        severity="Warning", focus_node=subject, path=predicate, value=term, source=MAIN_LABEL,
                        constraint="UnknownQUDTTerm",
                        message=f"{to_label(term)} is not defined in the bundled QUDT files (data/qudt): "
                                f"check the spelling or choose another unit / quantity kind."))
        return out

    @staticmethod
    def _describe_outside(finding: Finding, data: rdflib.Graph, model_subjects):
        """A focus node outside the model (e.g. a room-book row): its label and the model nodes linked to it."""
        node = finding.focus_node
        if node is None or node in model_subjects:
            return
        label = None
        for predicate in LABEL_PREDICATES:
            label = data.value(node, predicate)
            if label is not None:
                break
        finding.focus_label = str(label) if label is not None else ""
        finding.linked = tuple(sorted({s for s in data.subjects(None, node) if s in model_subjects}, key=str))


def merged_report(reports) -> rdflib.Graph:
    """One sh:ValidationReport graph with all results; each result gets rdfs:comment = source label."""
    from rdflib import RDFS, Literal
    out = rdflib.Graph()
    out.bind("sh", SH)
    for label, report in reports.items():
        for t in report:
            out.add(t)
        for result in report.subjects(SH.resultSeverity, None):
            out.add((result, RDFS.comment, Literal(f"source: {label}")))
    return out


REPORT_FORMATS = {".ttl": "Turtle (sh:ValidationReport)", ".csv": "CSV", ".md": "Markdown"}


def findings_report(findings: Iterable[Finding]) -> rdflib.Graph:
    """sh:ValidationReport built from findings (e.g. the GUI's last run); rdfs:comment = source label."""
    from rdflib import BNode, Literal
    out = rdflib.Graph()
    out.bind("sh", SH)
    findings = list(findings)
    report = BNode()
    out.add((report, rdflib.RDF.type, SH.ValidationReport))
    out.add((report, SH.conforms, Literal(not any(f.severity == "Violation" for f in findings))))
    for f in findings:
        result = BNode()
        out.add((report, SH.result, result))
        out.add((result, rdflib.RDF.type, SH.ValidationResult))
        out.add((result, SH.resultSeverity, rdflib.URIRef(str(SH) + f.severity)))
        if f.focus_node is not None:
            out.add((result, SH.focusNode, f.focus_node))
        if f.path is not None:
            out.add((result, SH.resultPath, f.path))
        if f.value is not None:
            out.add((result, SH.value, f.value))
        if f.message:
            out.add((result, SH.resultMessage, Literal(f.message)))
        if f.constraint:
            out.add((result, SH.sourceConstraintComponent, rdflib.URIRef(str(SH) + f.constraint)
                     if f.constraint.endswith("ConstraintComponent") else Literal(f.constraint)))
        out.add((result, RDFS.comment, Literal(f"source: {f.source}")))
    return out


def write_findings(findings: Iterable[Finding], path: str, element_name=None, title: str = "") -> None:
    """Write findings to `path`; format by extension (REPORT_FORMATS): .ttl SHACL report, .csv, .md.
    `element_name(finding) -> str` gives a readable element column (default: prefixed focus node)."""
    import csv
    findings = list(findings)
    name = element_name or (lambda f: to_label(f.focus_node) if f.focus_node is not None else "")
    ext = os.path.splitext(path)[1].lower()
    if ext == ".ttl":
        findings_report(findings).serialize(destination=path, format="turtle")
        return
    columns = ["Severity", "Source", "Element", "Focus node", "Path", "Value", "Constraint", "Message"]

    def row(f):
        return [f.severity, f.source, name(f), "" if f.focus_node is None else str(f.focus_node), f.path_label,
                "" if f.value is None else to_label(f.value), f.constraint or "", f.message]

    if ext == ".csv":
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:     # BOM: Excel reads UTF-8
            writer = csv.writer(fh)
            writer.writerow(columns)
            writer.writerows(row(f) for f in findings)
        return
    if ext == ".md":
        counts = {s: sum(f.severity == s for f in findings) for s in SEVERITY_ORDER}
        cell = lambda v: str(v).replace("|", "\\|").replace("\n", " ")
        lines = [f"# Validation report{' – ' + title if title else ''}", "",
                 ", ".join(f"{n} {s}(s)" for s, n in counts.items()), "",
                 "| Severity | Source | Element | Path | Message |", "|---|---|---|---|---|"]
        lines += [f"| {' | '.join(cell(v) for v in (f.severity, f.source, name(f), f.path_label, f.message))} |"
                  for f in findings]
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        return
    raise ValueError(f"Unknown report format '{ext}' (use {', '.join(REPORT_FORMATS)})")


def main(argv=None) -> int:
    """
    python -m open223Builder.core.validation MODEL [MODEL ...] [--pipeline P.json] [--shapes A.ttl …] [--conventions]
                                        [--ontology O.ttl …] [--instances I.ttl …] [--req] [--brick]
                                        [--main-shapes 223P.ttl] [--without KEY …] [--skip-check KEY …] [--no-223p]
                                        [--report OUT.ttl] [--reasoned OUT.ttl] [--quiet]
    Pipeline: --pipeline (one JSON row per line, as pipeline.encode_files writes them) or the core pipeline
    (223P + open223-flow in pass 1) + the options (shapes = checks in pass 2, ontologies = knowledge, instances =
    data).
    Exit code 1 if any model has violations.
    """
    import argparse

    parser = argparse.ArgumentParser(prog="python -m open223Builder.core.validation",
                                     description="Validate 223 models (Turtle) with a pipeline of SHACL passes.")
    parser.add_argument("models", nargs="+", help="model files (.ttl); visu: layout triples are ignored")
    parser.add_argument("--pipeline", help="pipeline file: one JSON row per line "
                                           '({"path", "uses": {"1": "checks", "2": "known:used"}, "label", "color", "enabled"}); '
                                           "relative paths resolve against the file")
    parser.add_argument("--shapes", nargs="*", default=[], help="checks files run in pass 2")
    parser.add_argument("--conventions", action="store_true",
                        help=f"run the bundled conventions in pass 2 ({os.path.relpath(CONVENTIONS_PATH)})")
    parser.add_argument("--ontology", nargs="*", default=[], help="knowledge files (class definitions), passes 1–2")
    parser.add_argument("--instances", nargs="*", default=[], help="data files, passes 1–2 (e.g. a room book)")
    parser.add_argument("--brick", action="store_true", help="run the bundled Brick shapes (Brick.ttl) in pass 2")
    parser.add_argument("--req", action="store_true",
                        help="REQ vocabulary as data and its rules in pass 2 ($REQ_DIR or ../REQ)")
    parser.add_argument("--main-shapes", default=DEFAULT_SHAPES_PATH, help="223P shapes file (default: bundled)")
    parser.add_argument("--without", nargs="*", default=[], choices=WITHOUT_KEYS,
                        help="default rows: open223-flow checks / knowledge, Brick knowledge off; QUDT in pass 1 only")
    parser.add_argument("--skip-check", nargs="*", default=[], choices=OPTIONAL_CHECK_KEYS,
                        help="switch slow 223P checks off (medium compatibility, closed world s223 / QUDT)")
    parser.add_argument("--no-223p", action="store_true", help="do not report the findings labelled 223P")
    parser.add_argument("--report", help="write the sh:ValidationReport (all rows) to this .ttl (one model only)")
    parser.add_argument("--reasoned", help="write the reasoned graph (model + inferences of all passes + their data "
                                           "rows, no layout) to this .ttl (one model only)")
    parser.add_argument("--quiet", action="store_true", help="only the summary line per model")
    args = parser.parse_args(argv)

    if args.pipeline:
        with open(args.pipeline, encoding="utf-8") as handle:
            files = decode_files([line for line in handle if line.strip()], base=args.pipeline)
    else:
        extra = list(args.shapes) + ([CONVENTIONS_PATH] if args.conventions else [])
        ontologies = list(args.ontology)
        if args.req:
            if req_dir() is None:
                parser.error("--req: REQ project not found (set REQ_DIR or place it next to this repository)")
            extra += req_files(REQ_SHAPES)
            ontologies += req_files(REQ_ONTOLOGIES)
        files = S223Validator(args.main_shapes, extra_shapes=extra, ontologies=ontologies,
                              instances=args.instances).files
        if args.brick:
            for f in files:
                if f.key == pipeline._norm(BRICK_PATH):
                    f.uses[2] = CHECKS
    validator = S223Validator(files=apply_without(files, args.without), skipped_checks=args.skip_check)
    failed = False
    for path in args.models:
        t0 = time.time()
        results, reports, reasoned = validator._validate(rdflib.Graph().parse(path), reason=bool(args.reasoned))
        if reasoned is not None:
            reasoned.serialize(destination=args.reasoned, format="turtle")
            print(f"reasoned graph ({len(reasoned)} triples) written to {args.reasoned}")
        if args.no_223p:
            results = [f for f in results if f.source != MAIN_LABEL]
            reports = {k: v for k, v in reports.items() if k != MAIN_LABEL}
        counts = {s: sum(f.severity == s for f in results) for s in SEVERITY_ORDER}
        by_source = {}
        for f in results:
            by_source.setdefault(f.source, 0)
            by_source[f.source] += 1
        print(f"{path}: {counts} by source {by_source} ({time.time() - t0:.2f}s)")
        if not args.quiet:
            for p in validator.last_passes:
                print(f"  {format_pass(p)}")
            for f in results:
                name = to_label(f.focus_node) + (f" '{f.focus_label}'" if f.focus_label else "")
                print(f"  [{f.source}] [{f.severity}] {name}: {f.message}")
        failed = failed or counts["Violation"] > 0
        if args.report:
            merged_report(reports).serialize(destination=args.report, format="turtle")
            print(f"report written to {args.report}")
    return 1 if failed else 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
