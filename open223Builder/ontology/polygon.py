"""
2D polygon helpers (no Qt) for PhysicalSpace outlines (IFC space footprints come from open223-ifc).

A PhysicalSpace keeps its bounding box (`pos`, `width`, `height`) and optionally an `outline`: the
polygon vertices as fractions (0..1) of that box. Resizing the box therefore scales the polygon, and
everything that works on the box (layout, pages, proxies) keeps working. `None` = plain rectangle.
"""
from typing import List, Optional, Sequence, Tuple

Point = Tuple[float, float]


def area(points: Sequence[Point]) -> float:
    """Signed area (shoelace); positive = counter-clockwise in a y-up system."""
    s = 0.0
    n = len(points)
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return s / 2.0


def contains(points: Sequence[Point], p: Point) -> bool:
    """Even-odd point-in-polygon test."""
    x, y = p
    inside = False
    n = len(points)
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xi:
                inside = not inside
    return inside


def simplify(points: Sequence[Point], tolerance: float = 1e-6) -> List[Point]:
    """Drop duplicate consecutive vertices and vertices on a straight line between their neighbours
    (distance below `tolerance`)."""
    pts = []
    for p in points:
        if not pts or abs(p[0] - pts[-1][0]) > tolerance or abs(p[1] - pts[-1][1]) > tolerance:
            pts.append((float(p[0]), float(p[1])))
    while len(pts) > 1 and abs(pts[0][0] - pts[-1][0]) <= tolerance and abs(pts[0][1] - pts[-1][1]) <= tolerance:
        pts.pop()
    changed = True
    while changed and len(pts) > 3:
        changed = False
        for i in range(len(pts)):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % len(pts)]
            length = ((c[0] - a[0]) ** 2 + (c[1] - a[1]) ** 2) ** 0.5
            cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if length == 0 or abs(cross) / length <= tolerance:
                pts.pop(i)
                changed = True
                break
    return pts


def bounds(points: Sequence[Point]) -> Tuple[float, float, float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def normalize(points: Sequence[Point]) -> Tuple[float, float, float, float, Optional[List[Point]]]:
    """Absolute vertices -> (x, y, width, height, fractions). fractions is None for an axis-aligned
    rectangle (the plain box is drawn then)."""
    x0, y0, x1, y1 = bounds(points)
    w, h = max(x1 - x0, 1e-9), max(y1 - y0, 1e-9)
    fractions = [((p[0] - x0) / w, (p[1] - y0) / h) for p in points]
    return x0, y0, x1 - x0, y1 - y0, (None if is_box(fractions) else fractions)


def is_box(fractions: Optional[Sequence[Point]], tolerance: float = 1e-6) -> bool:
    """True if the (simplified) polygon is the full unit box."""
    if fractions is None:
        return True
    pts = simplify(fractions, tolerance)
    if len(pts) != 4:
        return False
    corners = {(0, 0), (1, 0), (1, 1), (0, 1)}
    return {(round(x), round(y)) for x, y in pts} == corners and \
        all(abs(x - round(x)) <= tolerance and abs(y - round(y)) <= tolerance for x, y in pts)


def to_text(fractions: Sequence[Point]) -> str:
    return " ".join(f"{v:.6g}" for p in fractions for v in p)


def from_text(text) -> Optional[List[Point]]:
    """Parse `visu:outline`; None if empty or malformed (fewer than 3 vertices)."""
    try:
        values = [float(v) for v in str(text).split()]
    except ValueError:
        return None
    if len(values) < 6 or len(values) % 2:
        return None
    return [(values[i], values[i + 1]) for i in range(0, len(values), 2)]
