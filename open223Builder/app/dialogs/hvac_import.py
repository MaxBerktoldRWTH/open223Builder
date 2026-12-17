"""
File → Import IFC… (spec F4): read the HVAC structure of an IFC file (directly, with
ifcopenshell) – or a 223 Turtle file from another tool – into the canvas.

Steps (one undo step for the whole import):

1. `read_preview(path)` reads an IFC file (converted by the open223-ifc package, ifc/converter.py) or a 223 Turtle file
   from another tool and classifies its elements (rooms, equipment, connections,
   systems), finds the room and storey of every equipment item and the elements that cannot be drawn.
2. The dialog shows no element preview: everything converted is imported. It shows the counts, the
   converter's report and *IFC data issues*, the layout choice and the options. For .ifc input these are
   the open223-ifc options (ifc/options.py, widgets in app/dialogs/ifc_options_ui.py, remembered in the
   settings): *Conversion options* (rules profiles / files, 223P ontology; *Re-convert* = dialog result
   `RECONVERT`) and *Floor plan layout settings* (passed to `tool_layout_graph`). For every input the
   collapsible *Content* (ifc/content.py) chooses kinds of content to leave out (datapoints,
   domain spaces, room-air links, zones, systems, rooms / spaces, unconnected equipment, a network, IFC
   metadata); applied in `build_import` before the layout.
3. `build_import(scene, preview, excluded=(), ifc_path)` loads the graph with the IRIs unchanged (no
   remapping), skips elements already in the model, reuses rooms already in the model (same IRI, or same
   IFC GlobalId from the rooms' IFC references) and places the new elements with the auto layout
   (app/layout/auto_layout.py). `excluded` (scripts / tests only) leaves out single elements together with
   everything that hangs on them (`dependents`). For a 223 Turtle file, `ifc_path` is the .ifc used for
   the floor plan layout.
   **.ifc input + floor plan:** the layout comes from open223-ifc as well (`tool_layout_graph`:
   `open223_ifc.plan_layout` on the *filtered* graph, so left-out elements take no space); model +
   `visu:` layout are loaded as one Turtle file like *File → Open* (pages, port side hints, routes
   along the IFC runs). Items the tool leaves unplaced (parts, no IFC position) get the auto layout.
   The result is a new project: no undo step (`HvacImportResult.command` is None, history cleared).

`read_preview`, `dependents` and `filtered_graph` have no Qt widgets and are tested directly.
"""
import html
import os
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Iterable, List, Optional, Set

import rdflib
from rdflib import RDF, RDFS, URIRef

from open223Builder.core.namespaces import S223
from open223Builder.core.catalog import load_catalog

KINDS = ("space", "domain", "equipment", "connection", "system")
RECONVERT = 2           # dialog result: convert the .ifc again with changed conversion options


@dataclass
class Element:
    iri: URIRef
    kind: str                       # one of KINDS
    cls: str                        # local name of the 223 class
    label: str = ""
    room: Optional[URIRef] = None   # equipment: room it belongs to; room: itself
    storey: Optional[URIRef] = None
    systems: List[URIRef] = field(default_factory=list)
    container: Optional[URIRef] = None   # equipment inside other equipment (s223:contains)

    def text(self) -> str:
        return self.label or str(self.iri).split('#')[-1]


@dataclass
class HvacPreview:
    path: str
    graph: rdflib.Graph
    elements: Dict[URIRef, Element] = field(default_factory=dict)
    not_drawable: List[URIRef] = field(default_factory=list)    # e.g. equipment without rdf:type
    from_ifc: bool = False          # converted from an .ifc file (GlobalIds already in the graph)
    report: object = None           # open223_ifc.ConversionReport for IFC input

    def of_kind(self, kind: str) -> List[Element]:
        return [e for e in self.elements.values() if e.kind == kind]

    def counts(self) -> Dict[str, int]:
        counts = {k: 0 for k in KINDS}
        for e in self.elements.values():
            counts[e.kind] += 1
        return counts


def _local(iri) -> str:
    return str(iri).split('#')[-1].split('/')[-1]


def _kind(catalog, cls) -> Optional[str]:
    if cls == S223.System:
        return "system"
    if cls == S223.DomainSpace:
        return "domain"
    if cls in (S223.Connection, S223.Pipe, S223.Duct, S223.Conductor):
        return "connection"
    name = _local(cls)
    if name not in catalog.classes:
        return None
    if catalog.is_a(cls, 'PhysicalSpace'):
        return "space"
    if catalog.is_a(cls, 'Equipment') or catalog.is_a(cls, 'Junction'):
        return "equipment"
    return None


def read_preview(path: str, options=None) -> HvacPreview:
    """Preview of an IFC file (converted with open223-ifc, ifc/converter.py) or of a 223 Turtle file.
    options: app/ifc_options.IfcImportOptions (rules profiles, ontology); None = open223-ifc defaults."""
    catalog = load_catalog()
    if path.lower().endswith(".ifc"):
        from open223Builder.ifc import converter as ifc_converter
        args = options.convert_args(ifc_converter.default_profiles()) if options is not None else {}
        g, report = ifc_converter.convert(path, **args)
        preview = preview_from_graph(g, path, catalog)
        preview.from_ifc = True
        preview.report = report
        return preview
    g = rdflib.Graph()
    g.parse(path, format="turtle")
    return preview_from_graph(g, path, catalog)


def preview_from_graph(g: rdflib.Graph, path: str, catalog=None) -> HvacPreview:
    catalog = catalog or load_catalog()
    preview = HvacPreview(path=path, graph=g)
    for s, cls in g.subject_objects(RDF.type):
        if not isinstance(s, URIRef) or s in preview.elements:
            continue
        kind = _kind(catalog, cls)
        if kind is None:
            continue
        label = g.value(s, RDFS.label)
        preview.elements[s] = Element(s, kind, _local(cls), str(label) if label is not None else "")
    el = preview.elements

    # rooms: spaces without child spaces; storey = the space that contains the room
    children = defaultdict(list)
    for parent, child in g.subject_objects(S223.contains):
        if parent in el and child in el:
            if el[parent].kind == "space" and el[child].kind == "space":
                children[parent].append(child)
            elif el[parent].kind == "equipment" and el[child].kind == "equipment":
                el[child].container = parent
    for space in preview.of_kind("space"):
        if not children[space.iri]:
            space.room = space.iri
            parents = [p for p in g.subjects(S223.contains, space.iri) if p in el and el[p].kind == "space"]
            space.storey = parents[0] if parents else None
    room_of_ds = {}
    for room, ds in g.subject_objects(S223.encloses):
        if room in el and ds in el:
            room_of_ds.setdefault(ds, room)

    def owner_of_cp(cp):
        return g.value(cp, S223.isConnectionPointOf) or next(g.subjects(S223.hasConnectionPoint, cp), None)

    neighbours = defaultdict(set)
    for conn in g.subjects(RDF.type, None):
        if conn in el and el[conn].kind == "connection":
            owners = [owner_of_cp(cp) for cp in g.objects(conn, S223.connectsAt)]
            owners = [o for o in owners if o is not None]
            for a in owners:
                for b in owners:
                    if a != b:
                        neighbours[a].add(b)

    for eq in preview.of_kind("equipment"):
        room = g.value(eq.iri, S223.hasPhysicalLocation)
        if room not in el or el[room].kind != "space":
            room = None
        if room is None:
            obs = g.value(eq.iri, S223.hasObservationLocation)
            room = room_of_ds.get(obs)
        if room is None:
            room = next((room_of_ds[n] for n in sorted(neighbours[eq.iri], key=str) if n in room_of_ds), None)
        eq.room = room
        if room is not None and room in el:
            eq.storey = el[room].storey
    for system in preview.of_kind("system"):
        for member in g.objects(system.iri, S223.hasMember):
            if member in el:
                el[member].systems.append(system.iri)

    # subjects with connection points or system membership but no drawable type
    candidates = set(g.subjects(S223.hasConnectionPoint, None)) | set(g.objects(None, S223.hasMember))
    preview.not_drawable = sorted((s for s in candidates if isinstance(s, URIRef) and s not in el), key=str)
    return preview


def network_of_medium(medium) -> Optional[str]:
    """"air" for air, "water" for water, glycol, steam and refrigerants, else None."""
    from open223Builder.core.media import medium_ancestors
    names = medium_ancestors(medium)
    if "Fluid-Air" in names:
        return "air"
    if "Fluid-Water" in names or "Fluid-Refrigerant" in names:
        return "water"
    return None


def networks_of(preview: HvacPreview) -> Dict[URIRef, FrozenSet[str]]:
    """
    Network(s) of every equipment item / junction for *Separate air and hydraulic networks*:
    the networks ("air", "water") of its connection points that are connected to other equipment;
    without such ports those of its unconnected ports, then those of ports that only lead to spaces
    (the air side of a radiator to its room does not count while the radiator has a connected pipe).
    Items without ports (sensors) take the networks of what they observe or actuate.
    Elements missing from the result (rooms, DomainSpaces, room sensors) belong to all networks.
    """
    g, el = preview.graph, preview.elements

    def owner(cp):
        return g.value(cp, S223.isConnectionPointOf) or next(g.subjects(S223.hasConnectionPoint, cp), None)

    def medium(cp):
        return g.value(cp, S223.ofMedium) or g.value(cp, S223.hasMedium)

    result: Dict[URIRef, FrozenSet[str]] = {}
    for e in preview.of_kind("equipment"):
        connected, loose, to_space = set(), set(), set()
        for cp in g.objects(e.iri, S223.hasConnectionPoint):
            net = network_of_medium(medium(cp))
            if net is None:
                continue
            conns = set(g.subjects(S223.connectsAt, cp)) | set(g.objects(cp, S223.connectsThrough))
            others = [owner(other) for c in conns for other in g.objects(c, S223.connectsAt) if other != cp]
            others = [o for o in others if o is not None and o != e.iri]
            if any(o not in el or el[o].kind not in ("space", "domain") for o in others):
                connected.add(net)
            elif others:
                to_space.add(net)
            else:
                loose.add(net)
        nets = connected or loose or to_space
        if nets:
            result[e.iri] = frozenset(nets)
    for e in preview.of_kind("equipment"):
        if e.iri in result:
            continue
        for p in (S223.hasObservationLocation, S223.actuates):
            target = g.value(e.iri, p)
            if target is None:
                continue
            if target in result:
                result[e.iri] = result[target]
                break
            net = network_of_medium(medium(target))
            if net is not None:
                result[e.iri] = frozenset({net})
                break
    return result


def dependents(preview: HvacPreview, excluded: Iterable[URIRef], kept_rooms: Iterable[URIRef] = ()) -> Set[URIRef]:
    """
    Everything that has to be left out with the excluded elements: their connection points and
    properties, contained equipment, connections touching a left-out connection point, and the
    DomainSpaces of left-out rooms (unless another kept room encloses them).
    `kept_rooms` are rooms that are left out of the file but exist in the model already (reused):
    their DomainSpaces stay.
    """
    g, el = preview.graph, preview.elements
    drop = set(excluded)
    kept_rooms = set(kept_rooms)
    queue = list(drop)
    while queue:
        s = queue.pop()
        new = set()
        new.update(g.objects(s, S223.hasConnectionPoint))
        new.update(g.subjects(S223.isConnectionPointOf, s))
        new.update(g.objects(s, S223.hasProperty))
        if s in el and el[s].kind == "equipment":
            new.update(g.objects(s, S223.contains))
        if s in el and el[s].kind == "space" and s not in kept_rooms:
            for ds in g.objects(s, S223.encloses):
                others = [r for r in g.subjects(S223.encloses, ds) if r not in drop or r in kept_rooms]
                if not others:
                    new.add(ds)
        # a connection point that goes: its connections go too
        if g.value(s, S223.isConnectionPointOf) is not None or (None, S223.hasConnectionPoint, s) in g:
            new.update(g.objects(s, S223.connectsThrough))
            new.update(g.subjects(S223.connectsAt, s))
        for n in new:
            if isinstance(n, URIRef) and n not in drop:
                drop.add(n)
                queue.append(n)
    # zones whose DomainSpaces are all left out (s223:Zone needs at least one)
    for zone in set(g.subjects(RDF.type, S223.Zone)):
        members = set(g.objects(zone, S223.hasDomainSpace))
        if members and members <= drop:
            drop.add(zone)
    return drop


def filtered_graph(preview: HvacPreview, drop: Set[URIRef], keep_objects: Iterable[URIRef] = ()) -> rdflib.Graph:
    """The preview graph without the dropped subjects; links *to* `keep_objects` (reused rooms) stay."""
    keep_objects = set(keep_objects)
    out = rdflib.Graph()
    for prefix, ns in preview.graph.namespaces():
        out.bind(prefix, ns)
    for s, p, o in preview.graph:
        if s in drop or (o in drop and o not in keep_objects):
            continue
        out.add((s, p, o))
    return out


# --- import into a scene ------------------------------------------------------------------------

@dataclass
class HvacImportResult:
    items: list = field(default_factory=list)       # new top-level items
    reused_rooms: int = 0
    skipped_existing: int = 0
    not_drawn: int = 0
    plan_pages: int = 0                              # storey pages of the floor plan layout
    proxies: int = 0                                 # proxies on further network pages
    routed: int = 0                                  # pipes/ducts drawn along their IFC runs (tool layout)
    layout_summary: str = ""                         # open223-ifc LayoutReport.summary()
    content_summary: str = ""                        # import_content.ContentResult.summary()
    command: object = None                          # None: loaded like File → Open (tool layout, no undo)


def tool_layout_graph(preview: HvacPreview, graph: rdflib.Graph, separate_networks: bool = False,
                      route_runs: bool = True, grid: Optional[float] = None,
                      layout_options: Optional[dict] = None):
    """(model + open223-ifc floor plan layout as one graph, LayoutReport) for an .ifc preview.
    `graph` is the filtered model; the layout is computed for it only. No Qt.
    layout_options: further open223_ifc.LayoutOptions fields (IfcImportOptions.layout_overrides());
    grid is always the canvas grid, separate_networks / route_runs win over the same keys there."""
    from open223Builder.ifc import converter as ifc_converter
    if grid is None:
        from open223Builder.app.scene.items import CanvasProperties
        grid = CanvasProperties.grid_size
    options = {k: v for k, v in (layout_options or {}).items() if v is not None}
    options.update(grid=grid, networks=separate_networks, route_runs=route_runs)
    layout, report = ifc_converter.plan_layout(graph, preview.report, ifc_converter.read_plan(preview.path),
                                               **options)
    merged = rdflib.Graph()
    for prefix, ns in list(graph.namespaces()) + list(layout.namespaces()):
        merged.bind(prefix, ns, override=False)
    merged += graph
    merged += layout
    return merged, report


def build_import(scene, preview: HvacPreview, excluded: Iterable[URIRef] = (),
                 ifc_path: Optional[str] = None, layout=True,
                 separate_networks: bool = False, route_runs: bool = True,
                 layout_options: Optional[dict] = None, content=None) -> HvacImportResult:
    """Load the selected part of the preview into the scene and return one command (not pushed yet).
    layout: "plan" = floor plan per storey from the IFC coordinates (needs an .ifc), rest schematic;
    True / "auto" = schematic auto layout; False = none.
    separate_networks (floor plan only): one page per storey and network (air / hydraulics).
    route_runs (.ifc floor plan only): pipes / ducts along their IFC runs.
    layout_options (.ifc floor plan only): further open223-ifc layout settings (tool_layout_graph).
    content: import_content.ContentOptions (what kinds of content are taken; None = everything).
    .ifc input + "plan" into an empty model: open223-ifc layout, loaded like File → Open, `command` None."""
    plan_cmd = None
    from open223Builder.app.scene.items import PhysicalSpace, DomainSpace
    from open223Builder.app.scene.commands import (AddContainedItemCommand, AddEnclosedSpaceCommand,
                                             CompoundCommand, InsertItemsCommand)
    from open223Builder.app.persistence import load_from_turtle
    from open223Builder.app.layout import auto_layout
    from open223Builder.ifc.reference import read_ifc_reference

    result = HvacImportResult()
    el = preview.elements
    in_scene = {getattr(i, 'inst_uri', None): i for i in scene.items() if getattr(i, 'inst_uri', None) is not None}

    # rooms already in the model: same IRI, or same IFC GlobalId (from the rooms' IFC references)
    rename: Dict[URIRef, URIRef] = {}
    existing_rooms = {s.ifc_reference.global_id: s for s in scene.items()
                      if isinstance(s, PhysicalSpace) and s.ifc_reference is not None}
    for space in preview.of_kind("space"):
        own = read_ifc_reference(preview.graph, space.iri)
        if own is not None and own.global_id in existing_rooms and existing_rooms[own.global_id].inst_uri != space.iri:
            rename[space.iri] = existing_rooms[own.global_id].inst_uri
    reused = {iri for iri in el if el[iri].kind == "space" and (iri in in_scene or iri in rename)}
    existing_other = {iri for iri in el if el[iri].kind != "space" and iri in in_scene}
    existing_other |= {z for z in preview.graph.subjects(RDF.type, S223.Zone) if z in in_scene}
    result.reused_rooms = len(reused)
    result.skipped_existing = len(existing_other)

    drop = dependents(preview, set(excluded) | existing_other | reused, kept_rooms=reused)
    graph = filtered_graph(preview, drop, keep_objects=reused)
    # relations from the file to reused rooms, applied after loading
    relations_to_reused = []
    for room in reused:
        target = rename.get(room, room)
        for ds in preview.graph.objects(room, S223.encloses):
            if ds not in drop:
                relations_to_reused.append(("encloses", target, ds))
        for parent in preview.graph.subjects(S223.contains, room):
            if parent not in drop:
                relations_to_reused.append(("contains", parent, target))
        for child in preview.graph.objects(room, S223.contains):
            if child not in drop:
                relations_to_reused.append(("contains", target, child))
        if room in rename:   # equipment located in the file's room -> the existing room
            for s in list(graph.subjects(S223.hasPhysicalLocation, room)):
                graph.remove((s, S223.hasPhysicalLocation, room))
                graph.add((s, S223.hasPhysicalLocation, target))

    # content options (import_content.py): leave out kinds of content, before the layout
    from open223Builder.ifc import content as import_content
    filtered = import_content.apply(preview, graph, content)
    graph = filtered.graph
    result.content_summary = filtered.summary()
    strip_ifc = content is not None and not content.ifc_metadata

    # .ifc into an empty model: model + open223-ifc layout in one file, loaded like File → Open
    tool_layout = (layout == "plan" and preview.from_ifc and not reused and not existing_other
                   and not in_scene)
    layout_report = None
    if tool_layout:
        graph, layout_report = tool_layout_graph(preview, graph, separate_networks, route_runs,
                                                 layout_options=layout_options)

    before = set(scene.items())
    with tempfile.NamedTemporaryFile(suffix=".ttl", delete=False) as handle:
        tmp = handle.name
    try:
        graph.serialize(destination=tmp, format="turtle")
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            ok = load_from_turtle(scene, tmp, remap_uris=False)
    finally:
        os.remove(tmp)
    if not ok:
        raise ValueError(f"Could not load {preview.path}")
    report = getattr(scene, 'load_report', {}) or {}
    result.not_drawn = report.get('not_drawn', 0)
    new_items = [i for i in scene.items() if i not in before]
    top_level = [i for i in new_items if i.parentItem() is None]
    result.items = top_level

    if tool_layout:
        _finish_tool_layout(scene, result, top_level, layout_report)
        if strip_ifc:               # after the layout: the floor plan needs the GlobalIds
            import_content.strip_ifc_metadata(scene, new_items)
        return result

    command = CompoundCommand("Import IFC")
    command.add_command(InsertItemsCommand(scene, top_level, name="Import IFC"))
    now = {getattr(i, 'inst_uri', None): i for i in scene.items() if getattr(i, 'inst_uri', None) is not None}
    for kind, a, b in relations_to_reused:
        container, item = now.get(a), now.get(b)
        if container is None or item is None:
            continue
        if kind == "encloses" and isinstance(container, PhysicalSpace) and isinstance(item, DomainSpace):
            if item.inst_uri not in container.enclosed_domain_spaces:
                command.add_command(AddEnclosedSpaceCommand(container, item))
        elif kind == "contains" and isinstance(container, PhysicalSpace) and isinstance(item, PhysicalSpace):
            if item not in container.contained_items:
                command.add_command(AddContainedItemCommand(container, item))
    command.execute()           # relations must exist before the layout looks at them
    plan_source = preview.path if preview.from_ifc else ifc_path
    if layout == "plan" and plan_source:
        from open223Builder.app.layout import plan_layout
        from open223Builder.ifc.converter import read_plan
        networks = networks_of(preview) if separate_networks else None
        plan_cmd, placed = plan_layout.plan_command(scene, top_level, read_plan(plan_source), networks=networks)
        if plan_cmd is not None:
            plan_cmd.execute()
            command.add_command(plan_cmd)
            done = set(placed)
            scene.unplaced_items = [i for i in getattr(scene, 'unplaced_items', []) if i not in done]
            result.plan_pages = len(plan_cmd.pages)
            result.proxies = len(plan_cmd.proxies)
    if layout:                  # schematic layout for the rest (all of it without a floor plan)
        layout_command = auto_layout.arrange_command(scene, "unplaced")
        if layout_command is not None:
            layout_command.execute()
            command.add_command(layout_command)
            placed = set(layout_command.placed)
            scene.unplaced_items = [i for i in scene.unplaced_items if i not in placed]
    if plan_source and layout == "plan":
        from open223Builder.app.layout import port_layout     # the auto layout orients its own items
        port_layout.orient_ports(top_level)
        for proxy in getattr(plan_cmd, 'proxies', []):        # proxies show the oriented ports
            proxy.refresh_ports()
    if strip_ifc:
        import_content.strip_ifc_metadata(scene, new_items)
    result.command = _AlreadyDone(command)
    return result


def _finish_tool_layout(scene, result: HvacImportResult, top_level, layout_report) -> HvacImportResult:
    """After loading model + open223-ifc layout: canvas settings of the file, auto layout for what the
    tool left unplaced, ports facing their partners (hinted ports keep their side). No undo step."""
    from open223Builder.app.layout import auto_layout
    from open223Builder.app.scene import canvas_settings
    from open223Builder.app.layout import port_layout
    from open223Builder.app.scene.proxies import ProxyItem
    loaded = getattr(scene, 'loaded_canvas', None) or {}
    if loaded:
        canvas_settings.apply_canvas(scene, loaded.get('width', scene.canvas_width),
                                     loaded.get('height', scene.canvas_height), loaded.get('grid_size'))
    if getattr(scene, 'unplaced_items', None):
        layout_command = auto_layout.arrange_command(scene, "unplaced")
        if layout_command is not None:
            layout_command.execute()
            placed = set(layout_command.placed)
            scene.unplaced_items = [i for i in scene.unplaced_items if i not in placed]
    port_layout.orient_ports(top_level)
    proxies = [i for i in scene.items() if isinstance(i, ProxyItem)]
    for proxy in proxies:
        proxy.refresh_ports()
    result.plan_pages = len(layout_report.pages)
    result.proxies = len(proxies)
    result.routed = layout_report.routed
    result.layout_summary = layout_report.summary()
    result.command = None
    return result


class _AlreadyDone:
    """Wraps a command that was executed while building the import: the first push does nothing."""

    def __init__(self, command):
        self.command = command
        self.name = getattr(command, 'name', "Import")
        self._first = True

    def execute(self):
        if self._first:
            self._first = False
            return True
        return self.command.execute()

    def undo(self):
        return self.command.undo()


# --- dialog --------------------------------------------------------------------------------------

def guess_ifc(path: str) -> str:
    """HG_223.ttl -> HG.ifc in the same folder (or the only .ifc there), else ''."""
    folder = os.path.dirname(path)
    stem = os.path.splitext(os.path.basename(path))[0]
    candidates = [stem.rsplit('_', 1)[0] + ".ifc", stem + ".ifc"]
    for name in candidates:
        if os.path.isfile(os.path.join(folder, name)):
            return os.path.join(folder, name)
    try:
        ifcs = [f for f in os.listdir(folder or ".") if f.lower().endswith(".ifc")]
    except OSError:
        ifcs = []
    return os.path.join(folder, ifcs[0]) if len(ifcs) == 1 else ""


def import_hvac_dialog(window):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QDialog
    title = "Import IFC"
    path, _ = QFileDialog.getOpenFileName(
        window, "Import IFC", window._last_dir(),
        "IFC Files (*.ifc);;223 model from another tool (*.ttl *.turtle);;All Files (*)")
    if not path:
        return None
    # an IFC file is a building of its own: it starts a new project (the current diagram is closed)
    new_project = path.lower().endswith(".ifc")
    if new_project and not window._maybe_save():
        return None
    window.settings.setValue("files/last_dir", os.path.dirname(path))
    from open223Builder.ifc import options as ifc_options
    options = ifc_options.load_options(window.settings)     # remembered open223-ifc options
    in_scene = set() if new_project else {getattr(i, 'inst_uri', None) for i in window.canvas.scene.items()}
    while True:                         # repeated on *Re-convert* (changed conversion options)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            preview = read_preview(path, options)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            fallback = ifc_options.load_options(window.settings)      # last options that converted fine
            if options.conversion_key() == fallback.conversion_key():
                fallback = ifc_options.IfcImportOptions()             # ... broken as well: open223-ifc defaults
            if not path.lower().endswith(".ifc") or options.conversion_key() == fallback.conversion_key():
                QMessageBox.warning(window, title, f"Could not read {path}:\n{e}")
                return None
            QMessageBox.warning(window, title, f"Could not convert {path} with these conversion options:\n{e}\n\n"
                                "Converting again with the previous options.")
            options = ifc_options.IfcImportOptions(
                profiles=fallback.profiles, rules_files=fallback.rules_files, ontology=fallback.ontology,
                layout=options.layout, separate_networks=options.separate_networks, route_runs=options.route_runs,
                content=options.content)
            continue
        QApplication.restoreOverrideCursor()
        counts = preview.counts()
        if not (counts["space"] or counts["equipment"] or counts["connection"]):
            QMessageBox.information(window, title,
                f"{os.path.basename(path)} contains no 223 spaces, equipment or connections "
                f"({len(preview.graph)} triples).")
            return None
        if preview.from_ifc:
            ifc_options.save_options(window.settings, options)     # these converted fine
        dialog = _make_dialog_class()(preview, in_scene, "" if preview.from_ifc else guess_ifc(path), window,
                                      options=options)
        code = dialog.exec()
        if code == RECONVERT:
            options = dialog.options()
            continue
        if code != QDialog.Accepted:
            return None
        options = dialog.options()
        ifc_options.save_options(window.settings, options)     # conversion options unchanged for Turtle input
        break
    QApplication.setOverrideCursor(Qt.WaitCursor)
    if new_project:
        window._clear_canvas()
        window.current_file = None
        window._mark_saved()
        window.validation_panel.show_findings([], 0.0)
    try:
        result = build_import(window.canvas.scene, preview, (),
                              None if preview.from_ifc else (dialog.ifc_path() or None),
                              layout=dialog.layout_mode(), separate_networks=dialog.separate_networks(),
                              route_runs=dialog.route_runs(),
                              layout_options=options.layout_overrides() if preview.from_ifc else None,
                              content=options.content)
    except Exception as e:
        QApplication.restoreOverrideCursor()
        QMessageBox.warning(window, "Import IFC", f"Import failed:\n{e}")
        return None
    QApplication.restoreOverrideCursor()
    if result.command is None:              # loaded like File → Open (open223-ifc layout): new project
        window.canvas.command_history.clear()     # also creates the page tabs (_on_history_changed)
        window._saved_state = object()            # imported model is not saved yet: ask before closing
        window._update_title()
        window.canvas_tabs.setCurrentWidget(window.canvas)
        from open223Builder.app.scene import layers
        layers.apply(window.canvas.scene)
        window.live_validator.schedule()
    else:
        window.canvas.command_history.push(result.command)
    from open223Builder.app.scene import canvas_settings
    canvas_settings.grow_to_content(window.canvas.scene)
    window.space_browser.refresh()
    window.datapoint_browser.refresh()
    window._zoom_to_fit()
    text = f"Imported {len(result.items)} element(s)"
    if result.reused_rooms:
        text += f", {result.reused_rooms} room(s) reused"
    if result.skipped_existing:
        text += f", {result.skipped_existing} already in the model"
    if result.not_drawn:
        text += f"; {result.not_drawn} element(s) not drawn (kept in the file)"
    if result.plan_pages:
        text += f"; floor plan on {result.plan_pages} page(s)"
    if result.proxies:
        text += f" ({result.proxies} element(s) shown on several pages)"
    if result.routed:
        text += f", {result.routed} pipe(s)/duct(s) along their IFC runs"
    if result.content_summary:
        text += f"; content options: {result.content_summary}"
    window._output_to_status_bar(text)
    return result


def _make_dialog_class():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
        QLineEdit, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget
    )

    class HvacImportDialog(QDialog):
        """Summary of the converted model (no element selection: everything is imported), IFC data
        issues, layout choice and the open223-ifc / content options."""

        def __init__(self, preview: HvacPreview, in_scene: Set, ifc_guess: str = "", parent=None,
                     options=None):
            """options: IfcImportOptions the preview was converted with (also the initial layout settings);
            in_scene: IRIs already in the model (skipped on import)."""
            super().__init__(parent)
            self.preview = preview
            self.in_scene = in_scene
            self.setWindowTitle(f"Import IFC – {os.path.basename(preview.path)}")
            layout = QVBoxLayout(self)
            c = preview.counts()
            layout.addWidget(QLabel(
                f"<b>{c['space']}</b> spaces, <b>{c['domain']}</b> domain spaces, <b>{c['equipment']}</b> "
                f"equipment items, <b>{c['connection']}</b> connections, <b>{c['system']}</b> systems, "
                f"<b>{len(set(preview.graph.subjects(RDF.type, S223.Zone)))}</b> zones"))
            text = "Everything is imported; use <i>Content</i> below to leave out kinds of content."
            present = sum(1 for iri in preview.elements if iri in in_scene)
            if present:
                text += f" {present} element(s) already in the model are skipped."
            note = QLabel(text)
            note.setWordWrap(True)
            layout.addWidget(note)
            report = getattr(preview, 'report', None)
            lines = []
            if report is not None:
                lines.append(f"Converted from IFC: {report.summary()}.")
                lines += [w for w in report.warnings if not w.startswith("IFC data:")]
            if preview.not_drawable:
                lines.append(f"{len(preview.not_drawable)} element(s) have no drawable 223 class and will "
                             "only be kept in the file.")
            if lines:
                details = QLabel("<ul style='margin-left:-20px'>" + "".join(
                    f"<li>{html.escape(t)}</li>" for t in lines) + "</ul>")
                details.setWordWrap(True)
                details.setStyleSheet("color: gray;")
                layout.addWidget(details)
            issues = list(getattr(report, 'issues', None) or [])
            if issues:
                n = sum(len(i.cases) for i in issues)
                banner = QLabel(f"<b>{n} problem(s) in the IFC data</b> – imported as they are, not repaired. "
                                "Details and GlobalIds in <i>IFC data issues</i> below.")
                banner.setWordWrap(True)
                banner.setStyleSheet("background:#fff4e0; color:#3a2800; border:1px solid #e0a040; padding:6px;")
                layout.addWidget(banner)

            if issues:
                group = QLabel(f"<b>IFC data issues ({n})</b>")
                layout.addWidget(group)
                self.issues_page = self._issues_tab(issues)
                layout.addWidget(self.issues_page, 1)
                self.resize(820, 720)
            else:
                self.issues_page = None
                self.resize(720, 0)

            row = QHBoxLayout()
            row.addWidget(QLabel("IFC file (floor plan, optional):"))
            self.ifc_edit = QLineEdit(ifc_guess)
            row.addWidget(self.ifc_edit, 1)
            browse = QPushButton("…")
            browse.clicked.connect(self._browse)
            row.addWidget(browse)
            if not preview.from_ifc:          # the .ifc input is its own floor plan source
                layout.addLayout(row)
            else:
                for w in (self.ifc_edit, browse):
                    w.hide()
            row = QHBoxLayout()
            row.addWidget(QLabel("Layout:"))
            self.layout_combo = QComboBox()
            self.layout_combo.addItem("Floor plan: one page per storey (IFC coordinates)", "plan")
            self.layout_combo.addItem("Schematic (Auto Layout)", "auto")
            self.layout_combo.addItem("None (elements stay unplaced)", "none")
            self.layout_combo.setToolTip(
                "Floor plan needs the IFC file. Elements without an IFC position and AHU parts are "
                "arranged schematically on the main page.")
            row.addWidget(self.layout_combo, 1)
            layout.addLayout(row)
            self.separate_check = QCheckBox("Separate air and hydraulic networks (one page each per storey)")
            self.separate_check.setToolTip(
                "Floor plan only: ducts and air equipment go to '<storey> – Air', pipes and water "
                "equipment to '<storey> – Hydraulics'. Rooms, room sensors and equipment on both "
                "networks (e.g. AHUs) appear on both pages; the second one is a proxy.")
            layout.addWidget(self.separate_check)
            self.route_check = QCheckBox("Draw pipes and ducts along their IFC runs")
            self.route_check.setChecked(True)
            self.route_check.setToolTip(
                "Floor plan of an .ifc file only (layout by open223-ifc): pipes and ducts follow the "
                "segments and fittings of their IFC run instead of the automatic orthogonal route.")
            if preview.from_ifc:
                layout.addWidget(self.route_check)
            else:
                self.route_check.hide()

            # open223-ifc options (ifc/options.py): conversion (needs Re-convert) + layout settings
            from open223Builder.ifc.options import IfcImportOptions
            self._options = options or IfcImportOptions()
            self.separate_check.setChecked(self._options.separate_networks)
            self.route_check.setChecked(self._options.route_runs)
            self.conversion_panel = self.layout_panel = self.layout_box = None
            # content options (ifc/content.py): .ifc and Turtle input, no re-conversion
            from open223Builder.app.dialogs import ifc_options_ui
            self.content_panel = ifc_options_ui.ContentPanel(self._options.content)
            self.content_box = ifc_options_ui.Collapsible("Content", self.content_panel,
                                                          expanded=not self._options.content.is_default())
            self.content_box.setToolTip("Kinds of content to take into the model (applied on Import)")
            self.content_box.set_summary(self._options.content.summary())
            self.content_panel.changed.connect(
                lambda: self.content_box.set_summary(self.content_panel.values().summary()))
            layout.addWidget(self.content_box)
            if preview.from_ifc:
                from open223Builder.app.dialogs import ifc_options_ui as ui
                from open223Builder.ifc import converter as ifc_converter
                self._defaults = ifc_converter.default_profiles()
                self._used_key = self._options.conversion_key(self._defaults)   # the preview was made with these
                self.conversion_panel = ui.ConversionPanel(self._options, ifc_converter.available_profiles(),
                                                           self._defaults)
                self.conversion_box = ui.Collapsible("Conversion options", self.conversion_panel)
                layout.addWidget(self.conversion_box)
                row = QHBoxLayout()
                self.pending_label = QLabel("Conversion options changed – re-convert before importing.")
                self.pending_label.setStyleSheet("color: #c06000;")
                self.reconvert_button = QPushButton("Re-convert")
                self.reconvert_button.setToolTip("Convert the IFC file again with these options; the layout "
                                                 "and content settings are kept")
                self.reconvert_button.clicked.connect(lambda: self.done(RECONVERT))
                row.addWidget(self.pending_label, 1)
                row.addWidget(self.reconvert_button)
                self.pending_row = QWidget()
                self.pending_row.setLayout(row)
                layout.addWidget(self.pending_row)
                from open223Builder.app.scene.items import CanvasProperties
                self.layout_panel = ui.LayoutPanel(self._options, self.options,
                                                   lambda: CanvasProperties.grid_size)
                # the page options belong to the floor plan: first rows of its settings
                for check in (self.separate_check, self.route_check):
                    layout.removeWidget(check)
                    self.layout_panel.add_top_row(check)
                    check.toggled.connect(self._options_changed)
                self.layout_box = ui.Collapsible("Floor plan layout settings", self.layout_panel)
                self.layout_box.setToolTip("Settings of the open223-ifc floor plan layout (floor plan of an .ifc only)")
                layout.addWidget(self.layout_box)
                self.conversion_panel.changed.connect(self._options_changed)
                self.layout_panel.changed.connect(self._options_changed)
                self.layout_panel.loaded.connect(self._layout_loaded)

            def plan_options(_=None):
                plan = self.layout_combo.currentData() == "plan"
                self.separate_check.setEnabled(plan)
                self.route_check.setEnabled(plan and preview.from_ifc)
                if self.layout_box is not None:
                    self.layout_box.setEnabled(plan)
            self.layout_combo.currentIndexChanged.connect(plan_options)
            buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            self.import_button = buttons.button(QDialogButtonBox.Ok)
            self.import_button.setText("Import")
            buttons.accepted.connect(self.accept)
            buttons.rejected.connect(self.reject)
            if self.issues_page is None:
                layout.addStretch(1)
            layout.addWidget(buttons)
            self._options_changed()

        # --- open223-ifc options ---
        def options(self):
            """IfcImportOptions as currently set in the dialog."""
            from open223Builder.ifc.options import IfcImportOptions
            o = self._options
            opts = IfcImportOptions(profiles=o.profiles, rules_files=list(o.rules_files), ontology=o.ontology,
                                    layout=dict(o.layout), separate_networks=self.separate_check.isChecked(),
                                    route_runs=self.route_check.isChecked(), content=o.content)
            if getattr(self, 'content_panel', None) is not None:
                opts.content = self.content_panel.values()
            if self.conversion_panel is not None:
                v = self.conversion_panel.values()
                opts.profiles, opts.rules_files, opts.ontology = v["profiles"], v["rules_files"], v["ontology"]
            if self.layout_panel is not None:
                opts.layout = self.layout_panel.values()
            return opts

        def conversion_pending(self) -> bool:
            return (self.conversion_panel is not None
                    and self.options().conversion_key(self._defaults) != self._used_key)

        def _options_changed(self, *_):
            if self.conversion_panel is None:
                return
            opts = self.options()
            pending = self.conversion_pending()
            self.conversion_box.set_summary(opts.conversion_summary(self._defaults))
            self.layout_box.set_summary(opts.layout_summary())
            self.pending_row.setVisible(pending)
            self.import_button.setEnabled(not pending)
            self.import_button.setToolTip("Re-convert first: the conversion options changed" if pending else "")

        def _layout_loaded(self, data):
            if "separate_networks" in data:
                self.separate_check.setChecked(data["separate_networks"])
            if "route_runs" in data:
                self.route_check.setChecked(data["route_runs"])

        def accept(self):
            if self.conversion_pending():
                return
            if self.layout_panel is not None and self.layout_mode() == "plan":
                from PySide6.QtWidgets import QMessageBox
                from open223Builder.app.scene.items import CanvasProperties
                from open223Builder.ifc import converter as ifc_converter
                values = self.options().layout_overrides()
                boxes = values.get("boxes")
                try:
                    if boxes and not os.path.isfile(boxes):
                        raise ValueError(f"symbol sizes file not found: {boxes}")
                    ifc_converter.check_layout_options(grid=CanvasProperties.grid_size, **values)
                except Exception as e:
                    QMessageBox.warning(self, "Floor plan layout settings", f"Invalid layout settings:\n{e}")
                    self.layout_box.button.setChecked(True)
                    return
            super().accept()

        # --- IFC data issues ---
        def _issues_tab(self, issues):
            """Tree: problem kind -> case -> elements (name, GlobalId); explanation of the selected kind."""
            from PySide6.QtWidgets import QApplication, QWidget
            page = QWidget()
            box = QVBoxLayout(page)
            tree = QTreeWidget()
            tree.setColumnCount(3)
            tree.setHeaderLabels(["Problem / element", "IFC class", "GlobalId"])
            tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
            tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
            tree.header().setSectionResizeMode(2, QHeaderView.ResizeToContents)
            for issue in issues:
                group = QTreeWidgetItem(tree, [f"{issue.title} ({len(issue.cases)})"])
                font = group.font(0)
                font.setBold(True)
                group.setFont(0, font)
                group.setData(0, Qt.UserRole, issue.explanation)
                for k, case in enumerate(issue.cases, 1):
                    row = QTreeWidgetItem(group, [f"{k}.  " + "  ↔  ".join(
                        f"{role} {cls}" if role else cls for role, _, cls, _ in case)])
                    row.setData(0, Qt.UserRole, issue.explanation)
                    for role, name, cls, gid in case:
                        child = QTreeWidgetItem(row, [f"{role}: {name}" if role else name, cls, gid])
                        child.setData(0, Qt.UserRole, issue.explanation)
                        child.setToolTip(0, name)
                        child.setToolTip(2, "Ctrl+C or double-click copies the GlobalId")
                group.setExpanded(True)
                group.setFirstColumnSpanned(True)
                for k in range(group.childCount()):
                    group.child(k).setFirstColumnSpanned(True)
            explanation = QLabel("Select a problem to see what it means.")
            explanation.setWordWrap(True)
            explanation.setStyleSheet("color: gray; padding: 4px;")

            def selected():
                item = tree.currentItem()
                if item is not None:
                    explanation.setText(item.data(0, Qt.UserRole) or "")
            tree.currentItemChanged.connect(lambda *_: selected())

            def copy_id(item=None, _column=0):
                item = item or tree.currentItem()
                if item is not None and item.text(2):
                    QApplication.clipboard().setText(item.text(2))
            tree.itemDoubleClicked.connect(copy_id)
            from PySide6.QtGui import QKeySequence
            from PySide6.QtGui import QShortcut
            QShortcut(QKeySequence.Copy, tree, activated=lambda: copy_id())
            copy_all = QPushButton("Copy full list")
            copy_all.setToolTip("All problems with names and GlobalIds as text, e.g. for the IFC author")
            copy_all.clicked.connect(lambda: QApplication.clipboard().setText(
                "\n\n".join(i.text() for i in issues)))
            box.addWidget(tree, 1)
            box.addWidget(explanation)
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(copy_all)
            box.addLayout(row)
            return page

        def layout_mode(self):
            """Value for build_import(layout=...): "plan", "auto" or False."""
            mode = self.layout_combo.currentData()
            return False if mode == "none" else mode

        def separate_networks(self) -> bool:
            return self.separate_check.isEnabled() and self.separate_check.isChecked()

        def route_runs(self) -> bool:
            return self.route_check.isEnabled() and self.route_check.isChecked()

        def ifc_path(self) -> str:
            path = self.ifc_edit.text().strip()
            return path if path and os.path.isfile(path) else ""

        def _browse(self):
            path, _ = QFileDialog.getOpenFileName(self, "IFC file", os.path.dirname(self.preview.path),
                                                  "IFC Files (*.ifc);;All Files (*)")
            if path:
                self.ifc_edit.setText(path)

    return HvacImportDialog


def __getattr__(name):
    # the dialog class is built lazily so that this module imports without a QApplication
    if name == "HvacImportDialog":
        cls = _make_dialog_class()
        globals()["HvacImportDialog"] = cls
        return cls
    raise AttributeError(name)
