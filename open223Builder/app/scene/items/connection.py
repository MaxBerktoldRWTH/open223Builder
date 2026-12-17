"""
`Connection` (s223:Connection / Pipe / Duct / Conductor).
"""
from __future__ import annotations

from typing import List, Optional

import rdflib
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPainterPathStroker, QPen
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPathItem, QStyle

from open223Builder.app.scene.commands import S223
from open223Builder.core.library import connection_color, connection_library
from open223Builder.core.media import more_specific_medium
from open223Builder.core.namespaces import BLDG, short_uuid
from open223Builder.app.scene.items.routing import ROUTING_STRAIGHT, RouteEditMixin


class Connection(RouteEditMixin, QGraphicsPathItem):
    allowed_types = [S223.Connection, S223.Pipe, S223.Duct, S223.Conductor]

    ROUTING_ORTHOGONAL = "orthogonal"
    ROUTING_STRAIGHT = ROUTING_STRAIGHT
    HANDLE_SIZE = 8

    def __init__(
            self,
            source: ConnectionPoint,
            target: ConnectionPoint,
            type_uri: rdflib.URIRef = S223.Pipe,
            inst_uri: str = None,
    ):
        super().__init__()

        if type_uri not in self.allowed_types:
            raise ValueError(f"Connection type must be one of s223.Pipe, s223.Duct, s223.Conductor Not {type_uri}")

        self.type_uri = type_uri
        self.inst_uri = inst_uri if inst_uri else BLDG[short_uuid()]
        self.label: str = ""
        self.comment: str = ""
        self.role: rdflib.URIRef | None = None  # s223:hasRole (e.g. Role-Supply / Role-Return on a pipe)
        self.extra_roles: list[rdflib.URIRef] = []  # further s223:hasRole values; `role` stays the primary
        self.source = source
        self.target = target

        # Routing: orthogonal (default) with draggable segments, or a straight line.
        # route_bends: (first segment vertical?, coordinates), None = automatic (RouteEditMixin)
        self.routing: str = self.ROUTING_ORTHOGONAL
        self.route_bends: Optional[tuple] = None
        self._route: Optional[Route] = None
        self._drag_index: Optional[int] = None
        self.ifc_reference = None   # origin in an IFC model (pipe/duct segment), ontology.ifc.IfcReference
        # Pages (app/scene/pages.py): page the connection was drawn on (preferred page) and the proxy
        # representations its ends are drawn on there ((None, None) = the connectables themselves).
        # Both are set by PageManager.refresh(); without pages nothing changes.
        self.page = None
        self.end_reps = None
        self._mid_vertical = True
        self._handle_pos: Optional[QPointF] = None
        self._points: List[QPointF] = []
        # Properties of the pipe/duct itself (s223:hasProperty on the Connection). Qt children; each
        # hangs at prop.anchor_t (fraction of the route length) and keeps its offset to that point.
        self.properties: list[Property] = []

        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setZValue(1)
        self.setAcceptHoverEvents(True)

        self.update_path()

        self.source.connected_to = self
        self.target.connected_to = self

        self.source.parentItem().setFlag(QGraphicsItem.ItemSendsGeometryChanges, True)
        self.target.parentItem().setFlag(QGraphicsItem.ItemSendsGeometryChanges, True)

    @property
    def medium(self):
        return more_specific_medium(self.source.medium, self.target.medium)

    @medium.setter
    def medium(self, new_medium):
        self.source.medium = new_medium
        self.target.medium = new_medium
        self.update_path()

    # --- Routing -------------------------------------------------------------------

    def _end_reps(self):
        """Proxy representations the ends are drawn on (pages, app/scene/pages.py), (None, None) = the items."""
        return getattr(self, 'end_reps', None) or (None, None)

    def _endpoints(self):
        source_rep, target_rep = self._end_reps()
        return port_scene_pos(self.source, source_rep), port_scene_pos(self.target, target_rep)

    def route_points(self) -> List[QPointF]:
        """Polyline (scene coordinates) from source to target."""
        source_rep, target_rep = self._end_reps()
        route = compute_route(self.source, self.target, self.routing, self.route_bends, source_rep, target_rep)
        self._apply_route(route)
        return route.points

    def _flow_direction(self) -> int:
        return flow_direction(self.source.type_uri, self.target.type_uri)

    def update_path(self, width: Optional[int] = None):
        self._route_sig = None          # refresh_path recomputes after any direct update
        color = connection_color(self.medium, self.type_uri, self.role)
        for cp in (self.source, self.target):       # ports and junctions take the role color of their pipes
            if isinstance(cp, ConnectionPoint):
                cp.update_appearance()               # also repaints a junction owner
        if width is None:
            width = connection_library[self.type_uri].get('width')

        self.prepareGeometryChange()
        self.setPen(QPen(QColor(*color), width, Qt.SolidLine, Qt.FlatCap, Qt.MiterJoin))

        points = self.route_points()
        self._points = points
        drawn = self._drawn_points(points)

        path = QPainterPath(drawn[0])
        for p in drawn[1:]:
            path.lineTo(p)

        self._draw_arrow(path, drawn)
        self.setPath(path)
        self._follow_properties()

    def _route_signature(self) -> tuple:
        """Everything update_path depends on. refresh_path skips the work when it is unchanged."""
        def end(cp, rep):
            owner = rep if rep is not None else getattr(cp, 'connectable', None)
            p = port_scene_pos(cp, rep)
            rect = _owner_rect(cp, rep)
            return (id(cp), id(rep), cp.type_uri, cp.medium, getattr(cp, 'role', None),
                    p.x(), p.y(), rect.x(), rect.y(), rect.width(), rect.height(),
                    owner.rotation() if owner is not None else 0,
                    cp.relative_x, cp.relative_y)
        source_rep, target_rep = self._end_reps()
        bends = self.route_bends
        return (end(self.source, source_rep), end(self.target, target_rep), self.routing,
                repr(bends), self.type_uri, self.role, tuple(id(p) for p in self.properties))

    def refresh_path(self):
        """update_path, unless nothing it depends on changed since the last call (the history refresh
        re-routes every connection after each edit; most of them did not move)."""
        try:
            signature = self._route_signature()
        except (AttributeError, TypeError, RuntimeError):
            signature = None
        if signature is not None and signature == getattr(self, '_route_sig', None):
            return
        self.update_path()
        self._route_sig = signature

    def _drawn_points(self, points: List[QPointF]) -> List[QPointF]:
        """The route as drawn (route_points stays the reference for anchors and handles)."""
        return drawn_route(points, self.source, self.target, *self._end_reps())

    # --- properties on the connection ----------------------------------------------

    def anchor_point(self, t: float) -> QPointF:
        """Point at fraction t of the route (scene = item coordinates, the connection sits at 0,0)."""
        return polyline_point(self._points, t)

    def fraction_at(self, scene_pos: QPointF) -> float:
        return polyline_fraction(self._points, scene_pos)

    def snapped_fraction(self, scene_pos: QPointF) -> float:
        """Fraction of the route point nearest scene_pos, on the grid along the pipe."""
        return snap_on_polyline(self._points, scene_pos)

    @property
    def has_leaders(self) -> bool:
        """Pipes and ducts: property tags at 90° to the line, solid leader, limited length."""
        return self.type_uri in LEADER_TYPES

    def leader_position(self, prop: 'Property', proposed: QPointF) -> QPointF:
        """Tag position for `proposed`: perpendicular to the pipe at the anchor, length in grid steps."""
        anchor = self.anchor_point(prop.anchor_t)
        return anchor + perpendicular_offset(proposed - anchor, polyline_direction(self._points, prop.anchor_t))

    def place_property(self, prop: 'Property', t: Optional[float] = None, offset: Optional[QPointF] = None,
                       snap: bool = True):
        """Put a property tag at fraction t of the route (anchor snapped along the pipe)."""
        if t is not None:
            prop.anchor_t = min(max(float(t), 0.0), 1.0)
        if snap and len(self._points) >= 2:
            prop.anchor_t = self.snapped_fraction(self.anchor_point(prop.anchor_t))
        anchor = self.anchor_point(prop.anchor_t)
        if offset is None:
            # default: one grid step to the left of / above the line
            offset = QPointF(-25, -25)
        prop._anchor_cache = anchor
        prop.setPos(anchor + offset)       # itemChange applies the 90° leader (pipes/ducts)

    def property_offset(self, prop: 'Property') -> QPointF:
        return prop.pos() - self.anchor_point(prop.anchor_t)

    def _follow_properties(self):
        """Re-routing moves the anchor points: re-snap them along the pipe, keep side and leader length."""
        for prop in getattr(self, 'properties', []):
            old = getattr(prop, '_anchor_cache', None)
            if old is None:
                continue
            offset = prop.pos() - old
            self.place_property(prop, None, offset)
            prop.update()

    def add_property(self, property_item: 'Property'):
        if property_item not in self.properties:
            self.properties.append(property_item)
            if property_item.parentItem() != self:
                property_item.setParentItem(self)
            if self.scene() and not property_item.scene():
                self.scene().addItem(property_item)
        return property_item

    def remove_property(self, property_item: 'Property'):
        if property_item in self.properties:
            self.properties.remove(property_item)
            return True
        return False

    def _draw_arrow(self, path: QPainterPath, points: List[QPointF]):
        add_flow_arrow(path, points, self._flow_direction())

    def set_routing(self, routing: str):
        self.routing = routing
        self.update_path()

    def set_route_mid(self, value: Optional[float]):
        self.route_mid = value
        self.update_path()

    # --- Painting & interaction ---------------------------------------------------

    def shape(self) -> QPainterPath:
        stroker = QPainterPathStroker()
        stroker.setWidth(max(self.pen().widthF(), 10))
        return stroker.createStroke(self.path())

    def boundingRect(self) -> QRectF:
        margin = self.HANDLE_SIZE + self.pen().widthF()
        return super().boundingRect().adjusted(-margin, -margin, margin, margin)

    def paint(self, painter, option, widget=None):
        option.state &= ~QStyle.State_Selected  # no dashed bounding box
        if self.isSelected():
            halo = QPen(QColor(0, 120, 215, 90), self.pen().widthF() + 6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            painter.setPen(halo)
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
        self._route_reset()     # double click resets the route to automatic
        event.accept()

    def hoverEnterEvent(self, event):
        width = connection_library[self.type_uri].get('width') + 2
        self.update_path(width)

    def hoverMoveEvent(self, event):
        self._route_cursor(event.scenePos())

    def hoverLeaveEvent(self, event):
        self.unsetCursor()
        self.update_path()

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemSceneHasChanged and self.scene():
            for item in [self.source.parentItem(), self.target.parentItem()]:
                if item:
                    item.itemChange = self._monitor_parent_changes(item.itemChange)
        return super().itemChange(change, value)

    def _monitor_parent_changes(self, original_itemChange):
        def wrapped_itemChange(change, value):
            result = original_itemChange(change, value)
            if change == QGraphicsItem.ItemPositionHasChanged:
                self.update_path()
            return result

        return wrapped_itemChange

    def remove(self, scene):
        self.source.connected_to = None
        self.target.connected_to = None
        scene.removeItem(self)


# imported last: these modules import this one (runtime use only, no import cycle at load time)
from open223Builder.app.scene.items.ports import ConnectionPoint  # noqa: E402
from open223Builder.app.scene.items.property import Property  # noqa: E402
from open223Builder.app.scene.items.routing import (
    LEADER_TYPES, Route, _owner_rect, add_flow_arrow, compute_route, drawn_route, flow_direction,
    perpendicular_offset, polyline_direction, polyline_fraction, polyline_point, port_scene_pos,
    snap_on_polyline
)  # noqa: E402
