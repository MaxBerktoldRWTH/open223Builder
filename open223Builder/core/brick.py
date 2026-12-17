"""
Brick 1.4 support: point class catalog and the BACnet reference pattern.

A 223P property and a Brick point describe the same data point. open223 Builder stores them as
ONE RDF node: the property gets an additional ``rdf:type brick:<Point class>`` and a structured
external reference that is valid for both vocabularies::

    pt:reaTSup_y a s223:QuantifiableObservableProperty, brick:Leaving_Hot_Water_Temperature_Sensor ;
        qudt:hasUnit unit:K ; brick:hasUnit unit:K ;
        s223:hasExternalReference _:r ; ref:hasExternalReference _:r .
    _:r a s223:BACnetExternalReference, ref:BACnetReference ;
        bacnet:object-identifier "analog-input,35" ; bacnet:object-name "reaTSup_y" ;
        bacnet:device-identifier "device,599" ; bacnet:objectOf pt:device_599 .

This module has no Qt dependency. ``load_brick_catalog()`` parses the bundled Brick.ttl once
(~2 s) and caches the point classes as JSON next to the 223P catalog cache.
"""

import hashlib
import json
import os

from open223Builder.core.paths import data_path
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, Iterable, List, Optional

from rdflib import BNode, Graph, Literal, URIRef
from rdflib import RDF, XSD

from open223Builder.core.namespaces import BACNET, BRICK, QUDT, QUDTQK, REF, S223
from open223Builder.core.catalog import CACHE_DIR
import logging

log = logging.getLogger(__name__)

BRICK_ONTOLOGY = URIRef("https://brickschema.org/schema/1.4/Brick")

DEFAULT_BRICK_PATH = data_path("Brick.ttl")
BRICK_CACHE_VERSION = 3          # 3: BrickPoint.parents

# Direct subclasses of brick:Point
POINT_KINDS = ("Sensor", "Setpoint", "Command", "Status", "Alarm", "Parameter")

# 223P media (local names, see media.py) -> Brick substance roots
MEDIUM_TO_SUBSTANCE = {
    "Fluid-Water": "Water",
    "Fluid-Air": "Air",
    "Fluid-NaturalGas": "Gas",
    "Fluid-Refrigerant": "Refrigerant",
    "Fluid-Oil": "Oil",
}
# more specific media -> Brick substances (rank higher, not required)
MEDIUM_TO_SUBSTANCE_SPECIFIC = {
    "Water-HotWater": "Hot_Water",
    "Water-ChilledWater": "Chilled_Water",
    "Water-Steam": "Steam",
}

# BACnet identifier pattern required by the 223P shape (object-identifier, device-identifier)
BACNET_ID_RE = re.compile(r"^[A-Za-z0-9-]+,[1-9][0-9]*$")

BACNET_OBJECT_TYPES = [
    "analog-input", "analog-output", "analog-value",
    "binary-input", "binary-output", "binary-value",
    "multi-state-input", "multi-state-output", "multi-state-value",
    "integer-value", "positive-integer-value", "large-analog-value",
    "schedule", "calendar", "trend-log", "loop", "accumulator",
]


def _local(uri) -> str:
    text = str(uri)
    for ns in (str(BRICK), str(S223)):
        if text.startswith(ns):
            return text[len(ns):]
    return text


def is_brick(uri) -> bool:
    return str(uri).startswith(str(BRICK))


# --- Catalog -------------------------------------------------------------------------------

@dataclass
class BrickPoint:
    name: str                      # local name, e.g. "Leaving_Hot_Water_Temperature_Sensor"
    label: str
    definition: str
    kind: Optional[str]            # Sensor / Setpoint / Command / Status / Alarm / Parameter
    quantities: List[str] = field(default_factory=list)   # QUDT QK IRIs (incl. broader ones)
    substances: List[str] = field(default_factory=list)   # Brick substance local names (incl. broader)
    deprecated: bool = False
    replaced_by: Optional[str] = None
    parents: List[str] = field(default_factory=list)      # direct superclasses ("Point" for the kinds)

    @property
    def uri(self) -> URIRef:
        return BRICK[self.name]

    def matches(self, text: str) -> bool:
        """Every word of ``text`` occurs in the name or label (case-insensitive, '_' = space)."""
        haystack = f"{self.name} {self.label}".replace("_", " ").lower()
        return all(word in haystack for word in search_words(text))


def search_words(text: str) -> List[str]:
    return [w for w in re.split(r"[\s_]+", (text or "").lower()) if w]


def _build(ttl_path: str) -> dict:
    from rdflib import RDFS, OWL, SKOS
    g = Graph().parse(ttl_path, format="turtle")
    points = set(g.transitive_subjects(RDFS.subClassOf, BRICK.Point)) - {BRICK.Point}

    def broader(node) -> List[URIRef]:
        """node + everything reachable over skos:broader / hasQUDTReference."""
        seen, todo = [], [node]
        while todo:
            n = todo.pop()
            if n in seen:
                continue
            seen.append(n)
            todo += list(g.objects(n, SKOS.broader)) + list(g.objects(n, BRICK.hasQUDTReference))
        return seen

    def inherited(cls, pred) -> List[URIRef]:
        for anc in [cls] + [a for a in g.transitive_objects(cls, RDFS.subClassOf) if a != cls]:
            values = list(g.objects(anc, pred))
            if values:
                return values
        return []

    result = {}
    for cls in points:
        if not str(cls).startswith(str(BRICK)):
            continue
        ancestors = set(g.transitive_objects(cls, RDFS.subClassOf))
        # The class name wins over the hierarchy: some deprecated stubs in Brick 1.4 sit in the
        # wrong branch (e.g. Supply_Hot_Water_Temperature_Setpoint below Temperature_Sensor).
        kind = next((k for k in POINT_KINDS if _local(cls).endswith("_" + k) or _local(cls) == k), None) \
            or next((k for k in POINT_KINDS if BRICK[k] in ancestors), None)
        quantities = []
        for q in inherited(cls, BRICK.hasQuantity):
            for b in broader(q):
                if str(b).startswith(str(QUDTQK)) and str(b) not in quantities:
                    quantities.append(str(b))
        substances = []
        for s in inherited(cls, BRICK.hasSubstance):
            for b in broader(s):
                if _local(b) not in substances:
                    substances.append(_local(b))
        replaced = g.value(cls, BRICK.isReplacedBy)
        result[_local(cls)] = {
            "label": str(g.value(cls, RDFS.label) or _local(cls).replace("_", " ")),
            "definition": str(g.value(cls, SKOS.definition) or ""),
            "kind": kind,
            "quantities": quantities,
            "substances": substances,
            "deprecated": bool(g.value(cls, OWL.deprecated)),
            "replaced_by": _local(replaced) if replaced is not None else None,
            "parents": sorted(_local(p) for p in g.objects(cls, RDFS.subClassOf)
                              if isinstance(p, URIRef) and p != cls and (p in points or p == BRICK.Point)
                              and str(p).startswith(str(BRICK))),
        }
    version = None
    for onto in g.subjects(RDF.type, OWL.Ontology):
        version = version or g.value(onto, OWL.versionInfo)
    return {"version": BRICK_CACHE_VERSION, "brick_version": str(version or ""), "points": result}


class BrickCatalog:
    def __init__(self, data: dict):
        self.brick_version: str = data.get("brick_version", "")
        self.points: Dict[str, BrickPoint] = {
            name: BrickPoint(name=name, **info) for name, info in data.get("points", {}).items()}
        self._children: Optional[Dict[str, List[str]]] = None

    def children(self, name: str = "Point") -> List[str]:
        """Direct subclasses of a point class (local names, sorted); "Point" gives the kinds.
        Classes with several parents appear under each of them."""
        if self._children is None:
            tree: Dict[str, List[str]] = {}
            for p in self.points.values():
                for parent in p.parents or ["Point"]:
                    tree.setdefault(parent, []).append(p.name)
            self._children = {k: sorted(v) for k, v in tree.items()}
        return self._children.get(name, [])

    def ancestors(self, name: str) -> List[str]:
        """One path from the kind down to ``name`` (first parent each step), e.g.
        ['Sensor', 'Temperature_Sensor', 'Air_Temperature_Sensor']."""
        path, seen = [], set()
        while name in self.points and name not in seen:
            seen.add(name)
            path.insert(0, name)
            parents = self.points[name].parents
            name = parents[0] if parents else ""
        return path

    def search(self, text: str, include_deprecated=False) -> List[BrickPoint]:
        """Point classes whose name/label contain every word of ``text``; shorter names first."""
        found = [p for p in self.points.values()
                 if (include_deprecated or not p.deprecated) and p.matches(text)]
        return sorted(found, key=lambda p: (len(p.name), p.name))

    def __contains__(self, uri) -> bool:
        return _local(uri) in self.points

    def get(self, uri) -> Optional[BrickPoint]:
        return self.points.get(_local(uri)) if uri is not None else None

    def candidates(self, property_type=None, aspect=None, quantity_kind=None, medium=None,
                   include_deprecated=False) -> List[BrickPoint]:
        """
        Point classes consistent with a 223P property, best matches first.

        property_type: 223 class -> allowed Brick kinds (see allowed_kinds()).
        aspect:        s223:Aspect-Setpoint narrows actuatable properties to *_Setpoint.
        quantity_kind: QUDT QK; classes with that quantity rank first, classes without any
                       quantity are kept (generic), classes with another quantity are dropped.
        medium:        223 medium; classes with a substance of another family are dropped.
        """
        kinds = allowed_kinds(property_type, aspect)
        substance = substance_for_medium(medium)
        specific = specific_substance_for_medium(medium)
        ranked = []
        for p in self.points.values():
            if p.deprecated and not include_deprecated:
                continue
            if kinds and p.kind not in kinds:
                continue
            score = 0
            if quantity_kind is not None:
                if str(quantity_kind) in p.quantities:
                    score += 2
                elif p.quantities:
                    continue
            if substance is not None:
                if substance in p.substances:
                    score += 1
                    if specific in p.substances:
                        score += 1
                elif p.substances:
                    continue
            ranked.append((-score, p.name, p))
        return [p for _, _, p in sorted(ranked, key=lambda t: (t[0], t[1]))]


def allowed_kinds(property_type, aspect=None) -> List[str]:
    """Brick point kinds consistent with a 223P property class (rule 2 of the recommendation)."""
    t = _local(property_type) if property_type is not None else ""
    setpoint = aspect is not None and _local(aspect).endswith("Setpoint")
    if "Observable" in t:
        return ["Sensor", "Status", "Alarm"]
    if "Actuatable" in t:
        return ["Setpoint"] if setpoint else ["Command"]
    if t in ("QuantifiableProperty", "EnumerableProperty"):
        return ["Setpoint", "Parameter", "Status"]
    return []          # s223:Property: anything


def substance_for_medium(medium) -> Optional[str]:
    if medium is None:
        return None
    from open223Builder.core.media import medium_ancestors
    for ancestor in medium_ancestors(medium):
        if ancestor in MEDIUM_TO_SUBSTANCE:
            return MEDIUM_TO_SUBSTANCE[ancestor]
    return None


def specific_substance_for_medium(medium) -> Optional[str]:
    if medium is None:
        return None
    from open223Builder.core.media import medium_ancestors
    for ancestor in medium_ancestors(medium):
        if ancestor in MEDIUM_TO_SUBSTANCE_SPECIFIC:
            return MEDIUM_TO_SUBSTANCE_SPECIFIC[ancestor]
    return None


def _cache_file(ttl_path: str) -> str:
    stat = os.stat(ttl_path)
    key = f"{os.path.abspath(ttl_path)}|{stat.st_size}|{int(stat.st_mtime)}|{BRICK_CACHE_VERSION}"
    return os.path.join(CACHE_DIR, "brick_" + hashlib.sha1(key.encode()).hexdigest()[:16] + ".json")


@lru_cache(maxsize=2)
def load_brick_catalog(ttl_path: str = DEFAULT_BRICK_PATH) -> BrickCatalog:
    if not os.path.isfile(ttl_path):
        return BrickCatalog({})
    cache = _cache_file(ttl_path)
    if os.path.isfile(cache):
        try:
            with open(cache, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("version") == BRICK_CACHE_VERSION:
                return BrickCatalog(data)
        except (OSError, ValueError):
            pass
    data = _build(ttl_path)
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(cache, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except OSError as e:
        log.error(f"Could not write Brick catalog cache: {e}")
    return BrickCatalog(data)


# --- External references -------------------------------------------------------------------

@dataclass
class ExternalReference:
    """
    Structured external reference of a property.

    protocol "bacnet": object_identifier / device_identifier use the form "type,instance".
    protocol "legacy": a plain string from an older file (kept as text until converted).
    ``node`` is the IRI of the reference (None: written as a blank node).
    """
    protocol: str = "bacnet"
    object_identifier: str = ""
    object_name: str = ""
    device_identifier: str = ""
    device: Optional[str] = None       # IRI of the bacnet:BACnetDevice (bacnet:objectOf)
    text: str = ""                     # legacy string
    node: Optional[str] = None

    def is_empty(self) -> bool:
        return not (self.object_identifier or self.object_name or self.device_identifier or self.text)

    def problems(self) -> List[str]:
        if self.protocol == "legacy":
            return ["plain string reference (not an s223:ExternalReference node)"]
        out = []
        if self.object_identifier and not BACNET_ID_RE.match(self.object_identifier):
            out.append(f"object-identifier '{self.object_identifier}' is not 'type,instance'")
        if self.device_identifier and not BACNET_ID_RE.match(self.device_identifier):
            out.append(f"device-identifier '{self.device_identifier}' is not 'type,instance'")
        return out

    def summary(self) -> str:
        if self.protocol == "legacy":
            return f"legacy: {self.text}"
        parts = [p for p in (self.object_name, self.object_identifier,
                             f"@{self.device_identifier}" if self.device_identifier else "") if p]
        return " ".join(parts)

    def copy(self) -> "ExternalReference":
        return ExternalReference(**self.__dict__)

    def __eq__(self, other):
        return isinstance(other, ExternalReference) and self.__dict__ == other.__dict__


def _device_iri(device_identifier: str, near: URIRef) -> URIRef:
    """Default bacnet:objectOf device IRI next to the property: <ns>device_<instance>."""
    ns = str(near)
    for sep in ("#", "/", ":"):
        if sep in ns:
            ns = ns[:ns.rfind(sep) + 1]
            break
    instance = device_identifier.split(",")[-1] if device_identifier else "unknown"
    return URIRef(f"{ns}device_{instance}")


def write_reference(g: Graph, prop_uri: URIRef, ref: ExternalReference, brick: bool = True):
    """Add the reference triples (223 and, with brick=True, Brick ref:) for one property.
    A reference without fields is still written when it has a node IRI (keeps the link to that node)."""
    if ref is None or (ref.is_empty() and not ref.node):
        return
    if ref.protocol == "legacy":
        # never write the invalid literal form; the string becomes the BACnet object name
        ref = legacy_to_bacnet(ref)
    node = URIRef(ref.node) if ref.node else BNode()
    g.add((prop_uri, S223.hasExternalReference, node))
    g.add((node, RDF.type, S223.BACnetExternalReference))
    if ref.object_identifier:
        g.add((node, BACNET["object-identifier"], Literal(ref.object_identifier, datatype=XSD.string)))
    if ref.object_name:
        g.add((node, BACNET["object-name"], Literal(ref.object_name, datatype=XSD.string)))
    if ref.device_identifier:
        g.add((node, BACNET["device-identifier"], Literal(ref.device_identifier, datatype=XSD.string)))
    if brick:
        g.add((prop_uri, REF.hasExternalReference, node))
        g.add((node, RDF.type, REF.BACnetReference))
        device = URIRef(ref.device) if ref.device else _device_iri(ref.device_identifier, prop_uri)
        g.add((node, BACNET.objectOf, device))
        g.add((device, RDF.type, BACNET.BACnetDevice))
        if ref.device_identifier:
            g.add((device, BACNET["device-identifier"], Literal(ref.device_identifier, datatype=XSD.string)))


def read_reference(g: Graph, prop_uri: URIRef) -> Optional[ExternalReference]:
    """Read the (first) external reference of a property; literals become 'legacy' references."""
    nodes = list(g.objects(prop_uri, S223.hasExternalReference)) + \
        list(g.objects(prop_uri, REF.hasExternalReference))
    if not nodes:
        return None
    for node in nodes:
        if isinstance(node, Literal):
            continue
        obj_id = g.value(node, BACNET["object-identifier"])
        name = g.value(node, BACNET["object-name"])
        dev_id = g.value(node, BACNET["device-identifier"])
        device = g.value(node, BACNET.objectOf)
        if dev_id is None and device is not None:
            dev_id = g.value(device, BACNET["device-identifier"])
            if dev_id is None and g.value(device, BACNET["device-instance"]) is not None:
                dev_id = f"device,{g.value(device, BACNET['device-instance'])}"
        return ExternalReference(
            protocol="bacnet",
            object_identifier=str(obj_id or ""), object_name=str(name or ""),
            device_identifier=str(dev_id or ""),
            device=str(device) if device is not None else None,
            node=str(node) if isinstance(node, URIRef) else None)
    return ExternalReference(protocol="legacy", text=str(nodes[0]))


def legacy_to_bacnet(ref: ExternalReference) -> ExternalReference:
    """Convert a legacy string reference: the string becomes the BACnet object name."""
    if ref is None or ref.protocol != "legacy":
        return ref
    return ExternalReference(protocol="bacnet", object_name=ref.text)


def brick_types(g: Graph, subject) -> List[URIRef]:
    return [t for t in g.objects(subject, RDF.type) if is_brick(t)]


# --- Point lists ---------------------------------------------------------------------------

@dataclass
class PointRecord:
    """One point of an imported Brick/BACnet point list."""
    uri: str
    name: str
    brick_class: Optional[str] = None     # full IRI
    unit: Optional[str] = None
    comment: str = ""
    reference: Optional[ExternalReference] = None


def read_point_list(path: str) -> List[PointRecord]:
    """
    Points of a Brick/BACnet TTL file: every subject typed with a brick:Point subclass (or
    carrying a ref:/s223: external reference).
    """
    from rdflib import RDFS
    g = Graph().parse(path)
    catalog = load_brick_catalog()
    subjects = set()
    for s, t in g.subject_objects(RDF.type):
        if is_brick(t) and (_local(t) in catalog.points or _local(t) in POINT_KINDS + ("Point",)):
            subjects.add(s)
    subjects |= set(g.subjects(REF.hasExternalReference, None))
    records = []
    for s in subjects:
        if not isinstance(s, URIRef):
            continue
        classes = [t for t in brick_types(g, s) if _local(t) != "Point"]
        # most specific: one that is not a known kind root
        classes.sort(key=lambda t: (_local(t) in POINT_KINDS, _local(t)))
        unit = g.value(s, BRICK.hasUnit) or g.value(s, QUDT.hasUnit)
        ref = read_reference(g, s)
        name = _local(s).split("#")[-1].split("/")[-1].split(":")[-1]
        records.append(PointRecord(
            uri=str(s), name=name,
            brick_class=str(classes[0]) if classes else None,
            unit=str(unit) if unit is not None else None,
            comment=str(g.value(s, RDFS.comment) or g.value(s, RDFS.label) or ""),
            reference=ref if ref is not None and ref.protocol != "legacy" else None))
    return sorted(records, key=lambda r: r.name.lower())


def property_type_for_point(brick_class, quantifiable=True) -> URIRef:
    """223 property class consistent with a Brick point class (inverse of allowed_kinds)."""
    point = load_brick_catalog().get(brick_class) if brick_class else None
    kind = point.kind if point else (_local(brick_class) if brick_class else None)
    if kind in ("Sensor",):
        return S223.QuantifiableObservableProperty
    if kind in ("Status", "Alarm"):
        return S223.EnumeratedObservableProperty
    if kind == "Command":
        return S223.QuantifiableActuatableProperty if quantifiable else S223.EnumeratedActuatableProperty
    if kind in ("Setpoint", "Parameter"):
        return S223.QuantifiableProperty
    return S223.Property


def quantity_kind_for_point(brick_class) -> Optional[URIRef]:
    point = load_brick_catalog().get(brick_class) if brick_class else None
    return URIRef(point.quantities[0]) if point and point.quantities else None


if __name__ == "__main__":
    cat = load_brick_catalog()
    print(cat.brick_version, len(cat.points))
    for p in cat.candidates(S223.QuantifiableObservableProperty, None,
                            QUDTQK.Temperature,
                            S223["Water-HotWater"])[:10]:
        print(p.name, p.quantities, p.substances)
