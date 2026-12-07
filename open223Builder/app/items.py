import math
import re
import rdflib

from typing import List, Optional, Tuple

import shiboken6
from PySide6.QtCore import QLineF

from PySide6.QtSvgWidgets import QGraphicsSvgItem
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QGraphicsItem, QGraphicsEllipseItem, QGraphicsPathItem, QGraphicsView, QGraphicsLineItem, QStyle
)

from PySide6.QtGui import QPen, QBrush, QColor, QPainter, QPainterPath, QPainterPathStroker, QFont, QPolygonF
from open223Builder.ontology import polygon as polygon_util

from open223Builder.ontology.namespaces import (
    BLDG, short_uuid, to_label,
)

from open223Builder.library import (
    port_library, svg_library, medium_library, connection_library, domain_styles, NO_DOMAIN_STYLE,
    connection_color, role_color, connection_network,
)

from open223Builder.ontology.media import media_compatible, more_specific_medium
from open223Builder.ontology.catalog import load_catalog, default_ports
from open223Builder.ontology.brick import ExternalReference
from open223Builder.app.commands import *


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


class SpaceQuantity:
    """
    Model-only s223:QuantifiableProperty with a value on a PhysicalSpace (e.g. net floor area from
    IFC). Not drawn on the canvas; listed in the property panel.
    """

    def __init__(self, label: str, value: float, unit=None, quantity_kind=None, inst_uri=None):
        self.inst_uri = inst_uri if inst_uri else BLDG[short_uuid()]
        self.label = label
        self.value = float(value)
        self.unit = unit
        self.quantity_kind = quantity_kind

    def copy(self, new_uri: bool = True) -> 'SpaceQuantity':
        return SpaceQuantity(self.label, self.value, self.unit, self.quantity_kind,
                             None if new_uri else self.inst_uri)

    def text(self) -> str:
        unit = str(self.unit).rsplit('/', 1)[-1] if self.unit else ""
        unit = {"M2": "m²", "M3": "m³", "M": "m"}.get(unit, unit)
        return f"{self.label}: {self.value:g} {unit}".strip()


class PhysicalSpace(EdgeResizeMixin, QGraphicsItem):
    HANDLE_SIZE = 10
    MIN_SIZE = 50
    PADDING = 10
    COLOR = QColor(240, 240, 240)
    COLOR_ALPHA = 150
    COLOR_SELECTED = QColor(200, 200, 220)
    COLOR_BORDER = Qt.black

    def __init__(self, inst_uri: rdflib.URIRef = None, type_uri: rdflib.URIRef = None):
        super().__init__()

        self.type_uri = type_uri or S223.PhysicalSpace
        self.inst_uri = inst_uri if inst_uri else BLDG[short_uuid()]
        self.label: str = to_label(self.inst_uri)
        self.comment: str = str()
        self.enclosed_domain_spaces: set = set()
        self.contained_items: set[Union['PhysicalSpace', 'ConnectableItem']] = set()
        # no `role`: 223P has no s223:hasRole for PhysicalSpace
        # origin in an IFC model (ontology.ifc.IfcReference) and model-only quantities
        self.ifc_reference = None
        self.quantities: List[SpaceQuantity] = []

        self.width = 200
        self.height = 150
        # plan polygon as fractions (0..1) of width/height; None = plain rectangle (visu:outline)
        self.outline: Optional[List[Tuple[float, float]]] = None
        self._vertex_drag = None      # (index, start state, absolute scene points) while dragging

        self.initial_position = None
        self.resizing = False
        self.resize_handle_corner = Qt.BottomRightCorner
        self.resize_start_pos = None
        self.resize_start_rect = None

        self._setup()

    def _setup(self):
        self.setFlags(
            QGraphicsItem.ItemIsMovable |
            QGraphicsItem.ItemIsSelectable |
            QGraphicsItem.ItemSendsGeometryChanges
        )
        self.setZValue(Z_PHYSICAL_SPACE)
        self.setAcceptHoverEvents(True)

    def get_handle_rect(self) -> QRectF:
        """Calculate the rectangle for the resize handle."""
        handle_x = self.width - self.HANDLE_SIZE - self.PADDING / 2
        handle_y = self.height - self.HANDLE_SIZE - self.PADDING / 2
        return QRectF(handle_x, handle_y, self.HANDLE_SIZE, self.HANDLE_SIZE)

    def encloses_domain_space(self, domain_space: 'ConnectableItem') -> bool:
        if isinstance(domain_space, DomainSpace):
            self.enclosed_domain_spaces.add(domain_space.inst_uri)
            self.update()
            return True
        return False

    def remove_enclosed_domain_space(self, domain_space: 'ConnectableItem') -> bool:
        if domain_space.inst_uri in self.enclosed_domain_spaces:
            self.enclosed_domain_spaces.remove(domain_space.inst_uri)
            self.update()
            return True
        return False

    def add_item(self, item: 'PhysicalSpace') -> bool:
        """s223:contains another PhysicalSpace. Only the relation; both stay independent on the canvas."""
        if not isinstance(item, PhysicalSpace) or item is self:
            print(f"Error: PhysicalSpace '{self.label}' cannot contain item of type {type(item)}.")
            return False
        if item in self.contained_items:
            return False
        self.contained_items.add(item)
        self.update()
        return True

    def remove_item(self, item: 'PhysicalSpace') -> bool:
        if item in self.contained_items:
            self.contained_items.remove(item)
            self.update()
            return True
        return False

    def paint(self, painter: QPainter, option, widget=None):

        rect = QRectF(0, 0, self.width, self.height)

        pen_color = self.COLOR_BORDER
        pen_width = 1
        fill_color = QColor(self.COLOR)
        fill_color.setAlpha(self.COLOR_ALPHA)

        if self.isSelected():
            pen_color = self.COLOR_SELECTED
            pen_width = 2

            fill_color = QColor(self.COLOR_SELECTED)
            fill_color.setAlpha(self.COLOR_ALPHA + 20)

        pen = QPen(pen_color, pen_width)
        painter.setPen(pen)
        painter.setBrush(QBrush(fill_color))
        if self.outline:
            painter.drawPolygon(self.local_polygon())
            if self.isSelected():
                self._paint_vertex_handles(painter)
        else:
            painter.drawRect(rect)

        parts = []
        if self.contained_items:
            parts.append(f"contains {len(self.contained_items)}")
        if self.enclosed_domain_spaces:
            parts.append(f"encloses {len(self.enclosed_domain_spaces)}")
        info_text = " · ".join(parts)
        if info_text:
            info_font = QFont()
            info_font.setPixelSize(11)
            painter.setFont(info_font)

            painter.setPen(Qt.black)

            bl = self._label_anchor(bottom=True)
            text_rect = QRectF(bl.x() + self.PADDING / 2 + 5,
                               bl.y() - self.PADDING / 2 - 20,
                               rect.right() - bl.x() - self.PADDING - 10, 15)
            painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignBottom, info_text.strip())

        # room name in the top-left corner
        name_font = QFont()
        name_font.setPixelSize(12)
        name_font.setBold(True)
        painter.setFont(name_font)
        painter.setPen(QColor(60, 60, 60))
        name = self.label or "Physical Space"
        if self.type_uri != S223.PhysicalSpace:
            name += f"  ({str(self.type_uri).split('#')[-1]})"
        tl = self._label_anchor()
        avail = max(20.0, rect.right() - tl.x() - 12)
        painter.drawText(QRectF(tl.x() + 6, tl.y() + 3, avail, 16),
                         Qt.AlignLeft | Qt.AlignVCenter,
                         painter.fontMetrics().elidedText(name, Qt.ElideRight, int(avail)))

    # --- polygon outline -----------------------------------------------------------------------
    VERTEX_HANDLE = 4          # half size of a vertex handle (item px)
    VERTEX_HIT = 7             # pick distance for vertices / edges (item px)

    def local_points(self) -> List[QPointF]:
        """Vertices in item coordinates (the box corners for a plain rectangle)."""
        fr = self.outline or [(0, 0), (1, 0), (1, 1), (0, 1)]
        return [QPointF(fx * self.width, fy * self.height) for fx, fy in fr]

    def local_polygon(self) -> QPolygonF:
        return QPolygonF(self.local_points())

    def scene_polygon(self) -> QPolygonF:
        return self.mapToScene(self.local_polygon())

    def contains_scene_rect(self, rect: QRectF) -> bool:
        """True if `rect` lies inside the room (its polygon, else its box)."""
        if not self.sceneBoundingRect().contains(rect):
            return False
        if not self.outline:
            return True
        path = QPainterPath()
        path.addPolygon(self.scene_polygon())
        path.closeSubpath()
        return path.contains(rect)

    def _label_anchor(self, bottom=False) -> QPointF:
        """Top-left (or bottom-left) vertex: where name / info text are drawn."""
        if not self.outline:
            return QPointF(0, self.height if bottom else 0)
        pts = self.local_points()
        if bottom:
            return min(pts, key=lambda p: (-round(p.y(), 3), p.x()))
        return min(pts, key=lambda p: (round(p.y(), 3), p.x()))

    def _paint_vertex_handles(self, painter: QPainter):
        s = self.VERTEX_HANDLE
        painter.setPen(QPen(QColor(60, 60, 140), 1))
        painter.setBrush(QBrush(Qt.white))
        for p in self.local_points():
            painter.drawRect(QRectF(p.x() - s, p.y() - s, 2 * s, 2 * s))

    def outline_state(self):
        return (QPointF(self.pos()), self.width, self.height,
                list(self.outline) if self.outline else None)

    def set_outline_state(self, pos: QPointF, width: float, height: float, outline):
        self.prepareGeometryChange()
        self.outline = list(outline) if outline else None
        self.set_geometry(pos, width, height)

    def state_from_scene_points(self, points) -> tuple:
        """Outline state for absolute scene vertices (bounding box + fractions; never None, so an
        edited rectangle stays editable as a polygon)."""
        pts = [(p.x(), p.y()) for p in points]
        x0, y0, x1, y1 = polygon_util.bounds(pts)
        w, h = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
        return (QPointF(x0, y0), x1 - x0, y1 - y0, [((x - x0) / w, (y - y0) / h) for x, y in pts])

    def vertex_at(self, pos: QPointF) -> int:
        """Index of the vertex near the item position `pos`, else -1 (polygons only)."""
        if not self.outline:
            return -1
        for i, p in enumerate(self.local_points()):
            if abs(p.x() - pos.x()) <= self.VERTEX_HIT and abs(p.y() - pos.y()) <= self.VERTEX_HIT:
                return i
        return -1

    def edge_at(self, pos: QPointF) -> int:
        """Index i of the edge (vertex i -> i+1) near `pos`, else -1 (polygons only)."""
        if not self.outline:
            return -1
        pts = self.local_points()
        best, best_d = -1, self.VERTEX_HIT
        for i in range(len(pts)):
            a, b = pts[i], pts[(i + 1) % len(pts)]
            dx, dy = b.x() - a.x(), b.y() - a.y()
            length2 = dx * dx + dy * dy
            if length2 == 0:
                continue
            t = max(0.0, min(1.0, ((pos.x() - a.x()) * dx + (pos.y() - a.y()) * dy) / length2))
            d = math.hypot(a.x() + t * dx - pos.x(), a.y() + t * dy - pos.y())
            if d <= best_d:
                best, best_d = i, d
        return best

    def convert_to_polygon_command(self):
        """Command: plain rectangle -> editable 4-vertex polygon (None if already a polygon)."""
        if self.outline:
            return None
        new = (QPointF(self.pos()), self.width, self.height, [(0, 0), (1, 0), (1, 1), (0, 1)])
        return OutlineCommand(self, self.outline_state(), new, "Convert Room to Polygon")

    def reset_to_rectangle_command(self):
        """Command: polygon -> its bounding box (None if already a rectangle)."""
        if not self.outline:
            return None
        new = (QPointF(self.pos()), self.width, self.height, None)
        return OutlineCommand(self, self.outline_state(), new, "Reset Room to Rectangle")

    def insert_vertex_command(self, scene_pos: QPointF, edge: int = None):
        """Command: new vertex on edge `edge` (default: nearest edge) at the grid-snapped point."""
        local = self.mapFromScene(scene_pos)
        edge = self.edge_at(local) if edge is None else edge
        if edge < 0:
            return None
        pts = [self.mapToScene(p) for p in self.local_points()]
        pts.insert(edge + 1, CanvasProperties.snap_to_grid(scene_pos))
        return OutlineCommand(self, self.outline_state(), self.state_from_scene_points(pts), "Add Room Vertex")

    def remove_vertex_command(self, index: int):
        """Command: delete vertex `index` (a polygon keeps at least 3 vertices)."""
        if not self.outline or len(self.outline) <= 3 or not 0 <= index < len(self.outline):
            return None
        pts = [self.mapToScene(p) for p in self.local_points()]
        del pts[index]
        return OutlineCommand(self, self.outline_state(), self.state_from_scene_points(pts), "Remove Room Vertex")

    def _vertex_press(self, event) -> bool:
        if event.button() != Qt.LeftButton or not self.isSelected():
            return False
        index = self.vertex_at(event.pos())
        if index < 0:
            return False
        if event.modifiers() & Qt.ControlModifier:          # Ctrl+click: delete the vertex
            cmd = self.remove_vertex_command(index)
            if cmd is not None and self.scene():
                push_command_to_scene(self.scene(), cmd)
            event.accept()
            return True
        self.resizing = True                                 # keeps the canvas from recording a move
        self._vertex_drag = (index, self.outline_state(), [self.mapToScene(p) for p in self.local_points()])
        event.accept()
        return True

    def _vertex_move(self, event) -> bool:
        if self._vertex_drag is None:
            return False
        index, _start, pts = self._vertex_drag
        pts = list(pts)
        pts[index] = CanvasProperties.snap_to_grid(event.scenePos())
        self.set_outline_state(*self.state_from_scene_points(pts))
        event.accept()
        return True

    def _vertex_release(self, event) -> bool:
        if self._vertex_drag is None:
            return False
        _index, start, _pts = self._vertex_drag
        self._vertex_drag = None
        self.resizing = False
        new = self.outline_state()
        if (start[0], start[1], start[2], start[3]) != (new[0], new[1], new[2], new[3]) and self.scene():
            push_command_to_scene(self.scene(), OutlineCommand(self, start, new, "Move Room Vertex"))
        event.accept()
        return True

    def mouseDoubleClickEvent(self, event):
        """Double click on an edge of a selected polygon adds a vertex there."""
        if event.button() == Qt.LeftButton and self.isSelected() and self.outline \
                and self.vertex_at(event.pos()) < 0:
            cmd = self.insert_vertex_command(event.scenePos())
            if cmd is not None and self.scene():
                push_command_to_scene(self.scene(), cmd)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def boundingRect(self) -> QRectF:
        s = self.VERTEX_HANDLE + 1 if self.outline else 0
        return QRectF(-s, -s, self.width + 2 * s, self.height + 2 * s)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        m = self.EDGE_MARGIN
        if not self.outline:
            path.addRect(QRectF(-m, -m, self.width + 2 * m, self.height + 2 * m))
            return path
        # polygon: the inside plus a margin along the outline (vertices and edges can be grabbed)
        path.addPolygon(self.local_polygon())
        path.closeSubpath()
        stroker = QPainterPathStroker()
        stroker.setWidth(2 * max(m, self.VERTEX_HIT))
        return path.united(stroker.createStroke(path)).simplified()

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionChange and self.scene() and not self.resizing:
            if CanvasProperties.enable_grid:
                return CanvasProperties.snap_to_grid(value)
            return value
        elif change == QGraphicsItem.ItemPositionHasChanged:

            pass
        elif change == QGraphicsItem.ItemParentHasChanged:

            pass

        return super().itemChange(change, value)

    def mousePressEvent(self, event):
        if self._vertex_press(event):
            return
        if self._resize_press(event):
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._vertex_move(event):
            return
        if self._resize_move(event):
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._vertex_release(event):
            return
        if self._resize_release(event):
            return
        super().mouseReleaseEvent(event)

    def hoverMoveEvent(self, event):
        if self.isSelected() and self.vertex_at(event.pos()) >= 0:
            self.setCursor(Qt.CrossCursor)
        elif self.isSelected() and self.edge_at(event.pos()) >= 0:
            self.setCursor(Qt.PointingHandCursor)
        else:
            self._resize_hover(event)
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event):
        self.unsetCursor()
        super().hoverLeaveEvent(event)

    def remove(self, scene):
        # Relations (contains/encloses) are kept on the objects: they only count for items that are
        # in the scene, so undoing the deletion restores them automatically.
        if self.scene():
            scene.removeItem(self)


def leader_pen() -> QPen:
    """Leader line from a property tag to what it describes (same everywhere)."""
    return QPen(QColor(40, 40, 40), 1.6, Qt.SolidLine, Qt.FlatCap)


class PropertyLeader(QGraphicsItem):
    """
    Leader line of a property of equipment / a connection point. Child of the equipment with
    ItemStacksBehindParent, so the symbol covers the line (the tag itself stays on top). For
    domain spaces it is drawn above the space's fill. Draws nothing while its property is not
    in the scene (deleted / undone). Properties of pipes/ducts draw their leader themselves.
    """

    def __init__(self, prop: 'Property', owner: 'ConnectableItem'):
        super().__init__(owner)
        self.prop = prop
        self.setFlag(QGraphicsItem.ItemStacksBehindParent, not isinstance(owner, DomainSpace))
        self.setZValue(-100)        # below the tags (z -10) and ports among the owner's children
        self.setAcceptedMouseButtons(Qt.NoButton)
        self._line = QLineF()

    def _active(self) -> bool:
        prop = self.prop
        return (prop.scene() is not None and prop.scene() is self.scene() and prop.isVisible()
                and prop.parent_item is not None)

    def refresh(self):
        self.prepareGeometryChange()
        if not self._active():
            self._line = QLineF()
        else:
            start = self.mapFromScene(self.prop.scenePos())
            end = self.mapFromScene(self.prop.parent_anchor_scene())
            self._line = QLineF(start, end)
        self.update()

    def boundingRect(self) -> QRectF:
        if self._line.isNull():
            return QRectF()
        return QRectF(self._line.p1(), self._line.p2()).normalized().adjusted(-2, -2, 2, 2)

    def paint(self, painter, option, widget=None):
        if self._line.isNull() or not self._active():
            return
        painter.setPen(leader_pen())
        painter.drawLine(self._line)


class Property(QGraphicsItem):
    """A property (datapoint) of equipment, a domain space, a connection point or a connection."""

    default_size = 10
    hover_size = 12
    offset_scale = 15

    allowed_types = [
        S223.Property, S223.ObservableProperty, S223.ActuatableProperty,
        S223.EnumerableProperty, S223.QuantifiableProperty,
        S223.QuantifiableObservableProperty, S223.QuantifiableActuatableProperty,
        S223.EnumeratedObservableProperty, S223.EnumeratedActuatableProperty,
    ]

    @classmethod
    def new(cls, parent, prop_data) -> 'Property':

        property = Property(
            parent_item=parent,
            property_type=prop_data['property_type'],
            identifier=prop_data['identifier'],
            inst_uri=prop_data.get('inst_uri'),     # e.g. the IRI of an imported point
        )

        try:
            pos = QPointF(prop_data['position_x'], prop_data['position_y'])
        except KeyError:
            raise KeyError(prop_data)
        if isinstance(parent, Connection):
            # position_x/y = offset from the anchor point on the route
            parent.place_property(property, prop_data.get('anchor_t', 0.5),
                                  pos if (pos.x() or pos.y()) else None)
        else:
            property.setPos(pos)

        property.label = prop_data.get('label') or ""
        property.comment = prop_data.get('comment') or ""
        property.aspect = prop_data.get('aspect')
        property.enumeration_kind = prop_data.get('enumeration_kind')
        ref = prop_data.get('external_reference')
        if isinstance(ref, ExternalReference):
            ref = ref.copy()
            if not prop_data.get('inst_uri'):
                ref.node = None     # a pasted copy must not share the reference node of the original
        property.external_reference = ref
        property.internal_reference = prop_data.get('internal_reference')
        property.delta_quantity = bool(prop_data.get('delta_quantity'))
        property.brick_class = prop_data.get('brick_class')

        property.unit = prop_data.get('unit')
        property.quantity_kind = prop_data.get('quantity_kind')

        property.value = prop_data.get('value', "")
        property.medium = prop_data.get('medium')
        property.template_ref = str(prop_data.get('template_ref') or "")

        return property

    def __init__(self,

                 parent_item: Union['ConnectableItem', 'ConnectionPoint', 'Connection'],
                 property_type: rdflib.URIRef = None,
                 inst_uri: rdflib.URIRef = None,
                 identifier: str = "P",
                 unit: Optional[rdflib.URIRef] = None,
                 quantity_kind: Optional[rdflib.URIRef] = None,
                 ):
        super().__init__(parent=parent_item)

        if property_type and property_type not in self.allowed_types:
            print(f"Warning: Property type {property_type} not in allowed list. Defaulting to s223:Property.")
            property_type = S223.Property

        self.parent_item = parent_item
        self._property_type = property_type or S223.Property
        self.inst_uri = inst_uri if inst_uri else BLDG[short_uuid()]
        self._label: str = str()
        self._comment: str = str()

        self._aspect = None
        # s223:hasEnumerationKind (EnumerableProperty, e.g. s223:Binary-OnOff); load/save only, no widget yet
        self.enumeration_kind: Optional[rdflib.URIRef] = None
        self._external_reference: Optional[ExternalReference] = None
        self._brick_class: Optional[rdflib.URIRef] = None
        self._internal_reference: Optional[rdflib.URIRef] = None
        # qudt:isDeltaQuantity true: the value is a difference (differential sensor with
        # s223:hasReferenceLocation); only written for quantifiable properties
        self.delta_quantity: bool = False
        self._value = str()
        self._medium = None
        # origin in a datapoint template, e.g. "AGG_PPE_E1_AMEV1/HZV.MOT.SB~01" (ontology/bactwin.py)
        self.template_ref: str = ""

        self._unit: Optional[rdflib.URIRef] = unit
        self._quantity_kind: Optional[rdflib.URIRef] = quantity_kind

        self._identifier = identifier if identifier else str()

        # only for properties of a Connection: position along the route (0..1) and its last point
        self.anchor_t: float = 0.5
        self._anchor_cache: Optional[QPointF] = None
        self._anchor_drag = None

        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setFlag(QGraphicsItem.ItemIsMovable)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges)
        self.setZValue(-10)
        self.setAcceptHoverEvents(True)

        parent_item.add_property(self)

        self.initial_position: QPointF = QPointF(0, 0)
        # leader line behind the equipment (not for pipes/ducts, see paint)
        owner = parent_item.connectable if isinstance(parent_item, ConnectionPoint) else parent_item
        self.leader = PropertyLeader(self, owner) if isinstance(owner, ConnectableItem) else None

    @property
    def property_type(self):
        return self._property_type

    @property_type.setter
    def property_type(self, value):
        if value in self.allowed_types:
            self._property_type = value
        else:
            print(f"Warning: Invalid property type {value}. Keeping {self._property_type}.")

    @property
    def label(self):
        return self._label

    @label.setter
    def label(self, value):
        self._label = str(value)

    @property
    def comment(self):
        return self._comment

    @comment.setter
    def comment(self, value):
        self._comment = str(value)

    @property
    def aspect(self):
        return self._aspect

    @aspect.setter
    def aspect(self, value):
        self._aspect = value

    @property
    def external_reference(self) -> Optional[ExternalReference]:
        """Structured reference (ontology.brick.ExternalReference) or None."""
        return self._external_reference

    @external_reference.setter
    def external_reference(self, value):
        # plain strings (older files, old dialogs) become a BACnet reference with that object name
        if isinstance(value, str):
            value = ExternalReference(protocol="bacnet", object_name=value) if value.strip() else None
        if value is not None and value.is_empty():
            value = None
        self._external_reference = value

    @property
    def brick_class(self) -> Optional[rdflib.URIRef]:
        """Brick point class, stored as an additional rdf:type of the property."""
        return self._brick_class

    @brick_class.setter
    def brick_class(self, value):
        self._brick_class = rdflib.URIRef(value) if value else None

    @property
    def internal_reference(self) -> Optional[rdflib.URIRef]:
        """s223:hasInternalReference: IRI of another Property (soft reference) or None."""
        return self._internal_reference

    @internal_reference.setter
    def internal_reference(self, value):
        # only IRIs are valid (223P: sh:class s223:Property); free text from older files is
        # migrated by load_from_turtle before it gets here
        if isinstance(value, rdflib.Literal):
            value = None
        self._internal_reference = rdflib.URIRef(value) if value else None

    @property
    def value(self):
        return self._value

    @value.setter
    def value(self, value):
        self._value = "" if value is None else str(value)

    @property
    def medium(self):
        return self._medium

    @medium.setter
    def medium(self, value):
        self._medium = value

    @property
    def identifier(self):
        return self._identifier

    @identifier.setter
    def identifier(self, value):
        self._identifier = str(value)[:1] if value else "P"
        self.update()

    @property
    def unit(self) -> Optional[rdflib.URIRef]:
        return self._unit

    @unit.setter
    def unit(self, value: Optional[rdflib.URIRef]):
        if value is None or isinstance(value, rdflib.URIRef):
            self._unit = value
        else:
            print(f"Warning: Invalid type for unit: {type(value)}. Expected URIRef or None.")

    @property
    def quantity_kind(self) -> Optional[rdflib.URIRef]:
        return self._quantity_kind

    @quantity_kind.setter
    def quantity_kind(self, value: Optional[rdflib.URIRef]):
        if value is None or isinstance(value, rdflib.URIRef):
            self._quantity_kind = value
        else:
            print(f"Warning: Invalid type for quantity_kind: {type(value)}. Expected URIRef or None.")

    def boundingRect(self):
        adjust = (self.hover_size - self.default_size) / 2
        return QRectF(-self.default_size / 2 - adjust, -self.default_size / 2 - adjust,
                      self.default_size + 2 * adjust, self.default_size + 2 * adjust)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addEllipse(QRectF(-self.default_size / 2, -self.default_size / 2,
                               self.default_size, self.default_size))
        return path

    def parent_anchor_scene(self) -> QPointF:
        """Scene point the leader goes to: center of the equipment / connection point, or the anchor on a pipe."""
        parent = self.parent_item
        if isinstance(parent, Connection):
            return parent.mapToScene(parent.anchor_point(self.anchor_t))
        if isinstance(parent, ConnectionPoint):
            return parent.mapToScene(parent.rect().center())
        return parent.mapToScene(parent.boundingRect().center())

    def refresh_leader(self):
        if getattr(self, 'leader', None) is not None:
            self.leader.refresh()

    def paint(self, painter, option, widget):

        if isinstance(self.parent_item, Connection):
            # leader on a pipe/duct: drawn by the tag, with a small dot at the anchor
            anchor = self.mapFromScene(self.parent_anchor_scene())
            painter.setPen(leader_pen())
            painter.drawLine(QPointF(0, 0), anchor)
            painter.setPen(QPen(Qt.black, 1))
            painter.setBrush(QBrush(Qt.white))
            painter.drawEllipse(anchor, 2.5, 2.5)

        current_size = self.hover_size if option.state & QStyle.State_MouseOver else self.default_size
        ellipse_rect = QRectF(-current_size / 2, -current_size / 2, current_size, current_size)

        if self.isSelected():
            painter.setPen(QPen(Qt.black, 1.5))
            painter.setBrush(QBrush(Qt.lightGray))
        else:
            painter.setPen(QPen(Qt.black, 1))
            painter.setBrush(QBrush(Qt.white))
        painter.drawEllipse(ellipse_rect)

        font = painter.font()
        font.setPixelSize(max(1, int(current_size * 0.8)))
        painter.setFont(font)
        painter.setPen(Qt.black)
        # tags are children of the (possibly rotated) equipment: keep the letter upright
        t = self.sceneTransform()
        angle = math.degrees(math.atan2(t.m12(), t.m11()))
        if abs(angle) > 0.01:
            painter.save()
            painter.rotate(-angle)
            painter.drawText(ellipse_rect, Qt.AlignCenter, self.identifier)
            painter.restore()
        else:
            painter.drawText(ellipse_rect, Qt.AlignCenter, self.identifier)

    def itemChange(self, change, value):

        if change == QGraphicsItem.ItemPositionChange and isinstance(self.parent_item, Connection) \
                and self.parent_item.has_leaders and getattr(self.parent_item, '_points', None):
            # on a pipe/duct: leader at 90° to the line, length in grid steps (max LEADER_MAX)
            return self.parent_item.leader_position(self, value)

        if change == QGraphicsItem.ItemPositionChange and self.scene() and self.parent_item:
            if CanvasProperties.enable_grid:
                proposed_scene_center_pos = self.parent_item.mapToScene(value)
                snapped_scene_center_pos = CanvasProperties.snap_to_grid(proposed_scene_center_pos)
                corrected_parent_pos = self.parent_item.mapFromScene(snapped_scene_center_pos)
                return corrected_parent_pos
            else:
                return value

        elif change in (QGraphicsItem.ItemPositionHasChanged, QGraphicsItem.ItemSceneHasChanged,
                        QGraphicsItem.ItemVisibleHasChanged):
            self.refresh_leader()

        return super().itemChange(change, value)

    def mousePressEvent(self, event):

        if event.button() == Qt.LeftButton and event.modifiers() & Qt.ShiftModifier \
                and isinstance(self.parent_item, Connection):
            # Shift+drag: slide the point where the tag is attached along the pipe/duct
            self._anchor_drag = (self.anchor_t, QPointF(self.pos()),
                                 self.parent_item.property_offset(self))
            self.setCursor(Qt.SizeAllCursor)
            event.accept()
            return
        if event.button() == Qt.LeftButton:
            self.initial_position = self.pos()

        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._anchor_drag is not None:
            _, _, offset = self._anchor_drag
            conn = self.parent_item
            conn.place_property(self, conn.snapped_fraction(event.scenePos()), offset, snap=False)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._anchor_drag is not None:
            old_t, old_pos, _ = self._anchor_drag
            self._anchor_drag = None
            self.unsetCursor()
            if self.anchor_t != old_t and self.scene() is not None:
                push_command_to_scene(self.scene(), MovePropertyAnchorCommand(
                    self, old_t, old_pos, self.anchor_t, QPointF(self.pos())))
            event.accept()
            return
        if event.button() == Qt.LeftButton and self.initial_position is not None:

            current_position = self.pos()

            if current_position != self.initial_position:
                scene = self.scene()
                if scene:
                    command = MovePropertyCommand(
                        self,
                        old_position=self.initial_position,
                        new_position=current_position,
                    )
                    push_command_to_scene(scene, command)

            self.initial_position = None

        super().mouseReleaseEvent(event)

    def hoverEnterEvent(self, event):
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self.update()
        super().hoverLeaveEvent(event)

    def remove(self, scene):
        """Removes the property from its parent and the scene."""
        if self.parent_item and hasattr(self.parent_item, 'remove_property'):
            self.parent_item.remove_property(self)
        else:

            self.setParentItem(None)
        if self.scene():
            scene.removeItem(self)


_SVG_RENDERERS = {}


def _shared_svg_renderer(svg_data: str) -> QSvgRenderer:
    """One QSvgRenderer per symbol, shared by all items that use it (parsing once per symbol
    instead of once per item matters for models with thousands of elements)."""
    renderer = _SVG_RENDERERS.get(svg_data)
    if renderer is None:
        renderer = _SVG_RENDERERS[svg_data] = QSvgRenderer(QByteArray(svg_data.encode()))
    return renderer


class ConnectableItem(QGraphicsSvgItem):

    def __init__(self, type_uri: rdflib.URIRef, inst_uri: rdflib.URIRef = None):

        self.properties: list[Property] = []

        self.type_uri = type_uri
        self.inst_uri = inst_uri if inst_uri else BLDG[short_uuid()]
        self.label: str = ""
        self.comment: str = ""
        self.role: rdflib.URIRef | None = None
        self.contained_items: set['ConnectableItem'] = set()
        self.physical_location_uri: Optional[rdflib.URIRef] = None
        self.observation_location_uri: Optional[rdflib.URIRef] = None
        # sensor / actuator relations, edited with app/relation_picker.py (soft references by IRI)
        self.observes_uri: Optional[rdflib.URIRef] = None             # s223:observes -> ObservableProperty
        self.reference_location_uri: Optional[rdflib.URIRef] = None   # s223:hasReferenceLocation
        self.actuates_uri: Optional[rdflib.URIRef] = None             # s223:actuates -> Equipment
        self.actuated_by_uris: tuple = ()                             # s223:actuatedByProperty (0..n)
        # origin in an IFC model (ontology.ifc.IfcReference); not copied by copy/paste
        self.ifc_reference = None

        super().__init__()

        svg_data = resolve_svg(self.type_uri)
        if not svg_data:
            # Generic symbol for classes without a drawing (e.g. taken from the ontology)
            self.renderer = None
            self.width = 60
            self.height = 60

            self.setElementId("")
        else:
            self.renderer = _shared_svg_renderer(svg_data)
            self.width = self.renderer.defaultSize().width()
            self.height = self.renderer.defaultSize().height()
            self.setSharedRenderer(self.renderer)
            # Performance: keep the rendered symbol as a pixmap instead of re-rendering the SVG on
            # every repaint (zoom/rotation re-render it once). Junctions paint themselves in a
            # role/medium color that changes without update() calls, so they are not cached.
            # Export switches caching off (export._CleanRender) so SVG/PDF stay vector.
            if not self.is_junction:
                self.setCacheMode(QGraphicsItem.DeviceCoordinateCache)

        self.setTransformOriginPoint(self.width / 2, self.height / 2)
        self.setFlags(
            QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemSendsGeometryChanges
        )
        self.setZValue(3)
        self.setScale(1.0)
        self.setAcceptDrops(True)

        self.connection_points: list[ConnectionPoint] = []

        self.initial_position = None

    def __str__(self):
        return f"{self.__class__.__name__}(ports={[str(port) for port in self.connection_points]})"

    def boundingRect(self) -> QRectF:

        if self.renderer:
            # QGraphicsSvgItem paints the symbol into its default size, not into the viewBox
            # (they differ for the AHU symbol: viewBox 512, size 200)
            size = self.renderer.defaultSize()
            return QRectF(0, 0, size.width(), size.height())
        else:

            return QRectF(0, 0, self.width, self.height)

    @property
    def is_junction(self) -> bool:
        return self.type_uri == S223.Junction or load_catalog().is_a(self.type_uri, 'Junction')

    @property
    def supports_role(self) -> bool:
        """223P defines s223:hasRole for Equipment, not for Junction (a Connectable, sibling of Equipment)."""
        return not self.is_junction

    def junction_medium(self):
        """Common medium of all ports (most specific), or None when the ports carry different media."""
        media = [cp.medium for cp in self.connection_points if cp.medium is not None]
        if not media:
            return None
        common = media[0]
        for medium in media[1:]:
            if not media_compatible(common, medium):
                return None
            common = more_specific_medium(common, medium)
        return common

    def junction_role_color(self):
        """Role color (RGB) of the supply/return ports and pipes/ducts at this junction, if they all agree.

        223P gives junctions no role, so the junction takes the color of its ports and connections."""
        colors = set()
        for cp in self.connection_points:
            color = cp.port_role_color()
            if color is not None:
                colors.add(tuple(color))
        return colors.pop() if len(colors) == 1 else None

    def _paint_junction(self, painter):
        """A junction is a node of the network: a disk in the role color of its supply/return
        pipes/ducts, else in the color of its medium (white if mixed)."""
        rect = self.boundingRect()
        medium = self.junction_medium()
        role_color = self.junction_role_color()
        try:
            if role_color is not None:
                color = QColor(*role_color)
            else:
                color = QColor(*medium_library[medium]['color']) if medium is not None else None
        except (KeyError, TypeError):
            color = None
        painter.setRenderHint(QPainter.Antialiasing)
        selected = self.isSelected()
        if color is not None:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(color))
            painter.drawEllipse(rect.center(), rect.width() / 2, rect.height() / 2)
        else:
            painter.setPen(QPen(Qt.black, 2 if selected else 1))
            painter.setBrush(QBrush(Qt.white))
            painter.drawEllipse(rect.center(), rect.width() / 2 - 0.5, rect.height() / 2 - 0.5)
        if selected:
            painter.setPen(QPen(QColor(0, 120, 215), 1, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(rect)

    def paint(self, painter, option, widget=None):
        if self.is_junction:
            self._paint_junction(painter)
        elif self.renderer:
            super().paint(painter, option, widget)
        else:

            rect = self.boundingRect().adjusted(0.5, 0.5, -0.5, -0.5)
            painter.setPen(QPen(Qt.black, 1))
            painter.setBrush(QBrush(Qt.white))
            painter.drawRoundedRect(rect, 6, 6)

            font = QFont()
            font.setPixelSize(9)
            painter.setFont(font)
            painter.drawText(rect.adjusted(3, 3, -3, -3), Qt.AlignCenter | Qt.TextWordWrap,
                             split_camel_case(str(self.type_uri).split('#')[-1]))

    def load_default_connection_points(self):
        print('Loading default connection points for', self.inst_uri)

        ports_data = resolve_ports(self.type_uri)

        for cp in list(self.connection_points):
            self.remove_connection_point(cp)

        for port_config in ports_data:
            try:

                ConnectionPoint(connectable=self, **port_config)

            except Exception as e:
                print(f"Error creating connection point for {self.inst_uri}: {e} with config {port_config}")

    def add_property(self, property_item: Property):
        """Add a property to this component."""

        if property_item not in self.properties:
            self.properties.append(property_item)

            if property_item.parentItem() != self:
                property_item.setParentItem(self)

            if self.scene() and not property_item.scene():
                self.scene().addItem(property_item)

        return property_item

    def remove_property(self, property_item: Property):
        """Remove a property from this component."""

        if property_item in self.properties:
            self.properties.remove(property_item)

            return True

        return False

    def update_properties(self):
        """Update positions of properties attached directly to this component."""

        parent_width = self.boundingRect().width()
        parent_height = self.boundingRect().height()
        # for prop in self.properties:
        #     prop.update_position()

    def update_connection_points(self):
        """Update the position of connection points and their properties."""

        br = self.boundingRect()
        self.width = br.width()
        self.height = br.height()

        for cp in self.connection_points:
            cp.update_position()
            if cp.connected_to:
                cp.connected_to.update_path()

        scene = self.scene()
        if scene is not None and hasattr(scene, 'update_maps_to_links'):
            scene.update_maps_to_links()      # mapsTo lines on interior sheets follow the move

        for prop in list(self.properties) + [p for cp in self.connection_points for p in cp.properties]:
            prop.refresh_leader()             # e.g. a resized domain space has a new center

        self.update_properties()

    def add_connection_point(self, connection_point: 'ConnectionPoint'):
        if connection_point not in self.connection_points:
            self.connection_points.append(connection_point)
            if connection_point.parentItem() != self:
                connection_point.setParentItem(self)
            if self.scene() and not connection_point.scene():
                self.scene().addItem(connection_point)
            connection_point.update_position()
        return connection_point

    def add_item(self, item: 'ConnectableItem') -> bool:
        """s223:contains other equipment. Only the relation; see relations.MoveIntoCommand for the layout."""
        if not isinstance(item, ConnectableItem) or isinstance(item, (DomainSpace, PhysicalSpace)) or item is self:
            print(f"Error: Equipment '{self.label}' cannot contain item of type {type(item)}.")
            return False
        if item in self.contained_items:
            return False
        self.contained_items.add(item)
        self.update()
        return True

    def remove_item(self, item: 'ConnectableItem') -> bool:
        if item in self.contained_items:
            self.contained_items.remove(item)
            self.update()
            return True
        return False

    def remove_connection_point(self, connection_point: 'ConnectionPoint'):
        """Removes a connection point from this component and the scene."""
        if connection_point in self.connection_points:
            self.connection_points.remove(connection_point)

            if connection_point.scene():
                connection_point.remove(connection_point.scene())
            return True
        return False

    def itemChange(self, change, value):
        scene = self.scene()

        if change == QGraphicsItem.ItemPositionChange and scene and not getattr(self, 'resizing', False):

            if CanvasProperties.enable_grid:
                origin_in_item_coords = self.transformOriginPoint()
                proposed_top_left_pos = value
                proposed_center_pos = proposed_top_left_pos + origin_in_item_coords
                snapped_center_pos = CanvasProperties.snap_to_grid(proposed_center_pos)
                snapped_top_left_pos = snapped_center_pos - origin_in_item_coords
                new_pos = snapped_top_left_pos
            else:
                new_pos = value

            return new_pos

        elif (change == QGraphicsItem.ItemPositionHasChanged or change == QGraphicsItem.ItemParentHasChanged) and scene:

            call_later(self.update_connection_points)
            pages = getattr(scene, 'pages', None)
            if pages is not None:
                pages.element_moved(self)       # connections drawn to proxies on this page

            for sys_item in systems_of(scene, self):
                call_later(sys_item.update_bounding_rect)

        return super().itemChange(change, value)

    def remove(self, scene):
        """Removes the item with its CPs and properties. Relations stay on the objects (see PhysicalSpace.remove)."""

        for prop in list(self.properties):
            prop.remove(scene)

        for connection_point in list(self.connection_points):
            connection_point.remove(scene)

        for item in scene.items():
            if isinstance(item, SystemItem) and self in item.members:
                item.remove_member(self)

        if self.scene():
            scene.removeItem(self)


class DomainSpace(EdgeResizeMixin, ConnectableItem):
    MIN_SIZE = 50
    HEADER_HEIGHT = 20

    def __init__(self, type_uri=S223.DomainSpace, inst_uri=None):

        super().__init__(type_uri=type_uri, inst_uri=inst_uri)

        self.domain: rdflib.URIRef | None = None

        self.renderer = None
        self.setCacheMode(QGraphicsItem.NoCache)    # painted by hand (domain color, header)
        self.width = 150
        self.height = 100
        self.setElementId("")

        self.setTransformOriginPoint(self.width / 2, self.height / 2)
        self.setFlags(
            QGraphicsItem.ItemIsMovable |
            QGraphicsItem.ItemIsSelectable |
            QGraphicsItem.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self.setZValue(Z_DOMAIN_SPACE)

        self.resizing = False
        self.update_connection_points()

    @property
    def domain(self):
        return getattr(self, '_domain', None)

    @domain.setter
    def domain(self, value):
        self._domain = value
        self.update()

    @property
    def style(self):
        return domain_styles.get(self.domain, NO_DOMAIN_STYLE)

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self.width, self.height)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        m = self.EDGE_MARGIN
        path.addRect(QRectF(-m, -m, self.width + 2 * m, self.height + 2 * m))
        return path

    def paint(self, painter: QPainter, option, widget=None):
        (r, g, b), domain_name = self.style
        color = QColor(r, g, b)
        rect = self.boundingRect().adjusted(1, 1, -1, -1)

        fill = QColor(color)
        fill.setAlpha(55 if self.isSelected() else 30)
        pen = QPen(color, 3 if self.isSelected() else 1.5, Qt.DashLine if self.domain is None else Qt.SolidLine)
        painter.setPen(pen)
        painter.setBrush(QBrush(fill))
        painter.drawRoundedRect(rect, 6, 6)

        # Header: label left, domain badge right
        font = QFont()
        font.setPixelSize(11)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        badge_w = metrics.horizontalAdvance(domain_name) + 12
        badge = QRectF(rect.right() - badge_w - 4, rect.top() + 4, badge_w, 15)
        if badge.left() > rect.left() + 20:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(color if self.domain is not None else QColor(225, 225, 225)))
            painter.drawRoundedRect(badge, 7, 7)
            painter.setPen(Qt.white if self.domain is not None else QColor(90, 90, 90))
            painter.drawText(badge, Qt.AlignCenter, domain_name)
            label_right = badge.left() - 4
        else:
            label_right = rect.right() - 4

        font.setBold(True)
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor(30, 30, 30))
        label = self.label if self.label else "Domain Space"
        label_rect = QRectF(rect.left() + 6, rect.top() + 3, max(0.0, label_right - rect.left() - 6), 17)
        painter.drawText(label_rect, Qt.AlignLeft | Qt.AlignVCenter,
                         painter.fontMetrics().elidedText(label, Qt.ElideRight, int(label_rect.width())))

    # --- interaction: border resize -------------------------------------------------

    def mousePressEvent(self, event):
        if self._resize_press(event):
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._resize_move(event):
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._resize_release(event):
            return
        super().mouseReleaseEvent(event)

    def hoverMoveEvent(self, event):
        self._resize_hover(event)
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event):
        self.unsetCursor()
        super().hoverLeaveEvent(event)

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionChange and self.scene() and not self.resizing:
            # snap the top-left corner (not the center) so the borders stay on the grid
            return CanvasProperties.snap_to_grid(value)
        elif change in (QGraphicsItem.ItemPositionHasChanged, QGraphicsItem.ItemParentHasChanged) and self.scene():
            self.update_connection_points()
            pages = getattr(self.scene(), 'pages', None)
            if pages is not None:
                pages.element_moved(self)
            for item in systems_of(self.scene(), self):
                call_later(item.update_bounding_rect)
        return QGraphicsItem.itemChange(self, change, value)

    # --- ports ------------------------------------------------------------------------

    def nearest_edge_position(self, scene_pos: QPointF, rep=None) -> tuple:
        """Relative (x, y) of the point on the border closest to scene_pos (rep: proxy on another page)."""
        shape = rep if rep is not None else self
        p = shape.mapFromScene(scene_pos)
        x = min(max(p.x() / shape.width, 0.0), 1.0)
        y = min(max(p.y() / shape.height, 0.0), 1.0)
        distances = {'l': x, 'r': 1 - x, 't': y, 'b': 1 - y}
        side = min(distances, key=distances.get)
        x, y = min(max(x, 0.1), 0.9), min(max(y, 0.1), 0.9)  # keep ports off the corners
        if side == 'l':
            return 0.0, y
        if side == 'r':
            return 1.0, y
        if side == 't':
            return x, 0.0
        return x, 1.0

    def port_position_for(self, drop_pos: QPointF, source_pos: QPointF, rep=None) -> tuple:
        """Where a new port goes: at the border if dropped close to it, else on the side facing the source."""
        shape = rep if rep is not None else self
        p = shape.mapFromScene(drop_pos)
        distance_to_border = min(p.x(), shape.width - p.x(), p.y(), shape.height - p.y())
        return self.nearest_edge_position(drop_pos if distance_to_border <= 20 else source_pos, rep)

    def free_edge_position(self, side: str) -> tuple:
        """A free slot on the given side ('l', 'r', 't', 'b') for a new connection point."""
        used = {(round(cp.relative_x, 2), round(cp.relative_y, 2)) for cp in self.connection_points}
        for t in (0.5, 0.25, 0.75, 0.125, 0.375, 0.625, 0.875):
            pos = {'l': (0.0, t), 'r': (1.0, t), 't': (t, 0.0), 'b': (t, 1.0)}[side]
            if (round(pos[0], 2), round(pos[1], 2)) not in used:
                return pos
        return {'l': (0.0, 0.5), 'r': (1.0, 0.5), 't': (0.5, 0.0), 'b': (0.5, 1.0)}[side]

    def add_item(self, item: Union['PhysicalSpace', 'ConnectableItem']) -> bool:
        return False

    def remove_item(self, item: Union['PhysicalSpace', 'ConnectableItem']) -> bool:
        return False

    def dragEnterEvent(self, event):
        event.ignore()

    def dropEvent(self, event):
        event.ignore()


# --- port placement helpers (relative coordinates 0..1 of the owner's unrotated box) ---------------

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
        # s223:pairedConnectionPoint: inlet/outlet of the same flow path through the equipment
        # (e.g. heat exchanger); saved in both directions; load/save only, no widget yet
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
        """DomainSpace (or a proxy of one, app/proxies.py) under scene_pos."""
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


ROUTE_STUB = 15  # length of the straight stub leaving/entering a connection point


def _port_direction(cp: 'ConnectionPoint', rep=None) -> QPointF:
    """
    Unit vector (scene coordinates, axis aligned) pointing out of the connectable at this port.
    rep: a proxy representation of the connectable on another page (app/proxies.py); None = the item itself.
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
# One value = the old single movable middle segment (routeMid). None = automatic route.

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


def _auto_mid(a: QPointF, source_dir: QPointF, b: QPointF, source_rect: QRectF, target_rect: QRectF):
    """(middle segment vertical?, coordinate) of the automatic route."""
    # A horizontal exit normally gets a vertical middle segment (and vice versa). If the target
    # lies behind the exit direction, detour around the items with a middle segment parallel
    # to the exit instead of running back through the symbol.
    horizontal_exit = source_dir.x() != 0
    if horizontal_exit:
        target_ahead = (b.x() - a.x()) * source_dir.x() >= 0
    else:
        target_ahead = (b.y() - a.y()) * source_dir.y() >= 0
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
    representation (pages, app/proxies.py)."""
    sp, tp = port_scene_pos(source, source_rep), port_scene_pos(target, target_rep)
    if routing == Connection.ROUTING_STRAIGHT:
        return Route([sp, tp], [], None, (sp, sp, tp, tp))
    sd = _port_direction(source, source_rep)
    a = sp + sd * ROUTE_STUB
    b = tp + _port_direction(target, target_rep) * ROUTE_STUB
    if bends is None or not bends[1]:
        bends = (lambda v, m: (v, (m,)))(*_auto_mid(a, sd, b, _owner_rect(source, source_rep),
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
        if route is None or self.routing == Connection.ROUTING_STRAIGHT:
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
        if self.routing != Connection.ROUTING_STRAIGHT and route.bends is not None:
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
    a = source_pos + source_dir * ROUTE_STUB
    b = target_pos + target_dir * ROUTE_STUB
    mid_vertical, default_mid = _auto_mid(a, source_dir, b, source_rect, target_rect)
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
            if grid:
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


class Connection(RouteEditMixin, QGraphicsPathItem):
    allowed_types = [S223.Connection, S223.Pipe, S223.Duct, S223.Conductor]

    ROUTING_ORTHOGONAL = "orthogonal"
    ROUTING_STRAIGHT = "straight"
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
        self.source = source
        self.target = target

        # Routing: orthogonal (default) with draggable segments, or a straight line.
        # route_bends: (first segment vertical?, coordinates), None = automatic (RouteEditMixin)
        self.routing: str = self.ROUTING_ORTHOGONAL
        self.route_bends: Optional[tuple] = None
        self._route: Optional[Route] = None
        self._drag_index: Optional[int] = None
        self.ifc_reference = None   # origin in an IFC model (pipe/duct segment), ontology.ifc.IfcReference
        # Pages (app/pages.py): page the connection was drawn on (preferred page) and the proxy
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
        """Proxy representations the ends are drawn on (pages, app/pages.py), (None, None) = the items."""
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


def systems_of(scene, item) -> list:
    """Systems/zones of the scene that have `item` as member (registry kept by SystemItem.itemChange;
    cheap enough to call on every position change while dragging)."""
    registry = scene.__dict__.get('_system_items') if scene is not None else None
    if not registry:
        return []
    found = []
    for key, system in list(registry.items()):
        try:
            alive = system.scene() is scene
        except RuntimeError:            # C++ object already deleted (scene.clear())
            alive = False
        if not alive:
            registry.pop(key, None)
        elif item in system.members:
            found.append(system)
    return found


class SystemItem(QGraphicsItem):
    PADDING = 20
    COLOR = QColor(100, 100, 100)
    COLOR_SELECTED = QColor(150, 150, 150)

    def __init__(self, members: List[ConnectableItem], inst_uri: rdflib.URIRef = None):

        if not isinstance(members, list):
            raise ValueError("Members must be a list")

        for member in members:
            if not isinstance(member, ConnectableItem):
                raise ValueError("Members must be ConnectableItem instances")
            if isinstance(member, (DomainSpace, PhysicalSpace)):
                raise ValueError("System members cannot be DomainSpace or PhysicalSpace")

        super().__init__()

        self.inst_uri = inst_uri if inst_uri else BLDG[short_uuid()]
        self.label: str = to_label(self.inst_uri)
        self.comment: str = str()
        self.members: set[ConnectableItem] = set()
        self.role: rdflib.URIRef | None = None

        self._bounding_rect = QRectF()
        self._setup()

        if members:
            for member in members:
                self.add_member(member)

    def _setup(self):
        self.setFlags(
            QGraphicsItem.ItemIsSelectable |
            QGraphicsItem.ItemSendsGeometryChanges
        )
        self.setZValue(Z_SYSTEM)
        self.setAcceptHoverEvents(True)
        self.update_bounding_rect()

    def add_member(self, item: ConnectableItem) -> bool:
        if isinstance(item, ConnectableItem) and \
                not isinstance(item, (DomainSpace, PhysicalSpace)) and \
                item not in self.members:
            self.members.add(item)
            self.update_bounding_rect()
            return True
        return False

    def remove_member(self, item: ConnectableItem) -> bool:
        if item in self.members:
            self.members.remove(item)
            self.update_bounding_rect()
            if not self.members and self.scene():
                pass
            return True
        return False

    def update_bounding_rect(self):
        """Calculates the bounding rectangle based on the scene coordinates of members."""
        self.prepareGeometryChange()

        if not self.members or not self.scene():
            self._bounding_rect = QRectF()
            self.update()
            return

        total_rect_in_scene = QRectF()
        first = True
        # members on several sheets / pages: frame only those on the main diagram (else on the first
        # sheet / page), a frame across sheets would span ~100 000 px. Members on other pages get a
        # dotted frame there (PageManager.paint_overlay).
        scene = self.scene()
        sheets = getattr(scene, 'sheets', None)
        pages = getattr(scene, 'pages', None)
        if pages is not None:
            view_of = pages.home_view
        elif sheets is not None:
            view_of = sheets.sheet_of
        else:
            view_of = None
        shown = [m for m in self.members if m.scene() and m.isVisible()]
        home = None
        if view_of is not None and shown:
            views = [view_of(m) for m in shown]
            if pages is not None and pages.main in views:
                home = pages.main
            else:
                home = None if None in views else views[0]
        self.frame_view = home
        for member in self.members:
            if not member.scene() or not member.isVisible():
                continue  # hidden members (only in the space tree) don't stretch the frame
            if view_of is not None and view_of(member) is not home:
                continue

            member_rect = member.boundingRect()
            member_rect_in_scene = member.mapRectToScene(member_rect)

            if first:
                total_rect_in_scene = member_rect_in_scene
                first = False
            else:
                total_rect_in_scene = total_rect_in_scene.united(member_rect_in_scene)

        if first:
            self._bounding_rect = QRectF()
        else:
            rect_in_item_coords = self.mapRectFromScene(total_rect_in_scene)
            self._bounding_rect = rect_in_item_coords.adjusted(-self.PADDING, -self.PADDING, self.PADDING, self.PADDING)

        self.update()

    def paint(self, painter: QPainter, option, widget=None):
        if not self.members or self._bounding_rect.isEmpty():
            return

        pen = QPen(self.COLOR, 1, Qt.DashLine)

        if option.state & QStyle.State_Selected:
            pen.setColor(self.COLOR_SELECTED)
            pen.setStyle(Qt.SolidLine)
            pen.setWidth(2)

        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(self._bounding_rect)

        label_rect = QRectF(
            self._bounding_rect.left(),
            self._bounding_rect.top() - 20,
            self._bounding_rect.width(),
            20,
        )

        font = QFont()
        font.setPixelSize(13)
        painter.setFont(font)
        painter.setPen(Qt.black)
        painter.drawText(label_rect, Qt.AlignLeft | Qt.AlignVCenter, self.label)

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemSceneChange:
            # registry of the systems in a scene (systems_of): no scene.items() scan while dragging
            old = self.scene()
            if old is not None:
                old.__dict__.get('_system_items', {}).pop(id(self), None)
            if value is not None:
                value.__dict__.setdefault('_system_items', {})[id(self)] = self
        if change == QGraphicsItem.ItemChildAddedChange or \
                change == QGraphicsItem.ItemChildRemovedChange or \
                change == QGraphicsItem.ItemSceneHasChanged:
            call_later(self.update_bounding_rect)

        return super().itemChange(change, value)

    def boundingRect(self) -> QRectF:
        pen_width = 2
        adjusted_rect = self._bounding_rect.adjusted(-pen_width / 2, -pen_width / 2, pen_width / 2, pen_width / 2)
        label_height = 20
        adjusted_rect.setTop(adjusted_rect.top() - label_height)
        return adjusted_rect

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addRect(self._bounding_rect)
        return path

    def remove(self, scene):
        if self.scene():
            scene.removeItem(self)


class ZoneItem(SystemItem):
    """
    s223:Zone - a logical group of DomainSpaces of one domain (s223:hasDomainSpace, s223:hasDomain).
    Drawn as a colored outline around its DomainSpaces; only the outline is clickable so the
    spaces inside stay selectable.
    """
    PADDING = 12

    def __init__(self, members: List['DomainSpace'], inst_uri: rdflib.URIRef = None, domain=None):
        QGraphicsItem.__init__(self)
        self.inst_uri = inst_uri if inst_uri else BLDG[short_uuid()]
        self.label: str = "Zone"
        self.comment: str = str()
        self.members: set = set()
        self.role = None
        self.domain = domain
        self._bounding_rect = QRectF()
        self._setup()
        self.setZValue(Z_ZONE)
        for member in members or []:
            self.add_member(member)
        if self.domain is None:
            domains = {m.domain for m in self.members if m.domain is not None}
            if len(domains) == 1:
                self.domain = domains.pop()

    def add_member(self, item) -> bool:
        if isinstance(item, DomainSpace) and item not in self.members:
            self.members.add(item)
            self.update_bounding_rect()
            return True
        return False

    def paint(self, painter: QPainter, option, widget=None):
        if not self.members or self._bounding_rect.isEmpty():
            return
        (r, g, b), domain_name = domain_styles.get(self.domain, NO_DOMAIN_STYLE)
        color = QColor(r, g, b)
        selected = bool(option.state & QStyle.State_Selected)
        painter.setPen(QPen(color, 3 if selected else 2, Qt.DashDotLine))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(self._bounding_rect, 10, 10)

        # label as a small tag on the bottom border, so it doesn't collide with room names
        font = QFont()
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        text = self.label or f"{domain_name} Zone"
        width = painter.fontMetrics().horizontalAdvance(text) + 14
        tag = QRectF(self._bounding_rect.left() + 10, self._bounding_rect.bottom() - 8, width, 16)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(color))
        painter.drawRoundedRect(tag, 8, 8)
        painter.setPen(Qt.white)
        painter.drawText(tag, Qt.AlignCenter, text)

    def shape(self) -> QPainterPath:
        outline = QPainterPath()
        outline.addRoundedRect(self._bounding_rect, 10, 10)
        stroker = QPainterPathStroker()
        stroker.setWidth(10)
        path = stroker.createStroke(outline)
        label = QPainterPath()
        label.addRect(QRectF(self._bounding_rect.left() + 10, self._bounding_rect.bottom() - 8, 160, 16))
        return path.united(label)

    def boundingRect(self) -> QRectF:
        return self._bounding_rect.adjusted(-3, -3, 200, 12)
