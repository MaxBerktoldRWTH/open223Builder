"""
*Content* options of the IFC import (*File → Import IFC…*): which kinds of 223P content are taken
into the model. No Qt; used by `hvac_import.build_import`, edited in the dialog
(`ifc_options_ui.ContentPanel`), stored with the other options (`ifc_options.IfcImportOptions.content`).

The filters work on the converted graph after the check-tree selection, so they need no
re-conversion and also apply to 223 Turtle input. What they leave out takes everything that hangs on it
along (`hvac_import.dependents`: ports, properties, connections, parts, DomainSpaces of left-out rooms,
empty zones). Rules for what depends on the left-out content:

* **ports**: a connection point that loses all its connections through a filter is removed too, unless
  223P requires it for its owner's class (e.g. the air port of a Radiator) – `_dangling_ports`;
* **observed properties**: a sensor's observed property whose owner is left out (a DomainSpace) moves
  to the room that enclosed that DomainSpace, else to the sensor (`_rehost`); the sensor loses its
  observation location (223P: validation violation – PhysicalSpace is no allowed location);
* **properties** "sensor_values" keeps exactly the properties a kept sensor observes (223P requires one
  per sensor), "none" drops all (sensors without `observes` are a validation violation);
* **spatial** "storeys": rooms (IfcSpace, else spaces two levels below the root) are left out and their
  equipment is located in the storey; "none": no PhysicalSpaces at all;
* **unconnected equipment**: equipment without any connection is left out, except sensors / actuators,
  what they observe or act on, composites and their parts;
* **network** "air" / "water": equipment that is only on the other network (`hvac_import.networks_of`) and
  connections of the other network's medium are left out; equipment on both keeps its ports;
* systems / zones that lose all members are left out;
* **IFC metadata** is stripped from the loaded items *after* the layout (the floor plan needs the
  GlobalIds) – `strip_ifc_metadata`.
"""
from dataclasses import asdict, dataclass, field, fields
from typing import Dict, Iterable, List, Optional, Set

import rdflib
from rdflib import BNode, RDF, URIRef

from open223Builder.core.namespaces import S223

PROPERTY_MODES = ("all", "sensor_values", "none")
SPATIAL_MODES = ("full", "storeys", "none")
NETWORK_MODES = ("both", "air", "water")


@dataclass
class ContentOptions:
    properties: str = "all"           # PROPERTY_MODES
    domain_spaces: bool = True
    room_air: bool = True             # air connections terminals / radiators <-> room DomainSpace
    zones: bool = True
    systems: bool = True
    spatial: str = "full"             # SPATIAL_MODES
    unconnected: bool = True          # keep equipment without any connection
    network: str = "both"             # NETWORK_MODES
    ifc_metadata: bool = True         # keep IFC references (GlobalId, class, names) on the elements

    def is_default(self) -> bool:
        return self == ContentOptions()

    def summary(self) -> str:
        """Short text of what is left out ("everything" when nothing is)."""
        out = []
        if self.properties == "sensor_values":
            out.append("only sensor datapoints")
        elif self.properties == "none":
            out.append("no datapoints")
        if not self.domain_spaces:
            out.append("no domain spaces")
        elif not self.room_air:
            out.append("no room-air links")
        if not self.zones:
            out.append("no zones")
        if not self.systems:
            out.append("no systems")
        if self.spatial == "storeys":
            out.append("no rooms")
        elif self.spatial == "none":
            out.append("no spaces")
        if not self.unconnected:
            out.append("no unconnected equipment")
        if self.network != "both":
            out.append(f"{self.network} network only")
        if not self.ifc_metadata:
            out.append("no IFC metadata")
        return "everything" if not out else ", ".join(out)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data) -> "ContentOptions":
        out = cls()
        if not isinstance(data, dict):
            return out
        choices = {"properties": PROPERTY_MODES, "spatial": SPATIAL_MODES, "network": NETWORK_MODES}
        for f in fields(cls):
            if f.name not in data:
                continue
            value = data[f.name]
            if f.name in choices:
                if value in choices[f.name]:
                    setattr(out, f.name, value)
            else:
                setattr(out, f.name, bool(value))
        return out


@dataclass
class ContentResult:
    graph: rdflib.Graph
    left_out: Dict[str, int] = field(default_factory=dict)   # category -> number of elements
    moved_properties: int = 0                                 # observed properties re-hosted
    kept_ports: int = 0                                       # ports kept because 223P requires them

    def summary(self) -> str:
        parts = [f"{n} {k}" for k, n in self.left_out.items() if n]
        return ("left out " + ", ".join(parts)) if parts else ""


# --- helpers -------------------------------------------------------------------------------------

def _owner(g, cp):
    return g.value(cp, S223.isConnectionPointOf) or next(g.subjects(S223.hasConnectionPoint, cp), None)


def _connections(g, cp) -> Set:
    return set(g.objects(cp, S223.connectsThrough)) | set(g.subjects(S223.connectsAt, cp))


def _present(g, iri) -> bool:
    return (iri, RDF.type, None) in g


def _medium(g, node):
    return g.value(node, S223.hasMedium) or g.value(node, S223.ofMedium)


def _view(preview, g):
    """An HvacPreview over `g` (same elements) for hvac_import.dependents / networks_of."""
    from open223Builder.app.dialogs.hvac_import import HvacPreview
    return HvacPreview(path=preview.path, graph=g, elements=preview.elements, from_ifc=preview.from_ifc,
                       report=preview.report)


def _without(g: rdflib.Graph, drop: Set) -> rdflib.Graph:
    out = rdflib.Graph()
    for prefix, ns in g.namespaces():
        out.bind(prefix, ns)
    for s, p, o in g:
        if s in drop or o in drop:
            continue
        out.add((s, p, o))
    return out


def _drop_orphan_bnodes(g: rdflib.Graph) -> None:
    """Remove blank-node subtrees no IRI points to any more (e.g. references of dropped properties)."""
    while True:
        referenced = {o for o in g.objects() if isinstance(o, BNode)}
        orphans = {s for s in g.subjects() if isinstance(s, BNode) and s not in referenced}
        if not orphans:
            return
        for b in orphans:
            g.remove((b, None, None))


def _class_names(g, iri) -> List[str]:
    ns = str(S223)
    return [str(t)[len(ns):] for t in g.objects(iri, RDF.type) if str(t).startswith(ns)]


def _required_ports(catalog, g, owner) -> List[dict]:
    out: List[dict] = []
    for name in _class_names(g, owner):
        if name in catalog.classes:
            out += catalog.required_ports(S223[name])
    return out


def _satisfies(g, cp, port: dict) -> bool:
    from open223Builder.core.media import medium_ancestors
    if port["type"] not in _class_names(g, cp):
        return False
    return port["medium"] is None or port["medium"] in medium_ancestors(_medium(g, cp))


def _dangling_ports(g: rdflib.Graph, before: rdflib.Graph, catalog, result: ContentResult) -> Set:
    """Ports that had a connection in `before` and have none in `g` – minus those 223P requires."""
    candidates = [cp for cp in set(before.subjects(S223.connectsThrough, None)) | set(before.objects(None, S223.connectsAt))
                  if _present(g, cp) and not _connections(g, cp)]
    drop: Set = set()
    for cp in sorted(candidates, key=str):
        owner = _owner(g, cp)
        if owner is None:
            drop.add(cp)
            continue
        remaining = [p for p in g.objects(owner, S223.hasConnectionPoint) if p not in drop and p != cp]
        needed = False
        for port in _required_ports(catalog, g, owner):
            if _satisfies(g, cp, port):
                same = [p for p in remaining if _satisfies(g, p, port)]
                count = sum(1 for q in _required_ports(catalog, g, owner) if q == port)
                if len(same) < count:
                    needed = True
                    break
        if needed:
            result.kept_ports += 1
        else:
            drop.add(cp)
    return drop


# --- main ----------------------------------------------------------------------------------------

def apply(preview, graph: rdflib.Graph, options: Optional[ContentOptions], catalog=None) -> ContentResult:
    """`graph` (the selected part of `preview.graph`) with the content options applied."""
    from open223Builder.app.dialogs.hvac_import import dependents, network_of_medium, networks_of
    if options is None or _only_metadata(options):        # IFC metadata: strip_ifc_metadata after loading
        return ContentResult(graph)
    if catalog is None:
        from open223Builder.core.catalog import load_catalog
        catalog = load_catalog()
    el = preview.elements
    result = ContentResult(graph)
    count = result.left_out
    original = graph
    g = graph

    def kind_of(iri):
        return el[iri].kind if iri in el else None

    def present_of(kind):
        return [iri for iri, e in el.items() if e.kind == kind and _present(g, iri)]

    # --- phase A: seeds of the structural filters --------------------------------------------------
    seeds: Dict[str, Set] = {}
    if not options.systems:
        seeds["systems"] = set(g.subjects(RDF.type, S223.System))
    if not options.zones:
        seeds["zones"] = set(g.subjects(RDF.type, S223.Zone))
    relocate: Dict[URIRef, URIRef] = {}
    if options.spatial != "full":
        spaces = present_of("space")
        if options.spatial == "none":
            seeds["spaces"] = set(spaces)
        else:
            rooms = _rooms(g, el, spaces)
            seeds["rooms"] = rooms
            for room in rooms:
                storey = el[room].storey if room in el else None
                if storey is not None and storey not in rooms:
                    relocate[room] = storey
    if not options.domain_spaces:
        seeds["domain spaces"] = set(present_of("domain"))
    elif not options.room_air:
        domains = set(present_of("domain"))
        links = set()
        for ds in domains:
            for cp in g.objects(ds, S223.hasConnectionPoint):
                links |= _connections(g, cp)
        seeds["room-air links"] = links
    if options.network != "both":
        nets = networks_of(_view(preview, g))
        other = {"air": "water", "water": "air"}[options.network]
        off_eq = {iri for iri, n in nets.items() if options.network not in n and _present(g, iri)}
        off_conn = {c for c in present_of("connection") if network_of_medium(_medium(g, c)) == other}
        seeds["other network"] = off_eq | off_conn

    excluded = set().union(*seeds.values()) if seeds else set()
    if excluded:
        drop = dependents(_view(preview, g), excluded)
        for name, s in seeds.items():
            count[name] = len(s)
        # equipment located in a left-out room -> its storey
        additions = []
        for room, storey in relocate.items():
            for eq in g.subjects(S223.hasPhysicalLocation, room):
                if eq not in drop and (eq, S223.hasPhysicalLocation, storey) not in g:
                    additions.append((eq, S223.hasPhysicalLocation, storey))
        keep_props = _rehost(g, drop, options, additions, result)
        drop -= keep_props
        g = _without(g, drop)
        for t in additions:
            g.add(t)

    # --- phase B: equipment without any connection -------------------------------------------------
    if not options.unconnected:
        loose = _unconnected(g, el, kind_of)
        if loose:
            count["unconnected equipment"] = len(loose)
            drop = dependents(_view(preview, g), loose)
            g = _without(g, drop)

    # --- phase C: ports left without connection, empty systems / zones ------------------------------
    if g is not original:
        dangling = _dangling_ports(g, original, catalog, result)
        if dangling:
            g = _without(g, dangling)
        empty = {s for s in g.subjects(RDF.type, S223.System)
                 if not list(g.objects(s, S223.hasMember)) and list(original.objects(s, S223.hasMember))}
        empty |= {z for z in g.subjects(RDF.type, S223.Zone) if not list(g.objects(z, S223.hasDomainSpace))}
        if empty:
            count["empty systems/zones"] = len(empty)
            g = _without(g, empty)

    # --- phase D: properties -------------------------------------------------------------------------
    if options.properties != "all":
        props = set(g.objects(None, S223.hasProperty)) | set(g.objects(None, S223.observes)) | \
            set(g.objects(None, S223.actuatedByProperty))
        if options.properties == "sensor_values":
            observed = {p for s, p in g.subject_objects(S223.observes) if _present(g, s)}
            props -= observed
        if props:
            count["datapoints"] = len(props)
            g = _without(g, props)

    if g is not original:
        _drop_orphan_bnodes(g)
    result.graph = g
    return result


def _only_metadata(options: ContentOptions) -> bool:
    """True if IFC metadata is the only non-default option (handled after loading)."""
    other = ContentOptions(**{**options.to_dict(), "ifc_metadata": True})
    return other.is_default()


def _rooms(g, el, spaces) -> Set:
    """Rooms among the spaces: ifcOWL IfcSpace, else (no ifcOWL classes) leaf spaces two levels deep."""
    from open223Builder.core.namespaces import IFCOWL
    typed = {s for s in spaces if (s, RDF.type, IFCOWL.IfcSpace) in g}
    if typed or any(t for s in spaces for t in g.objects(s, RDF.type) if str(t).startswith(str(IFCOWL))):
        return typed
    space_set = set(spaces)
    out = set()
    for s in spaces:
        if any(c in space_set for c in g.objects(s, S223.contains)):
            continue                                     # has child spaces
        parent = next((p for p in g.subjects(S223.contains, s) if p in space_set), None)
        if parent is not None and any(p in space_set for p in g.subjects(S223.contains, parent)):
            out.add(s)
    return out


def _rehost(g, drop: Set, options: ContentOptions, additions: list, result: ContentResult) -> Set:
    """Observed properties of kept sensors whose owner goes: move them (room of the DomainSpace, else the
    sensor). Returns the properties to keep."""
    if options.properties == "none":
        return set()
    keep = set()
    for sensor, prop in g.subject_objects(S223.observes):
        if sensor in drop or prop not in drop:
            continue
        owners = list(g.subjects(S223.hasProperty, prop))
        if owners and not all(o in drop for o in owners):
            continue
        new_owner = None
        for owner in owners:
            room = next((r for r in g.subjects(S223.encloses, owner) if r not in drop), None)
            if room is not None:
                new_owner = room
                break
        additions.append((new_owner if new_owner is not None else sensor, S223.hasProperty, prop))
        keep.add(prop)
        result.moved_properties += 1
    return keep


def _unconnected(g, el, kind_of) -> Set:
    """Equipment (no junctions) without any connection; sensors / actuators, their targets, composites
    and parts are kept."""
    relations = (S223.observes, S223.hasObservationLocation, S223.hasReferenceLocation, S223.actuates,
                 S223.actuatedByProperty)
    targets = set()
    for p in (S223.hasObservationLocation, S223.hasReferenceLocation, S223.actuates):
        targets |= set(g.objects(None, p))
    out = set()
    for iri, e in el.items():
        if e.kind != "equipment" or e.cls == "Junction" or not _present(g, iri):
            continue
        if any((iri, p, None) in g for p in relations) or iri in targets:
            continue
        if (iri, S223.contains, None) in g or (None, S223.contains, iri) in g:
            continue
        if any(_connections(g, cp) for cp in g.objects(iri, S223.hasConnectionPoint)):
            continue
        out.add(iri)
    return out


# --- after loading -------------------------------------------------------------------------------

def strip_ifc_metadata(scene, items: Iterable) -> int:
    """Remove the IFC references of the loaded items (no undo of its own: part of the import) and the IFC
    project nodes kept in the pass-through. Returns the number of items changed."""
    from open223Builder.ifc.reference import IFC_PROJECT_PREFIX
    changed = 0
    for item in items:
        if getattr(item, 'ifc_reference', None) is not None:
            item.ifc_reference = None
            changed += 1
    store = getattr(scene, 'passthrough', None)
    if store is not None:
        for s in {s for s in store.graph.subjects() if str(s).startswith(IFC_PROJECT_PREFIX)}:
            store.graph.remove((s, None, None))
    return changed
