"""
QUDT vocabulary for the 223P validation.

223P imports QUDT (``owl:imports <http://qudt.org/.../qudt-all>``) and checks, among others,
``qudt:hasUnit`` with ``sh:class qudt:Unit``, ``qudt:hasQuantityKind`` with
``sh:class qudt:QuantityKind`` and the dimension vectors of unit and quantity kind. Without the
QUDT vocabulary every QuantifiableProperty gets two false violations.

The QUDT Turtle files in ``data/qudt/`` (schema, quantity kinds, units; QUDT 3.5.x,
CC BY 4.0, https://qudt.org) are large. They are parsed once and reduced to the triples the
223P shapes need (types, class hierarchy, dimension vectors, quantity kinds of units). The
reduced index is cached as N-Triples in ~/.open223builder/cache and rebuilt automatically when
a file in ``data/qudt/`` changes.

Before a validation run, ``context_for(model)`` returns only the index triples of the units and
quantity kinds the model refers to, so the validated graph stays small.

This module has no Qt dependency.
"""

import glob
import hashlib
import os

from open223Builder.core.paths import data_path
from functools import lru_cache
from typing import Iterable, Optional, Set

from rdflib import Graph, URIRef
from rdflib import RDF, RDFS

from open223Builder.core.catalog import CACHE_DIR
from open223Builder.core.namespaces import BRICK, QUDT


DEFAULT_QUDT_DIR = data_path("qudt")
QUDT_CACHE_VERSION = 1

# predicates of a unit / quantity kind that the 223P shapes and rules use
_KEEP = (RDF.type, QUDT.hasDimensionVector, QUDT.hasQuantityKind)
# relations in a model that point to units / quantity kinds
REFERENCES = (QUDT.hasUnit, QUDT.hasQuantityKind, BRICK.hasUnit)
_REFERENCES = REFERENCES


def qudt_files(qudt_dir: str = DEFAULT_QUDT_DIR):
    return sorted(glob.glob(os.path.join(qudt_dir, "*.ttl")))


def _cache_file(files) -> str:
    key = f"v{QUDT_CACHE_VERSION}|" + "|".join(
        f"{os.path.abspath(f)}:{os.path.getmtime(f)}:{os.path.getsize(f)}" for f in files)
    return os.path.join(CACHE_DIR, "qudt_" + hashlib.sha1(key.encode()).hexdigest()[:16] + ".nt")


def _build_index(files) -> Graph:
    full = Graph()
    for f in files:
        full.parse(f, format="turtle")
    index = Graph()
    # class hierarchy of the QUDT schema (e.g. qudt:DerivedUnit rdfs:subClassOf qudt:Unit)
    for s, o in full.subject_objects(RDFS.subClassOf):
        if isinstance(s, URIRef) and isinstance(o, URIRef):
            index.add((s, RDFS.subClassOf, o))
    classes = {QUDT.Unit, QUDT.QuantityKind}
    changed = True
    while changed:  # all subclasses of qudt:Unit / qudt:QuantityKind
        changed = False
        for s, o in index.subject_objects(RDFS.subClassOf):
            if o in classes and s not in classes:
                classes.add(s)
                changed = True
    for cls in classes:
        for term in full.subjects(RDF.type, cls):
            if not isinstance(term, URIRef):
                continue
            for p in _KEEP:
                for o in full.objects(term, p):
                    if isinstance(o, URIRef):
                        index.add((term, p, o))
    return index


@lru_cache(maxsize=4)
def load_qudt_index(qudt_dir: str = DEFAULT_QUDT_DIR) -> Optional[Graph]:
    """Reduced QUDT vocabulary (cached), or None if data/qudt/ has no .ttl files."""
    files = qudt_files(qudt_dir)
    if not files:
        return None
    cache = _cache_file(files)
    if os.path.isfile(cache):
        try:
            return Graph().parse(cache, format="nt")
        except Exception:
            pass  # damaged cache: rebuild
    index = _build_index(files)
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        index.serialize(cache, format="nt", encoding="utf-8")
    except OSError:
        pass
    return index


def _hierarchy(index: Graph) -> Iterable:
    return index.triples((None, RDFS.subClassOf, None))


def context_for(model: Graph, index: Optional[Graph]) -> Graph:
    """Index triples of the units / quantity kinds referenced in `model` (plus the QUDT class
    hierarchy and the quantity kinds of those units, which the 223P rules may infer)."""
    context = Graph()
    if index is None:
        return context
    terms: Set[URIRef] = {o for p in _REFERENCES for o in model.objects(None, p) if isinstance(o, URIRef)}
    for unit in list(terms):
        terms.update(o for o in index.objects(unit, QUDT.hasQuantityKind))
    for term in terms:
        for t in index.triples((term, None, None)):
            context.add(t)
    for t in _hierarchy(index):
        context.add(t)
    return context


def unknown_terms(model: Graph, index: Optional[Graph]) -> Set[URIRef]:
    """Units / quantity kinds referenced in `model` that the QUDT index does not define (no rdf:type there).
    Empty without an index (no QUDT files: nothing can be told apart)."""
    if index is None:
        return set()
    terms = {o for p in REFERENCES for o in model.objects(None, p) if isinstance(o, URIRef)}
    return {t for t in terms if (t, RDF.type, None) not in index}
