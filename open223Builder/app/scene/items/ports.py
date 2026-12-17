"""
`ConnectionPoint` and port placement helpers (sides, snapping, drag target highlight).
"""
from __future__ import annotations

from typing import Optional

import rdflib
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QPen
from PySide6.QtWidgets import QGraphicsEllipseItem, QGraphicsItem, QGraphicsLineItem, QStyle

from open223Builder.app.scene.commands import (
    AddConnectionCommand, AddConnectionPointCommand, ChangeAttributeCommand, CompoundCommand,
    MovePortCommand, RemoveConnectionCommand, S223
)
from open223Builder.core.library import connection_color, connection_network, medium_library, role_color
from open223Builder.core.media import media_compatible
from open223Builder.core.namespaces import BLDG, short_uuid


PORT_SIDES = {'l': "Left", 'r': "Right", 't': "Top", 'b': "Bottom"}
PORT_MAGNET = 10   # px: a port dragged this close to the border sticks to it


def port_side(rx: float, ry: float, eps: float = 0.005):
    """(side, position along the side 0..1) of a port on the border, or (None, None) inside."""
    if rx <= eps:
        return 'l', ry
    if rx >= 1 - eps:
        return 'r', ry
    if ry <= eps:
        return 't', rx
    if ry >= 1 - eps:
        return 'b', rx
    return None, None


def port_on_side(side: str, t: float) -> tuple:
    t = min(max(t, 0.0), 1.0)
    return {'l': (0.0, t), 'r': (1.0, t), 't': (t, 0.0), 'b': (t, 1.0)}[side]


def snap_port_position(connectable, scene_pos: QPointF, border_only: bool = False) -> tuple:
    """
    Relative (x, y) for a port dragged to scene_pos: snapped to the canvas grid, kept inside the
    owner's box, pulled onto the border when within PORT_MAGNET px (always with border_only).
    """
    width, height = max(connectable.width, 1e-6), max(connectable.height, 1e-6)
    local = connectable.mapFromScene(CanvasProperties.snap_to_grid(scene_pos))
    raw = connectable.mapFromScene(scene_pos)
    x = min(max(local.x(), 0.0), width)
    y = min(max(local.y(), 0.0), height)
    distances = {'l': raw.x(), 'r': width - raw.x(), 't': raw.y(), 'b': height - raw.y()}
    side = min(distances, key=distances.get)
    if border_only or distances[side] <= PORT_MAGNET:
        if side == 'l':
            x = 0.0
        elif side == 'r':
            x = width
        elif side == 't':
            y = 0.0
        else:
            y = height
    return x / width, y / height


class ConnectionPoint(QGraphicsEllipseItem):
    default_size = 5
    hover_size = 7
    allowed_types = [
        S223.InletConnectionPoint,
        S223.OutletConnectionPoint,
        S223.BidirectionalConnectionPoint,
    ]

    def __init__(
            self,
            connectable: ConnectableItem,
            medium: rdflib.URIRef,
            type_uri: rdflib.URIRef,
            inst_uri: rdflib.URIRef = None,
            position: tuple = (0.5, 0.5),
    ):
        if type_uri not in self.allowed_types:
            raise ValueError(f'Connection type must be one of Inlet, Outlet, or Bidirectional. Not {type_uri}')

        self.connectable = connectable
        self.type_uri = type_uri
        self.inst_uri = inst_uri if inst_uri else BLDG[short_uuid()]
        self.properties: list[Property] = []

        self.label: str = ""
        self.comment: str = ""
        self.role: rdflib.URIRef | None = None  # s223:hasRole (e.g. Role-Supply on a supply-air outlet)
        self.extra_roles: list[rdflib.URIRef] = []  # further s223:hasRole values; `role` stays the primary
        self.relative_x = position[0]
        self.relative_y = position[1]

        super().__init__(
            self.pos_x - self.default_size,
            self.pos_y - self.default_size,
            self.default_size * 2,
            self.default_size * 2,
            parent=connectable,
        )

        self.setPen(QPen(Qt.black, 1))
        self.setBrush(QBrush(Qt.gray))
        self.setZValue(4)
        self._painted = True
        self.medium = medium
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemSendsScenePositionChanges)
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.connected_to = None
        self.temp_connection = None
        # s223:mapsTo: CP of the containing equipment this (inner) CP stands for
        self.maps_to: Optional['ConnectionPoint'] = None
        # manual route of the mapsTo line (route_bends format, scene coordinates; None = automatic);
        # layout only, edited by dragging segments of the sheets.MapsToLink
        self.maps_to_bends: Optional[tuple] = None
        # s223:pairedConnectionPoint: inlet/outlet of the same flow path through the equipment
        # (e.g. heat exchanger); saved in both directions; edited in the Inspector via
        # relations.set_pairing_command (keeps both sides symmetric)
        self.paired_with: Optional['ConnectionPoint'] = None

        connectable.add_connection_point(connection_point=self)

    def __str__(self):
        return f"{self.__class__.__name__}(medium={self.medium}, pos_x={self.pos_x}, pos_y={self.pos_y})"

    @property
    def type_uri(self):
        return self._type_uri

    @type_uri.setter
    def type_uri(self, type_uri: rdflib.URIRef):
        if type_uri not in self.allowed_types:
            raise ValueError(f"Invalid connection point type: {type_uri}")
        self._type_uri = type_uri

    @property
    def medium(self) -> rdflib.URIRef:
        return self._medium

    @medium.setter
    def medium(self, medium: rdflib.URIRef):

        if not (isinstance(medium, rdflib.URIRef) or medium is None):
            raise ValueError(f"Medium must be an URIRef not {type(medium)}")

        self._medium = medium
        self.update_appearance()

    def set_relative_position(self, x: float, y: float):
        self.relative_x = max(0.0, min(1.0, x))
        self.relative_y = max(0.0, min(1.0, y))
        self.update_position()
        if self.connected_to:
            self.connected_to.update_path()
        for prop in self.properties:
            prop.refresh_leader()
        if isinstance(self.connectable, ConnectableItem):
            self.connectable.update()            # junction body follows its ports
        scene = self.scene()
        if scene is not None:
            if hasattr(scene, 'update_maps_to_links'):
                scene.update_maps_to_links()     # inner lines to this port / from this point
            if getattr(scene, 'pages', None) is not None:
                scene.pages.element_changed(self.connectable)   # ports of its proxies on other pages
            scene.update()                       # port on the interior sheet frame

    @property
    def pos_x(self):
        return self.connectable.width * self.relative_x

    @property
    def pos_y(self):
        return self.connectable.height * self.relative_y

    def update_position(self):
        self.setRect(
            self.pos_x - self.default_size,
            self.pos_y - self.default_size,
            self.default_size * 2,
            self.default_size * 2
        )

    _connected_to = None
    _role = None
    _painted = False            # True once the Qt item exists (setters may repaint)

    @property
    def connected_to(self):
        return self._connected_to

    @connected_to.setter
    def connected_to(self, connection):
        """Attach/detach a connection; the port color follows the role of its pipe/duct."""
        changed = connection is not self._connected_to
        self._connected_to = connection
        if changed and self._painted:
            self.update_appearance()

    @property
    def role(self):
        return self._role

    @role.setter
    def role(self, role):
        """s223:hasRole; Role-Supply/Return also sets the port color."""
        changed = role != self._role
        self._role = role
        if changed and self._painted:
            self.update_appearance()

    def port_color(self) -> tuple:
        """RGB of the port: role color if the port or its pipe/duct is Role-Supply/Return
        (water or air network, see library.role_color_library), else the medium color.
        A port joined by s223:mapsTo uses the role color of both ends (mapped_role_color)."""
        return self.mapped_role_color() or connection_color(self.medium, None)

    def mapped_partners(self) -> list:
        """Other end(s) of s223:mapsTo: the container port this one maps to, and the inner
        connection points that map to this one (from the scene's mapsTo line registry)."""
        scene = self.scene()
        target = getattr(self, 'maps_to', None)        # also called while __init__ runs
        partners = [target] if target is not None and target.scene() is scene else []
        links = scene.__dict__.get('_maps_to_links', {}) if scene is not None else {}
        partners += [cp for cp in links if cp.maps_to is self and cp.scene() is scene]
        return partners

    def mapped_role_color(self):
        """Role color shared by this port and its mapsTo partners (one physical point): the color if
        all ports with a role color agree, None if none has one or they contradict each other
        (same rule as Junction.junction_role_color)."""
        colors = {tuple(c) for c in [self.port_role_color()] + [p.port_role_color() for p in self.mapped_partners()]
                  if c is not None}
        return colors.pop() if len(colors) == 1 else None

    def port_role_color(self):
        """Role color of the port (own role first, else its pipe/duct's role), or None."""
        conn = self.connected_to if self.connected_to is not None and self.connected_to.scene() is not None \
            else None
        if conn is not None:
            conn_type = conn.type_uri
        else:
            conn_type = {'water': S223.Pipe, 'air': S223.Duct}.get(connection_network(self.medium, None))
        color = role_color(self.medium, conn_type, self.role)               # the port's own role first
        if color is None and conn is not None:
            color = role_color(conn.medium, conn.type_uri, getattr(conn, 'role', None))
        return color

    def update_appearance(self):
        color = QColor(*self.port_color())
        if self.brush().color() != color:
            self.setBrush(QBrush(color))
        self.update()
        owner = getattr(self, 'connectable', None)
        if owner is not None and getattr(owner, 'is_junction', False):
            owner.update()                       # junction color follows the media of its ports

    def paint(self, painter, option, widget=None):
        owner = self.connectable
        if self.connected_to is not None and getattr(owner, 'is_junction', False) \
                and not (option.state & (QStyle.State_MouseOver | QStyle.State_Selected)) \
                and not owner.isSelected():
            return      # a connected junction port is just where the pipe meets the node
        super().paint(painter, option, widget)

    def setSize(self, radius: float):
        self.setRect(
            self.pos_x - radius,
            self.pos_y - radius,
            radius * 2,
            radius * 2,
        )
        self.update()

    def set_highlighted(self, on: bool):
        """Enlarged port: hovered (only while free) or a valid target of a connection being drawn."""
        self.setSize(self.hover_size if on else self.default_size)

    def hoverEnterEvent(self, event):
        # a connected port cannot start another connection, so it does not grow
        self.set_highlighted(self.connected_to is None)
        self.setToolTip("Drag: connect / map to a port · Shift+drag: move this port · Ctrl+click: select")

    def hoverLeaveEvent(self, event):
        self.set_highlighted(False)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and event.modifiers() & Qt.ShiftModifier:
            # Shift+drag: move the port (snaps to the grid and to the border of its element)
            self._port_move_start = (self.relative_x, self.relative_y)
            self.setCursor(Qt.SizeAllCursor)
            event.accept()
        elif event.button() == Qt.LeftButton and not event.modifiers() == Qt.ControlModifier:
            scene_pos = self.mapToScene(event.pos())
            self.start_connection(scene_pos)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if getattr(self, '_port_move_start', None) is not None:
            self.set_relative_position(*snap_port_position(self.connectable, event.scenePos()))
            event.accept()
        elif self.temp_connection:
            scene_pos = self.mapToScene(event.pos())
            self.update_temp_connection(scene_pos)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and getattr(self, '_port_move_start', None) is not None:
            old, self._port_move_start = self._port_move_start, None
            self.unsetCursor()
            new = (self.relative_x, self.relative_y)
            if new != old and self.scene() is not None:
                push_command_to_scene(self.scene(), MovePortCommand(self, new, old))
            event.accept()
        elif event.button() == Qt.LeftButton and self.temp_connection:
            scene_pos = self.mapToScene(event.pos())
            target = self.find_connection_point_at(scene_pos)
            sheets = getattr(self.scene(), 'sheets', None)
            owner, port = sheets.port_at(scene_pos) if sheets is not None else (None, None)

            if port is not None:
                self.cancel_connection()
                self.map_to(port)
            elif target and target is not self:
                self.finalize_connection(target)
            else:
                domain_space = self.find_domain_space_at(scene_pos)
                if domain_space is not None:
                    self.connect_to_domain_space(domain_space, scene_pos)
                else:
                    self.cancel_connection()

            self.set_highlighted(self.isUnderMouse() and self.connected_to is None)
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def add_property(self, property_item: Property):
        """Add a property to this connection point."""
        if property_item not in self.properties:
            self.properties.append(property_item)

            if property_item.parentItem() != self:
                property_item.setParentItem(self)
            if self.scene() and not property_item.scene():
                self.scene().addItem(property_item)

        return property_item

    def remove_property(self, property_item: Property):
        """Remove a property from this connection point."""
        if property_item in self.properties:
            self.properties.remove(property_item)

            return True
        return False

    def update_properties(self):
        """Update positions of associated properties."""
        for prop in self.properties:
            prop.update_position()

    def start_connection(self, scene_pos):
        if not self.scene() or self.connected_to is not None:
            return

        self.temp_connection = QGraphicsLineItem()
        self.temp_connection.setPen(QPen(Qt.black, 2, Qt.DashLine))

        start_pos = self.mapToScene(QPointF(self.pos_x, self.pos_y))
        self.temp_connection.setLine(start_pos.x(), start_pos.y(), scene_pos.x(), scene_pos.y())

        self.scene().addItem(self.temp_connection)

    def update_temp_connection(self, scene_pos):
        if self.temp_connection:
            start_pos = self.mapToScene(QPointF(self.pos_x, self.pos_y))
            self.temp_connection.setLine(start_pos.x(), start_pos.y(), scene_pos.x(), scene_pos.y())
            self._drag_target = highlight_drag_target(self, scene_pos, getattr(self, '_drag_target', None))

    def can_connect_to(self, target: Optional['ConnectionPoint'], same_owner: bool = True) -> bool:
        """Would finalize_connection(target) create a connection? (both free, matching direction
        and media). same_owner=False also refuses ports of the same element (proxy ports)."""
        return (target is not None and target is not self
                and self.connected_to is None and target.connected_to is None
                and (same_owner or target.connectable is not self.connectable)
                and self._connection_is_possible(target))

    def find_connection_point_at(self, scene_pos):
        if not self.scene():
            return None

        items = self.scene().items(scene_pos)

        for item in items:
            if isinstance(item, ConnectionPoint) and item is not self:
                return item
            target = getattr(item, 'proxy_cp', None)       # port of a proxy on another page
            if target is not None and target is not self:
                return target

        return None

    def find_domain_space_at(self, scene_pos):
        """DomainSpace (or a proxy of one, app/scene/proxies.py) under scene_pos."""
        if not self.scene():
            return None
        for item in self.scene().items(scene_pos):
            if isinstance(item, DomainSpace) and item is not self.connectable:
                return item
            home = getattr(item, 'proxy_home', None)
            if isinstance(home, DomainSpace) and home is not self.connectable:
                return item
        return None

    def _page(self):
        pages = getattr(self.scene(), 'pages', None)
        return pages.page_of(self.connectable) if pages is not None else None

    def connect_to_domain_space(self, domain_space: 'DomainSpace', scene_pos: QPointF, source_pos=None, page=None):
        """
        Dropping a new connection on a DomainSpace creates a matching connection point on its
        nearest border (outlet -> inlet, inlet -> outlet, bidirectional -> bidirectional) and connects it.
        domain_space may be a proxy of a DomainSpace (pages); source_pos: where the drag started.
        """
        self.cancel_connection()
        if self.connected_to is not None or not self.scene():
            return
        counterpart = {
            S223.OutletConnectionPoint: S223.InletConnectionPoint,
            S223.InletConnectionPoint: S223.OutletConnectionPoint,
        }.get(self.type_uri, S223.BidirectionalConnectionPoint)

        rep = domain_space if getattr(domain_space, 'proxy_home', None) is not None else None
        if rep is not None:
            domain_space = rep.proxy_home
        if source_pos is None:
            source_pos = self.mapToScene(QPointF(self.pos_x, self.pos_y))
        scene = self.scene()
        new_point = ConnectionPoint(
            connectable=domain_space,
            medium=self.medium,
            type_uri=counterpart,
            position=domain_space.port_position_for(scene_pos, source_pos, rep=rep),
        )
        compound = CompoundCommand("Connect to DomainSpace")
        compound.add_command(AddConnectionPointCommand(connection_point=new_point))
        connection = Connection(source=self, target=new_point, type_uri=self._default_connection_type())
        connection.page = page if page is not None else self._page()
        compound.add_command(AddConnectionCommand(connection, scene))
        push_command_to_scene(scene, compound)

    def can_map_to(self, outer: 'ConnectionPoint') -> bool:
        """s223:mapsTo needs the same direction (inlet/outlet/bidirectional) and compatible media."""
        return (outer is not None and outer is not self and outer.connectable is not self.connectable
                and outer.type_uri == self.type_uri and media_compatible(outer.medium, self.medium))

    def map_to(self, outer: Optional['ConnectionPoint']) -> bool:
        """Set (or with None clear) s223:mapsTo as an undoable command."""
        scene = self.scene()
        if scene is None or (outer is not None and not self.can_map_to(outer)) or outer is self.maps_to:
            return False
        command = ChangeAttributeCommand([self], 'maps_to', outer, update_func=lambda cp: scene.update())
        if outer is not None and self.maps_to_bends is not None:
            # a manual route belongs to the old target port: the new line starts automatic
            compound = CompoundCommand("Map To")
            compound.add_command(ChangeAttributeCommand([self], 'maps_to_bends', None))
            compound.add_command(command)
            command = compound
        return bool(push_command_to_scene(scene, command))

    def _default_connection_type(self):
        try:
            return medium_library[self.medium].get('connection_type', S223.Pipe)
        except KeyError:
            return S223.Connection

    def _connection_is_possible(self, target_point):
        if not media_compatible(target_point.medium, self.medium):
            return False

        source_bidirectional = str(self.type_uri) == str(S223.BidirectionalConnectionPoint)
        target_bidirectional = str(target_point.type_uri) == str(S223.BidirectionalConnectionPoint)
        source_not_target = str(self.type_uri) != str(target_point.type_uri)

        if source_bidirectional and target_bidirectional:
            return True
        elif source_not_target and not (source_bidirectional or target_bidirectional):
            return True
        else:
            return False

    def finalize_connection(self, target_point, page=None):
        self.cancel_connection()

        if target_point.connected_to is not None or self.connected_to is not None:
            return
        if not self._connection_is_possible(target_point):
            return

        scene = self.scene()

        connection = Connection(
            source=self,
            target=target_point,
            type_uri=self._default_connection_type(),
        )
        connection.page = page if page is not None else self._page()

        command = AddConnectionCommand(connection, scene)

        push_command_to_scene(scene, command)

    def cancel_connection(self):
        self._drag_target = highlight_drag_target(self, None, getattr(self, '_drag_target', None))
        if self.temp_connection:
            self.scene().removeItem(self.temp_connection)
            self.temp_connection = None

    def remove(self, scene):
        if self.connected_to is not None:
            command = RemoveConnectionCommand(scene, self.connected_to)
            push_command_to_scene(scene, command)

        # Leave the owner's list too: otherwise a deleted port is still drawn on the owner's interior
        # sheet and still saved (s223:hasConnectionPoint). Undo re-adds it (RemoveItemCommand._undo ->
        # add_connection_point). Inner mapsTo references stay (soft references, restored by undo).
        owner = self.connectable
        if owner is not None and self in getattr(owner, 'connection_points', []):
            owner.connection_points.remove(self)

        scene.removeItem(self)


def highlight_drag_target(source: ConnectionPoint, scene_pos: Optional[QPointF], previous,
                          same_owner: bool = True):
    """
    While a connection is drawn from `source`, the mouse is grabbed by the source port, so other
    ports get no hover events. Enlarge the port item under scene_pos (ConnectionPoint or ProxyPort)
    if source can connect to it; shrink `previous`. scene_pos None only clears. Returns the new item.
    """
    target_item = None
    scene = source.scene()
    if scene is not None and scene_pos is not None:
        for item in scene.items(scene_pos):
            cp = item if isinstance(item, ConnectionPoint) else getattr(item, 'proxy_cp', None)
            if cp is None or cp is source or not hasattr(item, 'set_highlighted'):
                continue
            if source.can_connect_to(cp, same_owner=same_owner):
                target_item = item
            break
    if previous is not None and previous is not target_item:
        previous.set_highlighted(False)
    if target_item is not None and target_item is not previous:
        target_item.set_highlighted(True)
    return target_item


# imported last: these modules import this one (runtime use only, no import cycle at load time)
from open223Builder.app.scene.items.base import CanvasProperties, push_command_to_scene  # noqa: E402
from open223Builder.app.scene.items.connectable import ConnectableItem, DomainSpace  # noqa: E402
from open223Builder.app.scene.items.connection import Connection  # noqa: E402
from open223Builder.app.scene.items.property import Property  # noqa: E402
