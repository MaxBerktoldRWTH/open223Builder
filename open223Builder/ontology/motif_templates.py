"""
BuildingMOTIF templates -> builder templates (no Qt).

BuildingMOTIF (NREL) describes reusable model parts as YAML *templates*: a Turtle body whose
parameters live in the ``urn:___param___#`` namespace, an optional list of optional parameters and
dependencies on other templates. This module reimplements the small part of BuildingMOTIF needed to
turn such templates into plain 223P graphs, so the builder does not depend on BuildingMOTIF itself:

1. ``TemplateLibrary.load(folder)`` – parse every ``*.yml`` file.
2. ``TemplateLibrary.inline(name)`` – resolve dependencies recursively (BuildingMOTIF semantics: a
   dependency's parameters bound in ``args`` take the dependent's parameter name, all others get the
   prefix ``<bound name>-``, e.g. the ``mapsto`` of a fan's ``in`` port becomes ``in-mapsto``).
3. ``evaluate(template)`` – fill every parameter with an IRI in the building namespace; triples that
   use an optional parameter which was not requested are dropped. Every typed node gets a label.
4. ``migrate(graph, ontology)`` – bring the result to the bundled 223P (see ``MIGRATION RULES``
   below). Every change is reported; nothing is changed silently.
5. ``convert_library(...)`` – all of the above for every template + classification
   (insertable element vs. building block) + optional SHACL validation.

The NREL templates are vendored in ``tools/motif_sources/nrel-223p`` and converted by
``tools/import_motif_templates.py``.
"""
import glob
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, Iterable, List, Optional, Set, Tuple

import rdflib
from rdflib import RDF, RDFS, XSD, Literal, URIRef

from open223Builder.ontology.namespaces import BLDG, S223

PARAM = rdflib.Namespace("urn:___param___#")
QUDT = rdflib.Namespace("http://qudt.org/schema/qudt/")
DEFAULT_ONTOLOGY_PATH = os.path.join(os.path.dirname(__file__), "223p.ttl")


class TemplateError(Exception):
    """A template cannot be inlined (missing dependency, cycle, bad YAML)."""


# --------------------------------------------------------------------------------------------------
# Templates and inlining
# --------------------------------------------------------------------------------------------------

@dataclass
class Dependency:
    template: str
    args: Dict[str, str]
    library: Optional[str] = None


@dataclass
class Template:
    name: str
    body: rdflib.Graph
    optional: Set[str] = field(default_factory=set)
    dependencies: List[Dependency] = field(default_factory=list)
    source: str = ""                   # file name the template comes from

    @property
    def parameters(self) -> Set[str]:
        """Parameter names (without namespace) used in the body."""
        out = set()
        for triple in self.body:
            for term in triple:
                name = param_name(term)
                if name is not None:
                    out.add(name)
        return out


def param_name(term) -> Optional[str]:
    if isinstance(term, URIRef) and str(term).startswith(str(PARAM)):
        return str(term)[len(str(PARAM)):]
    return None


def _rename(graph: rdflib.Graph, mapping: Dict[str, str]) -> rdflib.Graph:
    def sub(term):
        name = param_name(term)
        return PARAM[mapping[name]] if name is not None and name in mapping else term
    out = rdflib.Graph()
    for s, p, o in graph:
        out.add((sub(s), sub(p), sub(o)))
    return out


def parse_body(text: str, name: str = "") -> rdflib.Graph:
    graph = rdflib.Graph()
    try:
        graph.parse(data=text, format="turtle")
    except Exception as e:                      # rdflib raises several parser exception types
        raise TemplateError(f"template '{name}': body is no valid Turtle ({e})") from e
    return graph


class TemplateLibrary:
    """Templates of one or more YAML files, addressed by name."""

    def __init__(self, templates: Iterable[Template] = ()):
        self.templates: Dict[str, Template] = {}
        self.warnings: List[str] = []
        for t in templates:
            self.add(t)
        self._inlined: Dict[str, Template] = {}

    def add(self, template: Template):
        if template.name in self.templates:
            self.warnings.append(f"template '{template.name}' defined twice; the later one "
                                 f"({template.source}) wins")
        self.templates[template.name] = template
        self._inlined = {}

    @classmethod
    def load(cls, folder: str) -> "TemplateLibrary":
        lib = cls()
        for path in sorted(glob.glob(os.path.join(folder, "*.yml")) + glob.glob(os.path.join(folder, "*.yaml"))):
            with open(path, encoding="utf-8") as f:
                lib.add_yaml(f.read(), os.path.basename(path))
        return lib

    def add_yaml(self, text: str, source: str = ""):
        try:
            import yaml
        except ImportError as e:                # optional dependency, like ifcopenshell
            raise TemplateError("Reading BuildingMOTIF templates needs PyYAML (pip install pyyaml).") from e
        data = yaml.safe_load(text) or {}
        if not isinstance(data, dict):
            raise TemplateError(f"{source}: expected a mapping of template names")
        for name, spec in data.items():
            if not isinstance(spec, dict) or "body" not in spec:
                self.warnings.append(f"{source}: '{name}' has no body, skipped")
                continue
            deps = []
            for dep in spec.get("dependencies") or []:
                args = {str(k): str(v) for k, v in (dep.get("args") or {}).items()}
                if "name" not in args:
                    raise TemplateError(f"template '{name}': dependency on '{dep.get('template')}' "
                                        f"does not bind 'name'")
                deps.append(Dependency(str(dep["template"]), args, dep.get("library")))
            self.add(Template(str(name), parse_body(spec["body"], name),
                              set(map(str, spec.get("optional") or [])), deps, source))

    # --- inlining ---
    def inline(self, name: str, _stack: Tuple[str, ...] = ()) -> Template:
        """The template with all dependencies merged into its body (cached)."""
        if name in self._inlined:
            return self._inlined[name]
        if name in _stack:
            raise TemplateError("dependency cycle: " + " -> ".join(_stack + (name,)))
        if name not in self.templates:
            where = f" (needed by '{_stack[-1]}')" if _stack else ""
            raise TemplateError(f"unknown template '{name}'{where}")
        template = self.templates[name]
        body = rdflib.Graph()
        body += template.body
        optional = set(template.optional)
        for dep in template.dependencies:
            if dep.library:
                raise TemplateError(f"template '{name}': dependencies on other libraries "
                                    f"('{dep.library}') are not supported")
            inner = self.inline(dep.template, _stack + (name,))
            prefix = dep.args["name"]
            inner_params = inner.parameters | inner.optional
            unknown = set(dep.args) - inner_params
            if unknown:
                self.warnings.append(f"template '{name}': dependency '{dep.template}' has no "
                                     f"parameter(s) {', '.join(sorted(unknown))}")
            mapping = {p: dep.args.get(p, f"{prefix}-{p}") for p in inner_params}
            body += _rename(inner.body, mapping)
            # optional stays optional unless the dependent binds it to one of its own parameters
            optional |= {mapping[p] for p in inner.optional if p not in dep.args}
            # a dependency bound to an optional parameter is optional as a whole
            if prefix in template.optional:
                optional |= {mapping[p] for p in inner_params if p not in dep.args}
        result = Template(name, body, optional, [], template.source)
        self._inlined[name] = result
        return result


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]+", "_", text).strip("_") or "x"


def evaluate(template: Template, namespace=BLDG, include: Iterable[str] = (),
             prefix: Optional[str] = None) -> rdflib.Graph:
    """
    Graph of an inlined template. Parameter p -> namespace['<prefix>-<p>'] ('name' -> '<prefix>');
    triples that use an optional parameter not listed in `include` are dropped. Typed nodes without
    rdfs:label get one built from the template / parameter name.
    """
    prefix = slug(prefix or template.name)
    drop = {p for p in template.optional if p not in set(include)}

    def iri(name):
        return URIRef(namespace[prefix if name == "name" else f"{prefix}-{slug(name)}"])

    out = rdflib.Graph()
    labels = {}
    for triple in template.body:
        names = [param_name(t) for t in triple]
        if any(n in drop for n in names if n is not None):
            continue
        out.add(tuple(iri(n) if n is not None else t for n, t in zip(names, triple)))
        for n in names:
            if n is not None:
                labels[iri(n)] = template.name if n == "name" else n
    for node, label in labels.items():
        if (node, RDF.type, None) in out and (node, RDFS.label, None) not in out:
            out.add((node, RDFS.label, Literal(label, datatype=XSD.string)))
    # labels as the builder writes them (xsd:string), so a save gives back the same literal
    for s, o in list(out.subject_objects(RDFS.label)):
        if isinstance(o, Literal) and o.language is None and o.datatype is None:
            out.remove((s, RDFS.label, o))
            out.add((s, RDFS.label, Literal(str(o), datatype=XSD.string)))
    return out


def untyped_parameters(template: Template, include: Iterable[str] = ()) -> List[str]:
    """Required parameters that never get an rdf:type – they must be bound to existing model nodes
    (e.g. a sensor's observation location), so the template cannot stand on its own."""
    drop = {p for p in template.optional if p not in set(include)}
    typed = {param_name(s) for s in template.body.subjects(RDF.type, None)}
    return sorted(p for p in template.parameters if p not in typed and p not in drop)


# --------------------------------------------------------------------------------------------------
# 223P vocabulary of the bundled ontology
# --------------------------------------------------------------------------------------------------

class Ontology:
    """Terms and class hierarchy of the bundled 223P."""

    def __init__(self, graph: rdflib.Graph):
        self.terms: Set[URIRef] = {s for s in graph.subjects() if isinstance(s, URIRef)
                                   and str(s).startswith(str(S223))}
        self.parents: Dict[URIRef, Set[URIRef]] = {}
        for s, o in graph.subject_objects(RDFS.subClassOf):
            if isinstance(s, URIRef) and isinstance(o, URIRef):
                self.parents.setdefault(s, set()).add(o)

    def __contains__(self, term) -> bool:
        return term in self.terms

    def is_a(self, cls, ancestor) -> bool:
        seen, queue = set(), [cls]
        while queue:
            c = queue.pop()
            if c == ancestor:
                return True
            if c not in seen:
                seen.add(c)
                queue.extend(self.parents.get(c, ()))
        return False


@lru_cache(maxsize=2)
def load_ontology(path: str = DEFAULT_ONTOLOGY_PATH) -> Ontology:
    return Ontology(rdflib.Graph().parse(path, format="turtle"))


# --------------------------------------------------------------------------------------------------
# MIGRATION RULES (BuildingMOTIF/NREL templates were written against the 2024 public review draft)
# --------------------------------------------------------------------------------------------------

PREDICATE_RENAMES = {
    S223.maspTo: (S223.mapsTo, "typo in the template"),
    S223.hasObservationLocationHigh: (S223.hasObservationLocation,
                                      "223P has no high/low location; the high side is kept"),
}
# predicates without a 223P counterpart -> removed (reported)
PREDICATE_DROPS = {
    S223.hasObservationLocationLow: "223P allows one observation location per sensor; the low side is dropped",
}

# enumeration kinds the templates define themselves -> closest kind of 223P
ENUMERATION_KINDS = {
    S223["EnumerationKind-RunStatus"]: S223["Binary-OnOff"],
    S223["EnumerationKind-FlowStatus"]: S223["Binary-OnOff"],
    S223["EnumerationKind-AlarmStatus"]: S223["Binary-Logical"],
    S223["EnumerationKind-Override"]: S223["Binary-Logical"],
}

# classes that do not exist in 223P (anymore) -> replacement; None = decided by a rule in migrate()
CLASS_RENAMES = {
    S223.HeatExchanger: None,                   # Hydronic- or AirHeatExchanger by port media
    S223.DifferentialSensor: S223.Sensor,
    S223.ElectricMeter: S223.Equipment,         # used for BTU meters; no thermal meter class in 223P
}

CONNECTION_POINT = S223.ConnectionPoint
CONNECTION = S223.Connection
SYSTEM = S223.System
PROPERTY = S223.Property


@dataclass
class Change:
    kind: str           # "migrated" (rule applied) or "check" (applied, but needs a human look)
    text: str


def _types(graph, node) -> Set[URIRef]:
    return set(graph.objects(node, RDF.type))


def _is(graph, onto: Ontology, node, ancestor) -> bool:
    return any(onto.is_a(t, ancestor) for t in _types(graph, node))


def _short(term) -> str:
    text = str(term)
    for ns, pre in ((str(S223), "s223:"), (str(BLDG), "")):
        if text.startswith(ns):
            return pre + text[len(ns):]
    return text


def migrate(graph: rdflib.Graph, onto: Ontology) -> List[Change]:
    """Rewrite `graph` in place to the bundled 223P. Returns the changes (deduplicated)."""
    changes: List[Change] = []

    def note(kind, text):
        if not any(c.kind == kind and c.text == text for c in changes):
            changes.append(Change(kind, text))

    # 1. ontology triples inside template bodies (class / enumeration definitions) -> removed;
    #    their rdfs:subClassOf tells the replacement of a self-made class
    declared_parent: Dict[URIRef, URIRef] = {}
    for s in sorted({s for s in graph.subjects() if isinstance(s, URIRef) and str(s).startswith(str(S223))}):
        for o in graph.objects(s, RDFS.subClassOf):
            declared_parent[s] = o
        graph.remove((s, None, None))
        note("migrated", f"removed the definition of {_short(s)} from the template body")

    # 2. predicate renames
    for old, (new, why) in PREDICATE_RENAMES.items():
        for s, o in list(graph.subject_objects(old)):
            graph.remove((s, old, o))
            graph.add((s, new, o))
            note("migrated" if new != S223.hasObservationLocation else "check",
                 f"{_short(old)} -> {_short(new)} ({why})")
    for old, why in PREDICATE_DROPS.items():
        if (None, old, None) in graph:
            graph.remove((None, old, None))
            note("check", f"{_short(old)} removed ({why})")

    # 3. classes
    for s, t in list(graph.subject_objects(RDF.type)):
        if not str(t).startswith(str(S223)) or t in onto:
            continue
        others = [x for x in _types(graph, s) if x != t and x in onto]
        graph.remove((s, RDF.type, t))
        if others:
            note("migrated", f"{_short(s)}: dropped unknown class {_short(t)} (also typed "
                             f"{', '.join(sorted(_short(x) for x in others))})")
            continue
        if t in CLASS_RENAMES and CLASS_RENAMES[t] is not None:
            new = CLASS_RENAMES[t]
        elif t == S223.HeatExchanger:
            media = {m for cp in graph.objects(s, S223.hasConnectionPoint)
                     for m in graph.objects(cp, S223.hasMedium)}
            if media and media <= {S223["Fluid-Water"]}:
                new = S223.HydronicHeatExchanger
            elif media and media <= {S223["Fluid-Air"]}:
                new = S223.AirHeatExchanger
            else:
                new = S223.Equipment
        elif declared_parent.get(t) in onto:
            new = declared_parent[t]
        else:
            new = S223.Equipment
        graph.add((s, RDF.type, new))
        kind = "migrated" if new not in (S223.Equipment,) else "check"
        note(kind, f"{_short(s)}: class {_short(t)} does not exist in 223P -> {_short(new)}")

    # 4. enumeration kinds
    for s, kind in list(graph.subject_objects(S223.hasEnumerationKind)):
        if kind in ENUMERATION_KINDS:
            new = ENUMERATION_KINDS[kind]
            graph.remove((s, S223.hasEnumerationKind, kind))
            graph.add((s, S223.hasEnumerationKind, new))
            note("check", f"enumeration kind {_short(kind)} (not in 223P) -> {_short(new)}")

    # 5. s223:cnx is a derived relation; the builder needs the asserted ones
    for s, o in list(graph.subject_objects(S223.cnx)):
        graph.remove((s, S223.cnx, o))
        s_cp, o_cp = _is(graph, onto, s, CONNECTION_POINT), _is(graph, onto, o, CONNECTION_POINT)
        s_conn, o_conn = _is(graph, onto, s, CONNECTION), _is(graph, onto, o, CONNECTION)
        if s_conn and o_cp:
            graph.add((s, S223.connectsAt, o))
            note("migrated", "s223:cnx connection -> point replaced by s223:connectsAt")
        elif s_cp and o_conn:
            graph.add((o, S223.connectsAt, s))
            note("migrated", "s223:cnx point -> connection replaced by s223:connectsAt")
        elif o_cp and not s_cp:
            graph.add((s, S223.hasConnectionPoint, o))
            note("migrated", "s223:cnx equipment -> point replaced by s223:hasConnectionPoint")
        elif s_cp and not o_cp:
            graph.add((o, S223.hasConnectionPoint, s))
            note("migrated", "s223:cnx point -> equipment replaced by s223:hasConnectionPoint")
        else:
            note("check", f"s223:cnx between {_short(s)} and {_short(o)} dropped (no connection point)")
    for conn in set(graph.subjects(S223.connectsAt, None)):
        for cp in graph.objects(conn, S223.connectsAt):
            graph.add((cp, S223.connectsThrough, conn))

    # 6. systems group their members with hasMember, not contains
    for s, o in list(graph.subject_objects(S223.contains)):
        if _is(graph, onto, s, SYSTEM):
            graph.remove((s, S223.contains, o))
            graph.add((s, S223.hasMember, o))
            note("migrated", "s223:System uses s223:hasMember instead of s223:contains")

    # 7. medium of a property is ofMedium
    for s, o in list(graph.subject_objects(S223.hasMedium)):
        if _is(graph, onto, s, PROPERTY):
            graph.remove((s, S223.hasMedium, o))
            graph.add((s, S223.ofMedium, o))
            note("migrated", "property medium s223:hasMedium -> s223:ofMedium")

    # 8. inverse port relation (223P defines both; the builder's loader reads isConnectionPointOf)
    for s, o in list(graph.subject_objects(S223.hasConnectionPoint)):
        graph.add((o, S223.isConnectionPointOf, s))

    # 9. a property has one owner: owned by equipment and by one of its ports -> the port keeps it
    for owner, prop in list(graph.subject_objects(S223.hasProperty)):
        ports = set(graph.objects(owner, S223.hasConnectionPoint))
        if any((cp, S223.hasProperty, prop) in graph for cp in ports):
            graph.remove((owner, S223.hasProperty, prop))
            note("check", "property owned by equipment and its port: kept on the port only")

    # hints (no change): ports whose name says the opposite of their class
    for cp in graph.subjects(RDF.type, S223.OutletConnectionPoint):
        if re.search(r"(^|-)in$", str(graph.value(cp, RDFS.label) or "")):
            note("check", f"{_short(cp)} is an outlet although its name says 'in'")
    for cp in graph.subjects(RDF.type, S223.InletConnectionPoint):
        if re.search(r"(^|-)out$", str(graph.value(cp, RDFS.label) or "")):
            note("check", f"{_short(cp)} is an inlet although its name says 'out'")

    for s in set(graph.subjects(S223.hasRole, None)):
        roles = sorted(_short(r) for r in graph.objects(s, S223.hasRole))
        if len(roles) > 1:
            note("check", f"{_short(s)} has several roles ({', '.join(roles)}); the builder keeps only one")

    # what is still unknown after the rules
    for triple in graph:
        for term in triple:
            if isinstance(term, URIRef) and str(term).startswith(str(S223)) and term not in onto:
                note("check", f"unknown 223P term {_short(term)} kept")
    return changes


# --------------------------------------------------------------------------------------------------
# Whole library
# --------------------------------------------------------------------------------------------------

STANDALONE_ROOTS = (S223.Equipment, S223.System, S223.Zone, S223.DomainSpace, S223.PhysicalSpace,
                    S223.Junction)


@dataclass
class ConversionResult:
    name: str
    source: str
    graph: Optional[rdflib.Graph] = None
    changes: List[Change] = field(default_factory=list)
    error: str = ""
    building_block: str = ""          # reason why the template is no insertable element ("" = it is)
    findings: list = field(default_factory=list)   # validation.Finding, if validated
    counts: Dict[str, int] = field(default_factory=dict)

    @property
    def exportable(self) -> bool:
        return not self.error and not self.building_block

    @property
    def violations(self) -> int:
        return sum(1 for f in self.findings if f.severity == "Violation")


def _counts(graph: rdflib.Graph, onto: Ontology) -> Dict[str, int]:
    counts = {"equipment": 0, "ports": 0, "properties": 0, "connections": 0}
    for s in set(graph.subjects(RDF.type, None)):
        if _is(graph, onto, s, CONNECTION_POINT):
            counts["ports"] += 1
        elif _is(graph, onto, s, PROPERTY):
            counts["properties"] += 1
        elif _is(graph, onto, s, CONNECTION):
            counts["connections"] += 1
        elif _is(graph, onto, s, S223.Equipment):
            counts["equipment"] += 1
    return counts


def convert_template(lib: TemplateLibrary, name: str, onto: Ontology,
                     namespace=BLDG, include: Iterable[str] = ()) -> ConversionResult:
    template = lib.templates[name]
    result = ConversionResult(name, template.source)
    try:
        inlined = lib.inline(name)
    except TemplateError as e:
        result.error = str(e)
        return result
    graph = evaluate(inlined, namespace, include)
    result.changes = migrate(graph, onto)
    result.graph = graph
    result.counts = _counts(graph, onto)
    root = URIRef(namespace[slug(name)])
    open_params = untyped_parameters(inlined, include)
    if open_params:
        result.building_block = "needs existing model nodes for: " + ", ".join(open_params)
    elif not any(_is(graph, onto, root, r) for r in STANDALONE_ROOTS):
        kinds = ", ".join(sorted(_short(t) for t in _types(graph, root))) or "untyped"
        result.building_block = f"part, not an element ({kinds})"
    return result


def convert_library(lib: TemplateLibrary, onto: Optional[Ontology] = None, validator=None,
                    names: Optional[Iterable[str]] = None) -> List[ConversionResult]:
    """Convert every template (or `names`); validate the insertable ones if a validator is given."""
    onto = onto or load_ontology()
    results = []
    for name in (names or sorted(lib.templates)):
        result = convert_template(lib, name, onto)
        if validator is not None and result.exportable:
            result.findings = validator.validate(result.graph)
        results.append(result)
    return results


TURTLE_PREFIXES = {
    "bldg": BLDG, "s223": S223, "qudt": QUDT, "rdfs": RDFS,
    "unit": rdflib.Namespace("http://qudt.org/vocab/unit/"),
    "quantitykind": rdflib.Namespace("http://qudt.org/vocab/quantitykind/"),
}


def to_turtle(result: ConversionResult, origin: str = "") -> str:
    """Builder template file: header comment (origin, migration notes) + Turtle."""
    graph = rdflib.Graph()
    for prefix, ns in TURTLE_PREFIXES.items():
        graph.bind(prefix, ns)
    graph += result.graph
    lines = [f"# Template '{result.name}' generated from BuildingMOTIF template ({result.source})."]
    if origin:
        lines.append(f"# Origin: {origin}")
    lines.append("# Generated by tools/import_motif_templates.py - do not edit; change the migration rules.")
    for c in result.changes:
        lines.append(f"# [{c.kind}] {c.text}")
    return "\n".join(lines) + "\n\n" + graph.serialize(format="turtle")
