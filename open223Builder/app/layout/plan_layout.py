"""
Floor plan layout (File → Import IFC…, layout *Floor plan*): one diagram page per storey,
rooms at their IFC footprint, equipment and junctions at their IFC plan position.

* positions come from open223-ifc's `read_plan` (`ontology/ifc_converter.read_plan`, a
  `open223_ifc.plan.PlanModel`; metres, world coordinates); all storeys share one
  scale and origin, so a riser sits at the same place on every page; IFC y points up, screen y down;
* rooms (IfcSpace) get their footprint (grid-snapped; non-rectangular rooms as a polygon outline,
  `PhysicalSpace.outline`) and are shown; storey / building boxes are hidden
  (the page is the storey); a DomainSpace sits in the top-left corner of its room;
* equipment and junctions are centred on their plan point, then moved to the nearest free grid point
  (symbols are bigger than the real distances between a radiator, its valve and its tee); points inside
  a foreign room cost extra, so items stay in their own room where possible;
* contained equipment (AHU parts on interior sheets) and items without a plan position are left to the
  schematic auto layout (main page, below the plan if the main page holds one).
* an empty main page (new project) is renamed and used for the first storey page, so no blank
  "Main" tab is left (`use_empty_main=False` always creates new pages).

* *Separate air and hydraulic networks* (`networks=`): every storey gets one page per network
  ("<storey> – Air", "<storey> – Hydraulics"); equipment goes to the page(s) of its network(s), rooms,
  DomainSpaces and items without a network to all pages of their storey. The first page holds the
  item itself, the others a proxy (app/scene/proxies.py); pipes and ducts follow their ends.

`plan_command(scene, items, plan, scale=None, networks=None, use_empty_main=True)` returns one CompoundCommand (not executed) and the
list of placed items. Connections between storeys are drawn as page reference stubs by the pages.
"""
from typing import Dict, FrozenSet, List, Optional, Tuple

PlanModel = "open223_ifc.plan.PlanModel"    # type hint only (open223-ifc is optional)

PAGE_MARGIN = 4            # grid steps around the plan on each page
TARGET_SIZE = 4000.0       # px of the longer plan side when no scale is given
MIN_SCALE, MAX_SCALE = 40.0, 160.0   # px per metre
NETWORK_LABELS = {"air": "Air", "water": "Hydraulics"}   # page suffixes, in page order


def default_scale(plan: PlanModel) -> float:
    bounds = plan.bounds()
    if bounds is None:
        return 80.0
    longest = max(bounds[2] - bounds[0], bounds[3] - bounds[1], 1.0)
    return max(MIN_SCALE, min(MAX_SCALE, TARGET_SIZE / longest))


def _outline_fractions(outline, to_page, g: float):
    """IFC plan polygon (metres) -> (x, y, w, h, fractions) on the page, vertices snapped to the grid.
    None if there is no polygon or it is a plain rectangle after snapping (the box is used then)."""
    from open223Builder.core import polygon
    if not outline or len(outline) < 3:
        return None
    pts = []
    for x, y in outline:
        px, py = to_page(x, y)
        pts.append((round(px / g) * g, round(py / g) * g))
    pts = polygon.simplify(pts, tolerance=0.5)
    if len(pts) < 3 or abs(polygon.area(pts)) < 4 * g * g:
        return None
    x0, y0, w, h, fractions = polygon.normalize(pts)
    if fractions is None:
        return None
    return x0, y0, w, h, fractions


def global_id_of(iri: str) -> str:
    """GlobalId behind an IRI of the IFC converter: `bldg:<GlobalId>` or `bldg:<GlobalId>_<suffix>`
    (inline sensor junctions, DomainSpaces `<space>_HVAC`, ...). GlobalIds have 22 characters."""
    local = str(iri).rsplit('#', 1)[-1].rsplit('/', 1)[-1]
    if len(local) > 22 and local[22] == '_':
        return local[:22]
    return local


def _global_id(item) -> str:
    ref = getattr(item, 'ifc_reference', None)
    if ref is not None and getattr(ref, 'global_id', None):
        return ref.global_id
    return global_id_of(item.inst_uri)


def plan_command(scene, items, plan: PlanModel, scale: Optional[float] = None,
                 networks: Optional[Dict[object, FrozenSet[str]]] = None, use_empty_main: bool = True):
    """(CompoundCommand or None, placed items) for the given new items (see module doc).
    networks: inst_uri -> {"air", "water"} (hvac_import.networks_of) to split every storey into
    one page per network; items missing from it are shown on all pages of their storey.
    use_empty_main: if the main page shows nothing but the new items, it is renamed and used for
    the first storey (no blank "Main" tab after importing into a new project)."""
    from PySide6.QtCore import QPointF
    from open223Builder.app.scene.items import CanvasProperties, DomainSpace, PhysicalSpace
    from open223Builder.app.scene.commands import (ChangeAttributeCommand, CompoundCommand, GeometryCommand,
                                             MoveItemsCommand, OutlineCommand, SetVisibleCommand)
    from open223Builder.app.scene.canvas_settings import CanvasSettingsCommand
    from open223Builder.app.scene.pages import AddPageCommand, AddProxyCommand, Page
    from open223Builder.app.scene.proxies import ProxyItem
    from open223Builder.app.scene import relations
    from open223Builder.app.layout.auto_layout import (_Occupancy, _RefreshFrames, _free_spot, _snap, _up)

    bounds = plan.bounds()
    if bounds is None or not plan.storeys:
        return None, []
    g = float(CanvasProperties.grid_size or 25)
    scale = scale or default_scale(plan)
    min_x, min_y, max_x, max_y = bounds
    margin = PAGE_MARGIN * g
    page_w = int(_up((max_x - min_x) * scale + 2 * margin, g))
    page_h = int(_up((max_y - min_y) * scale + 2 * margin, g))

    def to_page(page, x, y) -> Tuple[float, float]:
        o = page.origin
        return o.x() + margin + (x - min_x) * scale, o.y() + margin + (max_y - y) * scale

    items = [i for i in items if getattr(i, 'inst_uri', None) is not None and i.parentItem() is None]
    sheets = scene.sheets
    spaces = [i for i in items if isinstance(i, PhysicalSpace)]
    domain = [i for i in items if isinstance(i, DomainSpace)]
    equipment = [i for i in items if relations.is_equipment(i) and sheets.sheet_of(i) is None
                 and relations.container_of(i, scene) is None]

    # which storey every item is on
    storey_of: Dict[object, str] = {}
    for item in spaces + equipment:
        e = plan.elements.get(_global_id(item))
        if e is not None and e.storey is not None:
            storey_of[item] = e.storey
    used = [s for s in plan.storeys if s.global_id in set(storey_of.values())]
    if not used:
        return None, []

    def nets_of(item) -> Tuple[str, ...]:
        if networks is None:
            return ()
        nets = networks.get(item.inst_uri, ())
        return tuple(n for n in NETWORK_LABELS if n in nets)

    # pages: one per storey, or one per storey and network (networks given)
    keys_of_storey: Dict[str, List[Tuple[str, Optional[str]]]] = {}
    for s in used:
        nets = {n for item in equipment if storey_of.get(item) == s.global_id for n in nets_of(item)}
        ordered = [n for n in NETWORK_LABELS if n in nets] or [None]
        keys_of_storey[s.global_id] = [(s.global_id, n) for n in ordered]

    command = CompoundCommand("Floor Plan Layout")
    manager = scene.pages
    pages: Dict[Tuple[str, Optional[str]], Page] = {}
    next_slot = max(p.slot for p in manager.pages) + 1
    next_order = max(p.order for p in manager.pages) + 1
    # an empty main page (new project) becomes the first floor plan page instead of staying blank
    new_items = set(items)
    free_main = use_empty_main and not [i for i in manager.items_on(manager.main) if i not in new_items]
    for s in used:
        for key in keys_of_storey[s.global_id]:
            label = s.name if key[1] is None else f"{s.name} – {NETWORK_LABELS[key[1]]}"
            page = next((p for p in manager.pages if p.label == label), None)
            if page is None and free_main:
                free_main = False
                page = manager.main
                command.add_command(ChangeAttributeCommand([page], 'label', label))
                command.add_command(CanvasSettingsCommand(scene, max(page.width, page_w),
                                                          max(page.height, page_h), CanvasProperties.grid_size))
            if page is None:
                page = manager.new_page(label, page_w, page_h)
                page.slot, page.order = next_slot, next_order
                next_slot += 1
                next_order += 1
                command.add_command(AddPageCommand(manager, page))
            pages[key] = page

    def pages_of(item) -> List[Page]:
        """Pages that show the item: the first holds the item itself, the others a proxy."""
        keys = keys_of_storey[storey_of[item]]
        nets = nets_of(item)
        chosen = [k for k in keys if k[1] in nets] if nets else []
        return [pages[k] for k in (chosen or keys)]

    placed: List = []
    proxies: List = []
    geometry, moves, show, hide = [], [], [], []

    def add_proxy(item, page, x, y, w=None, h=None):
        proxy = ProxyItem(item, page, QPointF(x, y))
        if w is not None:
            proxy.width, proxy.height = w, h
            proxy.setTransformOriginPoint(w / 2, h / 2)
        proxies.append(AddProxyCommand(scene, proxy))

    # rooms: footprint; other spaces (storeys, building) are hidden
    room_rects: Dict[object, List[Tuple[Page, tuple]]] = {}
    for space in spaces:
        e = plan.elements.get(_global_id(space))
        if e is None or e.footprint is None or space not in storey_of:
            if space.isVisible() and relations.children_of(space, scene):
                hide.append(space)
            continue
        for n, page in enumerate(pages_of(space)):
            x0, y0 = to_page(page, e.footprint[0], e.footprint[3])
            x1, y1 = to_page(page, e.footprint[2], e.footprint[1])
            x0, y0, x1, y1 = _snap(x0, g), _snap(y0, g), _snap(x1, g), _snap(y1, g)
            w, h = max(x1 - x0, 2 * g), max(y1 - y0, 2 * g)
            fractions = None
            outline = _outline_fractions(e.outline, lambda x, y: to_page(page, x, y), g)
            if outline is not None:
                x0, y0, w, h, fractions = outline
            if n == 0:
                geometry.append(OutlineCommand(space, space.outline_state(),
                                               (QPointF(x0, y0), w, h, fractions), "Room Footprint"))
                placed.append(space)
                if not space.isVisible():
                    show.append(space)
            else:
                add_proxy(space, page, x0, y0, w, h)
            room_rects.setdefault(space, []).append((page, (x0, y0, w, h)))

    occ = _Occupancy()
    # DomainSpaces: top-left corner of their (first) room, on every page that shows the room
    for ds in domain:
        room = next((r for r in room_rects if ds.inst_uri in r.enclosed_domain_spaces), None)
        if room is None:
            continue
        for n, (page, (rx, ry, rw, rh)) in enumerate(room_rects[room]):
            w = min(float(ds.width), max(2 * g, rw - 2 * g))
            h = min(float(ds.height), max(2 * g, rh - 3 * g))
            x, y = rx + g, ry + 2 * g
            spot = _free_spot(occ, (x, y), (w, h), g, radius=20, centred=False)   # rooms may overlap
            if spot is not None:
                x, y = spot
            occ.add((x, y, w, h))
            if n == 0:
                geometry.append(GeometryCommand(ds, (ds.pos(), ds.width, ds.height), (QPointF(x, y), w, h)))
                placed.append(ds)
                if not ds.isVisible():
                    show.append(ds)
            else:
                add_proxy(ds, page, x, y, w, h)

    rooms_by_page = {}
    for room, rects in room_rects.items():
        for page, rect in rects:
            rooms_by_page.setdefault(page.slot, []).append((rect, {room}))
    by_uri = {r.inst_uri: r for r in room_rects}

    def area(item):
        r = item.boundingRect()
        return r.width() * r.height()
    # big symbols first, junctions last: they fit between the others
    order = sorted((e for e in equipment if e in storey_of),
                   key=lambda e: (getattr(e, 'is_junction', False), -area(e), str(e.inst_uri)))
    for item in order:
        e = plan.elements[_global_id(item)]
        r = item.boundingRect()
        w, h = r.width(), r.height()
        own = by_uri.get(getattr(item, 'physical_location_uri', None))
        friends = frozenset({own}) if own is not None else frozenset()
        home_done = False
        for page in pages_of(item):
            cx, cy = to_page(page, e.x, e.y)
            rooms = rooms_by_page.get(page.slot, ())
            if getattr(item, 'is_junction', False):       # junction: centre on the grid
                spot = _free_spot(occ, (cx, cy), (w, h), g, rooms, friends, radius=30)
                if spot is None:
                    continue
                x, y = spot[0] - w / 2, spot[1] - h / 2
            else:                                         # symbol: top-left on the grid (ports on the grid)
                spot = _free_spot(occ, (cx - w / 2, cy - h / 2), (w, h), g, rooms, friends, radius=30,
                                  centred=False)
                if spot is None:
                    continue
                x, y = spot
            occ.add((x, y, w, h))
            if not home_done:
                home_done = True
                moves.append((item, QPointF(x, y)))
                placed.append(item)
                if not item.isVisible():
                    show.append(item)
            else:
                add_proxy(item, page, x, y)

    for c in geometry:
        command.add_command(c)
    if moves:
        command.add_command(MoveItemsCommand([m[0] for m in moves], [m[0].pos() for m in moves],
                                             [m[1] for m in moves]))
        # hand-drawn routes of moved items would point to the old place: back to automatic
        routed = [cp.connected_to for item, _ in moves for cp in getattr(item, 'connection_points', [])
                  if cp.connected_to is not None and cp.connected_to.route_bends is not None]
        if routed:
            command.add_command(ChangeAttributeCommand(list(dict.fromkeys(routed)), 'route_bends', None,
                                                       update_func=lambda c: c.update_path()))
    if show:
        command.add_command(SetVisibleCommand(show, True))
    if hide:
        command.add_command(SetVisibleCommand(hide, False))
    for c in proxies:
        command.add_command(c)
    command.add_command(_RefreshFrames(scene))
    command.proxies = [c.proxy for c in proxies]
    command.pages = list(pages.values())
    return command, placed
