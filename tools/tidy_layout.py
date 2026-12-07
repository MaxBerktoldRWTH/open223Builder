"""
Tidy the diagram layout of a 223 model made by *Import IFC…* with the floor-plan layout
and separate air / hydraulic pages (e.g. the EON ERC main building, HG_223.ttl).

Only layout (`visu:`) changes, plus – optionally – `s223:hasPhysicalLocation` of relocated equipment:

1. ``--relocate CLASS PAGE SPACE_IRI``: equipment of an s223 class (e.g. AirHandlingUnit) gets its home
   on PAGE (proxies on other pages are removed) and SPACE_IRI as physical location; on that page it is
   put beside the elements it is connected to (air ports facing them, one straight row per air path).
2. ``--plant PAGE ROOM``: plant schematic (boiler/heat source, pump circuits) inside ROOM on PAGE:
   one row per circuit, supply flowing right, its return 200 px below flowing back to the source,
   headers as vertical distributors on the left, bypasses vertical; ROOM is enlarged on that page.
3. ``--branches PAGE``: hydraulic floor plans – mains straightened, supply / return mains separated,
   every radiator branch (tee → valve → radiator → tee) as a compact row next to its mains,
   DomainSpaces moved to a free spot in their room.
4. ``--straighten PAGE``: air floor plans – mains straightened, then connected ports aligned
   (items stay in their room, no overlaps).

All connection routes are reset (automatic routing) and junction ports face their partners.
Needs PySide6 (runs offscreen).

    python tools/tidy_layout.py HG_223.ttl HG_223_layout.ttl \
        --relocate AirHandlingUnit "Roof – Air" http://example.org/building#25thBUF19EYRtHqoene_ob \
        --plant "Basement Hydraulik – Hydraulics" "00.03 Maintainance" \
        --branches "Ground – Hydraulics" --branches "First Floor – Hydraulics" \
        --straighten "Ground – Air" --straighten "First Floor – Air"
"""
import argparse
import collections
import contextlib
import io
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv[:1])

import rdflib  # noqa: E402
from open223Builder.app.window import DiagramApplication, save_to_turtle  # noqa: E402
from open223Builder.app.scene.items import (ConnectableItem, DomainSpace, PhysicalSpace, Connection,  # noqa: E402
                                      port_scene_pos, _port_direction)
from open223Builder.app.scene.proxies import ProxyConnection, is_proxy  # noqa: E402
from open223Builder.app.scene.pages import _detach  # noqa: E402

G = 25.0


def home(it):
    return getattr(it, 'proxy_home', None) or it


def tname(it):
    return str(getattr(home(it), 'type_uri', '')).rsplit('#', 1)[-1]


def label(it):
    return getattr(home(it), 'label', '') or ''


def snap(v, g=G):
    return round(v / g) * g


def role(c):
    return str(c.role).rsplit('-', 1)[-1] if c.role is not None else ''


class PageGraph:
    """Nodes (representations of connectables) and connections drawn on one page."""

    def __init__(self, scene, page):
        self.scene, self.page = scene, page
        pm = scene.pages
        items = pm.items_on(page)
        self.rooms = [i for i in items if isinstance(home(i), PhysicalSpace)]
        self.nodes = [i for i in items if not isinstance(home(i), PhysicalSpace)]
        self.rep = {home(n): n for n in self.nodes}
        self.edges = []      # (conn, a_rep, b_rep)
        self.off = collections.defaultdict(list)   # rep -> [(conn, other element)]
        for c in scene.items():
            if not isinstance(c, Connection):
                continue
            a, b = self.rep.get(c.source.connectable), self.rep.get(c.target.connectable)
            if a is not None and b is not None:
                self.edges.append((c, a, b))
            elif a is not None:
                self.off[a].append((c, c.target.connectable))
            elif b is not None:
                self.off[b].append((c, c.source.connectable))
        self.adj = collections.defaultdict(list)
        for c, a, b in self.edges:
            self.adj[a].append((b, c))
            self.adj[b].append((a, c))

    def local(self, x, y):
        o = self.page.origin
        return QPointF(o.x() + x, o.y() + y)

    def center(self, n):
        w, h = size(n)
        p = n.pos() - self.page.origin
        return p.x() + w / 2, p.y() + h / 2

    def set_center(self, n, cx, cy):
        w, h = size(n)
        n.setPos(self.local(cx - w / 2, cy - h / 2))


def size(n):
    w, h = getattr(n, 'width', None), getattr(n, 'height', None)
    if w is None or h is None:
        r = n.boundingRect()
        return r.width(), r.height()
    return float(w), float(h)


def align_port_y(pg, item, other, y):
    """Shift item vertically so that its port connected to `other` lies at page y."""
    for cp in home(item).connection_points:
        conn = cp.connected_to
        if conn is None:
            continue
        o = conn.target if conn.source is cp else conn.source
        if o.connectable is home(other):
            p = port_scene_pos(cp, item if is_proxy(item) else None) - pg.page.origin
            item.setPos(item.pos() + QPointF(0, y - p.y()))
            return


def mirror_ports(item, flows_right):
    """Symmetric boxes (generic equipment): put the inlet on the upstream side instead of rotating
    the symbol (rotated text would be upside down)."""
    for cp in home(item).connection_points:
        kind = str(cp.type_uri)
        if 'Inlet' in kind:
            cp.set_relative_position(0.0 if flows_right else 1.0, cp.relative_y)
        elif 'Outlet' in kind:
            cp.set_relative_position(1.0 if flows_right else 0.0, cp.relative_y)


def orient_two_port(item, flows_right):
    if tname(item) in ('Equipment',):
        item.setRotation(0)
        mirror_ports(item, flows_right)
    else:
        item.setRotation(0 if flows_right else 180)


def page_named(scene, name):
    return next(p for p in scene.pages.pages if p.label == name)


def open_model(path):
    w = DiagramApplication()
    with contextlib.redirect_stdout(io.StringIO()):
        assert w.open_file(path, ask_to_save=False)
    return w


def set_box(item, page, x, y, w, h):
    if is_proxy(item):
        item.prepareGeometryChange()
        item.width, item.height = w, h
        item.setTransformOriginPoint(w / 2, h / 2)
        item.setPos(page.origin + QPointF(x, y))
    else:
        item.set_geometry(page.origin + QPointF(x, y), w, h)


def box(item, page):
    p = item.pos() - page.origin
    w = item.width if hasattr(item, 'width') else item.boundingRect().width()
    h = item.height if hasattr(item, 'height') else item.boundingRect().height()
    return p.x(), p.y(), float(w), float(h)


# ------------------------------------------------------------------------------------------
# 1. AHUs to the roof

def relocate(scene, type_name, roof_label, roof_space):
    """Home of all equipment of one class on page roof_label, location roof_space."""
    pm = scene.pages
    roof = page_named(scene, roof_label)
    ahus = [i for i in scene.items() if isinstance(i, ConnectableItem) and tname(i) == type_name
            and scene.sheets.sheet_of(i) is None]
    for k, ahu in enumerate(ahus):
        for proxy in list(pm.proxies_of(ahu)):
            _detach(scene, proxy)
        ahu.setPos(roof.origin + QPointF(100 + 300 * k, 100))
        ahu.physical_location_uri = rdflib.URIRef(roof_space)
    pm.refresh()
    return ahus


def layout_roof(scene, roof_label, type_name='AirHandlingUnit'):
    """Each AHU beside its silencers: air ports on the side facing them, one straight row per
    air path (supply out / exhaust in), the duct parts beyond the silencers in the same row."""
    page = page_named(scene, roof_label)
    pg = PageGraph(scene, page)
    for ahu in [n for n in pg.nodes if tname(n) == type_name]:
        nbrs = [b for b, c in pg.adj[ahu]]
        if not nbrs:
            continue
        cx = sum(pg.center(b)[0] for b in nbrs) / len(nbrs)
        cy = sum(pg.center(b)[1] for b in nbrs) / len(nbrs)
        side = 1 if cx > page.width / 2 else -1     # silencers point away from the page edge
        aw, ah = size(ahu)
        ax = snap(cx - side * (aw / 2 + 3 * COL))
        pg.set_center(ahu, ax, snap(cy))
        air = [cp for cp in ahu.connection_points if 'Air' in str(cp.medium)]
        air.sort(key=lambda cp: 0 if 'Outlet' in str(cp.type_uri) else 1)
        fx = 1.0 if side > 0 else 0.0
        for k, cp in enumerate(air):
            cp.set_relative_position(fx, 0.25 + 0.5 * k / max(1, len(air) - 1))
        water = [cp for cp in ahu.connection_points if cp not in air]
        for k, cp in enumerate(water):
            cp.set_relative_position((k + 1) / (len(water) + 1), 1.0)
        for cp in air:
            conn = cp.connected_to
            if conn is None:
                continue
            p = port_scene_pos(cp) - page.origin
            y = p.y()
            outflow = 'Outlet' in str(cp.type_uri)
            prev, cur = ahu, pg.rep.get((conn.target if conn.source is cp else conn.source).connectable)
            x = p.x() + side * 1.5 * COL
            seen = {ahu}
            while cur is not None and cur not in seen:
                seen.add(cur)
                cw, _ = size(cur)
                if len(home(cur).connection_points) == 2 and tname(cur) != 'Junction':
                    orient_two_port(cur, (side > 0) == outflow)
                pg.set_center(cur, x + side * cw / 2, y)
                align_port_y(pg, cur, prev, y)
                x += side * (cw + COL)
                nxt = [b for b, _ in pg.adj[cur] if b not in seen]
                prev, cur = cur, (nxt[0] if len(nxt) == 1 else None)
    return pg


# ------------------------------------------------------------------------------------------
# 2. Plant schematic: one row per circuit, supply above, return below

COL, ROWP, RGAP = 100.0, 350.0, 200.0


def _collect(tree, acc):
    for k, sub in tree.items():
        acc.append(k)
        _collect(sub, acc)
    return acc


def _leaves(tree):
    return sum(_leaves(s) if s else 1 for s in tree.values())


def _sub_of(tree, node):
    for k, s in tree.items():
        if k is node:
            return s
        r = _sub_of(s, node)
        if r is not None:
            return r
    return None


def plant_layout(scene, page_label, room_label, source_type='Boiler', debug=False):
    page = page_named(scene, page_label)
    pg = PageGraph(scene, page)
    boiler = next(n for n in pg.nodes if tname(n) == source_type)
    room = next(r for r in pg.rooms if label(r) == room_label)
    rx, ry, rw, rh = box(room, page)
    x0, y0 = rx + 2 * COL, ry + 150

    out, inc = collections.defaultdict(list), collections.defaultdict(list)
    for c, a, b in pg.edges:
        out[a].append((b, c))
        inc[b].append((a, c))

    def build(n, rl, nxt, seen):
        kids = []
        for b, c in nxt[n]:
            if role(c) != rl or b in seen:
                continue
            seen.add(b)
            kids.append(b)
        return {k: build(k, rl, nxt, seen) for k in kids}

    def prune(tree):
        res = {}
        for k, sub in tree.items():
            sub2 = prune(sub)
            if sub2 or pg.off.get(k):
                res[k] = sub2
        return res

    sup = prune(build(boiler, 'Supply', out, {boiler}))
    sup_nodes = set(_collect(sup, []))
    ret = prune(build(boiler, 'Return', inc, {boiler} | sup_nodes))
    ret_nodes = set(_collect(ret, []))

    def split(tree, depth, headers, chains):
        for k, sub in tree.items():
            if _leaves({k: sub}) == 1:
                chain, s = [k], sub
                while s:
                    (k2, s2), = s.items()
                    chain.append(k2)
                    s = s2
                chains.append(chain)
            else:
                headers.append((k, depth))
                split(sub, depth + 1, headers, chains)
    sh, schains, rh, rchains = [], [], [], []
    split(sup, 1, sh, schains)
    split(ret, 1, rh, rchains)
    max_d = max([d for _, d in sh + rh] + [1])
    xc = x0 + (max_d + 3) * COL

    pos, row_of, is_ret = {}, {}, set()
    for i, chain in enumerate(schains):
        for k, n in enumerate(chain):
            pos[n] = (xc + k * COL, y0 + i * ROWP)
            row_of[n] = i

    def ext(n):
        return {id(o) for _, o in pg.off.get(n, [])}
    sup_ext = {e: row_of[n] for chain in schains for n in chain for e in ext(n)}
    headers_s = {n for n, _ in sh}
    used, unmatched = set(), []
    for chain in rchains:
        row = anchor = me = None
        for n in chain:
            hit = _reach(pg, n, lambda x: x in row_of and x not in headers_s and x is not boiler
                         and x not in is_ret, lambda x: x not in ret_nodes and x not in sup_nodes)
            if hit is not None:
                row, anchor, me = row_of[hit], hit, n
                break
        if debug:
            print('RET', [label(x)[:10] for x in chain], 'anchor', label(anchor)[:12] if anchor else None, 'me', label(me)[:10] if me else None, row)
        if row is None:
            for n in chain:
                hit = [sup_ext[e] for e in ext(n) if e in sup_ext]
                if hit:
                    row = hit[0]
                    break
        if row is None or row in used:
            unmatched.append(chain)
            continue
        used.add(row)
        y = y0 + row * ROWP + RGAP
        if anchor is not None and pos[anchor][1] == y0 + row * ROWP:
            k0 = chain.index(me)
            xs = [pos[anchor][0] + (k - k0) * COL for k in range(len(chain))]
        else:
            xend = pos[schains[row][-1]][0]
            xs = [xend - (len(chain) - 1 - k) * COL for k in range(len(chain))]
        shift = max(0.0, x0 + (max_d + 1) * COL - xs[0])
        for n, x in zip(chain, xs):
            pos[n] = (x + shift, y)
            row_of[n] = row
            is_ret.add(n)
    for i, chain in enumerate(unmatched):
        row = len(schains) + i
        for k, n in enumerate(chain):
            pos[n] = (xc + k * COL, y0 + row * ROWP + RGAP)
            row_of[n] = row
            is_ret.add(n)

    def first_row(tree, n):
        rows = [row_of[x] for x in _collect(_sub_of(tree, n), []) if x in row_of]
        return min(rows) if rows else 0
    for n, d in sh:
        pos[n] = (x0 + d * COL, y0 + first_row(sup, n) * ROWP)
    for n, d in rh:
        pos[n] = (x0 + d * COL + COL / 2, y0 + first_row(ret, n) * ROWP + RGAP)
        is_ret.add(n)
    pos[boiler] = (x0 - COL, y0 + RGAP / 2)

    # leftovers (bypass pieces): on a vertical line between the supply and the return row
    rest = [n for n in pg.nodes if n not in pos and tname(n) not in ('TemperatureSensor', 'DomainSpace')
            and n is not boiler]
    vertical = {}
    for comp in _components(pg, rest):
        ends = list({id(b): (b, n) for n in comp for b, _ in pg.adj[n] if b in pos}.values())
        if len(ends) == 2 and abs(pos[ends[0][0]][0] - pos[ends[1][0]][0]) < 1:
            (a, na), (b, nb) = sorted(ends, key=lambda e: pos[e[0]][1])
            path = _path(pg, na, nb, set(comp))
            if path and len(path) == len(comp):
                xa, ya = pos[a]
                yb = pos[b][1]
                step = (yb - ya) / (len(path) + 1)
                for k, n in enumerate(path):
                    pos[n] = (xa, ya + (k + 1) * step)
                    vertical[n] = 90 if b in is_ret and _flows(pg, a, path) else 270
                continue
        for _ in range(3):
            for n in comp:
                if n in pos:
                    continue
                nb_ = [pos[b] for b, _ in pg.adj[n] if b in pos]
                if nb_:
                    pos[n] = _free(pos, snap(sum(p[0] for p in nb_) / len(nb_)),
                                   snap(sum(p[1] for p in nb_) / len(nb_)))
    for n, (x, y) in pos.items():
        pg.set_center(n, snap(x), snap(y))
        if tname(n) not in ('Junction', source_type) and len(home(n).connection_points) == 2:
            n.setRotation(vertical.get(n, 180 if n in is_ret else 0))
    for n in pg.nodes:
        if tname(n) != 'TemperatureSensor':
            continue
        j = sensor_partner(pg, n)
        if j is None or j not in pos:
            continue
        x, y = pos[j]
        pg.set_center(n, snap(x), snap(y) + (50 if j in is_ret else -50))
    if debug:
        print('supply chains', [[label(n)[:12] for n in c] for c in schains])
        print('unmatched return', [[label(n)[:12] for n in c] for c in unmatched])
        print('not placed', [label(n)[:30] for n in pg.nodes if n not in pos])
    xs = [p[0] for p in pos.values()]
    ys = [p[1] for p in pos.values()]
    return pg, room, (snap(max(xs) + 2 * COL - rx), snap(max(ys) + 150 - ry))


def _reach(pg, start, goal, through, depth=4):
    """First node satisfying goal reachable from start via nodes satisfying through."""
    frontier, seen = [start], {start}
    for _ in range(depth):
        nxt = []
        for n in frontier:
            for b, _ in pg.adj[n]:
                if b in seen:
                    continue
                seen.add(b)
                if goal(b):
                    return b
                if through(b):
                    nxt.append(b)
        frontier = nxt
    return None


def _components(pg, nodes):
    left, comps = set(nodes), []
    for n in nodes:
        if n not in left:
            continue
        comp, stack = [], [n]
        left.discard(n)
        while stack:
            x = stack.pop()
            comp.append(x)
            for b, _ in pg.adj[x]:
                if b in left:
                    left.discard(b)
                    stack.append(b)
        comps.append(comp)
    return comps


def _path(pg, a, b, allowed):
    prev, stack = {a: None}, [a]
    while stack:
        x = stack.pop(0)
        if x is b:
            out = []
            while x is not None:
                out.append(x)
                x = prev[x]
            return out[::-1]
        for y, _ in pg.adj[x]:
            if y in allowed and y not in prev:
                prev[y] = x
                stack.append(y)
    return None


def _flows(pg, top, path):
    """True if the flow runs from the top end down the path."""
    for b, c in pg.adj[path[0]]:
        if b is top:
            return c.source.connectable is home(top)
    return False


def _free(pos, x, y):
    taken = {(round(p[0]), round(p[1])) for p in pos.values()}
    for r in range(1, 12):
        for dx, dy in [(0, 0), (0, G * 2 * r), (0, -G * 2 * r), (G * 2 * r, 0), (-G * 2 * r, 0)]:
            if (round(x + dx), round(y + dy)) not in taken:
                return (x + dx, y + dy)
    return (x, y)


def sensor_partner(pg, sensor):
    s = str(home(sensor).inst_uri)
    for n in pg.nodes:
        if n is not sensor and tname(n) == 'Junction':
            u = str(home(n).inst_uri)
            if u.startswith(s) or s.startswith(u):
                return n
    return None


def fit_plant_room(scene, page_label, room, need):
    """Enlarge the plant room on its page; rooms to its right/below move away."""
    page = page_named(scene, page_label)
    pg = PageGraph(scene, page)
    rx, ry, rw, rh = box(room, page)
    nw, nh = max(rw, need[0]), max(rh, need[1])
    dx, dy = nw - rw, nh - rh
    for r in pg.rooms:
        if r is room:
            continue
        x, y, w, h = box(r, page)
        if x >= rx + rw - 1:
            moved = (dx, 0)
        elif y >= ry + rh - 1:
            moved = (0, dy)
        else:
            continue
        set_box(r, page, x + moved[0], y + moved[1], w, h)
        for n in pg.nodes:     # DomainSpaces etc. inside that room
            if isinstance(home(n), DomainSpace):
                cx, cy = pg.center(n)
                if x <= cx <= x + w and y <= cy <= y + h:
                    n.setPos(n.pos() + QPointF(*moved))
    set_box(room, page, rx, ry, nw, nh)


# ------------------------------------------------------------------------------------------

def reset_routes(scene):
    for c in scene.items():
        if isinstance(c, (Connection, ProxyConnection)):
            c.route_bends = None


def junction_ports(scene):
    """Junction ports on the side that faces their partner (on the page the junction is drawn on)."""
    pm = scene.pages
    slots = {'l': (0.0, 0.5), 'r': (1.0, 0.5), 't': (0.5, 0.0), 'b': (0.5, 1.0)}
    for j in scene.items():
        if not isinstance(j, ConnectableItem) or not getattr(j, 'is_junction', False):
            continue
        page = pm.page_of(j)
        if page is None:
            continue
        c = j.sceneBoundingRect().center()
        want = []
        for cp in j.connection_points:
            conn = cp.connected_to
            if conn is None:
                continue
            other = conn.target if conn.source is cp else conn.source
            rep = pm.representation_on(other.connectable, page)
            if rep is None:
                continue
            p = port_scene_pos(other, rep if is_proxy(rep) else None)
            dx, dy = p.x() - c.x(), p.y() - c.y()
            if abs(dx) >= abs(dy):
                pref = ['r' if dx > 0 else 'l', 'b' if dy > 0 else 't', 't' if dy > 0 else 'b',
                        'l' if dx > 0 else 'r']
            else:
                pref = ['b' if dy > 0 else 't', 'r' if dx > 0 else 'l', 'l' if dx > 0 else 'r',
                        't' if dy > 0 else 'b']
            want.append((max(abs(dx), abs(dy)) - min(abs(dx), abs(dy)), cp, pref))
        used = set()
        for _, cp, pref in sorted(want, key=lambda t: -t[0]):
            side = next((s for s in pref if s not in used), pref[0])
            used.add(side)
            cp.set_relative_position(*slots[side])


def finish(w):
    scene = w.canvas.scene
    junction_ports(scene)
    reset_routes(scene)
    scene.pages.refresh()
    from open223Builder.app.scene import canvas_settings
    canvas_settings.grow_to_content(scene)


# ------------------------------------------------------------------------------------------
# 3. Floor plan pages: straighten (connected ports in one line), items stay in their rooms

MAX_SHIFT = 300.0
GAP = 10.0


def straighten(scene, page_label, max_shift=MAX_SHIFT, debug=False):
    page = page_named(scene, page_label)
    pg = PageGraph(scene, page)
    rooms = [box(r, page) for r in pg.rooms]
    movable = [n for n in pg.nodes if not isinstance(home(n), DomainSpace)]
    fixed = set(n for n in pg.nodes if isinstance(home(n), DomainSpace))
    pos = {n: pg.center(n) for n in pg.nodes}
    sz = {n: size(n) for n in pg.nodes}

    def room_of(n):
        cx, cy = pos[n]
        inside = [r for r in rooms if r[0] <= cx <= r[0] + r[2] and r[1] <= cy <= r[1] + r[3]]
        return min(inside, key=lambda r: r[2] * r[3]) if inside else None
    home_room = {n: room_of(n) for n in pg.nodes}

    def port_off(n, cp):
        p = port_scene_pos(cp, n if is_proxy(n) else None) - page.origin
        cx, cy = pos[n]
        return p.x() - cx, p.y() - cy

    def is_j(n):
        return getattr(home(n), 'is_junction', False)

    # constraints
    cons = []
    for c, a, b in pg.edges:
        if a is b:
            continue
        ca = c.source if home(a) is c.source.connectable else c.target
        cb = c.target if ca is c.source else c.source
        oa, ob = port_off(a, ca), port_off(b, cb)
        da = _port_direction(ca, a if is_proxy(a) else None)
        db = _port_direction(cb, b if is_proxy(b) else None)
        pa = (pos[a][0] + oa[0], pos[a][1] + oa[1])
        pb = (pos[b][0] + ob[0], pos[b][1] + ob[1])
        dx, dy = pb[0] - pa[0], pb[1] - pa[1]
        if is_j(a) and is_j(b):
            axis = 'y' if abs(dx) >= abs(dy) else 'x'
        elif is_j(a) or is_j(b):
            d = db if is_j(a) else da
            axis = 'y' if abs(d.x()) > 0 else 'x'
        else:
            ha, hb = abs(da.x()) > 0, abs(db.x()) > 0
            if ha != hb:
                continue
            axis = 'y' if ha else 'x'
        k = 1 if axis == 'y' else 0
        if is_j(a) or is_j(b):       # junction ports will face the partner: use the centre
            if is_j(a):
                oa = (0.0, 0.0)
            if is_j(b):
                ob = (0.0, 0.0)
        delta = (pos[b][k] + ob[k]) - (pos[a][k] + oa[k])
        if abs(delta) > max_shift:
            continue
        cons.append((abs(delta), axis, a, oa[k], b, ob[k]))
    cons.sort(key=lambda t: t[0])

    groups = {'x': {n: [n] for n in pg.nodes}, 'y': {n: [n] for n in pg.nodes}}
    gid = {'x': {n: n for n in pg.nodes}, 'y': {n: n for n in pg.nodes}}

    def rect(n, p=None):
        cx, cy = p or pos[n]
        w, h = sz[n]
        return cx - w / 2, cy - h / 2, w, h

    def ok(n, p):
        x, y, w, h = rect(n, p)
        r = home_room[n]
        if r is not None and not (r[0] + 5 <= x and x + w <= r[0] + r[2] - 5 and
                                  r[1] + 20 <= y and y + h <= r[1] + r[3] - 5):
            return False
        return True

    def collide(moving, new):
        for n in moving:
            x, y, w, h = rect(n, new[n])
            for m in pg.nodes:
                if m in new:
                    continue
                X, Y, W, H = rect(m)
                if x < X + W + GAP and X < x + w + GAP and y < Y + H + GAP and Y < y + h + GAP:
                    return True
        return False

    accepted = 0
    for _, axis, a, oa, b, ob in cons:
        k = 0 if axis == 'x' else 1
        ga, gb = gid[axis][a], gid[axis][b]
        if ga is gb:
            continue
        need = (pos[a][k] + oa) - (pos[b][k] + ob)     # move group b by +need, or group a by -need
        options = []
        for g, shift in ((gb, need), (ga, -need)):
            members = groups[axis][g]
            if any(m in fixed for m in members) or abs(shift) > max_shift:
                continue
            options.append((len(members), g, shift))
        for _, g, shift in sorted(options, key=lambda t: t[0]):
            members = groups[axis][g]
            new = {}
            for m in members:
                p = list(pos[m])
                p[k] += shift
                new[m] = tuple(p)
            if not all(ok(m, new[m]) for m in members) or collide(members, new):
                continue
            pos.update(new)
            other = ga if g is gb else gb
            for m in members:
                gid[axis][m] = other
            groups[axis][other] += members
            del groups[axis][g]
            accepted += 1
            break
    for n in movable:
        pg.set_center(n, *pos[n])
    if debug:
        print(page_label, 'constraints', len(cons), 'accepted', accepted)
    return pg


# ------------------------------------------------------------------------------------------
# 4. Floor plan pages: mains straight, branches as compact templates

def _is_j(n):
    return getattr(home(n), 'is_junction', False)


def _is_ds(n):
    return isinstance(home(n), DomainSpace)


def _flow_from(c, a):
    """True if connection c flows out of element rep a."""
    return c.source.connectable is home(a)


def branch_layout(scene, page_label, debug=False, air_columns=True):
    page = page_named(scene, page_label)
    pg = PageGraph(scene, page)
    pos = {n: pg.center(n) for n in pg.nodes}
    sz = {n: size(n) for n in pg.nodes}
    room_by_uri = {home(r).inst_uri: box(r, page) for r in pg.rooms}
    rooms = [box(r, page) for r in pg.rooms]

    def room_at(p):
        inside = [r for r in rooms if r[0] <= p[0] <= r[0] + r[2] and r[1] <= p[1] <= r[1] + r[3]]
        return min(inside, key=lambda r: r[2] * r[3]) if inside else None

    # main = junctions + 2-port devices between two junctions
    main = set(n for n in pg.nodes if _is_j(n))
    for n in pg.nodes:
        if n in main or _is_ds(n):
            continue
        nb = [b for b, _ in pg.adj[n]]
        if len(nb) == 2 and all(_is_j(b) for b in nb):
            main.add(n)

    # --- 1. straighten the mains (union-find per axis, groups move as a whole)
    gid = {'x': {n: n for n in main}, 'y': {n: n for n in main}}
    groups = {'x': {n: [n] for n in main}, 'y': {n: [n] for n in main}}
    cons = []
    for c, a, b in pg.edges:
        if a in main and b in main and a is not b:
            dx, dy = pos[b][0] - pos[a][0], pos[b][1] - pos[a][1]
            axis = 'y' if abs(dx) >= abs(dy) else 'x'
            cons.append((min(abs(dx), abs(dy)), axis, a, b))
    cons.sort(key=lambda t: t[0])
    for d, axis, a, b in cons:
        if d > 250:
            continue
        k = 0 if axis == 'x' else 1
        ga, gb = gid[axis][a], gid[axis][b]
        if ga is gb:
            continue
        if len(groups[axis][ga]) < len(groups[axis][gb]):
            ga, gb, a, b = gb, ga, b, a
        shift = pos[a][k] - pos[b][k]
        new = {}
        for m in groups[axis][gb]:
            p = list(pos[m])
            p[k] += shift
            new[m] = tuple(p)
        # main items must not land on each other
        clash = False
        for m, p in new.items():
            for o in main:
                if o in new:
                    continue
                if abs(pos[o][0] - p[0]) < (sz[o][0] + sz[m][0]) / 2 + 5 and \
                        abs(pos[o][1] - p[1]) < (sz[o][1] + sz[m][1]) / 2 + 5:
                    clash = True
                    break
            if clash:
                break
        if clash:
            continue
        pos.update(new)
        for m in groups[axis][gb]:
            gid[axis][m] = ga
        groups[axis][ga] += groups[axis].pop(gb)

    # separate parallel mains of different roles (supply / return on one line)
    def group_role(members):
        cnt = collections.Counter()
        for m in members:
            for b, c in pg.adj[m]:
                if b in main:
                    cnt[role(c)] += 1
        return cnt.most_common(1)[0][0] if cnt else ''

    def toward_rooms(members, axis):
        k = 0 if axis == 'x' else 1
        votes = 0
        for m in members:
            for b, _ in pg.adj[m]:
                if b in main or _is_ds(b):
                    continue
                votes += 1 if pos[b][k] > pos[m][k] else -1
        return 1 if votes >= 0 else -1

    for axis in ('y', 'x'):
        k = 0 if axis == 'x' else 1
        gs = [g for g in groups[axis].values() if len(g) > 1]
        for i, g1 in enumerate(gs):
            for g2 in gs[i + 1:]:
                b1, b2 = pos[g1[0]][k], pos[g2[0]][k]
                if abs(b1 - b2) > 30:
                    continue
                lo1, hi1 = min(pos[m][1 - k] for m in g1), max(pos[m][1 - k] for m in g1)
                lo2, hi2 = min(pos[m][1 - k] for m in g2), max(pos[m][1 - k] for m in g2)
                if hi1 < lo2 or hi2 < lo1:
                    continue
                mover = g2 if group_role(g1) == 'Supply' else g1
                stay = g1 if mover is g2 else g2
                n_ = toward_rooms(mover, axis)
                target = pos[stay[0]][k] + n_ * 50
                for m in mover:
                    p = list(pos[m])
                    p[k] = target
                    pos[m] = tuple(p)

    def orient(n):
        """'h' if n lies on a horizontal main line, 'v' vertical, None."""
        hy = len(groups['y'][gid['y'][n]]) if n in main else 0
        vx = len(groups['x'][gid['x'][n]]) if n in main else 0
        if hy <= 1 and vx <= 1:
            nb = [b for b, _ in pg.adj[n] if b in main]
            if not nb:
                return None
            dx = sum(abs(pos[b][0] - pos[n][0]) for b in nb)
            dy = sum(abs(pos[b][1] - pos[n][1]) for b in nb)
            return 'h' if dx >= dy else 'v'
        return 'h' if hy >= vx else 'v'

    # --- 2. branches
    def walk(t, first):
        chain, prev, cur = [], t, first
        while True:
            if cur in main:
                return chain, cur
            if _is_ds(cur):
                return chain, cur
            chain.append(cur)
            nxt = [b for b, _ in pg.adj[cur] if b is not prev and not _is_ds(b)]
            if len(nxt) != 1:
                ds = [b for b, _ in pg.adj[cur] if _is_ds(b)]
                return chain, (ds[0] if ds and not nxt else None)
            prev, cur = cur, nxt[0]

    branches, seen = [], set()
    for t in [n for n in pg.nodes if _is_j(n)]:
        for b, c in pg.adj[t]:
            if b in main or _is_ds(b):
                continue
            chain, end = walk(t, b)
            key = frozenset(chain)
            if not chain or key in seen:
                continue
            seen.add(key)
            branches.append((t, chain, end))

    def interior(t, chain, o):
        loc = None
        for n in chain:
            uri = getattr(home(n), 'physical_location_uri', None)
            if uri in room_by_uri:
                loc = room_by_uri[uri]
                break
        if loc is None:
            cx = sum(pos[n][0] for n in chain) / len(chain)
            cy = sum(pos[n][1] for n in chain) / len(chain)
            loc = room_at((cx, cy))
        if loc is None:
            cx = sum(pos[n][0] for n in chain) / len(chain)
            cy = sum(pos[n][1] for n in chain) / len(chain)
        else:
            cx, cy = loc[0] + loc[2] / 2, loc[1] + loc[3] / 2
        if o == 'h':
            return 1 if cy >= pos[t][1] else -1
        return 1 if cx >= pos[t][0] else -1

    def uv(o, n_, u, v, base):
        """main-local (u along the main, v into the room) -> page (x, y)."""
        if o == 'h':
            return (u, base + n_ * v)
        return (base + n_ * v, u)

    occupied = []      # rects placed by templates

    def free(rects):
        for x, y, w, h in rects:
            for X, Y, W, H in occupied:
                if x < X + W + 5 and X < x + w + 5 and y < Y + H + 5 and Y < y + h + 5:
                    return False
        return True

    rot = {}
    placed = 0
    # hydraulic branches (supply tee -> devices -> return tee) first, packed along each main
    hyd = [(t, ch, e) for t, ch, e in branches if e is not None and _is_j(e) and e is not t]
    def upstream_first(t, ch, e):
        for b, c in pg.adj[t]:
            if b is ch[0] and not _flow_from(c, t):
                return e, ch[::-1], t
        return t, ch, e
    hyd = [upstream_first(*b) for b in hyd]
    branches = hyd + [b for b in branches if not (b[2] is not None and _is_j(b[2]) and b[2] is not b[0])]
    air = branches[len(hyd):]
    by_line = collections.defaultdict(list)
    def cand(n):
        c = set()
        if n in main and len(groups['y'][gid['y'][n]]) > 1:
            c.add('h')
        if n in main and len(groups['x'][gid['x'][n]]) > 1:
            c.add('v')
        return c

    def pair_orient(t, e):
        common = cand(t) & cand(e)
        dx, dy = abs(pos[t][0] - pos[e][0]), abs(pos[t][1] - pos[e][1])
        if len(common) == 1:
            return common.pop()
        if len(common) == 2:
            return 'h' if dy <= dx else 'v'
        for c in (cand(e), cand(t)):
            if len(c) == 1:
                return next(iter(c))
        return 'h' if dx >= dy else 'v'
    pair_o = {}
    for t, ch, e in hyd:
        o = pair_orient(t, e)
        if o is None:
            if debug:
                print('  no orient', label(ch[0])[:15], cand(t), cand(e), [round(v) for v in pos[t]], [round(v) for v in pos[e]], tname(t), tname(e))
            continue
        pair_o[(t, e)] = o
        k = 0 if o == 'h' else 1
        by_line[(o, round(pos[t][1 - k]))].append((pos[ch[0]][k], t, ch, e))
    for (o, base), items in by_line.items():
        k = 0 if o == 'h' else 1
        items.sort(key=lambda t: t[0])
        last = -1e9
        for want_u, t, ch, e in items:
            n_ = interior(t, ch, o)
            base_s = pos[t][1 - k]
            base_r = pos[e][1 - k]
            vr = (base_r - base_s) * n_       # return main offset (into the room positive)
            v_d = max(0.0, vr) + 100.0
            u_b = max(snap(want_u), last + 100.0)
            # devices along u
            us, u = [], u_b
            for n in ch:
                w = sz[n][0]
                us.append(u)
                u += w + 25.0
            u_s = u_b - sz[ch[0]][0] / 2 - 25.0
            u_r = us[-1] + sz[ch[-1]][0] / 2 + 25.0
            rects = []
            for n, uu in zip(ch, us):
                x, y = uv(o, n_, uu, v_d, base_s)
                w, h = sz[n] if o == 'h' else (sz[n][1], sz[n][0])
                rects.append((x - w / 2, y - h / 2, w, h))
            if not free(rects):
                if debug:
                    print('  skip occupied', label(ch[0])[:20], o, base, u_b)
                continue
            occupied.extend(rects)
            for n, uu in zip(ch, us):
                pos[n] = uv(o, n_, uu, v_d, base_s)
                rot[n] = (0 if o == 'h' else 90)
            ps, pr = list(pos[t]), list(pos[e])
            ps[k], pr[k] = u_s, u_r
            pos[t], pos[e] = tuple(ps), tuple(pr)
            last = u_r
            placed += 1

    # air branches: a column from the tee into the room
    for t, ch, e in (air if air_columns else []):
        o = orient(t)
        if o is None:
            continue
        n_ = interior(t, ch, o)
        k = 0 if o == 'h' else 1
        base = pos[t][1 - k]
        u = pos[t][k]
        flows_in = None
        for b, c in pg.adj[t]:
            if b is ch[0]:
                flows_in = _flow_from(c, t)
        v = 25.0
        new, rects = {}, []
        for n in ch:
            depth = sz[n][0]          # rotated: its width lies along v
            v += 50.0 + depth / 2
            x, y = uv(o, n_, u, v, base)
            w, h = (sz[n][1], sz[n][0]) if o == 'h' else sz[n]
            rects.append((x - w / 2, y - h / 2, w, h))
            new[n] = (x, y)
            v += depth / 2
        if not free(rects):
            continue
        occupied.extend(rects)
        pos.update(new)
        # flow direction along +v (into the room) or -v
        down = (n_ > 0) == bool(flows_in)
        for n in ch:
            if o == 'h':
                rot[n] = 90 if down else 270
            else:
                rot[n] = 0 if down else 180
        placed += 1

    # DomainSpaces: free spot in their room, near the room centre
    def blocked(x, y, w, h, me):
        for X, Y, W, H in occupied:
            if x < X + W + 10 and X < x + w + 10 and y < Y + H + 10 and Y < y + h + 10:
                return True
        for m in pg.nodes:
            if m is me or m in occ_ds:
                continue
            if _is_ds(m) and m not in done_ds:
                continue
            X, Y = pos[m][0] - sz[m][0] / 2, pos[m][1] - sz[m][1] / 2
            if x < X + sz[m][0] + 10 and X < x + w + 10 and y < Y + sz[m][1] + 10 and Y < y + h + 10:
                return True
        return False
    occ_ds, done_ds = set(), set()
    for ds in [n for n in pg.nodes if _is_ds(n)]:
        r = room_at(pos[ds])
        if r is None:
            continue
        w, h = sz[ds]
        cx0, cy0 = r[0] + r[2] / 2, r[1] + r[3] / 2
        best = None
        y = r[1] + 25
        while y + h <= r[1] + r[3] - 25:
            x = r[0] + 25
            while x + w <= r[0] + r[2] - 25:
                if not blocked(x, y, w, h, ds):
                    d = abs(x + w / 2 - cx0) + abs(y + h / 2 - cy0)
                    if best is None or d < best[0]:
                        best = (d, x, y)
                x += 25
            y += 25
        if best is not None:
            pos[ds] = (snap(best[1]) + w / 2, snap(best[2]) + h / 2)
        done_ds.add(ds)
    for n in pg.nodes:
        pg.set_center(n, *pos[n])
        if n in rot and len(home(n).connection_points) in (2, 3) and not _is_j(n):
            if tname(n) == 'Equipment' and rot[n] in (0, 180):
                orient_two_port(n, rot[n] == 0)
            else:
                if tname(n) == 'Equipment':
                    mirror_ports(n, True)
                n.setRotation(rot[n])
    if debug:
        print(page_label, 'branches', len(branches), 'hyd', len(hyd), 'air', len(air), 'placed', placed)
    return pg


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('input')
    ap.add_argument('output')
    ap.add_argument('--relocate', nargs=3, action='append', default=[], metavar=('CLASS', 'PAGE', 'SPACE_IRI'))
    ap.add_argument('--plant', nargs=2, action='append', default=[], metavar=('PAGE', 'ROOM'))
    ap.add_argument('--branches', action='append', default=[], metavar='PAGE')
    ap.add_argument('--straighten', action='append', default=[], metavar='PAGE')
    ap.add_argument('-v', '--verbose', action='store_true')
    a = ap.parse_args(argv)
    w = open_model(a.input)
    scene = w.canvas.scene
    for cls, page, space in a.relocate:
        relocate(scene, cls, page, space)
        layout_roof(scene, page, cls)
    for page, room in a.plant:
        _, r, need = plant_layout(scene, page, room, debug=a.verbose)
        fit_plant_room(scene, page, r, need)
    for page in a.branches:
        branch_layout(scene, page, debug=a.verbose)
    for page in a.straighten:
        branch_layout(scene, page, debug=a.verbose, air_columns=False)
        straighten(scene, page, debug=a.verbose)
    finish(w)
    with contextlib.redirect_stdout(io.StringIO()):
        ok = save_to_turtle(scene, a.output)
    print(f"{'saved' if ok else 'FAILED'}: {a.output}")
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
