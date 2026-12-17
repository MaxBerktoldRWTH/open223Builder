"""
Shared item helpers: symbol/port resolution, `Selection`, z-order constants, `CanvasProperties`,
`EdgeResizeMixin`.
"""
from __future__ import annotations

import re
from typing import Optional

import shiboken6
from PySide6.QtCore import QPointF, QRectF, QTimer, Qt

from open223Builder.app.scene.commands import Command, GeometryCommand, S223
from open223Builder.core.catalog import default_ports, load_catalog
from open223Builder.core.library import port_library, svg_library


def split_camel_case(name: str) -> str:
    """'FanCoilUnit' -> 'Fan Coil Unit'."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).replace("-", " ")


def resolve_svg(type_uri) -> Optional[str]:
    """Symbol of the class, or of its nearest superclass that has one (e.g. GaugePressureSensor)."""
    if type_uri in svg_library:
        return svg_library[type_uri]
    for ancestor in load_catalog().ancestors(type_uri):
        if ancestor in ('Equipment', 'Connectable'):
            break
        if S223[ancestor] in svg_library:
            return svg_library[S223[ancestor]]
    return None


def resolve_ports(type_uri) -> list:
    """
    Default connection points: hand-made port_library entry, else the connection points required
    by the 223P shapes of the class, else the port_library entry of the nearest superclass.
    """
    if type_uri in port_library:
        return port_library[type_uri]
    catalog = load_catalog()
    derived = default_ports(type_uri, catalog)
    if derived:
        return derived
    for ancestor in catalog.ancestors(type_uri):
        if ancestor in ('Equipment', 'Connectable'):
            break
        if S223[ancestor] in port_library:
            return port_library[S223[ancestor]]
    return []


def push_command_to_scene(scene, command: 'Command'):
    """Push `command` onto the scene's shared undo history; None if the scene has none.
    The only definition – `app.util` re-exports it."""
    if hasattr(scene, 'command_history'):
        return scene.command_history.push(command)
    return None


def call_later(method):
    """Run a bound method of a graphics item on the next event-loop turn, unless the item was
    deleted in the meantime (PySide6 deletes the C++ items with their scene)."""
    owner = getattr(method, '__self__', None)

    def run():
        if owner is None or shiboken6.isValid(owner):
            method()
    QTimer.singleShot(0, run)

class Selection(list):
    @property
    def last(self):
        return self[0] if len(self) > 0 else None

    @property
    def isEmpty(self) -> bool:
        return len(self) == 0

    @property
    def getConnectable(self) -> 'Selection':
        return Selection(item for item in self if isinstance(item, ConnectableItem))

    @property
    def getConnection(self) -> 'Selection':
        return Selection(item for item in self if isinstance(item, Connection))

    @property
    def getConnectionPoint(self) -> 'Selection':
        return Selection(item for item in self if isinstance(item, ConnectionPoint))

    @property
    def getSystem(self) -> 'Selection':
        return Selection(item for item in self if isinstance(item, SystemItem))

    @property
    def getPhysicalSpace(self) -> 'Selection':
        return Selection(item for item in self if isinstance(item, PhysicalSpace))

    @property
    def getDomainSpace(self) -> 'Selection':
        return Selection(item for item in self if isinstance(item, DomainSpace))

    @property
    def getProperty(self) -> 'Selection':
        return Selection(item for item in self if isinstance(item, Property))

    @property
    def onlyConnectable(self) -> bool:
        return all(isinstance(item, ConnectableItem) for item in self)

    @property
    def onlyConnection(self) -> bool:
        return all(isinstance(item, Connection) for item in self)

    @property
    def onlyConnectionPoint(self) -> bool:
        return all(isinstance(item, ConnectionPoint) for item in self)

    @property
    def onlyPhysicalSpace(self) -> bool:
        return all(isinstance(item, PhysicalSpace) for item in self)

    @property
    def onlyDomainSpace(self) -> bool:
        return all(isinstance(item, DomainSpace) for item in self)

    @property
    def onlyProperty(self) -> bool:
        return all(isinstance(item, Property) for item in self)


# Drawing order (back to front). Spaces, zones and system frames are always behind pipes/ducts
# and equipment; nested rooms get +0.04 per level (relations.refresh_z_order).
Z_PHYSICAL_SPACE = -4
Z_DOMAIN_SPACE = -3
Z_SYSTEM = -1.5
Z_ZONE = 2          # zone frames above pipes, below equipment
# mapsTo lines 0.5 (sheets.MapsToLink), connections 1, equipment 3 (its connection points and
# property tags are children and stay on top of it). Pipes end at the edge of a port circle, so
# ports of domain spaces (which lie below the pipes) stay visible; at junctions they run to the
# center of the node (Connection._drawn_points).


class CanvasProperties:
    width: int = 3000
    height: int = 2000
    grid_size: int = 25
    frame_width = 2
    frame_color = Qt.black
    enable_grid: bool = True     # snap to grid
    show_grid: bool = True       # draw the grid (app/canvas_settings.paint_canvas)

    @classmethod
    def snap_to_grid(cls, point: QPointF):
        if not cls.enable_grid or cls.grid_size <= 0:
            return point

        # Directly snap the coordinates of the input point
        snapped_x = round(point.x() / cls.grid_size) * cls.grid_size
        snapped_y = round(point.y() / cls.grid_size) * cls.grid_size

        return QPointF(snapped_x, snapped_y)


class EdgeResizeMixin:
    """
    Resize by dragging the border or a corner of the item (no handle needed).
    Edges snap to the grid; the change is one undoable GeometryCommand.
    Expects: self.width, self.height, self.MIN_SIZE, self.resizing.
    """
    EDGE_MARGIN = 6

    _EDGE_CURSORS = {
        't': Qt.SizeVerCursor, 'b': Qt.SizeVerCursor,
        'l': Qt.SizeHorCursor, 'r': Qt.SizeHorCursor,
        'tl': Qt.SizeFDiagCursor, 'br': Qt.SizeFDiagCursor,
        'tr': Qt.SizeBDiagCursor, 'bl': Qt.SizeBDiagCursor,
    }

    def _edges_at(self, pos: QPointF) -> str:
        m = self.EDGE_MARGIN
        if not QRectF(-m, -m, self.width + 2 * m, self.height + 2 * m).contains(pos):
            return ''
        edges = ''
        if abs(pos.y()) <= m:
            edges += 't'
        elif abs(pos.y() - self.height) <= m:
            edges += 'b'
        if abs(pos.x()) <= m:
            edges += 'l'
        elif abs(pos.x() - self.width) <= m:
            edges += 'r'
        return edges

    def set_geometry(self, pos: QPointF, width: float, height: float):
        was_resizing = self.resizing
        self.resizing = True  # bypass position snapping in itemChange
        self.prepareGeometryChange()
        self.width = width
        self.height = height
        self.setPos(pos)
        self.resizing = was_resizing
        if hasattr(self, 'setTransformOriginPoint'):
            self.setTransformOriginPoint(width / 2, height / 2)
        if hasattr(self, 'update_connection_points'):
            self.update_connection_points()
        self.update()

    def _resize_hover(self, event):
        cursor = self._EDGE_CURSORS.get(self._edges_at(event.pos()))
        if cursor is not None:
            self.setCursor(cursor)
        else:
            self.unsetCursor()

    def _resize_press(self, event) -> bool:
        if event.button() != Qt.LeftButton:
            return False
        edges = self._edges_at(event.pos())
        if not edges:
            return False
        self.resizing = True
        self._resize_edges = edges
        self._resize_start = (QPointF(self.pos()), self.width, self.height)
        if not self.isSelected():
            if self.scene():
                self.scene().clearSelection()
            self.setSelected(True)
        event.accept()
        return True

    def _resize_move(self, event) -> bool:
        if not self.resizing:
            return False
        # use the scene position: item coordinates shift while the left/top edge moves
        parent = self.parentItem()
        p = parent.mapFromScene(event.scenePos()) if parent is not None else event.scenePos()
        p = CanvasProperties.snap_to_grid(p)
        pos0, w0, h0 = self._resize_start
        left, top, right, bottom = pos0.x(), pos0.y(), pos0.x() + w0, pos0.y() + h0
        edges, min_size = self._resize_edges, self.MIN_SIZE
        if 'l' in edges:
            left = min(p.x(), right - min_size)
        if 'r' in edges:
            right = max(p.x(), left + min_size)
        if 't' in edges:
            top = min(p.y(), bottom - min_size)
        if 'b' in edges:
            bottom = max(p.y(), top + min_size)
        self.set_geometry(QPointF(left, top), right - left, bottom - top)
        event.accept()
        return True

    def _resize_release(self, event) -> bool:
        if not self.resizing or event.button() != Qt.LeftButton:
            return False
        self.resizing = False
        old = self._resize_start
        new = (QPointF(self.pos()), self.width, self.height)
        if (old[0] != new[0] or old[1] != new[1] or old[2] != new[2]) and self.scene():
            push_command_to_scene(self.scene(), GeometryCommand(self, old, new))
        event.accept()
        return True


# imported last: these modules import this one (runtime use only, no import cycle at load time)
from open223Builder.app.scene.items.connectable import ConnectableItem, DomainSpace  # noqa: E402
from open223Builder.app.scene.items.connection import Connection  # noqa: E402
from open223Builder.app.scene.items.groups import SystemItem  # noqa: E402
from open223Builder.app.scene.items.ports import ConnectionPoint  # noqa: E402
from open223Builder.app.scene.items.property import Property  # noqa: E402
from open223Builder.app.scene.items.spaces import PhysicalSpace  # noqa: E402
