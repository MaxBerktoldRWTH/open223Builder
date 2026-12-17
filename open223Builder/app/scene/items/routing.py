"""
Connection routing: `compute_route`, `Route`, bends, `RouteEditMixin`, polyline helpers,
property leader geometry on pipes/ducts.
"""
from __future__ import annotations

import math
from typing import List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainterPath, QPen

from open223Builder.app.scene.commands import ChangeAttributeCommand, S223
from open223Builder.core.library import connection_library, medium_library


ROUTING_STRAIGHT = "straight"   # = ROUTING_STRAIGHT (defined here: connection imports this module)
ROUTE_STUB = 15  # length of the straight stub leaving/entering a connection point


def _port_direction(cp: 'ConnectionPoint', rep=None) -> QPointF:
    """
    Unit vector (scene coordinates, axis aligned) pointing out of the connectable at this port.
    rep: a proxy representation of the connectable on another page (app/scene/proxies.py); None = the item itself.
    """
    rx, ry = cp.relative_x, cp.relative_y
    distances = {(-1, 0): rx, (1, 0): 1 - rx, (0, -1): ry, (0, 1): 1 - ry}
    dx, dy = min(distances, key=distances.get)
    owner = cp if rep is None else rep
    local = QPointF(cp.pos_x, cp.pos_y) if rep is None else QPointF(rep.width * rx, rep.height * ry)
    vector = owner.mapToScene(local + QPointF(dx, dy)) - owner.mapToScene(local)
    if abs(vector.x()) >= abs(vector.y()):
        return QPointF(1 if vector.x() > 0 else -1, 0)
    return QPointF(0, 1 if vector.y() > 0 else -1)


def port_scene_pos(cp: 'ConnectionPoint', rep=None) -> QPointF:
    """Scene position of a connection point, drawn on its connectable or on a proxy `rep` of it."""
    if rep is None:
        return cp.mapToScene(QPointF(cp.pos_x, cp.pos_y))
    return rep.mapToScene(QPointF(rep.width * cp.relative_x, rep.height * cp.relative_y))


def _owner_rect(cp: 'ConnectionPoint', rep=None) -> QRectF:
    if rep is None:
        return cp.connectable.sceneBoundingRect()
    return rep.mapRectToScene(QRectF(0, 0, rep.width, rep.height))


# --- Orthogonal routes with bends -------------------------------------------------------------------
#
# A manual route is stored as `route_bends = (first_vertical, values)`: the coordinates of the inner
# segments between the two stub ends a and b, alternating axes. values[i] is an x when segment i is
# vertical (first_vertical for i = 0, then alternating), else a y. Corners:
#   a -> (v0, a.y) -> (v0, v1) -> (v2, v1) -> ... -> b     (first_vertical = True)
# One value = a single movable middle segment (`route_mid`). None = automatic route.

ROUTE_MAGNET = 10       # px: a dragged segment this close to a port's line sticks to it
ROUTE_HANDLE_MIN = 16   # px: shorter segments get no handle


def bend_vertical(first_vertical: bool, index: int) -> bool:
    """Is the inner segment of values[index] vertical (its value an x)?"""
    return first_vertical if index % 2 == 0 else not first_vertical


def shift_bends(bends, dx: float, dy: float):
    """route_bends moved by (dx, dy) (None stays None)."""
    if bends is None:
        return None
    first_vertical, values = bends
    return (first_vertical, tuple(v + (dx if bend_vertical(first_vertical, i) else dy)
                                  for i, v in enumerate(values)))


def bends_to_text(bends) -> str:
    """'v 120 300' / 'h 80' (orientation of the first inner segment, then the coordinates)."""
    first_vertical, values = bends
    return " ".join(["v" if first_vertical else "h"] + [f"{float(v):g}" for v in values])


def bends_from_text(text) -> Optional[tuple]:
    parts = str(text).split()
    if len(parts) < 2 or parts[0] not in ("v", "h"):
        return None
    try:
        return (parts[0] == "v", tuple(float(p) for p in parts[1:]))
    except ValueError:
        return None


def bends_corners(a: QPointF, b: QPointF, first_vertical: bool, values) -> List[QPointF]:
    """Corners from stub end a to stub end b: [a, p1, ..., p(n+1), b] (not simplified)."""
    corners = [QPointF(a)]
    x, y = a.x(), a.y()
    for i, v in enumerate(values):
        if bend_vertical(first_vertical, i):
            x = v
        else:
            y = v
        corners.append(QPointF(x, y))
    if values:
        if bend_vertical(first_vertical, len(values) - 1):
            y = b.y()
        else:
            x = b.x()
        corners.append(QPointF(x, y))
    corners.append(QPointF(b))
    return corners


def _stub_length(sp: QPointF, sd: QPointF, tp: QPointF, td: QPointF) -> float:
    """Stub length for both ends. Ports facing each other closer than two stubs get half the gap,
    otherwise the stub ends would cross and the route would detour around both symbols."""
    facing = abs(sd.x() + td.x()) < 0.01 and abs(sd.y() + td.y()) < 0.01
    if facing:
        gap = (tp.x() - sp.x()) * sd.x() + (tp.y() - sp.y()) * sd.y()
        if 0 < gap < 2 * ROUTE_STUB:
            return gap / 2
    return ROUTE_STUB


def _auto_mid(a: QPointF, source_dir: QPointF, b: QPointF, target_dir: QPointF,
              source_rect: QRectF, target_rect: QRectF):
    """(middle segment vertical?, coordinate) of the automatic route."""
    # A horizontal exit normally gets a vertical middle segment (and vice versa). If the target
    # lies behind the exit direction, detour around the items with a middle segment parallel
    # to the exit instead of running back through the symbol.
    horizontal_exit = source_dir.x() != 0
    if horizontal_exit:
        target_ahead = (b.x() - a.x()) * source_dir.x() >= 0
    else:
        target_ahead = (b.y() - a.y()) * source_dir.y() >= 0
    # Perpendicular ports, each lying ahead of the other's opening: an L with a single corner.
    # The middle segment sits on the target stub end's line, so its second corner coincides
    # with b and is simplified away.
    perpendicular = abs(source_dir.x() * target_dir.x() + source_dir.y() * target_dir.y()) < 0.01
    if target_ahead and perpendicular:
        if horizontal_exit and (a.y() - b.y()) * target_dir.y() >= 0:
            return True, b.x()
        if not horizontal_exit and (a.x() - b.x()) * target_dir.x() >= 0:
            return False, b.y()
    if target_ahead:
        mid = (a.x() + b.x()) / 2 if horizontal_exit else (a.y() + b.y()) / 2
    else:
        mid = _detour(source_rect, target_rect, vertical_detour=horizontal_exit)
    return horizontal_exit == target_ahead, mid


class Route:
    """A computed connection route. points: simplified polyline (drawing, anchors); corners: inner
    corners from stub end a to stub end b (segment k = corners[k] -> corners[k+1]); bends: the
    (first_vertical, values) in use (automatic ones if the connection has none); ends: (source port,
    a, b, target port)."""
    __slots__ = ('points', 'corners', 'bends', 'ends')

    def __init__(self, points, corners, bends, ends):
        self.points, self.corners, self.bends, self.ends = points, corners, bends, ends


def compute_route(source, target, routing, bends, source_rep=None, target_rep=None) -> Route:
    """Route between two connection points, each drawn on its connectable or on a proxy
    representation (pages, app/scene/proxies.py)."""
    sp, tp = port_scene_pos(source, source_rep), port_scene_pos(target, target_rep)
    if routing == ROUTING_STRAIGHT:
        return Route([sp, tp], [], None, (sp, sp, tp, tp))
    sd, td = _port_direction(source, source_rep), _port_direction(target, target_rep)
    stub = _stub_length(sp, sd, tp, td)
    a, b = sp + sd * stub, tp + td * stub
    if bends is None or not bends[1]:
        bends = (lambda v, m: (v, (m,)))(*_auto_mid(a, sd, b, td, _owner_rect(source, source_rep),
                                                    _owner_rect(target, target_rep)))
    corners = bends_corners(a, b, *bends)
    return Route(_simplify_polyline([sp] + corners + [tp]), corners, bends, (sp, a, b, tp))


def route_segments(route: Route) -> List[Tuple[int, QPointF, bool]]:
    """(segment index, midpoint, vertical?) of the draggable segments of a route."""
    result = []
    c = route.corners
    for k in range(len(c) - 1):
        p, q = c[k], c[k + 1]
        if abs(q.x() - p.x()) + abs(q.y() - p.y()) < ROUTE_HANDLE_MIN:
            continue
        result.append((k, (p + q) / 2, abs(q.x() - p.x()) < 0.01))
    return result


def begin_segment_drag(route: Route, k: int):
    """(bends, index of the value that moves) for dragging segment k. The legs at both ends have no
    value yet: dragging them adds one (= two new bends), so either side of a route can be moved."""
    first_vertical, values = route.bends
    values = tuple(values)
    n = len(values)
    if 1 <= k <= n:
        return (first_vertical, values), k - 1
    p = route.corners[k]
    vertical = (not first_vertical) if k == 0 else (not bend_vertical(first_vertical, n - 1))
    coord = p.x() if vertical else p.y()
    if k == 0:
        return (not first_vertical, (coord,) + values), 0
    return (first_vertical, values + (coord,)), n


def snap_bend(scene_pos: QPointF, vertical: bool, route: Route) -> float:
    """Coordinate of a dragged segment: on the line of a port or its stub end (so the bend
    disappears and the line runs straight) within ROUTE_MAGNET, else on the grid."""
    raw = scene_pos.x() if vertical else scene_pos.y()
    best = min(((p.x() if vertical else p.y()) for p in route.ends), key=lambda c: abs(c - raw))
    if abs(best - raw) <= ROUTE_MAGNET:
        return best
    grid = CanvasProperties.snap_to_grid(scene_pos)
    return grid.x() if vertical else grid.y()


def normalize_bends(bends, route: Route, eps: float = 0.5):
    """Drop bends that draw nothing (value on the stub end's line, zero-length segments)."""
    first_vertical, values = bends
    values = list(values)
    a, b = route.ends[1], route.ends[2]
    changed = True
    while changed and len(values) > 1:
        changed = False
        if abs(values[0] - (a.x() if first_vertical else a.y())) < eps:
            values.pop(0)
            first_vertical = not first_vertical
            changed = True
            continue
        last_vertical = bend_vertical(first_vertical, len(values) - 1)
        if abs(values[-1] - (b.x() if last_vertical else b.y())) < eps:
            values.pop()
            changed = True
            continue
        for i in range(len(values) - 2):
            if abs(values[i] - values[i + 2]) < eps:
                del values[i + 1:i + 3]
                changed = True
                break
    return (first_vertical, tuple(values))


class RouteEditMixin:
    """
    Draggable segments of an orthogonal route, shared by Connection and proxies.ProxyConnection.
    The class provides: routing, route_bends, _route (last Route), _mid_vertical, update_path(),
    isSelected(), scene(). Every inner segment gets a handle; dragging moves it perpendicular to
    itself (one undo step on release), double click resets to the automatic route.
    """
    HANDLE_SIZE = 8

    # compatibility: a route with one bend = the former single middle segment (route_mid)
    @property
    def route_mid(self) -> Optional[float]:
        bends = self.route_bends
        return bends[1][0] if bends is not None and len(bends[1]) == 1 else None

    @route_mid.setter
    def route_mid(self, value):
        self.route_bends = None if value is None else (self._mid_vertical, (float(value),))

    def route_handles(self):
        route = getattr(self, '_route', None)
        if route is None or self.routing == ROUTING_STRAIGHT:
            return []
        return route_segments(route)

    def _handle_at(self, scene_pos: QPointF):
        if not self.isSelected():
            return None
        for handle in self.route_handles():
            pos = handle[1]
            if abs(scene_pos.x() - pos.x()) <= self.HANDLE_SIZE and abs(scene_pos.y() - pos.y()) <= self.HANDLE_SIZE:
                return handle
        return None

    def _on_handle(self, scene_pos: QPointF) -> bool:
        return self._handle_at(scene_pos) is not None

    def _paint_handles(self, painter):
        if not self.isSelected():
            return
        s = self.HANDLE_SIZE
        painter.setPen(QPen(QColor(0, 120, 215), 1))
        painter.setBrush(QBrush(Qt.white))
        for _, pos, _ in self.route_handles():
            painter.drawRect(QRectF(pos.x() - s / 2, pos.y() - s / 2, s, s))

    def _route_press(self, event) -> bool:
        if event.button() != Qt.LeftButton:
            return False
        handle = self._handle_at(event.scenePos())
        if handle is None:
            return False
        self._bends_before = self.route_bends
        self.route_bends, self._drag_index = begin_segment_drag(self._route, handle[0])
        self._drag_vertical = handle[2]
        return True

    def _route_move(self, event) -> bool:
        if getattr(self, '_drag_index', None) is None:
            return False
        first_vertical, values = self.route_bends
        values = list(values)
        values[self._drag_index] = snap_bend(event.scenePos(), self._drag_vertical, self._route)
        self.route_bends = (first_vertical, tuple(values))
        self.update_path()
        return True

    def _route_release(self, event) -> bool:
        if getattr(self, '_drag_index', None) is None:
            return False
        self._drag_index = None
        new = normalize_bends(self.route_bends, self._route)
        old = self._bends_before
        self.route_bends = old
        if new != old and self.scene() is not None:
            push_command_to_scene(self.scene(), ChangeAttributeCommand(
                [self], 'route_bends', new, update_func=lambda c: c.update_path()))
        else:
            self.update_path()
        return True

    def _route_reset(self):
        if self.route_bends is not None and self.scene() is not None:
            push_command_to_scene(self.scene(), ChangeAttributeCommand(
                [self], 'route_bends', None, update_func=lambda c: c.update_path()))

    def _route_cursor(self, scene_pos: QPointF):
        handle = self._handle_at(scene_pos)
        if handle is None:
            self.unsetCursor()
        else:
            self.setCursor(Qt.SizeHorCursor if handle[2] else Qt.SizeVerCursor)

    def _apply_route(self, route: Route):
        """Store a freshly computed route (called by update_path)."""
        self._route = route
        if self.routing != ROUTING_STRAIGHT and route.bends is not None:
            self._mid_vertical = route.bends[0]
        c = route.corners
        self._handle_pos = (c[1] + c[2]) / 2 if len(c) >= 3 else None


def _end_adjusted(cp: 'ConnectionPoint', end: QPointF, towards: QPointF, rep=None) -> List[QPointF]:
    """
    Junction: continue to the node's center (no gap, the hidden port leaves nothing to see).
    Other ports: stop at the edge of the port circle, so the port is never covered.
    """
    owner = cp.connectable
    if getattr(owner, 'is_junction', False):
        return [_owner_rect(cp, rep).center(), end]
    dx, dy = towards.x() - end.x(), towards.y() - end.y()
    length = math.hypot(dx, dy)
    r = cp.default_size
    if length <= r * 1.5:
        return [end]
    return [QPointF(end.x() + dx / length * r, end.y() + dy / length * r)]


def drawn_route(points, source, target, source_rep=None, target_rep=None) -> List[QPointF]:
    """The route as drawn (the reference route stays the base for anchors and handles)."""
    if len(points) < 2:
        return points
    start = _end_adjusted(source, points[0], points[1], source_rep)
    end = list(reversed(_end_adjusted(target, points[-1], points[-2], target_rep)))
    return _simplify_polyline(start + list(points[1:-1]) + end)


def _simplify_polyline(points: List[QPointF]) -> List[QPointF]:
    """Drop duplicate and collinear intermediate points."""
    result: List[QPointF] = []
    for p in points:
        if result and abs(result[-1].x() - p.x()) < 0.01 and abs(result[-1].y() - p.y()) < 0.01:
            continue
        if len(result) >= 2:
            a, b = result[-2], result[-1]
            if (abs(a.x() - b.x()) < 0.01 and abs(b.x() - p.x()) < 0.01) or \
                    (abs(a.y() - b.y()) < 0.01 and abs(b.y() - p.y()) < 0.01):
                result[-1] = p
                continue
        result.append(p)
    return result


def _detour(r1: QRectF, r2: QRectF, vertical_detour: bool) -> float:
    """y (or x) of a detour segment that passes between or around two rectangles."""
    gap = ROUTE_STUB * 2
    if vertical_detour:
        if r1.bottom() < r2.top() or r2.bottom() < r1.top():  # separated vertically
            upper, lower = (r1, r2) if r1.bottom() < r2.top() else (r2, r1)
            return (upper.bottom() + lower.top()) / 2
        return max(r1.bottom(), r2.bottom()) + gap
    if r1.right() < r2.left() or r2.right() < r1.left():
        left, right = (r1, r2) if r1.right() < r2.left() else (r2, r1)
        return (left.right() + right.left()) / 2
    return max(r1.right(), r2.right()) + gap


def orthogonal_route(source_pos: QPointF, source_dir: QPointF, target_pos: QPointF, target_dir: QPointF,
                     source_rect: QRectF, target_rect: QRectF, route_mid: Optional[float] = None):
    """
    Orthogonal polyline used by connections (and by the mapsTo lines on interior sheets).
    *_dir: unit vectors pointing away from the element at each end. Returns
    (points, handle position of the middle segment, middle segment is vertical).
    """
    stub = _stub_length(source_pos, source_dir, target_pos, target_dir)
    a, b = source_pos + source_dir * stub, target_pos + target_dir * stub
    mid_vertical, default_mid = _auto_mid(a, source_dir, b, target_dir, source_rect, target_rect)
    m = route_mid if route_mid is not None else default_mid
    if mid_vertical:
        c1, c2 = QPointF(m, a.y()), QPointF(m, b.y())
    else:
        c1, c2 = QPointF(a.x(), m), QPointF(b.x(), m)
    return _simplify_polyline([source_pos, a, c1, c2, b, target_pos]), (c1 + c2) / 2, mid_vertical


def flow_direction(source_type, target_type) -> int:
    """+1: flow source->target, -1: target->source, 0: bidirectional/unknown."""
    if source_type == S223.OutletConnectionPoint and target_type == S223.InletConnectionPoint:
        return 1
    if source_type == S223.InletConnectionPoint and target_type == S223.OutletConnectionPoint:
        return -1
    return 0


def add_flow_arrow(path: QPainterPath, points: List[QPointF], direction: int):
    """Arrow head in the middle of the longest segment (direction +1: along points, -1: against)."""
    if direction == 0 or len(points) < 2:
        return
    segments = list(zip(points[:-1], points[1:]))
    start, end = max(segments, key=lambda seg: math.hypot(seg[1].x() - seg[0].x(), seg[1].y() - seg[0].y()))
    if direction < 0:
        start, end = end, start

    arrow_size = 10
    arrow_angle = 45
    angle = math.atan2(end.y() - start.y(), end.x() - start.x())
    midpoint = (start + end) / 2
    arrow_point1 = QPointF(
        midpoint.x() + arrow_size * math.cos(angle + math.radians(180 - arrow_angle / 2)),
        midpoint.y() + arrow_size * math.sin(angle + math.radians(180 - arrow_angle / 2)))
    arrow_point2 = QPointF(
        midpoint.x() + arrow_size * math.cos(angle + math.radians(180 + arrow_angle / 2)),
        midpoint.y() + arrow_size * math.sin(angle + math.radians(180 + arrow_angle / 2)))
    arrow_tip = QPointF(
        midpoint.x() + (arrow_size / 2) * math.cos(angle),
        midpoint.y() + (arrow_size / 2) * math.sin(angle))
    path.moveTo(arrow_point1)
    path.lineTo(arrow_tip)
    path.lineTo(arrow_point2)


def connection_pen(medium, type_uri, color=None) -> QPen:
    """Pen of a connection of the given medium and class (color from medium_library unless `color`
    is given, width per class)."""
    if color is None:
        try:
            color = medium_library[medium].get('color', None) or (200, 200, 200)
        except KeyError:
            color = (200, 200, 200)
    try:
        width = connection_library[type_uri].get('width')
    except KeyError:
        width = 5
    return QPen(QColor(*color), width, Qt.SolidLine, Qt.FlatCap, Qt.MiterJoin)


def polyline_point(points: List[QPointF], t: float) -> QPointF:
    """Point at fraction t (0..1) of the length of a polyline."""
    if not points:
        return QPointF()
    lengths = [math.hypot(b.x() - a.x(), b.y() - a.y()) for a, b in zip(points, points[1:])]
    total = sum(lengths)
    if total <= 0:
        return QPointF(points[0])
    remaining = min(max(t, 0.0), 1.0) * total
    for (a, b), length in zip(zip(points, points[1:]), lengths):
        if remaining <= length and length > 0:
            f = remaining / length
            return QPointF(a.x() + (b.x() - a.x()) * f, a.y() + (b.y() - a.y()) * f)
        remaining -= length
    return QPointF(points[-1])


def polyline_fraction(points: List[QPointF], p: QPointF) -> float:
    """Fraction (0..1 of the length) of the polyline point closest to p."""
    if len(points) < 2:
        return 0.5
    best, best_dist, walked, total = 0.0, float('inf'), 0.0, 0.0
    lengths = [math.hypot(b.x() - a.x(), b.y() - a.y()) for a, b in zip(points, points[1:])]
    total = sum(lengths) or 1.0
    for (a, b), length in zip(zip(points, points[1:]), lengths):
        if length > 0:
            u = ((p.x() - a.x()) * (b.x() - a.x()) + (p.y() - a.y()) * (b.y() - a.y())) / (length * length)
            u = min(max(u, 0.0), 1.0)
            q = QPointF(a.x() + (b.x() - a.x()) * u, a.y() + (b.y() - a.y()) * u)
            dist = math.hypot(q.x() - p.x(), q.y() - p.y())
            if dist < best_dist:
                best, best_dist = (walked + u * length) / total, dist
        walked += length
    return best


def polyline_direction(points: List[QPointF], t: float) -> QPointF:
    """Unit direction of the polyline segment at fraction t."""
    lengths = [math.hypot(b.x() - a.x(), b.y() - a.y()) for a, b in zip(points, points[1:])]
    total = sum(lengths)
    if total <= 0:
        return QPointF(1, 0)
    remaining = min(max(t, 0.0), 1.0) * total
    chosen = None
    for (a, b), length in zip(zip(points, points[1:]), lengths):
        if length > 0:
            chosen = (a, b, length)
            if remaining <= length:
                break
        remaining -= length
    a, b, length = chosen
    return QPointF((b.x() - a.x()) / length, (b.y() - a.y()) / length)


def snap_on_polyline(points: List[QPointF], p: QPointF, grid: Optional[float] = None) -> float:
    """
    Fraction of the polyline point nearest to p, snapped to the grid along the segment
    (x on horizontal, y on vertical segments; diagonal segments: projection of the snapped point).
    """
    if len(points) < 2:
        return 0.5
    if grid is None:
        grid = CanvasProperties.grid_size if CanvasProperties.enable_grid else 0
    best, best_dist = None, float('inf')
    for a, b in zip(points, points[1:]):
        dx, dy = b.x() - a.x(), b.y() - a.y()
        length2 = dx * dx + dy * dy
        if length2 <= 0:
            continue
        u = min(max(((p.x() - a.x()) * dx + (p.y() - a.y()) * dy) / length2, 0.0), 1.0)
        q = QPointF(a.x() + dx * u, a.y() + dy * u)
        dist = math.hypot(q.x() - p.x(), q.y() - p.y())
        if dist < best_dist:
            best_dist = dist
            end = next((e for e in (a, b) if math.hypot(q.x() - e.x(), q.y() - e.y()) < 0.01), None)
            if end is not None:
                q = QPointF(end)            # on a corner: stays there (a corner off the grid would round either way)
            elif grid:
                if abs(dy) < 1e-6:          # horizontal
                    x = min(max(round(q.x() / grid) * grid, min(a.x(), b.x())), max(a.x(), b.x()))
                    q = QPointF(x, a.y())
                elif abs(dx) < 1e-6:        # vertical
                    y = min(max(round(q.y() / grid) * grid, min(a.y(), b.y())), max(a.y(), b.y()))
                    q = QPointF(a.x(), y)
                else:
                    snapped = QPointF(round(q.x() / grid) * grid, round(q.y() / grid) * grid)
                    u = min(max(((snapped.x() - a.x()) * dx + (snapped.y() - a.y()) * dy) / length2, 0.0), 1.0)
                    q = QPointF(a.x() + dx * u, a.y() + dy * u)
            best = q
    return polyline_fraction(points, best) if best is not None else 0.5


LEADER_MIN = 15     # px: shortest leader of a property on a pipe/duct (without grid snapping)
LEADER_MAX = 100    # px: longest leader (4 grid steps at the default grid)
LEADER_TYPES = (S223.Pipe, S223.Duct)   # connection classes whose property tags sit at 90° to the line


def perpendicular_offset(offset: QPointF, direction: QPointF, grid: Optional[float] = None) -> QPointF:
    """
    Offset of a tag from its anchor at 90° to the pipe/duct: n·d with the side taken from `offset`,
    d in grid steps (if snapping is on) and limited to [one grid step / LEADER_MIN, LEADER_MAX].
    """
    nx, ny = -direction.y(), direction.x()
    b = offset.x() * nx + offset.y() * ny
    side = 1 if b > 0 else -1
    d = abs(b)
    if grid is None:
        grid = CanvasProperties.grid_size if CanvasProperties.enable_grid else 0
    lower = grid if grid else LEADER_MIN
    upper = max(LEADER_MAX, lower)
    if grid:
        d = round(d / grid) * grid
        upper = max(lower, (upper // grid) * grid)
    d = min(max(d, lower), upper)
    return QPointF(nx * side * d, ny * side * d)


# imported last: these modules import this one (runtime use only, no import cycle at load time)
from open223Builder.app.scene.items.base import CanvasProperties, push_command_to_scene  # noqa: E402
from open223Builder.app.scene.items.ports import ConnectionPoint  # noqa: E402
