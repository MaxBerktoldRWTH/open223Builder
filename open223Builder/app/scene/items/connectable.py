"""
`ConnectableItem` (equipment, junctions: SVG symbol with ports) and `DomainSpace`.
"""
from __future__ import annotations

from typing import Optional, Union

import rdflib
from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtSvgWidgets import QGraphicsSvgItem
from PySide6.QtWidgets import QGraphicsItem

from open223Builder.app.scene.commands import S223
from open223Builder.core.catalog import load_catalog
from open223Builder.core.library import NO_DOMAIN_STYLE, domain_styles, medium_library
from open223Builder.core.media import media_compatible, more_specific_medium
from open223Builder.core.namespaces import BLDG, short_uuid
from open223Builder.app.scene.items.base import EdgeResizeMixin
import logging

log = logging.getLogger(__name__)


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
        # further s223:hasRole values (223P allows several); `role` stays the primary one (colors, quick fixes)
        self.extra_roles: list[rdflib.URIRef] = []
        self.contained_items: set['ConnectableItem'] = set()
        self.physical_location_uri: Optional[rdflib.URIRef] = None
        self.observation_location_uri: Optional[rdflib.URIRef] = None
        # sensor / actuator relations, edited with app/scene/relation_picker.py (soft references by IRI)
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
        log.debug("Loading default connection points for %s", self.inst_uri)

        ports_data = resolve_ports(self.type_uri)

        for cp in list(self.connection_points):
            self.remove_connection_point(cp)

        for port_config in ports_data:
            try:

                ConnectionPoint(connectable=self, **port_config)

            except Exception as e:
                log.error(f"Error creating connection point for {self.inst_uri}: {e} with config {port_config}")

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
            log.error(f"Error: Equipment '{self.label}' cannot contain item of type {type(item)}.")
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


# imported last: these modules import this one (runtime use only, no import cycle at load time)
from open223Builder.app.scene.items.base import (
    CanvasProperties, Z_DOMAIN_SPACE, call_later, resolve_ports, resolve_svg, split_camel_case
)  # noqa: E402
from open223Builder.app.scene.items.groups import SystemItem, systems_of  # noqa: E402
from open223Builder.app.scene.items.ports import ConnectionPoint  # noqa: E402
from open223Builder.app.scene.items.property import Property  # noqa: E402
from open223Builder.app.scene.items.spaces import PhysicalSpace  # noqa: E402
