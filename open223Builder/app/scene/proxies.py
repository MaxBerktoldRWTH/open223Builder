"""
Proxy representations: an element drawn a second (third, …) time on another diagram page.

A model element (equipment, junction, DomainSpace, PhysicalSpace, connection) exists once as its
canvas item, the *home representation* (ConnectableItem, PhysicalSpace, Connection). On every other
page it is shown by a proxy that holds only layout (position, rotation, size of spaces, routing) and
a reference to the home item (`proxy_home`). Everything else – properties, connection points,
relations – is read from the home item, so editing a proxy edits the element.

Rule: proxies are NOT subclasses of ConnectableItem / PhysicalSpace / Connection and have no
`inst_uri`. All code that walks scene.items() for model objects (save, validation, trees,
relations, BACtwin, datapoints) therefore sees every element exactly once. Code that needs the
drawing of one page asks the PageManager (app/scene/pages.py) for representations.

See documentation/PAGES_SPEC.md.
"""
from typing import Dict, Optional

from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QPen, QColor, QBrush, QPainterPath, QPainterPathStroker
from PySide6.QtWidgets import (
    QGraphicsItem, QGraphicsEllipseItem, QGraphicsPathItem, QGraphicsLineItem, QStyle
)

from open223Builder.core.library import medium_library, connection_library, connection_color
from open223Builder.app.scene.items import (
    CanvasProperties, ConnectableItem, DomainSpace, PhysicalSpace, Connection, ConnectionPoint,
    EdgeResizeMixin, compute_route, drawn_route, add_flow_arrow, push_command_to_scene,
    snap_port_position, port_scene_pos, RouteEditMixin, highlight_drag_target,
)
from open223Builder.app.scene.commands import ChangeAttributeCommand, MovePortCommand

PROXY_COLOR = QColor(0, 120, 215)


def is_proxy(item) -> bool:
    return getattr(item, 'proxy_home', None) is not None


def model_item(item):
    """The model object behind a canvas item: the home item of a proxy, the connection point of a
    proxy port, else the item itself."""
    if item is None:
        return None
    cp = getattr(item, 'proxy_cp', None)
    if cp is not None:
        return cp
    home = getattr(item, 'proxy_home', None)
    return home if home is not None else item


class ProxyItem(EdgeResizeMixin, QGraphicsItem):
    """Equipment, junction, DomainSpace or PhysicalSpace shown on a further page."""
    MIN_SIZE = 50

    def __init__(self, home, page, pos: Optional[QPointF] = None):
        super().__init__()
        self.proxy_home = home
        self.page = page
        self.resizable = isinstance(home, (PhysicalSpace, DomainSpace))
        self._w = float(home.width)
        self._h = float(home.height)
        self.resizing = False
        self.ports: Dict[ConnectionPoint, 'ProxyPort'] = {}
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable |
                      QGraphicsItem.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)
        self.setZValue(home.zValue())
        self.setTransformOriginPoint(self.width / 2, self.height / 2)
        if not self.resizable:
            self.setRotation(home.rotation())
        if pos is not None:
            self.setPos(pos)
        self.setToolTip("Also drawn on another page (proxy). Edits change the element everywhere; "
                        "Delete removes it from this page only.")
        self.refresh_ports()

    # --- geometry --------------------------------------------------------------------------

    @property
    def width(self) -> float:
        return self._w if self.resizable else self.proxy_home.boundingRect().width()

    @width.setter
    def width(self, value):
        self._w = float(value)

    @property
    def height(self) -> float:
        return self._h if self.resizable else self.proxy_home.boundingRect().height()

    @height.setter
    def height(self, value):
        self._h = float(value)

    def frame_rect(self) -> QRectF:
        return QRectF(0, 0, self.width, self.height)

    def boundingRect(self) -> QRectF:
        return self.frame_rect().adjusted(-3, -3, 3, 3)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        m = self.EDGE_MARGIN if self.resizable else 0
        outline = getattr(self.proxy_home, 'outline', None)
        if outline:      # polygon room: same outline, scaled to this proxy's box
            from PySide6.QtGui import QPolygonF, QPainterPathStroker
            path.addPolygon(QPolygonF([QPointF(fx * self.width, fy * self.height) for fx, fy in outline]))
            path.closeSubpath()
            stroker = QPainterPathStroker()
            stroker.setWidth(2 * m)
            return path.united(stroker.createStroke(path))
        path.addRect(self.frame_rect().adjusted(-m, -m, m, m))
        return path

    def update_connection_points(self):
        """Called by EdgeResizeMixin.set_geometry and after moves: ports and pipes follow."""
        self.refresh_ports()
        pages = getattr(self.scene(), 'pages', None)
        if pages is not None:
            pages.proxy_moved(self)

    def refresh_ports(self):
        """One ProxyPort per connection point of the home item, at the same relative position."""
        cps = [cp for cp in getattr(self.proxy_home, 'connection_points', []) if cp.scene() is not None]
        for cp in list(self.ports):
            if cp not in cps:
                port = self.ports.pop(cp)
                scene = port.scene()
                port.setParentItem(None)
                if scene is not None:
                    scene.removeItem(port)
        for cp in cps:
            port = self.ports.get(cp)
            if port is None:
                port = self.ports[cp] = ProxyPort(cp, self)
            port.refresh()
        self.prepareGeometryChange()
        self.setTransformOriginPoint(self.width / 2, self.height / 2)
        self.update()

    # --- painting --------------------------------------------------------------------------

    def paint(self, painter, option, widget=None):
        home = self.proxy_home
        saved = None
        if self.resizable:
            # spaces have their own size per page: paint the home item with this size
            saved = (home.width, home.height)
            home.width, home.height = self._w, self._h
        painter.save()
        try:
            home.paint(painter, option, widget)
        finally:
            painter.restore()
            if saved is not None:
                home.width, home.height = saved
        if self.isSelected():
            painter.setPen(QPen(PROXY_COLOR, 1.5, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(self.frame_rect())

    # --- interaction -----------------------------------------------------------------------

    def itemChange(self, change, value):
        scene = self.scene()
        if change == QGraphicsItem.ItemPositionChange and scene is not None and not self.resizing \
                and CanvasProperties.enable_grid:
            if self.resizable:
                return CanvasProperties.snap_to_grid(value)       # spaces: top-left corner on the grid
            origin = self.transformOriginPoint()                  # equipment: center on the grid
            return CanvasProperties.snap_to_grid(value + origin) - origin
        if change in (QGraphicsItem.ItemPositionHasChanged, QGraphicsItem.ItemRotationHasChanged) \
                and scene is not None:
            pages = getattr(scene, 'pages', None)
            if pages is not None:
                pages.proxy_moved(self)
        return super().itemChange(change, value)

    def mousePressEvent(self, event):
        if self.resizable and self._resize_press(event):
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.resizable and self._resize_move(event):
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.resizable and self._resize_release(event):
            return
        super().mouseReleaseEvent(event)

    def hoverMoveEvent(self, event):
        if self.resizable:
            self._resize_hover(event)
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event):
        self.unsetCursor()
        super().hoverLeaveEvent(event)


class ProxyPort(QGraphicsEllipseItem):
    """A connection point of the home item, drawn on a proxy. Dragging from it draws a connection
    between the real connection points (on this page); Shift+drag moves the port (for all pages)."""
    DEFAULT_SIZE = 5
    HOVER_SIZE = 7

    def __init__(self, cp: ConnectionPoint, rep: ProxyItem):
        super().__init__(rep)
        self.proxy_cp = cp
        self.rep = rep
        self._radius = self.DEFAULT_SIZE
        self._line: Optional[QGraphicsLineItem] = None
        self._move_start = None
        self.setZValue(4)
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(Qt.LeftButton)

    def center(self) -> QPointF:
        return QPointF(self.rep.width * self.proxy_cp.relative_x, self.rep.height * self.proxy_cp.relative_y)

    def refresh(self):
        c, r = self.center(), self._radius
        self.setRect(c.x() - r, c.y() - r, 2 * r, 2 * r)
        self.setPen(self.proxy_cp.pen())
        self.setBrush(self.proxy_cp.brush())
        self.setToolTip("Drag: connect · Shift+drag: move this port · Ctrl+click: select")

    def set_highlighted(self, on: bool):
        """Enlarged port: hovered (only while free) or a valid target of a connection being drawn."""
        self._radius = self.HOVER_SIZE if on else self.DEFAULT_SIZE
        self.refresh()

    def hoverEnterEvent(self, event):
        self.set_highlighted(self.proxy_cp.connected_to is None)   # connected ports do not grow

    def hoverLeaveEvent(self, event):
        self.set_highlighted(False)

    def mousePressEvent(self, event):
        cp = self.proxy_cp
        if event.button() != Qt.LeftButton:
            return super().mousePressEvent(event)
        if event.modifiers() & Qt.ShiftModifier:
            self._move_start = (cp.relative_x, cp.relative_y)
            self.setCursor(Qt.SizeAllCursor)
        elif event.modifiers() & Qt.ControlModifier:
            if self.scene() is not None:
                self.scene().clearSelection()
            self.rep.setSelected(True)
        elif cp.connected_to is None and self.scene() is not None:
            start = self.mapToScene(self.center())
            self._line = QGraphicsLineItem(start.x(), start.y(), start.x(), start.y())
            self._line.setPen(QPen(Qt.black, 2, Qt.DashLine))
            self.scene().addItem(self._line)
        event.accept()

    def mouseMoveEvent(self, event):
        if self._move_start is not None:
            self.proxy_cp.set_relative_position(*snap_port_position(self.rep, event.scenePos()))
        elif self._line is not None:
            start = self.mapToScene(self.center())
            self._line.setLine(start.x(), start.y(), event.scenePos().x(), event.scenePos().y())
            self._drag_target = highlight_drag_target(self.proxy_cp, event.scenePos(),
                                                      getattr(self, '_drag_target', None), same_owner=False)
        event.accept()

    def mouseReleaseEvent(self, event):
        cp = self.proxy_cp
        if self._move_start is not None:
            old, self._move_start = self._move_start, None
            self.unsetCursor()
            new = (cp.relative_x, cp.relative_y)
            if new != old and self.scene() is not None:
                push_command_to_scene(self.scene(), MovePortCommand(cp, new, old))
        elif self._line is not None:
            self._drag_target = highlight_drag_target(self.proxy_cp, None, getattr(self, '_drag_target', None))
            scene = self.scene()
            scene.removeItem(self._line)
            self._line = None
            self.finish_connection(event.scenePos())
            self.set_highlighted(self.isUnderMouse() and self.proxy_cp.connected_to is None)
        event.accept()

    def finish_connection(self, scene_pos: QPointF):
        """Connect the real connection point to whatever was hit at scene_pos (on this page)."""
        scene, cp = self.scene(), self.proxy_cp
        if scene is None:
            return
        for item in scene.items(scene_pos):
            target = item if isinstance(item, ConnectionPoint) else getattr(item, 'proxy_cp', None)
            if target is not None and target is not cp and target.connectable is not cp.connectable:
                cp.finalize_connection(target, page=self.rep.page)
                return
        for item in scene.items(scene_pos):
            ds = item if isinstance(item, DomainSpace) else getattr(item, 'proxy_home', None)
            if isinstance(ds, DomainSpace) and ds is not cp.connectable:
                cp.connect_to_domain_space(item, scene_pos, source_pos=self.mapToScene(self.center()),
                                           page=self.rep.page)
                return


class ProxyConnection(RouteEditMixin, QGraphicsPathItem):
    """A connection drawn on a further page (both of its ends are shown there). Own routing
    (route_bends, draggable segments from RouteEditMixin)."""
    HANDLE_SIZE = 8

    def __init__(self, home: Connection, page):
        super().__init__()
        self.proxy_home = home
        self.page = page
        self.routing = home.routing
        self.route_bends: Optional[tuple] = None
        self.end_reps = (None, None)
        self._points = []
        self._route = None
        self._drag_index = None
        self._handle_pos = None
        self._mid_vertical = True
        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setZValue(1)
        self.setAcceptHoverEvents(True)
        self.setToolTip("Connection also drawn on another page. Select to edit it; double-click resets the route.")

    def update_path(self, width: Optional[float] = None):
        home = self.proxy_home
        color = connection_color(home.medium, home.type_uri, getattr(home, 'role', None))
        if width is None:
            width = connection_library.get(home.type_uri, {}).get('width', 2)
        source_rep, target_rep = self.end_reps
        route = compute_route(home.source, home.target, self.routing, self.route_bends, source_rep, target_rep)
        self._apply_route(route)
        points = self._points = route.points
        drawn = drawn_route(points, home.source, home.target, source_rep, target_rep)
        self.prepareGeometryChange()
        self.setPen(QPen(QColor(*color), width, Qt.SolidLine, Qt.FlatCap, Qt.MiterJoin))
        path = QPainterPath(drawn[0])
        for p in drawn[1:]:
            path.lineTo(p)
        add_flow_arrow(path, drawn, home._flow_direction())
        self.setPath(path)

    def shape(self) -> QPainterPath:
        stroker = QPainterPathStroker()
        stroker.setWidth(max(self.pen().widthF(), 10))
        return stroker.createStroke(self.path())

    def boundingRect(self) -> QRectF:
        margin = self.HANDLE_SIZE + self.pen().widthF()
        return super().boundingRect().adjusted(-margin, -margin, margin, margin)

    def paint(self, painter, option, widget=None):
        option.state &= ~QStyle.State_Selected
        if self.isSelected():
            painter.setPen(QPen(QColor(0, 120, 215, 90), self.pen().widthF() + 6, Qt.SolidLine,
                                Qt.RoundCap, Qt.RoundJoin))
            painter.drawPath(self.path())
        super().paint(painter, option, widget)
        self._paint_handles(painter)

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
        self._route_reset()
        event.accept()

    def hoverMoveEvent(self, event):
        self._route_cursor(event.scenePos())

    def hoverLeaveEvent(self, event):
        self.unsetCursor()


def port_point(cp: ConnectionPoint, rep=None) -> QPointF:
    """Scene position of a connection point on its home item (rep=None) or on a proxy."""
    return port_scene_pos(cp, rep if is_proxy(rep) else None)
