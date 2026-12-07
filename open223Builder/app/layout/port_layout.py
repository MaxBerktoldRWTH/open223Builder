"""
Positions of connection points that come without layout (models from other tools, IFC import).

Before, every such port sat in the middle of its symbol. Now:

1. `assign_positions(ports, template, compatible)` (no Qt) puts them on the border:
   * the symbol's default ports (`items.resolve_ports`: port_library / 223P shapes) are used as slots:
     a port takes the first free slot of its kind (inlet / outlet; a bidirectional port fits any slot)
     whose medium is compatible – a two-way valve gets inlet left / outlet right, a three-way valve
     its third port at the bottom, a coil its water ports at the bottom;
   * ports without a slot: ports of the main medium (the medium most ports have) go left (inlets) or
     right (outlets; bidirectional: the side with fewer ports), ports of other media to the bottom;
     ports on one side are spread evenly;
   * junctions (drawn as a disk, ports hidden): all ports in the middle (0.5, 0.5);
   * side hints (`visu:portSide` "l"/"r"/"t"/"b", written by open223-ifc: the side that faces the
     IFC run): such a port takes a free compatible slot on that side first; an inlet/outlet whose
     symbol has a slot of its kind elsewhere keeps that slot (the symbol shows a direction); without a
     slot it is spread on the hinted side. Hinted ports keep `cp.side_hint` (not saved; the real
     `relativeX/Y` are) and are not swapped by `orient_ports`.
2. `orient_ports(items)` after the layout: the bidirectional ports of an item swap places so that
   each faces the element it is connected to (e.g. the radiator port fed by the supply tee on the
   left goes left). Inlets/outlets keep their side: the symbols show a direction.

`place_loaded_ports(item, ports_without_position)` is called by `load_from_turtle`; it marks the
item with `auto_ports = True` (not saved) so that the layouts may orient its ports.
"""
from itertools import permutations
from typing import Callable, Dict, List, Optional, Sequence, Tuple

Pos = Tuple[float, float]
KINDS = {"InletConnectionPoint": "I", "OutletConnectionPoint": "O", "BidirectionalConnectionPoint": "B"}
SPREAD_CANDIDATES = (0.5, 0.25, 0.75, 0.125, 0.375, 0.625, 0.875)


def kind_of(type_uri) -> str:
    return KINDS.get(str(type_uri).rsplit('#', 1)[-1], "B")


def _side(pos: Pos) -> Optional[str]:
    x, y = pos
    if x <= 0.005:
        return 'l'
    if x >= 0.995:
        return 'r'
    if y <= 0.005:
        return 't'
    if y >= 0.995:
        return 'b'
    return None


def _on_side(side: str, t: float) -> Pos:
    return {'l': (0.0, t), 'r': (1.0, t), 't': (t, 0.0), 'b': (t, 1.0)}[side]


def _along(side: str, pos: Pos) -> float:
    return pos[1] if side in 'lr' else pos[0]


def _spread(n: int) -> List[float]:
    return [(i + 1) / (n + 1) for i in range(n)]


def assign_positions(ports: Sequence[Tuple[str, object]], template: Sequence[dict] = (),
                     compatible: Callable[[object, object], bool] = lambda a, b: True,
                     fixed: Sequence[Pos] = (), junction: bool = False,
                     sides: Sequence[Optional[str]] = ()) -> List[Pos]:
    """Relative positions (0..1) for `ports` = [(kind 'I'/'O'/'B', medium)] (module doc).
    `fixed`: positions of ports of the same item that already have one (kept free).
    `sides`: optional side hint per port ('l'/'r'/'t'/'b' or None)."""
    def ok(a, b):
        return a is None or b is None or compatible(a, b)

    n = len(ports)
    result: List[Optional[Pos]] = [None] * n
    if junction:                                  # hidden ports, pipes meet in the node's centre
        return [(0.5, 0.5)] * n

    # 1. template slots (not where a fixed port already is)
    slots = [(kind_of(s.get('type_uri')), s.get('medium'), tuple(s['position'])) for s in template
             if 'position' in s]
    slots = [s for s in slots if not any(abs(s[2][0] - f[0]) + abs(s[2][1] - f[1]) < 0.05 for f in fixed)]
    used = [False] * len(slots)
    hints = [(sides[i] if i < len(sides) and sides[i] in ('l', 'r', 't', 'b') else None) for i in range(n)]

    # 0. hinted ports: a free compatible slot on the hinted side; directed ports (inlet / outlet)
    #    whose kind has a slot elsewhere keep the symbol's direction (handled in step 1)
    for exact in (True, False):
        for i, (kind, medium) in enumerate(ports):
            side = hints[i]
            if side is None or result[i] is not None:
                continue
            for k, (skind, smedium, pos) in enumerate(slots):
                if used[k] or _side(pos) != side or not ok(medium, smedium):
                    continue
                fits = (kind == skind) if exact else (kind == 'B' or skind == 'B')
                if fits:
                    result[i], used[k] = pos, True
                    break
    for i, (kind, medium) in enumerate(ports):
        if hints[i] is None or result[i] is not None or kind == 'B':
            continue
        if not any(not used[k] and skind == kind and ok(medium, smedium)
                   for k, (skind, smedium, _) in enumerate(slots)):
            continue                          # no slot of its kind: spread on the hinted side (step 2)
        hints[i] = None                       # the symbol's direction wins over the hint

    for exact in (True, False):               # exact kind first, then bidirectional ports in any slot
        for i, (kind, medium) in enumerate(ports):
            if result[i] is not None or hints[i] is not None:
                continue
            for k, (skind, smedium, pos) in enumerate(slots):
                if used[k] or not ok(medium, smedium):
                    continue
                fits = (kind == skind) if exact else (kind == 'B' or skind == 'B')
                if fits:
                    result[i], used[k] = pos, True
                    break

    # 2. the rest by kind and medium
    rest = [i for i in range(n) if result[i] is None]
    if not rest:
        return result
    groups: List[List[int]] = []              # ports with compatible media
    for i in range(n):
        for group in groups:
            if ok(ports[i][1], ports[group[0]][1]):
                group.append(i)
                break
        else:
            groups.append([i])
    main = set(max(groups, key=len))
    occupied: Dict[str, List[float]] = {s: [] for s in 'lrtb'}
    for pos in list(fixed) + [p for p in result if p is not None]:
        side = _side(pos)
        if side:
            occupied[side].append(_along(side, pos))
    extra: Dict[str, List[int]] = {s: [] for s in 'lrtb'}
    for i in rest:
        kind = ports[i][0]
        if hints[i] is not None:
            side = hints[i]
        elif i not in main:
            side = 'b'
        elif kind == 'I':
            side = 'l'
        elif kind == 'O':
            side = 'r'
        else:
            side = 'l' if len(occupied['l']) + len(extra['l']) <= len(occupied['r']) + len(extra['r']) else 'r'
        extra[side].append(i)
    for side, members in extra.items():
        if not members:
            continue
        if not occupied[side]:
            for i, t in zip(members, _spread(len(members))):
                result[i] = _on_side(side, t)
            continue
        taken = list(occupied[side])
        for i in members:
            t = next((c for c in SPREAD_CANDIDATES if all(abs(c - o) > 0.1 for o in taken)), None)
            if t is None:
                t = (max(taken) + 1.0) / 2
            taken.append(t)
            result[i] = _on_side(side, t)
    return result


def best_permutation(slots: Sequence[Pos], targets: Sequence[Optional[Pos]],
                     to_scene: Callable[[Pos], Pos]) -> List[int]:
    """Order of `slots` for the ports (index i gets slots[order[i]]) with the smallest total distance
    from each port to its target (scene points; None = no target). At most 6 ports are permuted."""
    n = len(slots)
    if n < 2 or n > 6 or not any(t is not None for t in targets):
        return list(range(n))
    points = [to_scene(s) for s in slots]

    def cost(order):
        total = 0.0
        for i, k in enumerate(order):
            if targets[i] is not None:
                total += abs(points[k][0] - targets[i][0]) + abs(points[k][1] - targets[i][1])
        return total
    best = list(range(n))
    best_cost = cost(best) - 1e-6                 # keep the current order on ties
    for order in permutations(range(n)):
        c = cost(order)
        if c < best_cost:
            best, best_cost = list(order), c
    return best


# --- scene helpers (Qt) --------------------------------------------------------------------------

def place_loaded_ports(item, ports) -> None:
    """Border positions for loaded ports of `item` without visu:relativeX/Y (see module doc)."""
    from open223Builder.app.scene.items import DomainSpace, resolve_ports
    from open223Builder.core.media import media_compatible
    if not ports:
        return
    others = [cp for cp in item.connection_points if cp not in ports]
    template = [] if isinstance(item, DomainSpace) else resolve_ports(item.type_uri)
    positions = assign_positions([(kind_of(cp.type_uri), cp.medium) for cp in ports], template,
                                 media_compatible, [(cp.relative_x, cp.relative_y) for cp in others],
                                 junction=getattr(item, 'is_junction', False),
                                 sides=[getattr(cp, 'side_hint', None) for cp in ports])
    for cp, pos in zip(ports, positions):
        if pos is not None:
            cp.set_relative_position(*pos)
    item.auto_ports = True


def _partner_point(cp):
    conn = cp.connected_to
    if conn is None:
        return None
    other = conn.target if conn.source is cp else conn.source
    if other is None or other.scene() is None:
        return None
    c = other.sceneBoundingRect().center()
    return c.x(), c.y()


def orient_changes(items) -> List[Tuple[object, Pos, Pos]]:
    """[(cp, old, new)]: bidirectional ports of auto-placed items facing their partners."""
    changes = []
    for item in items:
        if not getattr(item, 'auto_ports', False) or getattr(item, 'is_junction', False):
            continue
        cps = [cp for cp in item.connection_points if kind_of(cp.type_uri) == 'B'
               and not getattr(cp, 'side_hint', None)]       # hinted ports keep their side
        if len(cps) < 2:
            continue
        slots = [(cp.relative_x, cp.relative_y) for cp in cps]
        rect = item.boundingRect()

        def to_scene(pos, item=item, rect=rect):
            p = item.mapToScene(rect.x() + pos[0] * rect.width(), rect.y() + pos[1] * rect.height())
            return p.x(), p.y()
        order = best_permutation(slots, [_partner_point(cp) for cp in cps], to_scene)
        for cp, k in zip(cps, order):
            if slots[k] != (cp.relative_x, cp.relative_y):
                changes.append((cp, (cp.relative_x, cp.relative_y), slots[k]))
    return changes


def orient_ports(items) -> int:
    """Apply orient_changes directly (new items of an import: part of their insert). Two rounds,
    because partners may be auto-placed items too. Returns the number of moved ports."""
    moved = 0
    for _ in range(2):
        changes = orient_changes(items)
        for cp, _, new in changes:
            cp.set_relative_position(*new)
        moved += len(changes)
        if not changes:
            break
    return moved
