"""
All RDF namespaces of the builder in one place, plus small IRI helpers.

Import namespaces from here, never redefine them in other modules. `BLDG`, `VISU` and `BACTWIN`
are placeholders (http://example.org/...); changing them in existing files needs `replace_namespace`.
"""
import random
import string

from rdflib import Graph, Namespace, URIRef
from rdflib import OWL, RDF, RDFS, XSD
from rdflib.namespace import DCTERMS, DefinedNamespace

S223 = Namespace("http://data.ashrae.org/standard223#")
BLDG = Namespace("http://example.org/building#")
QUDT = Namespace("http://qudt.org/schema/qudt/")
QUDTQK = Namespace("http://qudt.org/vocab/quantitykind/")
QUDTU = Namespace("http://qudt.org/vocab/unit/")
BRICK = Namespace("https://brickschema.org/schema/Brick#")
REF = Namespace("https://brickschema.org/schema/Brick/ref#")
BACNET = Namespace("http://data.ashrae.org/bacnet/2020#")
IFCOWL = Namespace("https://standards.buildingsmart.org/IFC/DEV/IFC4/ADD2_TC1/OWL#")
BACTWIN = Namespace("http://example.org/bactwin#")
# open223-flow (../open223-flow): directed flow relations derived by its flow.ttl (placeholder IRI)
FLOW = Namespace("http://example.org/open223-flow#")


class VISU(DefinedNamespace):

    """Layout vocabulary (positions, routing, pages); only used to redraw a diagram."""

    _NS = Namespace("http://example.org/visualization#")

    positionX: URIRef  # The x-axis of a connectable.
    positionY: URIRef  # The y-axis of a connectable.
    rotation: URIRef  # The rotation of a connectable.

    relativeX: URIRef  # The relative x-axis of a connection point.
    relativeY: URIRef  # The relative y-axis of a connection point.
    portSide: URIRef  # Connection point without relativeX/Y: side hint "l"/"r"/"t"/"b" (open223-ifc layout; read only, not saved).

    offsetX: URIRef  # The offset x-axis of a property.
    offsetY: URIRef  # The offset y-axis of a property.
    identifier: URIRef  # The identifier of a property.

    width: URIRef  # The width of a domain space or physical space (equipment: nominal box of an imported layout, re-centred on load).
    height: URIRef  # The height of a domain space or physical space (equipment: see width).

    routing: URIRef  # Routing style of a connection ("orthogonal" or "straight").
    routeBends: URIRef  # Manual orthogonal route: "v|h c1 c2 ..." = orientation of the first inner segment, then the coordinate of each inner segment (alternating x / y).
    routeSource: URIRef  # Connection point the route starts at (route bends and property anchors depend on it).
    mapsToRouteBends: URIRef  # On an inner connection point: manual route of its s223:mapsTo line (format of routeBends, relative to the container's interior sheet).

    onSheet: URIRef  # Equipment whose interior sheet the item is drawn on; positions are then relative to it.
    hidden: URIRef  # true: element is only in the model / space tree, not drawn on the canvas.
    outline: URIRef  # PhysicalSpace drawn as a polygon: "x1 y1 x2 y2 ..." as fractions (0..1) of its width/height.

    canvas: URIRef  # Subject holding the canvas settings of the diagram (width, height, gridSize).
    gridSize: URIRef  # Grid spacing of the diagram.
    instanceFile: URIRef  # Older files, read only: on visu:canvas an instance data file (= data in passes 1–2), path relative to the model file.
    knowledgeFile: URIRef  # On visu:canvas: one project row of the validation pipeline (JSON of pipeline.encode_files, path relative to the model file).
    pipelineOverride: URIRef  # On visu:canvas: true = the project rows replace the app pipeline for this model.
    pipelinePass: URIRef  # On visu:canvas (with pipelineOverride): name / on-off of one pass (JSON of pipeline.encode_passes).
    anchor: URIRef  # Property of a connection: position along the route (0..1); positionX/Y are the offset.
    template: URIRef  # Property created from a datapoint template: "<template id>/<datapoint key>" (BACtwin).

    # diagram pages (app/scene/pages.py)
    pageLabel: URIRef  # Name of a diagram page (subject: the page, e.g. visu:page_ab12).
    order: URIRef  # Position of a page among the tabs.
    mainPage: URIRef  # true on the first page (the former main diagram, coordinates unchanged).
    onPage: URIRef  # Page an item (or a representation) is drawn on; its positions are relative to the page.
    representation: URIRef  # Further drawing of an element on another page (blank node with onPage, position …).


__all__ = [
    "S223", "VISU", "BLDG", "QUDT", "QUDTQK", "QUDTU", "BRICK", "REF", "BACNET", "IFCOWL", "BACTWIN", "FLOW",
    "DCTERMS", "OWL", "RDF", "RDFS", "XSD",
    "bindings", "PREFIXES", "bind_namespaces", "split_uri", "find_abbreviation", "to_label", "short_uuid",
    "replace_namespace",
]

# namespace -> abbreviation for UI labels (`to_label`: "s223.Fan", "qudtu.DEG_C")
bindings = {
    RDF: "rdf",
    RDFS: "rdfs",
    XSD: "xsd",
    S223: "s223",
    BLDG: "bldg",
    VISU: "visu",
    QUDT: "qudt",
    QUDTQK: "qudtqk",
    QUDTU: "qudtu",
    BRICK: "brick",
    FLOW: "flow",
}

# prefix -> namespace bound in saved model files (`bind_namespaces`)
PREFIXES = {
    "s223": S223,
    "visu": VISU,
    "bldg": BLDG,
    "rdf": RDF,
    "rdfs": RDFS,
    "qudt": QUDT,
    "qudtqk": QUDTQK,
    "brick": BRICK,
    "ref": REF,
    "bacnet": BACNET,
    "bactwin": BACTWIN,
}


def bind_namespaces(g: Graph) -> Graph:
    """Bind the builder's prefixes (`PREFIXES`) on a graph; returns the graph."""
    for prefix, namespace in PREFIXES.items():
        g.bind(prefix, namespace)
    return g


def split_uri(uri):
    uri = str(uri)  # in case it's a URIRef
    for sep in ['#', '/', ':']:
        index = uri.rfind(sep)
        if index != -1:
            namespace = uri[:index + 1]  # include separator
            term = uri[index + 1:]
            return namespace, term
    return "", uri


def find_abbreviation(uri):
    """Abbreviation (see `bindings`) of the namespace of a URI, or None."""
    uri = str(uri)  # in case it's a URIRef
    for ns, short in bindings.items():
        if uri.startswith(str(ns)):
            return short
    return None


def to_label(uri):
    """Converts a URI to a human-readable label."""
    if uri is None:
        return None
    ns, term = split_uri(uri)
    abbreviation = find_abbreviation(uri)
    if abbreviation is None:
        abbreviation = ns
    try:
        return abbreviation + '.' + term
    except TypeError:
        raise TypeError(f"Invalid URI format: {uri}.")


def short_uuid(length: int = 8):
    return ''.join(random.choices(string.ascii_letters, k=length))


def replace_namespace(g, oldns, newns):
    """Copy of `g` with every IRI starting with `oldns` moved to `newns`."""
    old, new = str(oldns), str(newns)

    def move(term):
        return URIRef(new + str(term)[len(old):]) if isinstance(term, URIRef) and str(term).startswith(old) else term

    new_graph = Graph()
    for s, p, o in g:
        new_graph.add((move(s), move(p), move(o)))
    return new_graph
