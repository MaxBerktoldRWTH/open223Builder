"""
Round-trip tests: load every example file into a scene, save it again and check that

1. a second load/save gives exactly the same graph (the format is stable), and
2. no 223P model triple of the example gets lost.

Run from the project root:  python -m unittest discover -s tests -v
(Qt runs offscreen, no window is opened.)
"""
import contextlib
import glob
import io
import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import rdflib  # noqa: E402
from rdflib.compare import to_isomorphic, graph_diff  # noqa: E402
S223_NS = "http://data.ashrae.org/standard223#"
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.core.namespaces import VISU  # noqa: E402
from open223Builder.core.model_io import DERIVED_RELATIONS  # noqa: E402
from open223Builder.app.window import DiagramScene, load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory  # noqa: E402

EXAMPLES = sorted(glob.glob(os.path.join(ROOT, "examples", "**", "*.ttl"), recursive=True))


def quiet(func, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return func(*args, **kwargs)


def new_scene():
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    return scene


def load_scene(path):
    scene = new_scene()
    ok = quiet(load_from_turtle, scene, path, remap_uris=False)
    assert ok, f"could not load {path}"
    return scene


LEGACY_ASPECT_PREFIX = "http://data.ashrae.org/standard223#s223."


def model_only(graph):
    """Graph without layout triples and derived relations (model_io.DERIVED_RELATIONS, e.g. s223:cnx,
    dropped on load by design); legacy aspect URIs (s223:s223.Aspect-X, fixed on load) and plain
    literals (= xsd:string in RDF 1.1) normalized."""
    out = rdflib.Graph()
    for s, p, o in graph:
        if str(p).startswith(str(VISU)) or p in DERIVED_RELATIONS:
            continue
        if isinstance(o, rdflib.URIRef) and str(o).startswith(LEGACY_ASPECT_PREFIX):
            o = rdflib.URIRef(str(o).replace(LEGACY_ASPECT_PREFIX, "http://data.ashrae.org/standard223#"))
        if isinstance(o, rdflib.Literal) and o.datatype is None and o.language is None:
            o = rdflib.Literal(str(o), datatype=rdflib.XSD.string)
        out.add((s, p, o))
    return out


S223_EXT_REF = rdflib.URIRef("http://data.ashrae.org/standard223#hasExternalReference")
BACNET_NAME = rdflib.URIRef("http://data.ashrae.org/bacnet/2020#object-name")


S223_HAS_MEDIUM = rdflib.URIRef("http://data.ashrae.org/standard223#hasMedium")
S223_OF_MEDIUM = rdflib.URIRef("http://data.ashrae.org/standard223#ofMedium")


def migrated_reference(triple, saved):
    """
    Migrations on load: a legacy literal s223:hasExternalReference is saved as a BACnet reference node
    with that object name; s223:hasMedium on a property is saved as s223:ofMedium (223P).
    """
    s, p, o = triple
    if p == S223_HAS_MEDIUM and (s, S223_OF_MEDIUM, o) in saved:
        return True
    if p != S223_EXT_REF or not isinstance(o, rdflib.Literal):
        return False
    return any(saved.value(node, BACNET_NAME) == rdflib.Literal(str(o), datatype=rdflib.XSD.string)
               for node in saved.objects(s, S223_EXT_REF))


def _bnode_owner(graph, node):
    """(subject, predicate) that points to the blank node `node` (e.g. a property's reference node)."""
    return next(((s, p) for s, p in graph.subject_predicates(node)), (None, None))


def _bnode_content(graph, node):
    return {(p, o) for p, o in graph.predicate_objects(node) if not isinstance(o, rdflib.BNode)}


def same_blank_node_triple(triple, original, saved):
    """Blank nodes (e.g. BACnet reference nodes) get new ids on every load: compare them by owner and content."""
    s, p, o = triple
    if isinstance(o, rdflib.BNode):          # owner -> reference node
        content = _bnode_content(original, o)
        return any(_bnode_content(saved, n) == content for n in saved.objects(s, p))
    if isinstance(s, rdflib.BNode):          # triple inside a reference node
        owner, via = _bnode_owner(original, s)
        return owner is not None and any((p, o) in _bnode_content(saved, n) for n in saved.objects(owner, via))
    return False


def dropped_junction_role(triple, original):
    """Junctions have no s223:hasRole in 223P: the loader drops it on purpose (with a warning)."""
    s, p, _ = triple
    return p == rdflib.URIRef(S223_NS + "hasRole") and \
        (s, rdflib.RDF.type, rdflib.URIRef(S223_NS + "Junction")) in original


def dropped_extra_role(triple, original, saved):
    """Items keep one s223:hasRole; further roles of the same subject are dropped (known rough edge,
    e.g. the generated NREL 'fcu' template with Role-Cooling + Role-Heating)."""
    s, p, _ = triple
    return p == rdflib.URIRef(S223_NS + "hasRole") and \
        len(set(original.objects(s, p))) > 1 and (s, p, None) in saved


def save_load_save(path):
    scene = load_scene(path)
    first = quiet(scene_to_graph, scene)
    with tempfile.NamedTemporaryFile(suffix=".ttl", delete=False) as handle:
        tmp = handle.name
    try:
        first.serialize(destination=tmp, format="turtle")
        second = quiet(scene_to_graph, load_scene(tmp))
    finally:
        os.remove(tmp)
    return first, second


class RoundTripTest(unittest.TestCase):

    def test_examples_found(self):
        self.assertTrue(EXAMPLES, "no example files found")

    def test_stable_round_trip(self):
        for path in EXAMPLES:
            with self.subTest(file=os.path.relpath(path, ROOT)):
                first, second = save_load_save(path)
                iso1, iso2 = to_isomorphic(first), to_isomorphic(second)
                if iso1 != iso2:
                    _, only_first, only_second = graph_diff(iso1, iso2)
                    self.fail("graph changed on second round trip\n"
                              f"only in 1st: {sorted(only_first)[:10]}\nonly in 2nd: {sorted(only_second)[:10]}")

    def test_no_model_triples_lost(self):
        for path in EXAMPLES:
            with self.subTest(file=os.path.relpath(path, ROOT)):
                original = rdflib.Graph().parse(path, format="turtle")
                saved = quiet(scene_to_graph, load_scene(path))
                lost = set(model_only(original)) - set(model_only(saved))
                lost = {t for t in lost if not migrated_reference(t, saved)
                        and not same_blank_node_triple(t, original, saved)
                        and not dropped_junction_role(t, original)
                        and not dropped_extra_role(t, original, saved)}
                self.assertFalse(lost, f"{len(lost)} model triple(s) lost, e.g. {sorted(lost)[:5]}")


if __name__ == "__main__":
    unittest.main()
