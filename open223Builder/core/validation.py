"""
SHACL validation of open223Builder models against the ASHRAE 223P shapes.

Uses pyshifty (import name ``shifty``), a Rust-based SHACL engine that is
roughly 30-80x faster than pyshacl on 223 models. This module has no Qt
dependency so it can be used from scripts and tests as well.

223P imports QUDT: the units and quantity kinds a model refers to are taken from the QUDT files
in data/qudt/ (see core/qudt.py) and added to the validated graph.

Knowledge graphs (Validate → Knowledge Graphs…, app/dialogs/knowledge_ui.py): besides shapes files the validator
takes ontologies (class definitions, e.g. the REQ vocabulary) and instance files (extra data, e.g. a room
book). 223P always checks the model alone. All other enabled shapes files are merged into ONE prepared
validator and checked in one pass against model + class hierarchy + connectivity + ontologies + instances;
their sh:rules run together in that pass (sh:order across files; e.g. REQ's requirements_223p.ttl needs the
room link of link_223p.ttl). The merged validator and the static data (hierarchy, ontologies, instances) are
built once and reused until a file is toggled or changes on disk. Findings keep the label of the file whose
shape produced them (sh:sourceShape -> file). Keeping 223P separate is deliberate: in the merged pass it
would run over the larger graph (1-2 s slower per run) and report ~200 extra Infos on its own enumerations.
"""

import json
import os
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Tuple

import rdflib
from rdflib.collection import Collection
from rdflib.namespace import RDFS, SH

from open223Builder.core.namespaces import S223, VISU, to_label
from open223Builder.core import qudt as qudtmod
from open223Builder.core import paths
from open223Builder.core.paths import data_path

DEFAULT_SHAPES_PATH = data_path("223p.ttl")
BRICK_PATH = data_path("Brick.ttl")
SHAPES_DIR = data_path("shapes")
CONVENTIONS_PATH = os.path.join(SHAPES_DIR, "conventions_223.ttl")
MAIN_LABEL = "223P"

# kinds of knowledge files
SHAPES, ONTOLOGY, INSTANCE = "shapes", "ontology", "instance"

SEVERITY_ORDER = {"Violation": 0, "Warning": 1, "Info": 2}

# sibling project REQ (room-book requirements): its vocabulary is a default ontology, its rules are offered
# (disabled) as shapes. Found via $REQ_DIR or ../REQ next to this repository.
REPO_ROOT = paths.REPO_ROOT
# rec_rooms.ttl is not needed: the REC room tree is part of the Brick class hierarchy the further shapes see
REQ_ONTOLOGIES = ("vocabulary/req.ttl",)
REQ_SHAPES = ("rules/link_223p.ttl", "rules/requirements_223p.ttl")   # room link + requirement checks
REQ_REMOVED_SHAPES = ("rules/req_rules.ttl",)                         # gone from REQ; dropped from the settings


# name of a focus node outside the model (first match wins); req:roomNumber names room-book rows
LABEL_PREDICATES = (rdflib.URIRef("http://example.org/req#roomNumber"), RDFS.label,
                    rdflib.URIRef("http://www.w3.org/2004/02/skos/core#prefLabel"))


def req_dir() -> Optional[str]:
    """Folder of the REQ project, or None."""
    for candidate in (os.environ.get("REQ_DIR"), os.path.join(os.path.dirname(REPO_ROOT), "REQ")):
        if candidate and os.path.isdir(candidate):
            return os.path.abspath(candidate)
    return None


def req_files(relative_paths) -> List[str]:
    """Existing REQ files (absolute paths) for the given paths relative to the REQ folder."""
    root = req_dir()
    if root is None:
        return []
    paths = [os.path.normpath(os.path.join(root, rel)) for rel in relative_paths]
    return [p for p in paths if os.path.isfile(p)]


@dataclass
class Finding:
    severity: str                       # "Violation", "Warning" or "Info"
    focus_node: rdflib.term.Node
    message: str
    path: Optional[rdflib.term.Node] = None
    value: Optional[rdflib.term.Node] = None
    constraint: Optional[str] = None
    source: str = MAIN_LABEL            # label of the shapes file that produced the finding
    focus_label: str = ""               # rdfs:label of a focus node outside the model (e.g. a room-book row)
    linked: Tuple = ()                  # model nodes pointing to such a focus node (e.g. the linked room)

    @property
    def path_label(self) -> str:
        return to_label(self.path) if isinstance(self.path, rdflib.URIRef) else ""


# conv:feeds = s223:connectedTo without the edges that leave a DomainSpace: paths along it run from the
# plant to the rooms and stop there (s223:connectedTo+ would continue through the room into the exhaust
# network and back to the AHU).
FEEDS = rdflib.URIRef("http://example.org/open223builder/conventions#feeds")


def infer_connectivity(model: rdflib.Graph):
    """
    s223:connectedTo / s223:connected (and conv:feeds, see FEEDS) between connectable things, derived from what the builder saves
    (connection points, connectsAt): outlet -> connection -> inlet gives A connectedTo B; a bidirectional
    point counts in both directions; inlet-inlet / outlet-outlet gives no direction (only connected).
    Ports of containers that inner connection points map to (s223:mapsTo) count as ports of the inner part.
    Yields triples (not added to `model`).
    """
    rdf_type = rdflib.RDF.type
    owner = {}
    for cp, eq in model.subject_objects(S223.isConnectionPointOf):
        owner[cp] = eq
    for eq, cp in model.subject_objects(S223.hasConnectionPoint):
        owner.setdefault(cp, eq)
    # a container's port that an inner connection point maps to belongs to that inner part, so paths
    # run through the parts of an AHU instead of jumping from its inlet to its outlet
    for inner, outer in model.subject_objects(S223.mapsTo):
        if inner in owner and outer in owner:
            owner[outer] = owner[inner]

    def direction(cp):
        types = set(model.objects(cp, rdf_type))
        if S223.OutletConnectionPoint in types:
            return "out"
        if S223.InletConnectionPoint in types:
            return "in"
        return "both"

    for conn in set(model.subjects(S223.connectsAt, None)):
        cps = [cp for cp in model.objects(conn, S223.connectsAt) if cp in owner]
        for a in cps:
            for b in cps:
                if a == b or owner[a] == owner[b]:
                    continue
                ea, eb = owner[a], owner[b]
                yield ea, S223.connected, eb
                da, db = direction(a), direction(b)
                if da in ("out", "both") and db in ("in", "both"):
                    yield ea, S223.connectedTo, eb
                    if (ea, rdf_type, S223.DomainSpace) not in model:
                        yield ea, FEEDS, eb     # like connectedTo, but never out of a room


@dataclass
class ShapesSource:
    """
    One knowledge file. kind SHAPES: the first source of S223Validator.sources is the 223P standard, the
    others are further shapes (conventions, REQ rules, …); `color` ("#rrggbb", "" = default violet) marks
    their findings. kind ONTOLOGY / INSTANCE: data added to what the further shapes see.
    """
    path: str
    label: str = ""
    enabled: bool = True
    color: str = ""
    kind: str = SHAPES

    def __post_init__(self):
        if not self.label:
            self.label = label_for(self.path)


KnowledgeSource = ShapesSource


def label_for(path: str) -> str:
    if os.path.abspath(path) == os.path.abspath(DEFAULT_SHAPES_PATH):
        return MAIN_LABEL
    if os.path.abspath(path) == os.path.abspath(CONVENTIONS_PATH):
        return "Conventions"
    return os.path.splitext(os.path.basename(path))[0]


def relocate_bundled(path: str) -> str:
    """A missing path whose file name is a bundled data file (e.g. 223p.ttl saved in the settings before the
    2026-12 move from open223Builder/ontology/ to open223Builder/data/) -> the bundled file; else unchanged."""
    if not path or os.path.isfile(path):
        return path
    name = os.path.basename(path.replace("\\", "/"))
    for candidate in (data_path(name), os.path.join(SHAPES_DIR, name)):
        if os.path.isfile(candidate):
            return candidate
    return path


def is_further_shapes(path: str) -> bool:
    """True for files that are never the 223P standard: the bundled conventions and REQ's rules files
    (matched by file name, so a REQ checkout elsewhere counts too)."""
    name = os.path.basename(path.replace("\\", "/")).lower()
    names = {os.path.basename(CONVENTIONS_PATH).lower()} | \
        {os.path.basename(rel).lower() for rel in REQ_SHAPES + REQ_REMOVED_SHAPES}
    return name in names


def encode_sources(sources: Iterable[ShapesSource]) -> List[str]:
    """QSettings value: one JSON object per file ({"path", "enabled", optional "label", "color"})."""
    out = []
    for s in sources:
        entry = {"path": s.path, "enabled": bool(s.enabled)}
        if s.label and s.label != label_for(s.path):
            entry["label"] = s.label
        if s.color:
            entry["color"] = s.color
        out.append(json.dumps(entry))
    return out


def decode_sources(values: Iterable[str], kind: str = SHAPES) -> List[ShapesSource]:
    """Reads encode_sources values and the older "1|path" form (1 = enabled). Moved bundled files are
    relocated (`relocate_bundled`)."""
    out = []
    for value in values or []:
        value = str(value)
        if value.startswith("{"):
            try:
                entry = json.loads(value)
            except ValueError:
                continue
            if entry.get("path"):
                out.append(ShapesSource(relocate_bundled(entry["path"]), label=entry.get("label", ""),
                                        enabled=bool(entry.get("enabled", True)), color=entry.get("color", ""),
                                        kind=kind))
            continue
        flag, _, path = value.partition("|")
        if path:
            out.append(ShapesSource(relocate_bundled(path), enabled=flag != "0", kind=kind))
    return out


_GRAPH_CACHE: Dict[str, Tuple[float, rdflib.Graph]] = {}


def _mtime(path: str) -> float:
    try:
        return os.path.getmtime(path)
    except OSError:
        return -1.0


def load_graph(path: str) -> rdflib.Graph:
    """Parsed Turtle file, cached until the file changes on disk (raises on missing / broken files)."""
    mtime = _mtime(path)
    cached = _GRAPH_CACHE.get(path)
    if cached is not None and cached[0] == mtime:
        return cached[1]
    graph = rdflib.Graph().parse(path, format="turtle")
    _GRAPH_CACHE[path] = (mtime, graph)
    return graph


def describe_source(source: ShapesSource) -> dict:
    """Status of a knowledge file for the UI: {'ok', 'message', 'triples', 'shapes', 'rules', 'modified'}."""
    info = {"ok": False, "message": "", "triples": 0, "shapes": 0, "rules": 0, "modified": _mtime(source.path)}
    if not os.path.isfile(source.path):
        info["message"] = "File not found"
        return info
    try:
        graph = load_graph(source.path)
    except Exception as e:      # parse errors
        info["message"] = f"Cannot read: {e}"
        return info
    info["ok"] = True
    info["triples"] = len(graph)
    info["shapes"] = len(set(graph.subjects(rdflib.RDF.type, SH.NodeShape)) |
                         set(graph.subjects(rdflib.RDF.type, SH.PropertyShape)))
    info["rules"] = sum(1 for _ in graph.triples((None, SH.rule, None)))
    if source.kind == SHAPES:
        info["message"] = f"{info['shapes']} shapes, {info['rules']} rules"
    else:
        info["message"] = f"{info['triples']} triples"
    return info


_SHAPE_VALUED = (SH.property, SH.node, SH.qualifiedValueShape, SH["not"])
_SHAPE_LISTS = (SH["or"], SH["and"], SH.xone)


def _named_shapes(graph: rdflib.Graph, index: int):
    """
    Copy of a shapes graph whose blank-node shapes (property shapes, nested shapes) get IRIs, so that the
    sh:sourceShape of a result in a merged run still says which file it came from. Paths and RDF lists stay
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


@dataclass
class _FurtherBundle:
    """Merged further shapes, prepared once, + the static data they see (S223Validator._further_bundle)."""
    key: tuple
    prepared: object                    # shifty.PreparedValidator or None
    shape_label: Dict                   # shape node -> source label
    static: rdflib.Graph                # class hierarchy + enabled ontologies + instance files
    problems: List[Finding]             # files left out (unreadable / not preparable)
    fallback: str                       # label for results whose shape is unknown

    def label_of(self, report: rdflib.Graph):
        return lambda result: self.shape_label.get(report.value(result, SH.sourceShape), self.fallback)


def _split_report(report: rdflib.Graph, label_of, labels) -> Dict[str, rdflib.Graph]:
    """One sh:ValidationReport graph per source label from the report of a merged run (results + the blank
    nodes they use); labels without results get a conforming report."""
    out = {}
    for label in labels:
        g = out[label] = rdflib.Graph()
        g.add((rdflib.URIRef(f"urn:open223builder:report:{label}"), rdflib.RDF.type, SH.ValidationReport))
    for result in report.subjects(SH.resultSeverity, None):
        label = label_of(result)
        g = out.setdefault(label, rdflib.Graph())
        g.add((rdflib.URIRef(f"urn:open223builder:report:{label}"), SH.result, result))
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
        node = rdflib.URIRef(f"urn:open223builder:report:{label}")
        g.add((node, rdflib.RDF.type, SH.ValidationReport))
        g.add((node, SH.conforms, rdflib.Literal((node, SH.result, None) not in g)))
    return out


class S223Validator:
    """
    Loads and prepares one or more shapes files once, then validates any number of graphs.
    sources[0] is the 223P standard (shapes_path), validated on the model alone. The enabled further sources
    (conventions, REQ rules, …) are merged into one prepared validator (`_further_bundle`, cached) and run in
    one pass on the model + 223P/Brick class hierarchy (so sh:class / sh:targetClass see subclasses) +
    knowledge data; their findings carry the source label.
    """

    def __init__(self, shapes_path: str = DEFAULT_SHAPES_PATH, qudt_dir: str = qudtmod.DEFAULT_QUDT_DIR,
                 extra_shapes: Iterable[str] = (), ontologies: Iterable[str] = (), instances: Iterable[str] = ()):
        self.sources: List[ShapesSource] = [ShapesSource(shapes_path)] + [ShapesSource(p) for p in extra_shapes]
        self.ontologies: List[ShapesSource] = [ShapesSource(p, kind=ONTOLOGY) for p in ontologies]
        self.instances: List[ShapesSource] = [ShapesSource(p, kind=INSTANCE) for p in instances]
        self.qudt_dir = qudt_dir
        self._prepared_by_path = {}
        self._prepared_mtime = {}    # path -> mtime the prepared validator was built from
        self._shapes_graphs = {}     # path -> rdflib shapes graph of the 223P source (for reason())
        self._hierarchy = None
        self._bundle = None          # _FurtherBundle of the enabled further sources (rebuilt when its key changes)
        self._qudt = None
        self._qudt_loaded = False

    def set_ontologies(self, sources: Iterable[ShapesSource]):
        self.ontologies = [s for s in sources]
        for s in self.ontologies:
            s.kind = ONTOLOGY

    def set_instances(self, sources: Iterable[ShapesSource]):
        self.instances = [s for s in sources]
        for s in self.instances:
            s.kind = INSTANCE

    def source_colors(self) -> Dict[str, str]:
        """label -> color of the further shapes files that have one."""
        return {s.label: s.color for s in self.sources[1:] if s.color}

    @property
    def shapes_path(self) -> str:
        return self.sources[0].path

    @property
    def _prepared(self):
        """Prepared validator of the 223P shapes (None until prepared)."""
        return self._prepared_by_path.get(self.shapes_path)

    def set_sources(self, sources: Iterable[ShapesSource]):
        sources = list(sources)
        if not sources:
            sources = [ShapesSource(DEFAULT_SHAPES_PATH)]
        self.sources = sources
        keep = {s.path for s in sources}
        self._prepared_by_path = {p: v for p, v in self._prepared_by_path.items() if p in keep}
        self._shapes_graphs = {p: g for p, g in self._shapes_graphs.items() if p == sources[0].path}

    def _qudt_index(self):
        """Reduced QUDT vocabulary (None without files in data/qudt/). 223P imports QUDT; without
        it every QuantifiableProperty fails the sh:class qudt:Unit / qudt:QuantityKind checks."""
        if not self._qudt_loaded:
            self._qudt = qudtmod.load_qudt_index(self.qudt_dir)
            self._qudt_loaded = True
        return self._qudt

    def _class_hierarchy(self) -> rdflib.Graph:
        """
        rdfs:subClassOf triples of 223P and Brick (added to the data graph of the extra sources, so that
        sh:class / sh:targetClass and `a/rdfs:subClassOf*` see subclasses).
        """
        if self._hierarchy is None:
            from rdflib import RDFS
            hierarchy = rdflib.Graph()
            for path in (self.shapes_path, BRICK_PATH):
                if not os.path.isfile(path):
                    continue
                source = rdflib.Graph().parse(path, format="turtle")
                for t in source.triples((None, RDFS.subClassOf, None)):
                    if isinstance(t[2], rdflib.URIRef) and isinstance(t[0], rdflib.URIRef):
                        hierarchy.add(t)
            self._hierarchy = hierarchy
        return self._hierarchy

    def _prepare_source(self, source: ShapesSource, main: bool):
        prepared = self._prepared_by_path.get(source.path)
        if prepared is not None and not main and self._prepared_mtime.get(source.path) != _mtime(source.path):
            prepared = None         # further shapes files are re-read when they change on disk
        if prepared is None:
            try:
                import shifty
            except ImportError as e:
                raise ImportError(
                    "Validation needs the 'pyshifty' package (pip install pyshifty[rdflib])."
                ) from e
            if not os.path.isfile(source.path):
                raise FileNotFoundError(f"Shapes file not found: {source.path}")
            shapes = load_graph(source.path) if not main else rdflib.Graph().parse(source.path, format="turtle")
            prepared = shifty.PreparedValidator(shapes)
            self._prepared_by_path[source.path] = prepared
            self._prepared_mtime[source.path] = _mtime(source.path)
            if main:
                self._shapes_graphs[source.path] = shapes     # rules for reason() without validation
        return prepared

    def _prepare(self):
        """Prepare every enabled source; returns the 223P validator. Unreadable further files are skipped
        here (they are reported as findings by _validate)."""
        self._qudt_index()
        main = self._prepare_source(self.sources[0], True)
        for source in self.sources[1:]:
            if source.enabled:
                try:
                    self._prepare_source(source, False)
                except Exception:
                    pass
        return main

    def _knowledge_data(self) -> Tuple[rdflib.Graph, List[Finding]]:
        """Enabled ontologies + instance files as one graph, and a finding per file that cannot be read."""
        data, problems = rdflib.Graph(), []
        for source in [s for s in self.ontologies if s.enabled] + list(self.instances):
            if not source.enabled:
                continue
            try:
                data += load_graph(source.path)
            except Exception as e:
                problems.append(self._file_problem(source, e))
        return data, problems

    @staticmethod
    def _file_problem(source: ShapesSource, error) -> Finding:
        reason = "file not found" if isinstance(error, FileNotFoundError) or not os.path.isfile(source.path) \
            else str(error).splitlines()[0][:200]
        kind = {SHAPES: "shapes file", ONTOLOGY: "ontology", INSTANCE: "instance file"}.get(source.kind, "file")
        return Finding(severity="Warning", focus_node=rdflib.URIRef("file:///" + source.path.replace("\\", "/").lstrip("/")),
                       message=f"Could not load {kind} '{source.label}': {reason}", source=source.label,
                       focus_label=source.path)

    def _further_bundle(self, extra_sources) -> "_FurtherBundle":
        """
        One prepared validator for all `extra_sources` + the static data they see (class hierarchy, enabled
        ontologies, instance files). Cached; rebuilt only when a file is toggled, added, removed or changes on
        disk. A file that cannot be read or prepared on its own is left out and reported as a finding.
        """
        knowledge = [s for s in self.ontologies if s.enabled] + [s for s in self.instances if s.enabled]
        key = (tuple((s.path, _mtime(s.path), s.label) for s in extra_sources),
               tuple((s.path, _mtime(s.path)) for s in knowledge), self.shapes_path)
        if self._bundle is not None and self._bundle.key == key:
            return self._bundle
        import shifty
        problems, merged, shape_label = [], rdflib.Graph(), {}
        for index, source in enumerate(extra_sources):
            try:
                self._prepare_source(source, False)     # alone first: a broken file must not break the others
                graph = load_graph(source.path)
            except Exception as e:
                problems.append(self._file_problem(source, e))
                continue
            renamed, labels = _named_shapes(graph, index)
            merged += renamed
            for shape in labels:
                shape_label[shape] = source.label
        prepared = None
        if len(merged):
            try:
                prepared = shifty.PreparedValidator(merged)
            except Exception as e:
                problems.append(Finding(severity="Warning", focus_node=rdflib.URIRef("urn:open223builder:further-shapes"),
                                        message=f"Could not prepare the further shapes together: {str(e).splitlines()[0][:200]}",
                                        source="Further shapes"))
        static = rdflib.Graph()
        static += self._class_hierarchy()
        data, knowledge_problems = self._knowledge_data()
        static += data
        fallback = extra_sources[0].label if len(extra_sources) == 1 else "Further shapes"
        self._bundle = _FurtherBundle(key, prepared, shape_label, static, problems + knowledge_problems, fallback)
        return self._bundle

    def set_shapes_path(self, path: str):
        """Replace the 223P shapes file (keeps the extra sources)."""
        self.sources[0] = ShapesSource(path)
        self._prepared_by_path.pop(path, None)
        self._shapes_graphs.pop(path, None)
        self._hierarchy = None

    @staticmethod
    def strip_layout(graph: rdflib.Graph) -> rdflib.Graph:
        """Return a copy of the graph without the VISU layout triples."""
        model = rdflib.Graph()
        visu_ns = str(VISU)
        for s, p, o in graph:
            if not str(p).startswith(visu_ns):
                model.add((s, p, o))
        return model

    def validate(self, graph: rdflib.Graph) -> List[Finding]:
        findings, _ = self.validate_with_reports(graph)
        return findings

    def _model_graph(self, graph: rdflib.Graph) -> rdflib.Graph:
        """Model without layout + the QUDT units / quantity kinds it uses (what the shapes see)."""
        model = self.strip_layout(graph)
        for t in qudtmod.context_for(model, self._qudt_index()):
            model.add(t)
        return model

    def _reasoned_copy(self, graph: rdflib.Graph, model: rdflib.Graph) -> rdflib.Graph:
        """Empty graph for the reasoned model: a copy of `model` with the prefixes of `graph`."""
        reasoned = rdflib.Graph()
        for prefix, namespace in graph.namespaces():
            reasoned.bind(prefix, namespace, override=False)
        reasoned += model
        return reasoned

    def _finish_reasoned(self, reasoned: rdflib.Graph) -> rdflib.Graph:
        """Adds the 223P + Brick class hierarchy after inference (so `a/rdfs:subClassOf*` works in queries)."""
        reasoned += self._class_hierarchy()
        return reasoned

    def validate_and_reason(self, graph: rdflib.Graph):
        """
        Like validate_with_reports, but also returns the reasoned graph: the model without layout, the QUDT
        context, every triple the 223P SHACL rules (sh:rule) derive, and the 223P/Brick class hierarchy.
        The inference is the one pyshifty runs before validating anyway (in_place=True keeps it), so this
        costs only a graph copy. Convention sources still see the asserted model (+ infer_connectivity).
        """
        return self._validate(graph, reason=True)

    def inferred_triples(self, graph: rdflib.Graph) -> rdflib.Graph:
        """Only what the 223P rules derive from `graph` (no model, QUDT context or class hierarchy)."""
        import shifty
        self._prepare()
        model = self._model_graph(graph)
        reasoned = self._reasoned_copy(graph, model)
        shifty.infer(reasoned, self._main_shapes_graph(), in_place=True)
        return reasoned - model

    def _main_shapes_graph(self) -> rdflib.Graph:
        shapes = self._shapes_graphs.get(self.shapes_path)
        if shapes is None:
            shapes = self._shapes_graphs[self.shapes_path] = rdflib.Graph().parse(self.shapes_path, format="turtle")
        return shapes

    def reason(self, graph: rdflib.Graph) -> rdflib.Graph:
        """Reasoned graph only (no validation): 223P rules via shifty.infer + class hierarchy."""
        import shifty
        self._prepare()
        model = self._model_graph(graph)
        reasoned = self._reasoned_copy(graph, model)
        shifty.infer(reasoned, self._main_shapes_graph(), in_place=True)
        return self._finish_reasoned(reasoned)

    def validate_with_reports(self, graph: rdflib.Graph):
        """Findings of all enabled sources + {source label: sh:ValidationReport graph}."""
        findings, reports, _ = self._validate(graph, reason=False)
        return findings, reports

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

    def _validate(self, graph: rdflib.Graph, reason: bool):
        """223P on the model alone, then all enabled further sources in one pass (see _further_bundle)."""
        self._prepare()
        model = self._model_graph(graph)
        findings, reports = [], {}

        # 1. 223P: the model alone; pyshifty infers before validating, in_place keeps that in the copy
        main = self._prepare_source(self.sources[0], True)
        if reason:
            reasoned = self._reasoned_copy(graph, model)
            _conforms, report, _text = main.validate(reasoned, in_place=True)
            self._finish_reasoned(reasoned)
        else:
            reasoned = None
            _conforms, report, _text = main.validate(model)
        reports[self.sources[0].label] = report
        findings.extend(self._findings_of(report, lambda _r: MAIN_LABEL))

        # 2. further sources: one merged validator, rules + constraints in one pass on model + static data
        extra = [s for s in self.sources[1:] if s.enabled]
        if extra:
            bundle = self._further_bundle(extra)
            findings.extend(bundle.problems)
            if bundle.prepared is not None:
                data = rdflib.Graph()
                data += model
                data += bundle.static
                connectivity = list(infer_connectivity(model))
                for t in connectivity:
                    data.add(t)
                _conforms, report, _text = bundle.prepared.validate(data, in_place=True)
                further = self._findings_of(report, bundle.label_of(report))
                model_subjects = set(model.subjects())
                for finding in further:
                    self._describe_outside(finding, data, model_subjects)
                findings.extend(further)
                reports.update(_split_report(report, bundle.label_of(report), [s.label for s in extra]))
                if reasoned is not None:
                    # what the further shapes see beyond the model: ontologies, instances, rule inferences
                    # (not the builder's own infer_connectivity helper triples, unless 223P inferred them too)
                    helper_only = [t for t in connectivity if t not in reasoned]
                    reasoned += data
                    for t in helper_only:
                        reasoned.remove(t)
        if reasoned is not None and not extra and self.instances:
            knowledge, _ = self._knowledge_data()
            reasoned += knowledge
        findings.sort(key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), str(f.focus_node), f.message))
        return findings, reports, reasoned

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


def main(argv=None) -> int:
    """
    python -m open223Builder.core.validation MODEL [MODEL ...] [--shapes A.ttl B.ttl] [--conventions]
                                        [--ontology O.ttl …] [--instances I.ttl …] [--req]
                                        [--no-223p] [--report OUT.ttl] [--reasoned OUT.ttl] [--quiet]
    Exit code 1 if any model has violations.
    """
    import argparse
    import time

    parser = argparse.ArgumentParser(prog="python -m open223Builder.core.validation",
                                     description="Validate 223 models (Turtle) against 223P and further shapes files.")
    parser.add_argument("models", nargs="+", help="model files (.ttl); visu: layout triples are ignored")
    parser.add_argument("--shapes", nargs="*", default=[], help="further shapes files (project conventions)")
    parser.add_argument("--conventions", action="store_true",
                        help=f"add the bundled conventions ({os.path.relpath(CONVENTIONS_PATH)})")
    parser.add_argument("--ontology", nargs="*", default=[],
                        help="ontology files added to the data of the further shapes (class definitions)")
    parser.add_argument("--instances", nargs="*", default=[],
                        help="instance files added to the data of the further shapes (e.g. a room book)")
    parser.add_argument("--req", action="store_true",
                        help="add the REQ vocabulary as ontologies and its 223P rules as shapes ($REQ_DIR or ../REQ)")
    parser.add_argument("--main-shapes", default=DEFAULT_SHAPES_PATH, help="223P shapes file (default: bundled)")
    parser.add_argument("--no-223p", action="store_true", help="report only the findings of --shapes/--conventions")
    parser.add_argument("--report", help="write the sh:ValidationReport (all sources) to this .ttl "
                                         "(one model only)")
    parser.add_argument("--reasoned", help="write the reasoned graph (model + 223P rule inferences + class "
                                           "hierarchy, no layout) to this .ttl (one model only)")
    parser.add_argument("--quiet", action="store_true", help="only the summary line per model")
    args = parser.parse_args(argv)

    extra = list(args.shapes) + ([CONVENTIONS_PATH] if args.conventions else [])
    ontologies = list(args.ontology)
    if args.req:
        if req_dir() is None:
            parser.error("--req: REQ project not found (set REQ_DIR or place it next to this repository)")
        extra += req_files(REQ_SHAPES)
        ontologies += req_files(REQ_ONTOLOGIES)
    validator = S223Validator(args.main_shapes, extra_shapes=extra, ontologies=ontologies,
                              instances=args.instances)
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
