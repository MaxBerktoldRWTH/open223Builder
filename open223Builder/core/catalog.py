"""
Class catalog of the 223P ontology.

Reads the class hierarchy, descriptions and the connection-point requirements (SHACL shapes)
of every s223 class from 223p.ttl. Parsing the ontology takes a few seconds, so the result is
cached as JSON in ~/.open223builder/cache and rebuilt automatically when the .ttl file changes.

The catalog drives the Entities tree (all equipment classes of the standard, not only the ones
with a hand-drawn symbol) and provides default connection points for classes that have no entry
in library.port_library.
"""

import hashlib
import json
import os

from open223Builder.core.paths import data_path
from functools import lru_cache
from typing import Dict, List, Optional

from open223Builder.core.namespaces import S223
import logging

log = logging.getLogger(__name__)

DEFAULT_ONTOLOGY_PATH = data_path("223p.ttl")
CACHE_DIR = os.path.join(os.path.expanduser("~"), ".open223builder", "cache")
CACHE_FORMAT_VERSION = 2

# Roots of the trees shown in the entity browser
PALETTE_ROOTS = ["Equipment", "Junction", "DomainSpace", "PhysicalSpace"]

CP_TYPES = ("InletConnectionPoint", "OutletConnectionPoint", "BidirectionalConnectionPoint")


def _local(uri) -> str:
    text = str(uri)
    return text[len(str(S223)):] if text.startswith(str(S223)) else text


# --- Building the catalog from the ontology (slow, cached) ----------------------------------

def _build_catalog(ttl_path: str) -> dict:
    import rdflib
    from rdflib import RDF, RDFS
    from rdflib.collection import Collection
    from rdflib.namespace import SH

    g = rdflib.Graph().parse(ttl_path, format="turtle")
    s223 = str(S223)

    def is_s223(node):
        return isinstance(node, rdflib.URIRef) and str(node).startswith(s223)

    # Media (to recognise sh:class values that are media)
    media = set(g.transitive_subjects(RDFS.subClassOf, S223["Substance-Medium"]))

    def media_in(node, depth=0) -> List[str]:
        """Media referenced inside a (qualified value) shape, in document/list order."""
        if node is None or depth > 8:
            return []
        found = []
        for cls in g.objects(node, SH["class"]):
            if cls in media:
                found.append(_local(cls))
        for value in g.objects(node, SH.hasValue):
            if value in media:
                found.append(_local(value))
        for key in (SH.node, SH.property):
            for child in g.objects(node, key):
                found += media_in(child, depth + 1)
        for key in (SH["or"], SH["and"], SH["xone"]):
            for lst in g.objects(node, key):
                for child in Collection(g, lst):
                    found += media_in(child, depth + 1)
        return found

    def own_ports(cls) -> List[dict]:
        ports = []
        for prop in g.objects(cls, SH.property):
            if g.value(prop, SH.path) != S223.hasConnectionPoint:
                continue
            qshape = g.value(prop, SH.qualifiedValueShape)
            count = g.value(prop, SH.qualifiedMinCount)
            if qshape is None or count is None or int(count) < 1:
                continue
            cp_type = next((_local(c) for c in g.objects(qshape, SH["class"]) if _local(c) in CP_TYPES), None)
            if cp_type is None:
                continue
            found_media = media_in(qshape)
            ports.append({
                "type": cp_type,
                "medium": found_media[0] if found_media else None,
                "count": min(int(count), 4),
            })
        return ports

    classes: Dict[str, dict] = {}
    roots = [S223[name] for name in PALETTE_ROOTS]
    relevant = set(roots)
    for root in roots:
        relevant |= set(g.transitive_subjects(RDFS.subClassOf, root))

    abstract = set(g.subjects(RDF.type, S223.AbstractClass))

    for cls in relevant:
        if not is_s223(cls):
            continue
        parents = sorted(_local(p) for p in g.objects(cls, RDFS.subClassOf) if p in relevant and p != cls)
        label = g.value(cls, RDFS.label)
        comment = g.value(cls, RDFS.comment)
        classes[_local(cls)] = {
            "label": str(label) if label else _local(cls),
            "comment": str(comment) if comment else "",
            "parents": parents,
            "abstract": cls in abstract,
            "ports": own_ports(cls),
        }

    return {"version": CACHE_FORMAT_VERSION, "source": os.path.abspath(ttl_path), "classes": classes}


def _cache_file(ttl_path: str) -> str:
    stat = os.stat(ttl_path)
    key = f"{os.path.abspath(ttl_path)}|{stat.st_size}|{int(stat.st_mtime)}|{CACHE_FORMAT_VERSION}"
    return os.path.join(CACHE_DIR, "catalog_" + hashlib.sha1(key.encode()).hexdigest()[:16] + ".json")


class ClassCatalog:
    def __init__(self, data: dict):
        self.classes: Dict[str, dict] = data.get("classes", {})
        children: Dict[str, List[str]] = {name: [] for name in self.classes}
        for name, info in self.classes.items():
            for parent in info["parents"]:
                children.setdefault(parent, []).append(name)
        self.children = {k: sorted(v) for k, v in children.items()}

    # --- hierarchy ---
    def __contains__(self, type_uri) -> bool:
        return _local(type_uri) in self.classes

    def ancestors(self, type_uri) -> List[str]:
        """Superclasses ordered by distance (nearest first), excluding the class itself."""
        result, queue, seen = [], list(self.classes.get(_local(type_uri), {}).get("parents", [])), set()
        while queue:
            name = queue.pop(0)
            if name in seen:
                continue
            seen.add(name)
            result.append(name)
            queue.extend(self.classes.get(name, {}).get("parents", []))
        return result

    def is_a(self, type_uri, ancestor: str) -> bool:
        return _local(type_uri) == ancestor or ancestor in self.ancestors(type_uri)

    def comment(self, type_uri) -> str:
        return self.classes.get(_local(type_uri), {}).get("comment", "")

    # --- connection points ---
    def required_ports(self, type_uri) -> List[dict]:
        """Connection points required by the SHACL shapes of the class and its superclasses."""
        merged = {}
        for name in [_local(type_uri)] + self.ancestors(type_uri):
            for port in self.classes.get(name, {}).get("ports", []):
                key = (port["type"], port["medium"])
                merged[key] = max(merged.get(key, 0), port["count"])
        ports = []
        for (cp_type, medium), count in merged.items():
            ports += [{"type": cp_type, "medium": medium}] * count
        return ports


@lru_cache(maxsize=4)
def load_catalog(ttl_path: str = DEFAULT_ONTOLOGY_PATH) -> ClassCatalog:
    """Load the class catalog (from the JSON cache when possible)."""
    if not os.path.isfile(ttl_path):
        return ClassCatalog({})
    cache = _cache_file(ttl_path)
    if os.path.isfile(cache):
        try:
            with open(cache, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("version") == CACHE_FORMAT_VERSION:
                return ClassCatalog(data)
        except (OSError, ValueError):
            pass
    data = _build_catalog(ttl_path)
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(cache, "w", encoding="utf-8") as f:
            json.dump(data, f)
    except OSError as e:
        log.error(f"Could not write catalog cache: {e}")
    return ClassCatalog(data)


def default_ports(type_uri, catalog: Optional[ClassCatalog] = None) -> List[dict]:
    """
    Port configurations (port_library format) for a class without a hand-made entry:
    inlets on the left, outlets on the right, bidirectional points at the bottom.
    """
    catalog = catalog or load_catalog()
    ports = catalog.required_ports(type_uri)
    sides = {
        "InletConnectionPoint": [p for p in ports if p["type"] == "InletConnectionPoint"],
        "OutletConnectionPoint": [p for p in ports if p["type"] == "OutletConnectionPoint"],
        "BidirectionalConnectionPoint": [p for p in ports if p["type"] == "BidirectionalConnectionPoint"],
    }
    result = []
    for cp_type, items in sides.items():
        n = len(items)
        for i, port in enumerate(items):
            t = (i + 1) / (n + 1)
            position = {"InletConnectionPoint": (0.0, t),
                        "OutletConnectionPoint": (1.0, t),
                        "BidirectionalConnectionPoint": (t, 1.0)}[cp_type]
            result.append({
                "type_uri": S223[cp_type],
                "medium": S223[port["medium"]] if port["medium"] else None,
                "position": position,
            })
    return result


if __name__ == "__main__":
    import sys
    import time

    t0 = time.time()
    cat = load_catalog(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_ONTOLOGY_PATH)
    print(f"{len(cat.classes)} classes ({time.time() - t0:.2f}s)")
    for name in ("Pump", "Radiator", "FanCoilUnit", "Luminaire", "HydronicHeatExchanger"):
        print(name, [(p['type_uri'].split('#')[-1], str(p['medium']).split('#')[-1], p['position'])
                     for p in default_ports(S223[name], cat)])
