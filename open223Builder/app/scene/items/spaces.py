"""
`PhysicalSpace` (+ `SpaceQuantity`): rooms, storeys, buildings drawn as rectangles or polygons.
"""
from __future__ import annotations

import math
from typing import List, Optional, Tuple, Union

import rdflib
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPainterPathStroker, QPen, QPolygonF
from PySide6.QtWidgets import QGraphicsItem

from open223Builder.app.scene.commands import OutlineCommand, S223
from open223Builder.core import polygon as polygon_util
from open223Builder.core.namespaces import BLDG, short_uuid, to_label
from open223Builder.app.scene.items.base import EdgeResizeMixin
import logging

log = logging.getLogger(__name__)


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
            log.error(f"Error: PhysicalSpace '{self.label}' cannot contain item of type {type(item)}.")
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


# imported last: these modules import this one (runtime use only, no import cycle at load time)
from open223Builder.app.scene.items.base import CanvasProperties, Z_PHYSICAL_SPACE, push_command_to_scene  # noqa: E402
from open223Builder.app.scene.items.connectable import ConnectableItem, DomainSpace  # noqa: E402
