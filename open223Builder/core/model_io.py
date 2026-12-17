"""
Helpers for loading/saving 223 models that were not drawn in the builder (e.g. the output of
ifcPlus/mapping/s223). No Qt: used by window.load_from_turtle / scene_to_graph and by tests.

Three things:

* DERIVED_RELATIONS – 223 relations the builder does not store. They are derived again from
  hasConnectionPoint / connectsAt / connectsThrough (223 inference or acd s223_ext) and are dropped
  on load without warnings.
* flow_hints() – connectsFrom / connectsTo of connections, kept in memory (scene.flow_hints) as
  flow direction for the auto layout before they are dropped.
* PassThrough – triples the builder does not understand (unknown predicates on items it created,
  e.g. s223:ofSubstance or dcterms:identifier, and everything about subjects it could not create,
  e.g. untyped equipment). They are written back unchanged on save, so nothing is lost silently.
"""
from typing import Dict, Iterable, Optional, Set, Tuple

import rdflib
from rdflib import BNode, URIRef

from open223Builder.core.namespaces import BRICK, QUDT, RDF, RDFS, REF, S223, VISU
from open223Builder.ifc.reference import is_ifc_owl

DERIVED_RELATIONS = frozenset(S223[name] for name in (
    'cnx', 'connected', 'connectedTo', 'connectedFrom', 'connectedThrough', 'connectsFrom', 'connectsTo'))

# Predicates the builder writes itself for the objects it creates (scene_to_graph). Values found in
# a file for these are either loaded into the items or intentionally dropped; never passed through.
MANAGED_PREDICATES = frozenset({
    RDF.type, RDFS.label, RDFS.comment,
    S223.hasRole, S223.hasConnectionPoint, S223.isConnectionPointOf, S223.hasMedium, S223.ofMedium,
    S223.connectsAt, S223.connectsThrough, S223.contains, S223.encloses, S223.hasDomain,
    S223.hasMember, S223.hasDomainSpace, S223.hasPhysicalLocation, S223.hasObservationLocation,
    S223.observes, S223.hasProperty, S223.hasValue, S223.hasAspect, S223.hasEnumerationKind,
    S223.hasInternalReference, S223.hasExternalReference, S223.mapsTo, S223.pairedConnectionPoint,
    S223.hasReferenceLocation, S223.actuates, S223.actuatedByProperty,
    QUDT.hasUnit, QUDT.hasQuantityKind, QUDT.isDeltaQuantity, BRICK.hasUnit, REF.hasExternalReference,
})

# Managed predicates that link two model objects. If the target could not be created (e.g. a system
# member without rdf:type), the link is passed through instead of being lost.
STRUCTURAL_PREDICATES = frozenset({
    S223.hasConnectionPoint, S223.isConnectionPointOf, S223.connectsAt, S223.connectsThrough,
    S223.contains, S223.encloses, S223.hasMember, S223.hasDomainSpace, S223.hasPhysicalLocation,
    S223.hasObservationLocation, S223.observes, S223.hasProperty, S223.mapsTo, S223.pairedConnectionPoint,
    S223.hasReferenceLocation, S223.actuates, S223.actuatedByProperty, S223.hasInternalReference,
})


def is_extension_class(cls) -> bool:
    """rdf:type values the builder does not write itself (classes outside 223P, Brick, QUDT and ifcOWL,
    e.g. g36:VAVWithReheat); they are passed through next to the item's 223P class."""
    if not isinstance(cls, URIRef) or is_ifc_owl(cls):
        return False
    if str(cls).startswith(str(S223)):  # s223 class missing from the bundled 223p.ttl (e.g. s223:DifferentialSensor)
        # all 223P terms, not only the palette catalog (Equipment/Junction/spaces): types of ports, connections,
        # properties, systems and zones are written by the builder and must not be passed through
        from open223Builder.core.catalog import load_catalog
        if str(cls)[len(str(S223)):] in load_catalog().classes:
            return False
        from open223Builder.core.motif_templates import load_ontology   # parsed once per process (lru_cache)
        return cls not in load_ontology()
    return not str(cls).startswith((str(S223), str(BRICK), str(REF), str(QUDT), str(RDFS), str(RDF),
                                    "http://www.w3.org/2002/07/owl#"))


def is_layout(predicate) -> bool:
    return str(predicate).startswith(str(VISU))


def flow_hints(g: rdflib.Graph) -> Dict[URIRef, Tuple[Optional[URIRef], Optional[URIRef]]]:
    """connection IRI -> (connectsFrom, connectsTo) equipment IRIs (either may be None)."""
    hints = {}
    for conn, _, src in g.triples((None, S223.connectsFrom, None)):
        hints[conn] = (src, hints.get(conn, (None, None))[1])
    for conn, _, dst in g.triples((None, S223.connectsTo, None)):
        hints[conn] = (hints.get(conn, (None, None))[0], dst)
    return hints


def count_derived(g: rdflib.Graph) -> int:
    return sum(1 for p in DERIVED_RELATIONS for _ in g.triples((None, p, None)))


class PassThrough:
    """Triples kept verbatim from loaded files (see module doc)."""

    def __init__(self):
        self.graph = rdflib.Graph()
        self.known: Set[URIRef] = set()     # IRIs of objects the builder created when loading

    def clear(self):
        self.graph = rdflib.Graph()
        self.known = set()

    def __len__(self):
        return len(self.graph)

    def collect(self, g: rdflib.Graph, created: Iterable[URIRef]) -> Set[URIRef]:
        """
        Remember the triples of `g` the builder does not handle itself. `created` are the IRIs of the
        items/CPs/connections/properties/systems built from `g`. Returns the subjects that were not
        created (and are therefore kept only in the pass-through), for the load report.
        Triples with blank nodes are not kept (their identity is lost on reload anyway).
        """
        created = set(created)
        self.known |= created
        subjects = set(g.subjects())
        orphans = set()
        for s, p, o in g:
            if is_layout(p) or p in DERIVED_RELATIONS:
                continue
            if isinstance(s, BNode) or isinstance(o, BNode):
                continue
            if s in created:
                if is_ifc_owl(p):       # ifc:predefinedType: rewritten from the item's IfcReference
                    continue
                if p == RDF.type and is_extension_class(o):
                    pass                # e.g. g36:VAVWithReheat next to s223:SingleDuctTerminal: kept
                elif p in MANAGED_PREDICATES and not (
                        p in STRUCTURAL_PREDICATES and o in subjects and o not in created):
                    continue
            else:
                orphans.add(s)
            self.graph.add((s, p, o))
        return orphans

    def write_to(self, g: rdflib.Graph, include_orphans: bool = True) -> int:
        """
        Add the kept triples to `g` (the graph scene_to_graph just built). Rules:
        * a triple about a created object is written only if that object is still exported;
        * a triple about anything else ("orphan") is written only if the builder did not write the
          subject itself (it may have regenerated it, e.g. an IFC project node) and include_orphans;
        * a triple pointing to a created object that is no longer exported is dropped.
        Returns the number of triples added.
        """
        if not len(self.graph):
            return 0
        written = set(g.subjects())
        added = 0
        for s, p, o in self.graph:
            if s in self.known:
                if s not in written:
                    continue
            elif not include_orphans or s in written:
                continue
            if isinstance(o, URIRef) and o in self.known and o not in written:
                continue
            g.add((s, p, o))
            added += 1
        return added


def passthrough_of(scene) -> PassThrough:
    """The scene's pass-through store (created on first use)."""
    store = getattr(scene, 'passthrough', None)
    if store is None:
        store = PassThrough()
        scene.passthrough = store
    return store
