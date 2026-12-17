"""
Interior sheets: the drill-down canvases for equipment composition (s223:contains between equipment).

All items live in ONE QGraphicsScene (one undo history, one save/load, one validation run). The main
diagram uses the scene rectangle (0, 0, CanvasProperties.width, .height). Every container that is
opened gets its own region ("sheet") far below the main diagram; a second view (an interior Canvas)
shows only that region. Equipment contained in X is drawn on X's sheet. X's connection points are
drawn as ports on the sheet frame; an inner connection point mapped to one of them is s223:mapsTo.

Which sheet an item is on follows from its position, so moving an item between sheets is a plain
position change (undoable with MoveItemsCommand). Files store positions relative to the sheet
(visu:onSheet, see window.scene_to_graph / load_from_turtle).

Every sheet owns a horizontal band of the scene (SHEET_SPACING high, any x): an item anywhere in
the band is on that sheet, so content placed beyond the default paper (SHEET_WIDTH x SHEET_HEIGHT)
is never lost. The drawn paper and the interior view grow to the content (`paper`, `refresh`).
"""
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QColor, QPen, QBrush, QFont, QPainter, QPainterPath, QPainterPathStroker
from PySide6.QtWidgets import QGraphicsPathItem, QGraphicsItem, QStyle

from open223Builder.app.scene.items.routing import RouteEditMixin

SHEET_WIDTH = 1400
SHEET_HEIGHT = 900
SHEET_BASE_Y = 100000  # far below the main diagram; multiple of the grid size
SHEET_SPACING = 4000
FRAME_MARGIN = 100
PORT_RADIUS = 9


class SheetManager:
    """Allocates and looks up interior sheets. One instance per scene (scene.sheets)."""

    def __init__(self):
        self._slots: Dict[object, int] = {}
        self._owner_of_slot: Dict[int, object] = {}
        self._paper: Dict[object, QRectF] = {}      # owner -> paper grown to the content (refresh)

    def clear(self):
        self._slots.clear()
        self._owner_of_slot.clear()
        self._paper.clear()

    # --- geometry ------------------------------------------------------------------------

    def rect(self, owner) -> QRectF:
        """Scene rectangle of the owner's sheet (allocated on first use)."""
        if owner not in self._slots:
            used = set(self._slots.values())
            slot = 0
            while slot in used:
                slot += 1
            self._slots[owner] = slot
            self._owner_of_slot[slot] = owner
        slot = self._slots[owner]
        return QRectF(0, SHEET_BASE_Y + slot * SHEET_SPACING, SHEET_WIDTH, SHEET_HEIGHT)

    def band(self, owner) -> Tuple[float, float]:
        """(top, bottom) y of the scene band that belongs to the owner's sheet (any x)."""
        top = self.rect(owner).top() - FRAME_MARGIN
        return top, top + SHEET_SPACING

    def paper(self, owner) -> QRectF:
        """Drawn sheet: the default rectangle, grown to the content found by the last refresh()."""
        return self._paper.get(owner) or self.rect(owner)

    def refresh(self, scene):
        """Grow each sheet's paper to the items drawn on it (after every history change)."""
        self._paper.clear()
        for owner in self.owners():
            paper = self.rect(owner)
            top, bottom = self.band(owner)
            area = QRectF(-1e7, top, 2e7, bottom - top)
            for item in scene.items(area):
                if item.parentItem() is None and isinstance(item, QGraphicsItem) \
                        and not isinstance(item, MapsToLink) and item.isVisible():
                    paper = paper.united(item.sceneBoundingRect().adjusted(-FRAME_MARGIN, -FRAME_MARGIN,
                                                                           FRAME_MARGIN, FRAME_MARGIN))
            paper.setTop(max(paper.top(), top))
            paper.setBottom(min(paper.bottom(), bottom))
            self._paper[owner] = paper

    def clamp_delta(self, owner, rect: QRectF) -> float:
        """Vertical shift that keeps `rect` inside the owner's band (0 if it already fits)."""
        top, bottom = self.band(owner)
        top, bottom = top + FRAME_MARGIN / 2, bottom - FRAME_MARGIN / 2
        if rect.top() < top:
            return top - rect.top()
        if rect.bottom() > bottom:
            return max(bottom - rect.bottom(), top - rect.top())
        return 0.0

    def frame(self, owner) -> QRectF:
        """The container's outline on its sheet; its ports sit on this border."""
        return self.rect(owner).adjusted(FRAME_MARGIN, FRAME_MARGIN, -FRAME_MARGIN, -FRAME_MARGIN)

    def has_sheet(self, owner) -> bool:
        return owner in self._slots

    def owners(self) -> list:
        """Containers with an allocated sheet that are still in a scene."""
        return [owner for owner in self._slots if owner.scene() is not None]

    def owner_at(self, scene_pos: QPointF):
        """Container whose sheet contains scene_pos (None: main diagram)."""
        offset = scene_pos.y() - (SHEET_BASE_Y - FRAME_MARGIN)
        if offset < 0:
            return None
        return self._owner_of_slot.get(int(offset // SHEET_SPACING))

    def sheet_of(self, item):
        """Container whose sheet the item is drawn on (None: main diagram)."""
        top = item
        while top.parentItem() is not None:
            top = top.parentItem()
        return self.owner_at(top.sceneBoundingRect().center()) if top.scene() is not None else None

    # --- ports ---------------------------------------------------------------------------

    def port_points(self, owner) -> List[Tuple[object, QPointF]]:
        """(connection point of the owner, scene position of its port on the sheet frame)."""
        frame = self.frame(owner)
        points = []
        for cp in getattr(owner, 'connection_points', []):
            x = frame.left() + cp.relative_x * frame.width()
            y = frame.top() + cp.relative_y * frame.height()
            points.append((cp, QPointF(x, y)))
        return points

    def frame_position(self, owner, scene_pos: QPointF) -> tuple:
        """Relative (x, y) of a port dragged to scene_pos on the owner's frame: nearest side, grid-snapped."""
        from open223Builder.app.scene.items import CanvasProperties
        frame = self.frame(owner)
        snapped = CanvasProperties.snap_to_grid(scene_pos)
        x = min(max((snapped.x() - frame.left()) / frame.width(), 0.0), 1.0)
        y = min(max((snapped.y() - frame.top()) / frame.height(), 0.0), 1.0)
        raw_x = (scene_pos.x() - frame.left()) / frame.width()
        raw_y = (scene_pos.y() - frame.top()) / frame.height()
        distances = {'l': abs(raw_x) * frame.width(), 'r': abs(1 - raw_x) * frame.width(),
                     't': abs(raw_y) * frame.height(), 'b': abs(1 - raw_y) * frame.height()}
        side = min(distances, key=distances.get)
        return {'l': (0.0, y), 'r': (1.0, y), 't': (x, 0.0), 'b': (x, 1.0)}[side]

    def port_at(self, scene_pos: QPointF, radius: float = PORT_RADIUS + 4):
        """(owner, connection point) of the sheet port at scene_pos, or (None, None)."""
        owner = self.owner_at(scene_pos)
        if owner is None:
            return None, None
        for cp, point in self.port_points(owner):
            if (point - scene_pos).manhattanLength() <= radius * 1.5:
                return owner, cp
        return None, None

    def port_point(self, cp) -> Optional[QPointF]:
        owner = cp.connectable
        if owner not in self._slots:
            return None
        for port_cp, point in self.port_points(owner):
            if port_cp is cp:
                return point
        return None

    def free_position(self, owner, index: int, cell=(150, 125)) -> QPointF:
        """Grid position inside the frame for auto-placing the index-th contained item."""
        frame = self.frame(owner)
        columns = max(1, int((frame.width() - 200) // cell[0]))
        row, column = divmod(index, columns)
        return QPointF(frame.left() + 100 + column * cell[0], frame.top() + 100 + row * cell[1])


# --- painting -------------------------------------------------------------------------------

def _medium_color(cp) -> QColor:
    try:
        return QColor(*cp.port_color())        # role color (supply/return, shared with mapsTo partners) or medium
    except Exception:
        return QColor(200, 200, 200)


def _short(uri) -> str:
    return str(uri).split('#')[-1].split('/')[-1] if uri is not None else ""


def port_text(cp) -> str:
    kind = {"InletConnectionPoint": "in", "OutletConnectionPoint": "out",
            "BidirectionalConnectionPoint": "bidir"}.get(_short(cp.type_uri), "")
    medium = _short(cp.medium).split('-', 1)[-1]
    return cp.label or f"{kind} · {medium}"


def paint_sheet(painter: QPainter, sheets: SheetManager, owner, exposed: QRectF, grid: int):
    """Background of one interior sheet: paper, dot grid, container frame with title and ports."""
    sheet = sheets.paper(owner)
    if not sheet.intersects(exposed):
        return
    painter.save()
    painter.setPen(QPen(QColor(200, 200, 200), 1))
    painter.setBrush(QBrush(QColor(252, 252, 252)))
    painter.drawRect(sheet)

    # dot grid (only the exposed part)
    area = sheet.intersected(exposed)
    painter.setPen(QPen(QColor(215, 215, 215), 1.5))
    x0 = int(area.left() // grid) * grid
    y0 = int(area.top() // grid) * grid
    y = y0
    while y <= area.bottom():
        x = x0
        while x <= area.right():
            painter.drawPoint(QPointF(x, y))
            x += grid
        y += grid

    frame = sheets.frame(owner)
    painter.setPen(QPen(QColor(90, 90, 90), 2, Qt.DashLine))
    painter.setBrush(Qt.NoBrush)
    painter.drawRoundedRect(frame, 12, 12)

    title_font = QFont()
    title_font.setPixelSize(22)
    title_font.setBold(True)
    painter.setFont(title_font)
    painter.setPen(QColor(60, 60, 60))
    type_name = _short(getattr(owner, 'type_uri', None))
    title = f"Inside: {owner.label or type_name}"
    if owner.label and type_name:
        title += f"  ({type_name})"
    painter.drawText(QRectF(frame.left(), frame.top() - 40, frame.width(), 30),
                     Qt.AlignLeft | Qt.AlignVCenter, title)
    hint_font = QFont()
    hint_font.setPixelSize(13)
    painter.setFont(hint_font)
    painter.setPen(QColor(120, 120, 120))
    painter.drawText(QRectF(frame.left(), frame.bottom() + 40, frame.width(), 40), Qt.AlignLeft | Qt.TextWordWrap,
                     "Equipment placed here is contained (s223:contains). Drag from an inner connection point "
                     "to a port on the frame (or back) to map it (s223:mapsTo); select a mapsTo line and drag "
                     "a segment handle to re-route it. Shift+drag a port or connection point to move it.")

    # ports of the container on the frame
    label_font = QFont()
    label_font.setPixelSize(14)
    painter.setFont(label_font)
    metrics = painter.fontMetrics()
    for cp, point in sheets.port_points(owner):
        color = _medium_color(cp)
        painter.setPen(QPen(QColor(40, 40, 40), 1.5))
        painter.setBrush(QBrush(color))
        if _short(cp.type_uri) == "BidirectionalConnectionPoint":
            painter.drawEllipse(point, PORT_RADIUS, PORT_RADIUS)
        else:
            painter.drawRect(QRectF(point.x() - PORT_RADIUS, point.y() - PORT_RADIUS, 2 * PORT_RADIUS, 2 * PORT_RADIUS))
        text = port_text(cp)
        width = metrics.horizontalAdvance(text) + 8
        # label outside the frame, next to the port
        if cp.relative_x <= 0.01:
            box = QRectF(point.x() - PORT_RADIUS - 6 - width, point.y() - 10, width, 20)
        elif cp.relative_x >= 0.99:
            box = QRectF(point.x() + PORT_RADIUS + 6, point.y() - 10, width, 20)
        elif cp.relative_y <= 0.01:
            box = QRectF(point.x() - width / 2, point.y() - PORT_RADIUS - 22, width, 18)
        else:
            box = QRectF(point.x() - width / 2, point.y() + PORT_RADIUS + 4, width, 18)
        painter.setPen(QColor(50, 50, 50))
        painter.drawText(box, Qt.AlignCenter, text)
    painter.restore()


def _inward_direction(cp) -> QPointF:
    """Unit vector from a port on the sheet frame into the sheet (opposite of the nearest frame side)."""
    rx, ry = cp.relative_x, cp.relative_y
    distances = {(1, 0): rx, (-1, 0): 1 - rx, (0, 1): ry, (0, -1): 1 - ry}
    dx, dy = min(distances, key=distances.get)
    return QPointF(dx, dy)


def maps_to_geometry(sheets: SheetManager, cp, bends=None):
    """(Route, flow direction) of the mapsTo line inner cp -> port of its container, or None.
    Same routing as a connection (routing.compute_route): stubs, then the inner segments of
    `bends` (route_bends format, scene coordinates; None = automatic)."""
    from open223Builder.app.scene.items.routing import (
        Route, _auto_mid, _port_direction, _simplify_polyline, _stub_length, bends_corners)
    from open223Builder.core.namespaces import S223
    target = getattr(cp, 'maps_to', None)
    if target is None or target.scene() is None or cp.scene() is None or not cp.isVisible():
        return None
    port = sheets.port_point(target)
    start = cp.mapToScene(QPointF(cp.pos_x, cp.pos_y))
    if port is None or sheets.owner_at(start) is not target.connectable:
        return None
    r = PORT_RADIUS
    sd, td = _port_direction(cp), _inward_direction(target)
    stub = _stub_length(start, sd, port, td)
    a, b = start + sd * stub, port + td * stub
    if bends is None or not bends[1]:
        vertical, mid = _auto_mid(a, sd, b, td, cp.connectable.sceneBoundingRect(),
                                  QRectF(port.x() - r, port.y() - r, 2 * r, 2 * r))
        bends = (vertical, (mid,))
    corners = bends_corners(a, b, *bends)
    route = Route(_simplify_polyline([start] + corners + [port]), corners, bends, (start, a, b, port))
    # inlets: the medium enters through the port and flows to the inner inlet (against the polyline)
    direction = {S223.InletConnectionPoint: -1, S223.OutletConnectionPoint: 1}.get(cp.type_uri, 0)
    return route, direction


def maps_to_route(sheets: SheetManager, cp):
    """(points, flow direction) of the mapsTo line inner cp -> port of its container, or None."""
    geometry = maps_to_geometry(sheets, cp, getattr(cp, 'maps_to_bends', None))
    if geometry is None:
        return None
    route, direction = geometry
    return route.points, direction


class MapsToLink(RouteEditMixin, QGraphicsPathItem):
    """
    Selectable line for one s223:mapsTo (inner connection point -> port on the container's sheet frame).

    Only a view of `cp.maps_to`: created and removed by DiagramScene.sync_maps_to_links().
    Deleting it (Delete key, context menu) clears cp.maps_to with an undoable command.
    Its route is edited like a pipe/duct (RouteEditMixin: drag a segment handle of the selected
    line, double click = automatic route); the bends live on the inner point (`cp.maps_to_bends`,
    saved as visu:mapsToRouteBends), so they survive re-creation of this view item.
    """
    HANDLE_SIZE = 8

    def __init__(self, cp):
        super().__init__()
        self.cp = cp
        self.routing = "orthogonal"
        self._route = None
        self._drag_index = None
        self._mid_vertical = True
        self._handle_pos = None
        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setZValue(0.5)            # above sheets/background, below connections (1) and symbols
        self.setAcceptHoverEvents(True)
        self.setToolTip("s223:mapsTo – drag a segment handle to re-route, double click resets the route, "
                        "Delete removes the mapping")

    @property
    def route_bends(self):
        return getattr(self.cp, 'maps_to_bends', None)

    @route_bends.setter
    def route_bends(self, value):
        self.cp.maps_to_bends = value

    def _sheets(self, sheets=None):
        if sheets is not None:
            return sheets
        scene = self.scene() or self.cp.scene()
        return getattr(scene, 'sheets', None)

    def update_path(self, sheets: 'SheetManager' = None, width: float = None):
        from open223Builder.app.scene.items import add_flow_arrow, connection_pen
        sheets = self._sheets(sheets)
        geometry = maps_to_geometry(sheets, self.cp, self.route_bends) if sheets is not None else None
        self.prepareGeometryChange()
        if geometry is None:
            self._route = None
            self.setPath(QPainterPath())
            return False
        route, direction = geometry
        self._apply_route(route)
        points = route.points
        path = QPainterPath(points[0])
        for p in points[1:]:
            path.lineTo(p)
        add_flow_arrow(path, points, direction)
        pen = connection_pen(self.cp.medium, self.cp._default_connection_type(), self.cp.port_color())
        if width is not None:
            pen.setWidthF(width)
        self.setPen(pen)
        self.setPath(path)
        return True

    def shape(self) -> QPainterPath:
        stroker = QPainterPathStroker()
        stroker.setWidth(max(self.pen().widthF(), 10))
        return stroker.createStroke(self.path())

    def boundingRect(self) -> QRectF:
        margin = self.pen().widthF() + self.HANDLE_SIZE + 6
        return super().boundingRect().adjusted(-margin, -margin, margin, margin)

    def paint(self, painter, option, widget=None):
        option.state &= ~QStyle.State_Selected   # no dashed bounding box
        if self.isSelected():
            painter.setPen(QPen(QColor(0, 120, 215, 90), self.pen().widthF() + 6, Qt.SolidLine,
                                Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(self.path())
        super().paint(painter, option, widget)
        self._paint_handles(painter)

    # --- route editing (same interaction as Connection) ---------------------------------------

    def mousePressEvent(self, event):
        if self._route_press(event):
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._route_move(event):
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._route_release(event):
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        self._route_reset()     # double click resets the route to automatic
        event.accept()

    def hoverEnterEvent(self, event):
        self.update_path(width=self.pen().widthF() + 2)

    def hoverMoveEvent(self, event):
        self._route_cursor(event.scenePos())

    def hoverLeaveEvent(self, event):
        self.unsetCursor()
        self.update_path()


def paint_maps_to(painter: QPainter, sheets: SheetManager, connection_points):
    """
    mapsTo from inner connection points to the ports on the container's sheet frame, drawn like a
    connection (orthogonal route, medium color, line width of the medium's connection class, flow
    arrow). Painted in the scene background, so symbols and connection points stay on top.
    """
    from PySide6.QtGui import QPainterPath
    from open223Builder.app.scene.items import add_flow_arrow, connection_pen
    painter.save()
    painter.setBrush(Qt.NoBrush)
    for cp in connection_points:
        route = maps_to_route(sheets, cp)
        if route is None:
            continue
        points, direction = route
        path = QPainterPath(points[0])
        for p in points[1:]:
            path.lineTo(p)
        add_flow_arrow(path, points, direction)
        painter.setPen(connection_pen(cp.medium, cp._default_connection_type(), cp.port_color()))
        painter.drawPath(path)
    painter.restore()
