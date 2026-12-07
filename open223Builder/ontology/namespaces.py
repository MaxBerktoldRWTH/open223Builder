import random
import string

from rdflib import Namespace, URIRef, Graph
from rdflib import RDF, RDFS, XSD
from rdflib.namespace import DefinedNamespace

S223 = Namespace("http://data.ashrae.org/standard223#")
VISU = Namespace("http://example.org/visualization#")
BLDG = Namespace("http://example.org/building#")
QUDT = Namespace("http://qudt.org/schema/qudt/")
QUDTQK = Namespace("http://qudt.org/vocab/quantitykind/")
QUDTU = Namespace("http://qudt.org/vocab/unit/")
BRICK = Namespace("https://brickschema.org/schema/Brick#")


__all__ = [
    "S223",
    "VISU",
    "BLDG",
    "RDF",
    "RDFS",
    "XSD",
    "QUDT",
    "QUDTQK",
    "QUDTU",
    "bindings"
]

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
}


def replace_last_backslash(s):
    index = s.rfind("/")
    if index != -1:
        return s[:index] + '#' + s[index + 1:]
    return s  # return original if no backslash found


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

    """Find the namespace of a given URI."""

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


def bind_namespaces(g):

    """Add a namespace prefix to a graph."""

    for namespace, prefix in bindings.items():
        g.bind(prefix, namespace)


def replace_namespace(g, oldns, newns):

    new_graph = Graph()

    for s, p, o in g:
        new_s = URIRef(str(s).replace(str(oldns), str(newns))) if isinstance(s, URIRef) and str(s).startswith(
            str(oldns)) else s
        new_p = URIRef(str(p).replace(str(oldns), str(newns))) if isinstance(p, URIRef) and str(p).startswith(
            str(oldns)) else p
        new_o = URIRef(str(o).replace(str(oldns), str(newns))) if isinstance(o, URIRef) and str(o).startswith(
            str(oldns)) else o

        new_graph.add((new_s, new_p, new_o))

    return new_graph


class VISU(DefinedNamespace):

    """ This namespace contains the visualization ontology. """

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
    routeMid: URIRef  # Older files: coordinate of the single movable middle segment (read only).
    routeBends: URIRef  # Manual orthogonal route: "v|h c1 c2 ..." = orientation of the first inner segment, then the coordinate of each inner segment (alternating x / y).
    routeSource: URIRef  # Connection point the route starts at (routeMid and property anchors depend on it).

    onSheet: URIRef  # Equipment whose interior sheet the item is drawn on; positions are then relative to it.
    hidden: URIRef  # true: element is only in the model / space tree, not drawn on the canvas.
    outline: URIRef  # PhysicalSpace drawn as a polygon: "x1 y1 x2 y2 ..." as fractions (0..1) of its width/height.

    canvas: URIRef  # Subject holding the canvas settings of the diagram (width, height, gridSize).
    gridSize: URIRef  # Grid spacing of the diagram.
    instanceFile: URIRef  # On visu:canvas: instance data file validated with the model (path relative to the model file).
    anchor: URIRef  # Property of a connection: position along the route (0..1); positionX/Y are the offset.
    template: URIRef  # Property created from a datapoint template: "<template id>/<datapoint key>" (BACtwin).

    # diagram pages (app/pages.py)
    pageLabel: URIRef  # Name of a diagram page (subject: the page, e.g. visu:page_ab12).
    order: URIRef  # Position of a page among the tabs.
    mainPage: URIRef  # true on the first page (the former main diagram, coordinates unchanged).
    onPage: URIRef  # Page an item (or a representation) is drawn on; its positions are relative to the page.
    representation: URIRef  # Further drawing of an element on another page (blank node with onPage, position …).


if __name__ == "__main__":

    label = to_label(QUDT.degreeCelsius)

    print(label)

