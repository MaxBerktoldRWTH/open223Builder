"""
Automatic first layout for models without positions (spec F2). The result is a usable starting
point – nothing overlaps, everything sits near what it belongs to – that the user finishes by hand.

Two layers:

* `compute_layout(LayoutInput) -> LayoutResult` – the algorithm, plain Python (ids, sizes, edges),
  no Qt, deterministic;
* `arrange_command(scene, mode)` – reads the scene into a LayoutInput, runs the algorithm and returns
  one undoable CompoundCommand (moves, room sizes, hiding empty rooms). Menu *Arrange → Auto Layout*.

Placement rules:

1. Storeys (PhysicalSpaces that contain rooms) are boxes stacked top to bottom, rooms inside them in a
   row-wrapping grid, sorted by name. Rooms without anything to show are hidden (tree only).
2. A room box holds its DomainSpace(s) and its equipment (hasPhysicalLocation, connected to the room's
   DomainSpace, or a sensor observing it) in a small grid; the box grows to fit.
3. Everything else that is connected forms the network: one block per connected component, BFS layers
   from the sources (no incoming connectsFrom/To flow, else pumps/AHUs/generators, else the node with
   the most connections) as columns, order inside a column by the barycenter of the previous column.
   BFS ignores direction, so loops of heating/air circuits need no special handling.
   Junctions take no column: for this step every cluster of connected junctions counts as one
   connection between the equipment it joins.
4. Junctions are placed last, where their pipes split (trunk + branches): each junction moves to the
   rectilinear median of its neighbours' connection points (other junctions included, iterated until
   stable). For a tee this is the optimal orthogonal Steiner point, so a chain of tees lines up as a
   straight trunk with straight branches to the ports it feeds. The point is snapped to the grid and
   moved to the nearest free cell (no overlap with symbols; rooms that hold none of its neighbours are
   avoided). Junction *centres* lie on the grid, so pipes run straight into the node.
5. Sensors that only observe something (e.g. inline sensors on a junction) sit next to their target.
6. Contained equipment (AHU parts) is laid out the same way on its container's interior sheet.
7. All other positions are multiples of the grid size.
"""
from collections import defaultdict, deque
from dataclasses import dataclass, field
from math import ceil, sqrt
from typing import Dict, Hashable, List, Optional, Set, Tuple

Id = Hashable
Size = Tuple[float, float]

ROOM_PADDING = 2          # grid steps around the content of a room box
ROOM_LABEL = 1            # grid steps for the room label
STOREY_PADDING = 2
MAX_ROW_WIDTH = 3200      # px before a row of rooms / network blocks wraps
GAP = 2                   # grid steps between boxes
STUB = 2                  # grid steps a junction keeps in front of a port of a symbol


@dataclass
class LayoutInput:
    grid: float = 25
    origin: Tuple[float, float] = (0.0, 0.0)
    sizes: Dict[Id, Size] = field(default_factory=dict)            # every node to place
    names: Dict[Id, str] = field(default_factory=dict)             # for sorting
    storeys: List[Tuple[Optional[Id], List[Id]]] = field(default_factory=list)   # (storey or None, rooms)
    room_spaces: Dict[Id, List[Id]] = field(default_factory=dict)  # room -> DomainSpaces
    room_equipment: Dict[Id, List[Id]] = field(default_factory=dict)
    network: List[Id] = field(default_factory=list)                # connected equipment outside rooms
    edges: List[Tuple[Id, Id]] = field(default_factory=list)       # undirected connections
    flow: List[Tuple[Id, Id]] = field(default_factory=list)        # directed (connectsFrom -> connectsTo)
    preferred_sources: Set[Id] = field(default_factory=set)        # pumps, AHUs, generators
    attached: Dict[Id, Id] = field(default_factory=dict)           # sensor -> observed node
    loose: List[Id] = field(default_factory=list)                  # unconnected, no room
    junctions: Set[Id] = field(default_factory=set)                # placed between their neighbours
    # offset of a node's connection point towards a neighbour, from the node's top-left (node, neighbour)
    port_offsets: Dict[Tuple[Id, Id], Tuple[float, float]] = field(default_factory=dict)
    fixed: Dict[Id, Tuple[float, float]] = field(default_factory=dict)   # nodes that keep their place
    obstacles: List[Tuple[float, float, float, float]] = field(default_factory=list)  # x, y, w, h


@dataclass
class LayoutResult:
    positions: Dict[Id, Tuple[float, float]] = field(default_factory=dict)
    sizes: Dict[Id, Size] = field(default_factory=dict)            # new sizes of rooms / storeys
    bottom: float = 0.0


def _up(value: float, grid: float) -> float:
    """Round up to a grid multiple (at least one step)."""
    return max(grid, ceil(value / grid - 1e-9) * grid)


def _snap(value: float, grid: float) -> float:
    return round(value / grid) * grid


# --- rooms -------------------------------------------------------------------------------------

def _layout_room(inp: LayoutInput, room: Id, res: LayoutResult) -> Size:
    """Positions of the room's content relative to the room's top-left; returns the room size."""
    g = inp.grid
    pad, top = ROOM_PADDING * g, (ROOM_PADDING + ROOM_LABEL) * g
    y = top
    width = 0.0
    for ds in inp.room_spaces.get(room, []):
        w, h = inp.sizes[ds]
        res.positions[ds] = (pad, y)
        y += _up(h, g) + g
        width = max(width, _up(w, g))
    left_bottom = y
    equipment = sorted(inp.room_equipment.get(room, []), key=lambda i: inp.names.get(i, str(i)))
    x0 = pad + (width + 2 * g if width else 0)
    rows_bottom = top
    if equipment:
        cell_w = max(_up(inp.sizes[e][0], g) for e in equipment) + 2 * g
        cell_h = max(_up(inp.sizes[e][1], g) for e in equipment) + 2 * g
        columns = max(1, ceil(sqrt(len(equipment))))
        for index, e in enumerate(equipment):
            row, col = divmod(index, columns)
            res.positions[e] = (x0 + col * cell_w, top + row * cell_h)
        rows = ceil(len(equipment) / columns)
        rows_bottom = top + rows * cell_h
        right = x0 + columns * cell_w
    else:
        right = pad + width
    return _up(right + pad, g), _up(max(left_bottom, rows_bottom) + pad, g)


def _offset(res: LayoutResult, ids, dx: float, dy: float):
    for i in ids:
        x, y = res.positions[i]
        res.positions[i] = (x + dx, y + dy)


def _layout_storeys(inp: LayoutInput, res: LayoutResult, x0: float, y0: float) -> float:
    """Storey boxes stacked vertically, rooms inside; returns the bottom y."""
    g = inp.grid
    y = y0
    for storey, rooms in inp.storeys:
        if not rooms:
            continue
        pad = STOREY_PADDING * g if storey is not None else 0
        top = pad + (ROOM_LABEL * g if storey is not None else 0)
        cx, cy, row_h, max_right = pad, top, 0.0, 0.0
        for room in sorted(rooms, key=lambda r: inp.names.get(r, str(r))):
            local = LayoutResult()
            w, h = _layout_room(inp, room, local)
            if cx > pad and cx + w > MAX_ROW_WIDTH:
                cx, cy, row_h = pad, cy + row_h + GAP * g, 0.0
            res.positions[room] = (x0 + cx, y + cy)
            res.sizes[room] = (w, h)
            for item, (lx, ly) in local.positions.items():
                res.positions[item] = (x0 + cx + lx, y + cy + ly)
            cx += w + GAP * g
            row_h = max(row_h, h)
            max_right = max(max_right, cx - GAP * g)
        height = cy + row_h + pad
        if storey is not None:
            res.positions[storey] = (x0, y)
            res.sizes[storey] = (_up(max_right + pad, g), _up(height, g))
        y += _up(height, g) + GAP * g
    return y


# --- network -----------------------------------------------------------------------------------

def _components(nodes: List[Id], adjacency) -> List[List[Id]]:
    seen, out = set(), []
    for start in nodes:
        if start in seen:
            continue
        comp, queue = [], deque([start])
        seen.add(start)
        while queue:
            n = queue.popleft()
            comp.append(n)
            for m in adjacency[n]:
                if m not in seen:
                    seen.add(m)
                    queue.append(m)
        out.append(comp)
    return out


def layer_nodes(nodes: List[Id], adjacency, incoming: Dict[Id, int], preferred: Set[Id],
                names: Dict[Id, str]) -> List[List[Id]]:
    """BFS layers of one connected component (see module doc for the choice of sources)."""
    key = lambda n: names.get(n, str(n))  # noqa: E731
    sources = [n for n in nodes if n in preferred]
    if not sources:
        has_flow = any(incoming.get(n) is not None for n in nodes)
        sources = [n for n in nodes if has_flow and incoming.get(n, 0) == 0 and adjacency[n]]
    if not sources:
        sources = [max(sorted(nodes, key=key), key=lambda n: len(adjacency[n]))]
    depth = {}
    queue = deque()
    for s in sorted(sources, key=key):
        depth[s] = 0
        queue.append(s)
    while queue:
        n = queue.popleft()
        for m in sorted(adjacency[n], key=key):
            if m not in depth:
                depth[m] = depth[n] + 1
                queue.append(m)
    layers: List[List[Id]] = [[] for _ in range(max(depth.values()) + 1)]
    for n in nodes:
        layers[depth.get(n, 0)].append(n)
    # order: first column by name, then barycenter of the neighbours in the previous column
    layers[0].sort(key=key)
    for i in range(1, len(layers)):
        rank = {n: r for r, n in enumerate(layers[i - 1])}

        def bary(n):
            ranks = [rank[m] for m in adjacency[n] if m in rank]
            return (sum(ranks) / len(ranks) if ranks else float(len(rank)), key(n))
        layers[i].sort(key=bary)
    return layers


def _layout_block(inp: LayoutInput, nodes: List[Id], adjacency, incoming, res: LayoutResult,
                  x0: float, y0: float) -> Size:
    """One connected component as columns; returns the block size."""
    g = inp.grid
    layers = layer_nodes(nodes, adjacency, incoming, inp.preferred_sources, inp.names)
    cell_h = max(_up(inp.sizes[n][1], g) for n in nodes) + 2 * g
    tallest, x = 0, x0
    for layer in layers:
        col_w = max(_up(inp.sizes[n][0], g) for n in layer) + 4 * g   # room for the junction lanes
        for row, n in enumerate(layer):
            res.positions[n] = (x + g, y0 + row * cell_h + g)
        tallest = max(tallest, len(layer))
        x += col_w
    return x - x0, tallest * cell_h


def _layout_network(inp: LayoutInput, res: LayoutResult, x0: float, y0: float) -> float:
    g = inp.grid
    nodes = [n for n in inp.network if n not in inp.junctions]
    if not nodes:
        return y0
    node_set = set(nodes)
    adjacency = defaultdict(set)
    for a, b in inp.edges:
        if a in node_set and b in node_set and a != b:
            adjacency[a].add(b)
            adjacency[b].add(a)
    # a cluster of junctions connects all equipment attached to it
    for members in _junction_clusters(inp).values():
        attached = sorted({n for n in members if n in node_set}, key=lambda n: inp.names.get(n, str(n)))
        for i, a in enumerate(attached):
            for b in attached[i + 1:]:
                adjacency[a].add(b)
                adjacency[b].add(a)
    incoming = {}
    for a, b in inp.flow:
        if a in node_set and b in node_set:
            incoming[b] = incoming.get(b, 0) + 1
            incoming.setdefault(a, 0)
    comps = _components(sorted(nodes, key=lambda n: inp.names.get(n, str(n))), adjacency)
    comps.sort(key=lambda c: -len(c))
    cx, cy, row_h = x0, y0, 0.0
    for comp in comps:
        local = LayoutResult()
        w, h = _layout_block(inp, comp, adjacency, incoming, local, 0.0, 0.0)
        if cx > x0 and cx - x0 + w > MAX_ROW_WIDTH:
            cx, cy, row_h = x0, cy + row_h + GAP * g, 0.0
        for n, (lx, ly) in local.positions.items():
            res.positions[n] = (cx + lx, cy + ly)
        cx += w + GAP * g
        row_h = max(row_h, h)
    return cy + row_h + GAP * g


# --- junctions ---------------------------------------------------------------------------------

def _junction_clusters(inp: LayoutInput) -> Dict[Id, Set[Id]]:
    """{representative junction: non-junction nodes attached to its cluster of connected junctions}."""
    parent = {j: j for j in inp.junctions}

    def find(j):
        while parent[j] != j:
            parent[j] = parent[parent[j]]
            j = parent[j]
        return j
    for a, b in inp.edges:
        if a in parent and b in parent:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[max(ra, rb, key=str)] = min(ra, rb, key=str)
    out: Dict[Id, Set[Id]] = defaultdict(set)
    for a, b in inp.edges:
        for j, other in ((a, b), (b, a)):
            if j in parent and other not in parent:
                out[find(j)].add(other)
    return out


def _median(values: List[float]) -> float:
    values = sorted(values)
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2


class _Occupancy:
    """Spatial hash of rectangles (x, y, w, h) for the free-cell search."""
    CELL = 200.0

    def __init__(self):
        self.cells = defaultdict(list)

    def _keys(self, x, y, w, h):
        c = self.CELL
        for cx in range(int(x // c), int((x + w) // c) + 1):
            for cy in range(int(y // c), int((y + h) // c) + 1):
                yield cx, cy

    def add(self, rect):
        for k in self._keys(*rect):
            self.cells[k].append(rect)

    def free(self, rect) -> bool:
        x, y, w, h = rect
        for k in self._keys(*rect):
            for ox, oy, ow, oh in self.cells.get(k, ()):
                if x < ox + ow and ox < x + w and y < oy + oh and oy < y + h:
                    return False
        return True


def _occupancy(inp: LayoutInput, res: LayoutResult) -> _Occupancy:
    occ = _Occupancy()
    for item, (x, y) in res.positions.items():
        if item in res.sizes or item not in inp.sizes:
            continue                                       # room / storey boxes are no obstacles
        w, h = inp.sizes[item]
        occ.add((x, y, w, h))
    for rect in inp.obstacles:
        occ.add(rect)
    return occ


def _room_boxes(inp: LayoutInput, res: LayoutResult):
    """[(rect, items drawn inside)] of the room boxes placed in this run."""
    out = []
    for _, rooms in inp.storeys:
        for room in rooms:
            if room in res.sizes and room in res.positions:
                x, y = res.positions[room]
                w, h = res.sizes[room]
                content = set(inp.room_spaces.get(room, [])) | set(inp.room_equipment.get(room, []))
                out.append(((x, y, w, h), content))
    return out


def _free_spot(occ: _Occupancy, centre, size, grid, rooms=(), friends=frozenset(), radius=24, centred=True):
    """Grid point nearest to `centre` where a box of `size` fits (centred on the point, or with its
    top-left there); None if nothing is free. Points inside a room box that holds none of `friends`
    cost a few extra steps."""
    w, h = size
    cx, cy = _snap(centre[0], grid), _snap(centre[1], grid)
    margin = grid / 4
    sx, sy = (w / 2, h / 2) if centred else (0.0, 0.0)
    best, best_cost = None, None
    for ring in range(radius + 1):
        if best_cost is not None and ring > best_cost:
            break
        for dx in range(-ring, ring + 1):
            for dy in range(-ring, ring + 1):
                if max(abs(dx), abs(dy)) != ring:
                    continue
                x, y = cx + dx * grid, cy + dy * grid
                if not occ.free((x - sx - margin, y - sy - margin, w + 2 * margin, h + 2 * margin)):
                    continue
                cost = abs(dx) + abs(dy)
                for (rx, ry, rw, rh), content in rooms:
                    if rx < x < rx + rw and ry < y < ry + rh and not (content & friends):
                        cost += 6
                        break
                if best_cost is None or cost < best_cost:
                    best, best_cost = (x, y), cost
    return best


def _place_junctions(inp: LayoutInput, res: LayoutResult) -> List[Id]:
    """Trunk + branches (module doc, rule 4). Returns the junctions that could not be anchored."""
    g = inp.grid
    todo = [j for j in list(inp.network) + list(inp.loose) if j in inp.junctions and j not in res.positions]
    todo = sorted(dict.fromkeys(todo), key=lambda j: inp.names.get(j, str(j)))
    if not todo:
        return []
    moving = set(todo)
    links: Dict[Id, List[Id]] = defaultdict(list)
    for a, b in inp.edges:
        if a == b:
            continue
        if a in moving:
            links[a].append(b)
        if b in moving:
            links[b].append(a)

    def anchor(node, toward):
        if node in res.positions:
            x, y = res.positions[node]
        elif node in inp.fixed:
            x, y = inp.fixed[node]
        else:
            return None
        w, h = inp.sizes.get(node, (0.0, 0.0))
        off = inp.port_offsets.get((node, toward))
        if off is None:
            return x + w / 2, y + h / 2
        # a port on the border points away from the symbol: anchor two grid steps outside, so the
        # trunk runs past the symbols and not through them
        px, py = off
        tol = 0.15 * max(w, h, 1.0)
        dx = -1 if px <= tol else (1 if px >= w - tol else 0)
        dy = -1 if py <= tol else (1 if py >= h - tol else 0)
        if dx and dy:                                    # corner: the nearer side wins
            if min(px, w - px) < min(py, h - py):
                dy = 0
            else:
                dx = 0
        return x + px + dx * STUB * g, y + py + dy * STUB * g

    centre: Dict[Id, Optional[Tuple[float, float]]] = {}
    for j in todo:
        points = [p for p in (anchor(n, j) for n in links[j] if n not in moving) if p is not None]
        centre[j] = (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points)) \
            if points else None
    changed = True
    while changed:                                    # junctions behind junctions: start from known ones
        changed = False
        for j in todo:
            if centre[j] is None:
                known = [centre[n] for n in links[j] if n in moving and centre[n] is not None]
                if known:
                    centre[j] = (sum(p[0] for p in known) / len(known), sum(p[1] for p in known) / len(known))
                    changed = True
    placed = [j for j in todo if centre[j] is not None]

    for _ in range(100):                              # rectilinear median, Gauss-Seidel
        shift = 0.0
        for j in placed:
            points = []
            for n in links[j]:
                p = centre.get(n) if n in moving else anchor(n, j)
                if p is not None:
                    points.append(p)
            if not points:
                continue
            new = (_median([p[0] for p in points]), _median([p[1] for p in points]))
            shift = max(shift, abs(new[0] - centre[j][0]), abs(new[1] - centre[j][1]))
            centre[j] = new
        if shift < 0.5:
            break

    occ = _occupancy(inp, res)
    rooms = _room_boxes(inp, res)
    # tees with many branches first: they define the trunk, the small ones fit in between
    for j in sorted(placed, key=lambda j: (-len(links[j]), inp.names.get(j, str(j)))):
        w, h = inp.sizes[j]
        spot = _free_spot(occ, centre[j], (w, h), g, rooms, frozenset(links[j]))
        if spot is None:
            centre[j] = None
            continue
        res.positions[j] = (spot[0] - w / 2, spot[1] - h / 2)
        occ.add((spot[0] - w / 2, spot[1] - h / 2, w, h))
    return [j for j in todo if j not in res.positions]


def _layout_grid(inp: LayoutInput, ids: List[Id], res: LayoutResult, x0: float, y0: float) -> float:
    g = inp.grid
    if not ids:
        return y0
    ids = sorted(ids, key=lambda i: inp.names.get(i, str(i)))
    cell_w = max(_up(inp.sizes[i][0], g) for i in ids) + 2 * g
    cell_h = max(_up(inp.sizes[i][1], g) for i in ids) + 2 * g
    columns = max(1, int(MAX_ROW_WIDTH // cell_w))
    for index, i in enumerate(ids):
        row, col = divmod(index, columns)
        res.positions[i] = (x0 + col * cell_w, y0 + row * cell_h)
    return y0 + ceil(len(ids) / columns) * cell_h + GAP * g


def compute_layout(inp: LayoutInput) -> LayoutResult:
    g = inp.grid
    res = LayoutResult()
    x0, y0 = _snap(inp.origin[0], g), _snap(inp.origin[1], g)
    y = _layout_storeys(inp, res, x0, y0)
    # the network goes to the right of the storeys (pipes to the rooms run horizontally)
    right = max((res.positions[i][0] + w for i, (w, h) in res.sizes.items()), default=None)
    if right is None:
        y = _layout_network(inp, res, x0, y)
    else:
        y = max(y, _layout_network(inp, res, _up(right, g) + 4 * GAP * g, y0))
    unanchored = _place_junctions(inp, res)
    pending = [i for i in inp.loose if i not in res.positions and i not in unanchored] + unanchored
    # attached sensors: above and right of their target (placed in this run), on a free grid point
    occ = _occupancy(inp, res) if inp.attached else None
    for sensor, target in sorted(inp.attached.items(), key=lambda kv: inp.names.get(kv[0], str(kv[0]))):
        if target in res.positions:
            tx, ty = res.positions[target]
            sw, sh = inp.sizes[sensor]
            # sx/sy, not x/y: `y` is the running bottom of the layout used for the leftover grid below
            sx, sy = _up(tx + inp.sizes.get(target, (0, 0))[0], g), _snap(ty, g) - _up(sh, g)
            spot = _free_spot(occ, (sx, sy), (sw, sh), g, radius=12, centred=False)
            if spot is not None:
                sx, sy = spot
            res.positions[sensor] = (sx, sy)
            occ.add((sx, sy, sw, sh))
        else:
            pending.append(sensor)
    y = _layout_grid(inp, pending, res, x0, y)
    res.bottom = y
    return res


# --- scene adapter (Qt) ------------------------------------------------------------------------

SOURCE_CLASSES = ("Pump", "AirHandlingUnit", "Boiler", "Chiller", "HeatPump", "HeatExchanger", "Fan")
MODES = ("unplaced", "selection", "all")


def _scene_parts(scene):
    from open223Builder.app.scene.items import ConnectableItem, Connection, DomainSpace, PhysicalSpace
    from open223Builder.app.scene import relations
    sheets = scene.sheets
    spaces = [i for i in scene.items() if isinstance(i, PhysicalSpace)]
    domain = [i for i in scene.items() if isinstance(i, DomainSpace)]
    equipment = [i for i in scene.items() if relations.is_equipment(i)]
    connections = [i for i in scene.items() if isinstance(i, Connection)]
    return sheets, spaces, domain, equipment, connections


def _is_unplaced(item, scene) -> bool:
    if item not in (getattr(scene, 'unplaced_items', None) or []):
        return False
    if scene.sheets.sheet_of(item) is not None:
        return True                                   # auto-placed on a sheet when loading
    return item.pos().x() == 0 and item.pos().y() == 0


def targets_for(scene, mode: str) -> list:
    """Items the layout may move for a mode (see MODES)."""
    from open223Builder.app.scene.items import PhysicalSpace
    from open223Builder.app.scene import relations
    if mode == "all":
        sheets, spaces, domain, equipment, _ = _scene_parts(scene)
        return spaces + domain + equipment
    if mode == "selection":
        selected = [i for i in scene.selectedItems() if hasattr(i, 'inst_uri') and i.parentItem() is None]
        out = list(selected)
        for item in selected:
            if isinstance(item, PhysicalSpace):
                out.extend(relations.descendants(item, scene))
                out.extend(d for d in relations.domain_spaces(scene) if d.inst_uri in item.enclosed_domain_spaces)
                out.extend(relations.located_equipment(item, scene))
        seen, unique = set(), []
        for i in out:
            if id(i) not in seen:
                seen.add(id(i))
                unique.append(i)
        return unique
    return [i for i in (getattr(scene, 'unplaced_items', None) or []) if i.scene() is scene and _is_unplaced(i, scene)]


def build_input(scene, targets: list, grid: float):
    """LayoutInput for the main diagram + {container: LayoutInput} for interior sheets."""
    from open223Builder.app.scene.items import Connection, DomainSpace, PhysicalSpace
    from open223Builder.app.scene import relations
    from open223Builder.core.catalog import load_catalog

    sheets, spaces, domain, equipment, connections = _scene_parts(scene)
    target_set = set(targets)
    by_uri = {i.inst_uri: i for i in spaces + domain + equipment}
    catalog = load_catalog()

    def size(item):
        if isinstance(item, (PhysicalSpace, DomainSpace)):
            return float(item.width), float(item.height)
        rect = item.boundingRect()
        return float(rect.width()), float(rect.height())

    def name(item):
        return (getattr(item, 'label', "") or "") + "|" + str(item.inst_uri)

    def connected_items(item):
        out = []
        for c in connections:
            if c.source.connectable is item:
                out.append(c.target.connectable)
            elif c.target.connectable is item:
                out.append(c.source.connectable)
        return out

    # rooms = spaces without child spaces; storeys = spaces whose children are rooms
    children = {s: [c for c in s.contained_items if isinstance(c, PhysicalSpace) and c.scene() is scene]
                for s in spaces}
    rooms = [s for s in spaces if not children[s]]
    ds_of_room = {r: [d for d in domain if d.inst_uri in r.enclosed_domain_spaces] for r in rooms}
    room_of_ds = {}
    for r, ds_list in ds_of_room.items():
        for d in ds_list:
            room_of_ds.setdefault(d, r)

    on_sheet = {e for e in equipment if sheets.sheet_of(e) is not None or relations.container_of(e, scene)}
    room_equipment = defaultdict(list)
    placed_in_room = set()
    for e in equipment:
        if e in on_sheet:
            continue
        room = None
        if e.physical_location_uri in by_uri and by_uri[e.physical_location_uri] in rooms:
            room = by_uri[e.physical_location_uri]
        if room is None:
            target = by_uri.get(getattr(e, 'observation_location_uri', None))
            if isinstance(target, DomainSpace) and target in room_of_ds:
                room = room_of_ds[target]
        if room is None and not getattr(e, 'is_junction', False):   # junctions go between their pipes
            for other in connected_items(e):
                if isinstance(other, DomainSpace) and other in room_of_ds:
                    room = room_of_ds[other]
                    break
        if room is not None and room in target_set:     # else laid out like other equipment
            room_equipment[room].append(e)
            placed_in_room.add(e)

    def has_content(room):
        if room_equipment.get(room):
            return True
        return any(connected_items(d) or getattr(d, 'properties', None) for d in ds_of_room[room])

    visible_rooms = [r for r in rooms if r in target_set and (has_content(r) or (r.isVisible() and r not in
                     (getattr(scene, 'unplaced_items', None) or [])))]
    hide = [r for r in rooms if r in target_set and r not in visible_rooms and r.isVisible()]
    hide += [d for r in hide for d in ds_of_room[r] if d.isVisible() and not connected_items(d)]

    inp = LayoutInput(grid=grid)
    storeys = defaultdict(list)
    for r in visible_rooms:
        parent = relations.container_of(r, scene)
        storeys[parent if parent in target_set else None].append(r)
    for storey, rs in sorted(storeys.items(), key=lambda kv: (kv[0] is None, name(kv[0]) if kv[0] else "")):
        inp.storeys.append((storey, rs))
    hide += [s for s in spaces if s in target_set and s not in visible_rooms and s not in storeys
             and children[s] and s.isVisible()]

    for r in visible_rooms:
        inp.room_spaces[r] = [d for d in ds_of_room[r] if d in target_set]
        inp.room_equipment[r] = [e for e in room_equipment.get(r, []) if e in target_set]

    # sensors / actuators sit next to what they observe or actuate: a port counts as its equipment, and
    # equipment drawn on an interior sheet as its container on this diagram
    from open223Builder.app.scene.items import ConnectionPoint

    def top_level(item):
        while item is not None and item in on_sheet:
            item = relations.container_of(item, scene)
        return item

    cp_owner = {cp.inst_uri: cp.connectable for cp in scene.items()
                if isinstance(cp, ConnectionPoint) and getattr(cp, 'inst_uri', None) is not None}

    def observed(e):
        for attr in ('observation_location_uri', 'actuates_uri'):
            uri = getattr(e, attr, None)
            target = top_level(by_uri.get(uri) or cp_owner.get(uri))
            if target is not None and target is not e:
                return target
        return None

    network, attached, loose = [], {}, []
    for e in equipment:
        if e in on_sheet or e in placed_in_room or e not in target_set:
            continue
        neighbours = connected_items(e)
        if neighbours:
            network.append(e)
            continue
        target = observed(e)
        if target is not None and not isinstance(target, (DomainSpace, PhysicalSpace)):
            attached[e] = target
        else:
            loose.append(e)
    inp.network, inp.attached, inp.loose = network, attached, loose
    inp.junctions = {e for e in equipment if e in target_set and getattr(e, 'is_junction', False)}
    for c in connections:
        a, b = c.source.connectable, c.target.connectable
        inp.edges.append((a, b))
        for node, cp, other in ((a, c.source, b), (b, c.target, a)):
            centre = cp.sceneBoundingRect().center()
            inp.port_offsets.setdefault((node, other), (centre.x() - node.pos().x(), centre.y() - node.pos().y()))
    # what stays where it is: anchors for junctions, obstacles for the free-cell search
    for item in domain + equipment:
        if item in target_set or not item.isVisible() or sheets.sheet_of(item) is not None:
            continue
        inp.fixed[item] = (item.pos().x(), item.pos().y())
        r = item.sceneBoundingRect()
        inp.obstacles.append((r.x(), r.y(), r.width(), r.height()))
    hints = getattr(scene, 'flow_hints', {}) or {}
    for c in connections:
        hint = hints.get(c.inst_uri)
        if hint and hint[0] in by_uri and hint[1] in by_uri:
            inp.flow.append((by_uri[hint[0]], by_uri[hint[1]]))
    inp.preferred_sources = {e for e in network if any(
        catalog.is_a(e.type_uri, cls) for cls in SOURCE_CLASSES if cls in catalog.classes)}
    for item in spaces + domain + equipment:
        inp.sizes[item] = size(item)
        inp.names[item] = name(item)
    # fixed attachment targets keep their place
    for sensor, target in attached.items():
        if target not in target_set:
            inp.loose.append(sensor)
    inp.attached = {s: t for s, t in attached.items() if t in target_set}

    # interior sheets: contained equipment of each container
    sheet_inputs = {}
    for container in {relations.container_of(e, scene) for e in on_sheet if e in target_set}:
        if container is None:
            continue
        kids = [e for e in on_sheet if e in target_set and relations.container_of(e, scene) is container]
        sub = LayoutInput(grid=grid, sizes={e: size(e) for e in kids}, names={e: name(e) for e in kids})
        kid_set = set(kids)
        sub.edges = [(a, b) for a, b in inp.edges if a in kid_set and b in kid_set]
        sub.network = [e for e in kids if any(e in pair for pair in sub.edges)]
        sub.loose = [e for e in kids if e not in sub.network]
        sub.junctions = {e for e in kids if getattr(e, 'is_junction', False)}
        sub.port_offsets = inp.port_offsets
        frame = sheets.frame(container)
        sub.origin = (frame.left() + 4 * grid, frame.top() + 4 * grid)
        sheet_inputs[container] = sub
    return inp, sheet_inputs, hide


def origin_for(scene, mode: str, targets: list, grid: float) -> Tuple[float, float]:
    """Where the new layout starts: below the fixed content (unplaced), at the selection, or top-left."""
    from open223Builder.app.scene.items import ConnectableItem, PhysicalSpace
    target_set = set(targets)
    if mode == "selection" and targets:
        xs = [t.pos().x() for t in targets if scene.sheets.sheet_of(t) is None]
        ys = [t.pos().y() for t in targets if scene.sheets.sheet_of(t) is None]
        if xs:
            return min(xs), min(ys)
    bottom = None
    pages = getattr(scene, 'pages', None)
    main = pages.main if pages is not None else None
    if mode == "unplaced":
        for item in scene.items():
            if item.parentItem() is None and isinstance(item, (ConnectableItem, PhysicalSpace)) \
                    and item not in target_set and item.isVisible() and scene.sheets.sheet_of(item) is None \
                    and (main is None or pages.page_of(item) is main):     # other pages don't count
                b = item.sceneBoundingRect().bottom()
                bottom = b if bottom is None else max(bottom, b)
    return 2 * grid, (2 * grid if bottom is None else _up(bottom + 2 * grid, grid))


def arrange_command(scene, mode: str = "unplaced"):
    """One undoable command that applies the auto layout, or None if there is nothing to place."""
    from PySide6.QtCore import QPointF
    from open223Builder.app.scene.items import CanvasProperties, DomainSpace, PhysicalSpace
    from open223Builder.app.scene.commands import (ChangeAttributeCommand, CompoundCommand, GeometryCommand,
                                             MoveItemsCommand, SetVisibleCommand)

    targets = targets_for(scene, mode)
    if not targets:
        return None
    grid = float(CanvasProperties.grid_size or 25)
    inp, sheet_inputs, hide = build_input(scene, targets, grid)
    inp.origin = origin_for(scene, mode, targets, grid)
    result = compute_layout(inp)
    for sub in sheet_inputs.values():
        sub_result = compute_layout(sub)
        result.positions.update(sub_result.positions)

    command = CompoundCommand("Auto Layout")
    moved, old, new = [], [], []
    for item, (x, y) in result.positions.items():
        if item in result.sizes and isinstance(item, (PhysicalSpace, DomainSpace)):
            continue
        pos = QPointF(x, y)
        if item.pos() != pos:
            moved.append(item)
            old.append(item.pos())
            new.append(pos)
    for item, (w, h) in result.sizes.items():
        x, y = result.positions[item]
        command.add_command(GeometryCommand(item, (item.pos(), item.width, item.height),
                                            (QPointF(x, y), w, h)))
    if moved:
        command.add_command(MoveItemsCommand(moved, old, new))
    to_show = [i for i in result.positions if not i.isVisible()]
    if to_show:
        command.add_command(SetVisibleCommand(to_show, True))
    if hide:
        command.add_command(SetVisibleCommand(hide, False))
    if not command.commands:
        return None
    # hand-drawn routes (scene coordinates) of moved / resized items would point to the old place: back to automatic
    relocated = moved + list(result.sizes)
    routed = [cp.connected_to for item in relocated for cp in getattr(item, 'connection_points', [])
              if cp.connected_to is not None and cp.connected_to.route_bends is not None]
    if routed:
        command.add_command(ChangeAttributeCommand(list(dict.fromkeys(routed)), 'route_bends', None,
                                                   update_func=lambda c: c.update_path()))
    command.add_command(_OrientPorts(list(result.positions)))
    command.add_command(_RefreshFrames(scene))
    command.placed = list(result.positions)
    return command


def place_now(scene, targets: list, origin: Tuple[float, float] = (0.0, 0.0)) -> list:
    """
    Apply the auto layout to `targets` directly, without an undo command – for items that are being
    inserted (templates without visu: positions) and are not in the history yet; the insert command
    records the result. Diagram items start at `origin` (default (0, 0); e.g. a page origin);
    interior-sheet items in their sheet frame.
    Returns the placed items and removes them from scene.unplaced_items.
    """
    from PySide6.QtCore import QPointF
    from open223Builder.app.scene.items import CanvasProperties, DomainSpace, PhysicalSpace
    from open223Builder.app.layout import port_layout
    if not targets:
        return []
    grid = float(CanvasProperties.grid_size or 25)
    inp, sheet_inputs, hide = build_input(scene, targets, grid)
    inp.origin = (float(origin[0]), float(origin[1]))
    result = compute_layout(inp)
    for sub in sheet_inputs.values():
        result.positions.update(compute_layout(sub).positions)
    for item, (x, y) in result.positions.items():
        if item in result.sizes and isinstance(item, (PhysicalSpace, DomainSpace)):
            w, h = result.sizes[item]
            item.set_geometry(QPointF(x, y), w, h)
        else:
            item.setPos(QPointF(x, y))
        if not item.isVisible():
            item.setVisible(True)
    for item in hide:
        item.setVisible(False)
    placed = list(result.positions)
    for _ in range(2):                      # bidirectional ports face their partners
        step = port_layout.orient_changes(placed)
        for cp, _, new in step:
            cp.set_relative_position(*new)
        if not step:
            break
    placed_set = set(placed)
    scene.unplaced_items = [i for i in (getattr(scene, 'unplaced_items', None) or []) if i not in placed_set]
    return placed


class _OrientPorts:
    """Bidirectional ports of auto-placed items face their partners (app/layout/port_layout.py). The changes
    are computed on the first execute, when the items are at their new places."""

    def __init__(self, items):
        self.items = items
        self.changes = None

    def execute(self):
        from open223Builder.app.layout import port_layout
        if self.changes is None:
            self.changes = []
            for _ in range(2):
                step = port_layout.orient_changes(self.items)
                for cp, _, new in step:
                    cp.set_relative_position(*new)
                self.changes += step
                if not step:
                    break
        else:
            for cp, _, new in self.changes:
                cp.set_relative_position(*new)
        return True

    def undo(self):
        for cp, old, _ in reversed(self.changes or []):
            cp.set_relative_position(*old)
        return True


class _RefreshFrames:
    """Last step of the layout command: system/zone frames follow their moved members (also on undo)."""

    def __init__(self, scene):
        self.scene = scene

    def _refresh(self):
        from open223Builder.app.scene.items import Connection, SystemItem
        for item in self.scene.items():
            if isinstance(item, SystemItem):
                item.update_bounding_rect()
            elif isinstance(item, Connection):
                item.update_path()

    def execute(self):
        self._refresh()
        return True

    def undo(self):
        self._refresh()
        return True


def run_auto_layout(window, mode: str):
    """Menu action: apply the layout as one undo step and report what happened."""
    scene = window.canvas.scene
    command = arrange_command(scene, mode)
    if command is None:
        window._output_to_status_bar("Auto Layout: nothing to place")
        return
    window.canvas.command_history.push(command)
    placed = set(command.placed)
    scene.unplaced_items = [i for i in (getattr(scene, 'unplaced_items', None) or []) if i not in placed]
    from open223Builder.app.scene import canvas_settings
    canvas_settings.grow_to_content(scene)
    window._zoom_to_fit()
    window._output_to_status_bar(f"Auto Layout: {len(placed)} element(s) placed")
