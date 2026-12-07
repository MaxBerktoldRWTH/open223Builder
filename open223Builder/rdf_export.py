"""
RDF export with options (File -> Export -> RDF Model with Options...). No Qt: usable from scripts/tests.

    graph = scene_to_graph(scene)                      # what *Save* writes (model + visu: layout)
    out, info = build_export_graph(graph, ExportOptions(reason=True), validator)
    write_export(graph, options, path, validator)      # + optional _report.ttl

Steps of build_export_graph (in this order):
 1. content     copy of the graph; optional 223P rule inferences (S223Validator.inferred_triples)
 2. filters     drop layout (visu:), IFC origin (ref:IFCReference nodes, ifc: classes/predicates),
                Brick typing (rdf:type brick:*, brick:* predicates; BACnet reference nodes stay);
                if Brick is kept: brick:hasPoint / isPointOf for Brick-typed properties (add_brick_points)
 3. hierarchy   rdfs:subClassOf chains of the classes used (223P + Brick + QUDT)
 4. ontologies  223P / QUDT / Brick as owl:imports of the header, or inlined
                (223P, Brick: whole file; QUDT: only the units/quantity kinds used)
 5. namespaces  rename namespace IRIs (e.g. bldg: -> project IRI), re-bind prefixes
 6. header      owl:Ontology node (IRI, label, version, comment, dcterms:created, imports)
 7. skolemize   blank nodes -> IRIs (<authority>/.well-known/genid/...)
"""

import datetime
import json
import os
from dataclasses import asdict, dataclass, field
from typing import Dict, Optional

import rdflib
from rdflib import OWL, RDF, RDFS, BNode, Literal, URIRef

from open223Builder.ontology import qudt as qudtmod

ONTOLOGY_DIR = os.path.join(os.path.dirname(__file__), "ontology")
VISU_NS = "http://example.org/visualization#"
REF_NS = "https://brickschema.org/schema/Brick/ref#"
BRICK_NS = "https://brickschema.org/schema/Brick#"
IFC_NS = "https://standards.buildingsmart.org/IFC/DEV/IFC4/ADD2_TC1/OWL#"
DCTERMS = rdflib.Namespace("http://purl.org/dc/terms/")

# key -> (label, owl:imports IRIs, files to inline; None = used QUDT subset)
ONTOLOGIES = {
    "223p": ("ASHRAE 223P", ["http://data.ashrae.org/standard223/1.0/model/all"],
             [os.path.join(ONTOLOGY_DIR, "223p.ttl")]),
    "qudt": ("QUDT", ["http://qudt.org/schema/shacl/qudt", "http://qudt.org/vocab/unit",
                      "http://qudt.org/vocab/quantitykind"], None),
    "brick": ("Brick 1.4", ["https://brickschema.org/schema/1.4/Brick"],
              [os.path.join(ONTOLOGY_DIR, "Brick.ttl")]),
}

FORMATS = {     # key -> (label, rdflib format, extension)
    "turtle": ("Turtle (.ttl)", "turtle", ".ttl"),
    "nt": ("N-Triples (.nt)", "nt", ".nt"),
    "json-ld": ("JSON-LD (.jsonld)", "json-ld", ".jsonld"),
    "xml": ("RDF/XML (.rdf)", "xml", ".rdf"),
}


@dataclass
class ExportOptions:
    # content
    layout: bool = False             # visu: triples (needed to reopen the diagram)
    ifc: bool = True                 # IFC references + ifcOWL classes
    brick: bool = True               # Brick classes / brick:hasUnit on points
    brick_points: bool = True        # brick:hasPoint / isPointOf owner <-> Brick-typed property (needs brick)
    reason: bool = False             # add 223P rule inferences
    hierarchy: bool = False          # rdfs:subClassOf chains of the classes used
    # ontologies: "none", "imports" or "inline"; which ones
    ontology_mode: str = "none"
    ontologies: Dict[str, bool] = field(default_factory=lambda: {"223p": True, "qudt": True, "brick": False})
    # namespaces: old IRI -> new IRI (renames terms) and IRI -> prefix (after renaming)
    namespace_map: Dict[str, str] = field(default_factory=dict)
    prefixes: Dict[str, str] = field(default_factory=dict)
    # header
    header: bool = False
    ontology_iri: str = ""           # "" = building namespace without trailing # or /
    label: str = ""
    version: str = ""
    comment: str = ""
    # output
    skolemize: bool = False
    fmt: str = "turtle"
    report: bool = False             # write <name>_report.ttl (sh:ValidationReport, all enabled sources)
    selection_only: bool = False     # handled by the caller (which graph is passed in)

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text: str) -> "ExportOptions":
        try:
            data = json.loads(text or "{}")
        except ValueError:
            data = {}
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        options = cls(**known)
        options.ontologies = {**cls().ontologies, **(options.ontologies or {})}
        return options


PRESETS = {
    "223 model only": dict(layout=False, ifc=True, brick=True, reason=False, hierarchy=False,
                           ontology_mode="none", header=False, skolemize=False, report=False),
    "Full project (re-openable)": dict(layout=True, ifc=True, brick=True, reason=False, hierarchy=False,
                                       ontology_mode="none", header=False, skolemize=False),
    "For other tools (reasoned, imports)": dict(layout=False, ifc=True, brick=True, reason=True,
                                                hierarchy=False, ontology_mode="imports", header=True,
                                                skolemize=False),
    "Self-contained (reasoned, inlined)": dict(layout=False, ifc=True, brick=True, reason=True,
                                               hierarchy=True, ontology_mode="inline", header=True,
                                               skolemize=False),
}


def apply_preset(options: ExportOptions, name: str) -> ExportOptions:
    for key, value in PRESETS[name].items():
        setattr(options, key, value)
    return options


# --- steps --------------------------------------------------------------------------------------

def _copy(graph: rdflib.Graph) -> rdflib.Graph:
    out = rdflib.Graph()
    for prefix, namespace in graph.namespaces():
        out.bind(prefix, namespace, override=True)
    out += graph
    return out


def _subtree(graph: rdflib.Graph, node) -> set:
    """Triples of a blank node and the blank nodes below it."""
    out, todo, seen = set(), [node], set()
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        for t in graph.triples((n, None, None)):
            out.add(t)
            if isinstance(t[2], BNode):
                todo.append(t[2])
    return out


def strip_layout(graph: rdflib.Graph):
    for t in [t for t in graph if str(t[1]).startswith(VISU_NS)]:
        graph.remove(t)


def strip_ifc(graph: rdflib.Graph):
    """ref:IFCReference nodes (+ project nodes), rdf:type ifc:*, ifc:* predicates."""
    ref_type, has_ref = URIRef(REF_NS + "IFCReference"), URIRef(REF_NS + "hasExternalReference")
    project_type = URIRef(REF_NS + "ifcProject")
    remove = set()
    for subject, node in graph.subject_objects(has_ref):
        if (node, RDF.type, ref_type) in graph:
            remove.add((subject, has_ref, node))
            remove |= _subtree(graph, node)
    for project in graph.subjects(RDF.type, project_type):
        remove |= set(graph.triples((project, None, None)))
    for s, p, o in graph:
        if str(p).startswith(IFC_NS) or (p == RDF.type and str(o).startswith(IFC_NS)):
            remove.add((s, p, o))
    for t in remove:
        graph.remove(t)


def strip_brick(graph: rdflib.Graph):
    """Brick typing of points (rdf:type brick:*, brick:* predicates). BACnet reference nodes stay
    (they are also typed s223:BACnetExternalReference)."""
    for t in [t for t in graph if str(t[1]).startswith(BRICK_NS)
              or (t[1] == RDF.type and str(t[2]).startswith(BRICK_NS))]:
        graph.remove(t)


S223_NS = "http://data.ashrae.org/standard223#"


def point_owner(graph: rdflib.Graph, owner):
    """Brick entity a point belongs to: the owner of s223:hasProperty, except that a property of a
    connection point belongs to the connection point's equipment / DomainSpace (a connection point
    is no Brick entity)."""
    for parent in graph.subjects(URIRef(S223_NS + "hasConnectionPoint"), owner):
        return parent
    parent = graph.value(owner, URIRef(S223_NS + "isConnectionPointOf"))
    return parent if parent is not None else owner


def add_brick_points(graph: rdflib.Graph) -> int:
    """brick:hasPoint / brick:isPointOf between each Brick-typed property and its owner (what the
    Brick-223P alignment would infer), so Brick-only tools find the points. Returns triples added."""
    has_point, is_point_of = URIRef(BRICK_NS + "hasPoint"), URIRef(BRICK_NS + "isPointOf")
    added = 0
    for owner, prop in list(graph.subject_objects(URIRef(S223_NS + "hasProperty"))):
        if not any(str(t).startswith(BRICK_NS) for t in graph.objects(prop, RDF.type)):
            continue
        entity = point_owner(graph, owner)
        for t in ((entity, has_point, prop), (prop, is_point_of, entity)):
            if t not in graph:
                graph.add(t)
                added += 1
    if added:
        graph.bind("brick", BRICK_NS)
    return added


def used_hierarchy(graph: rdflib.Graph, hierarchy: rdflib.Graph) -> rdflib.Graph:
    """rdfs:subClassOf triples from every class used in `graph` up to the roots."""
    out = rdflib.Graph()
    todo = {o for o in graph.objects(None, RDF.type) if isinstance(o, URIRef)}
    seen = set()
    while todo:
        cls = todo.pop()
        if cls in seen:
            continue
        seen.add(cls)
        for parent in hierarchy.objects(cls, RDFS.subClassOf):
            out.add((cls, RDFS.subClassOf, parent))
            todo.add(parent)
    return out


_ONTOLOGY_CACHE: Dict[str, rdflib.Graph] = {}


def _ontology_file(path: str) -> rdflib.Graph:
    if path not in _ONTOLOGY_CACHE:
        _ONTOLOGY_CACHE[path] = rdflib.Graph().parse(path, format="turtle")
    return _ONTOLOGY_CACHE[path]


def rename_namespaces(graph: rdflib.Graph, namespace_map: Dict[str, str]) -> rdflib.Graph:
    """New graph with every IRI that starts with an old namespace moved to the new one (longest first)."""
    pairs = sorted(((o, n) for o, n in namespace_map.items() if o and n and o != n), key=lambda p: -len(p[0]))
    if not pairs:
        return graph

    def move(term):
        if isinstance(term, URIRef):
            text = str(term)
            for old, new in pairs:
                if text.startswith(old):
                    return URIRef(new + text[len(old):])
        return term

    out = rdflib.Graph()
    renamed = dict(pairs)
    for prefix, namespace in graph.namespaces():
        out.bind(prefix, renamed.get(str(namespace), namespace), override=True, replace=True)
    for s, p, o in graph:
        out.add((move(s), move(p), move(o)))
    return out


def default_ontology_iri(graph: rdflib.Graph) -> str:
    for prefix, namespace in graph.namespaces():
        if prefix == "bldg":
            return str(namespace).rstrip("#/")
    return "http://example.org/building"


def used_namespaces(graph: rdflib.Graph) -> Dict[str, str]:
    """prefix -> namespace IRI of the bound prefixes that some term of the graph uses."""
    bound = {str(ns): prefix for prefix, ns in graph.namespaces()}
    used = set()
    for t in graph:
        for term in t:
            if isinstance(term, URIRef):
                text = str(term)
                for ns in bound:
                    if text.startswith(ns):
                        used.add(ns)
    return {bound[ns]: ns for ns in sorted(used, key=lambda n: bound[n])}


def build_export_graph(graph: rdflib.Graph, options: ExportOptions, validator=None):
    """Returns (export graph, info dict). `validator` (S223Validator) is needed for reason / hierarchy / QUDT."""
    info = {"asserted": len(graph), "inferred": 0}
    out = _copy(graph)

    # 1. reasoning on the full model (rules see IFC / Brick typing as well)
    if options.reason:
        if validator is None:
            raise ValueError("Reasoning needs a validator")
        inferred = validator.inferred_triples(graph)
        info["inferred"] = len(inferred)
        out += inferred

    # 2. filters
    if not options.layout:
        strip_layout(out)
    if not options.ifc:
        strip_ifc(out)
    if not options.brick:
        strip_brick(out)
    elif options.brick_points:
        info["brick_points"] = add_brick_points(out)

    # 3. class hierarchy of the classes used
    if options.hierarchy and validator is not None:
        out += used_hierarchy(out, validator._class_hierarchy())

    # 4. ontologies
    chosen = [k for k in ONTOLOGIES if options.ontologies.get(k)]
    imports = []
    if options.ontology_mode == "imports":
        imports = [iri for k in chosen for iri in ONTOLOGIES[k][1]]
    elif options.ontology_mode == "inline":
        for key in chosen:
            files = ONTOLOGIES[key][2]
            if files is None:       # QUDT: only what the model uses
                index = validator._qudt_index() if validator is not None else qudtmod.load_qudt_index()
                out += qudtmod.context_for(out, index)
            else:
                for path in files:
                    if os.path.isfile(path):
                        out += _ontology_file(path)

    # 5. namespaces
    building = default_ontology_iri(out) + "#"
    for old, new in options.namespace_map.items():
        if old and new and building.startswith(old):
            building = new + building[len(old):]
    default_iri = building.rstrip("#/")
    out = rename_namespaces(out, options.namespace_map)
    for namespace, prefix in options.prefixes.items():
        if prefix is not None:
            out.bind(prefix, options.namespace_map.get(namespace, namespace), override=True, replace=True)

    # 6. header (always when importing: owl:imports needs a subject)
    if options.header or imports:
        iri = URIRef(options.ontology_iri or default_iri)
        out.add((iri, RDF.type, OWL.Ontology))
        out.bind("dcterms", DCTERMS)
        if options.label:
            out.add((iri, RDFS.label, Literal(options.label)))
        if options.version:
            out.add((iri, OWL.versionInfo, Literal(options.version)))
        if options.comment:
            out.add((iri, RDFS.comment, Literal(options.comment)))
        out.add((iri, DCTERMS.created, Literal(datetime.date.today().isoformat(), datatype=rdflib.XSD.date)))
        out.add((iri, DCTERMS.creator, Literal("open223 Builder")))
        for target in imports:
            out.add((iri, OWL.imports, URIRef(target)))
        info["ontology_iri"] = str(iri)

    # 7. skolemize
    if options.skolemize:
        base = options.ontology_iri or default_iri
        scheme, _, rest = base.partition("://")
        authority = f"{scheme}://{rest.split('/')[0]}" if rest else "http://example.org"
        skolem = out.skolemize(authority=authority, basepath="/.well-known/genid/open223/")
        for prefix, namespace in out.namespaces():
            skolem.bind(prefix, namespace, override=True)
        out = skolem

    info["total"] = len(out)
    return out, info


def export_path(path: str, options: ExportOptions) -> str:
    """`path` with the extension of the chosen format if it has none."""
    return path if os.path.splitext(path)[1] else path + FORMATS[options.fmt][2]


def write_export(graph: rdflib.Graph, options: ExportOptions, path: str, validator=None) -> dict:
    """Builds and writes the export (+ <name>_report.ttl if options.report). Returns info."""
    out, info = build_export_graph(graph, options, validator)
    out.serialize(destination=path, format=FORMATS[options.fmt][1])
    info["path"] = path
    if options.report and validator is not None:
        from open223Builder.validation import merged_report
        findings, reports = validator.validate_with_reports(graph)
        report_path = os.path.splitext(path)[0] + "_report.ttl"
        merged_report(reports).serialize(destination=report_path, format="turtle")
        info["report_path"] = report_path
        info["findings"] = len(findings)
    return info
