import math
import re
import rdflib

from typing import List, Optional

from PyQt5.QtSvg import (
    QGraphicsSvgItem, QSvgRenderer,
)
from PyQt5.QtWidgets import (
    QGraphicsItem, QGraphicsEllipseItem, QGraphicsPathItem, QGraphicsView, QGraphicsLineItem, QStyle,
)

from PyQt5.QtGui import (
    QPen, QBrush, QColor, QPainter, QPainterPath, QPainterPathStroker, QFont
)

from open223Builder.ontology.namespaces import (
    BLDG, short_uuid, to_label,
)

from open223Builder.library import (
    port_library, svg_library, medium_library, connection_library, domain_styles, NO_DOMAIN_STYLE
)

from open223Builder.ontology.media import media_compatible, more_specific_medium
from open223Builder.ontology.catalog import load_catalog, default_ports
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


class CanvasProperties:
    width: int = 3000
    height: int = 2000
    grid_size: int = 25
    frame_width = 2
    frame_color = Qt.black
    enable_grid: bool = True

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
        self.role: rdflib.URIRef | None = None

        self.width = 200
        self.height = 150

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
        self.setZValue(2)
        self.setAcceptHoverEvents(True)
        self.setAcceptDrops(True)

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

    def add_item(self, item: Union['PhysicalSpace', 'ConnectableItem']) -> bool:

        if not isinstance(item, PhysicalSpace):
            print(f"Error: PhysicalSpace '{self.label}' cannot contain item of type {type(item)}.")
            return False

        if item not in self.contained_items:

            parent = self.parentItem()
            while parent:
                if parent == item:
                    print("Error: Cannot create cyclic containment.")
                    return False
                parent = parent.parentItem()

            self.contained_items.add(item)
            item.setParentItem(self)
            self.update()
            return True
        return False

    def remove_item(self, item: Union['PhysicalSpace', 'ConnectableItem']) -> bool:
        if item in self.contained_items:
            self.contained_items.remove(item)
            item.setParentItem(None)

            if self.scene() and item not in self.scene().items():
                self.scene().addItem(item)
            self.update()
            return True
        return False

    def paint(self, painter: QPainter, option, widget=None):

        rect = self.boundingRect()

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
        painter.drawRect(rect)

        info_text = ""

        if self.contained_items: info_text += f"C:{len(self.contained_items)} "
        enclosed_elsewhere = [uri for uri in self.enclosed_domain_spaces
                              if not any(getattr(c, 'inst_uri', None) == uri for c in self.childItems())]
        if enclosed_elsewhere: info_text += f"encloses {len(enclosed_elsewhere)} more"
        if info_text:
            info_font = QFont()
            info_font.setPixelSize(11)
            painter.setFont(info_font)

            painter.setPen(Qt.black)

            text_rect = QRectF(rect.left() + self.PADDING / 2 + 5,
                               rect.bottom() - self.PADDING / 2 - 20,
                               rect.width() - self.PADDING - 10, 15)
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
        painter.drawText(QRectF(rect.left() + 6, rect.top() + 3, rect.width() - 12, 16),
                         Qt.AlignLeft | Qt.AlignVCenter,
                         painter.fontMetrics().elidedText(name, Qt.ElideRight, int(rect.width() - 12)))

    def boundingRect(self) -> QRectF:

        return QRectF(0, 0, self.width, self.height)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        m = self.EDGE_MARGIN
        path.addRect(QRectF(-m, -m, self.width + 2 * m, self.height + 2 * m))
        return path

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

    def dragEnterEvent(self, event):
        mime_data = event.mimeData()
        source_widget = event.source()
        if isinstance(source_widget, QGraphicsView):
            items = source_widget.scene().selectedItems()
            if items:
                source_item = items[0]

                if isinstance(source_item, PhysicalSpace) and source_item != self:
                    event.accept()
                    return
                elif isinstance(source_item, DomainSpace):
                    event.accept()
                    return
        event.ignore()

    def dragMoveEvent(self, event):

        self.dragEnterEvent(event)

    def dropEvent(self, event):
        source_widget = event.source()
        if isinstance(source_widget, QGraphicsView):
            items = source_widget.scene().selectedItems()
            if items:
                source_item = items[0]
                scene = self.scene()

                if isinstance(source_item, PhysicalSpace) and source_item != self:

                    command = AddContainedItemCommand(self, source_item)
                    if push_command_to_scene(scene, command):
                        event.accept()
                    else:
                        event.ignore()

                elif isinstance(source_item, DomainSpace):

                    command = AddEnclosedSpaceCommand(self, source_item)
                    if push_command_to_scene(scene, command):
                        event.accept()
                    else:
                        event.ignore()
                else:
                    event.ignore()
            else:
                event.ignore()
        else:
            event.ignore()

    def remove(self, scene):

        for child_item in list(self.contained_items):
            self.remove_item(child_item)

        if self.parentItem():

            if isinstance(self.parentItem(), (PhysicalSpace, ConnectableItem)):
                self.parentItem().remove_item(self)
            else:
                self.setParentItem(None)

        if self.scene():
            scene.removeItem(self)


class Property(QGraphicsItem):
    """Represents a property (datapoint) associated with a component or connection point."""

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
        )

        try:
            pos = QPointF(prop_data['position_x'], prop_data['position_y'])
            property.setPos(pos)
        except KeyError:
            raise KeyError(prop_data)

        property.label = prop_data.get('label') or ""
        property.comment = prop_data.get('comment') or ""
        property.aspect = prop_data.get('aspect')
        property.external_reference = prop_data.get('external_reference') or ""
        property.internal_reference = prop_data.get('internal_reference')

        property.unit = prop_data.get('unit')
        property.quantity_kind = prop_data.get('quantity_kind')

        property.value = prop_data.get('value', "")
        property.medium = prop_data.get('medium')

        return property

    def __init__(self,

                 parent_item: Union['ConnectableItem', 'ConnectionPoint'],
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
        self._external_reference = str()
        self._internal_reference = str()
        self._value = str()
        self._medium = None

        self._unit: Optional[rdflib.URIRef] = unit
        self._quantity_kind: Optional[rdflib.URIRef] = quantity_kind

        self._identifier = identifier if identifier else str()

        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setFlag(QGraphicsItem.ItemIsMovable)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges)
        self.setZValue(-10)
        self.setAcceptHoverEvents(True)

        parent_item.add_property(self)

        self.initial_position: QPointF = QPointF(0, 0)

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
    def external_reference(self):
        return self._external_reference

    @external_reference.setter
    def external_reference(self, value):
        self._external_reference = "" if value is None else str(value)

    @property
    def internal_reference(self):
        return self._internal_reference

    @internal_reference.setter
    def internal_reference(self, value):
        self._internal_reference = "" if value is None else str(value)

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

    def paint(self, painter, option, widget):

        if self.parent_item:
            parent_center_in_parent_coords = QPointF(0, 0)

            if isinstance(self.parent_item, ConnectableItem):

                parent_rect = self.parent_item.boundingRect()
                parent_center_in_parent_coords = parent_rect.center()
            elif isinstance(self.parent_item, ConnectionPoint):

                cp_rect = self.parent_item.rect()
                parent_center_in_parent_coords = cp_rect.center()

            parent_center_in_property_coords = QPointF(0, 0)
            try:
                parent_center_in_property_coords = self.mapFromItem(
                    self.parent_item, parent_center_in_parent_coords
                )
            except Exception as e:

                pass

            painter.setPen(QPen(Qt.darkGray, 1, Qt.DashLine))
            painter.drawLine(QPointF(0, 0), parent_center_in_property_coords)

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
        painter.drawText(ellipse_rect, Qt.AlignCenter, self.identifier)

    def itemChange(self, change, value):

        if change == QGraphicsItem.ItemPositionChange and self.scene() and self.parent_item:
            if CanvasProperties.enable_grid:
                proposed_scene_center_pos = self.parent_item.mapToScene(value)
                snapped_scene_center_pos = CanvasProperties.snap_to_grid(proposed_scene_center_pos)
                corrected_parent_pos = self.parent_item.mapFromScene(snapped_scene_center_pos)
                return corrected_parent_pos
            else:
                return value

        elif change == QGraphicsItem.ItemPositionHasChanged:
            pass

        return super().itemChange(change, value)

    def mousePressEvent(self, event):

        if event.button() == Qt.LeftButton:
            self.initial_position = self.pos()

        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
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

        super().__init__()

        svg_data = resolve_svg(self.type_uri)
        if not svg_data:
            # Generic symbol for classes without a drawing (e.g. taken from the ontology)
            self.renderer = None
            self.width = 60
            self.height = 60

            self.setElementId("")
        else:
            self.renderer = QSvgRenderer(QByteArray(svg_data.encode()))
            self.width = self.renderer.defaultSize().width()
            self.height = self.renderer.defaultSize().height()
            self.setSharedRenderer(self.renderer)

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
            return self.renderer.viewBoxF()
        else:

            return QRectF(0, 0, self.width, self.height)

    def paint(self, painter, option, widget=None):
        if self.renderer:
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
        # Equipment (ConnectableItem) can only contain Equipment (ConnectableItem)
        # Exclude DomainSpace and PhysicalSpace from being contained by Equipment
        if not isinstance(item, ConnectableItem) or isinstance(item, (DomainSpace, PhysicalSpace)):
            print(f"Error: Equipment '{self.label}' cannot contain item of type {type(item)}.")
            return False

        if item != self and item not in self.contained_items:
            # Prevent cyclic containment
            parent = self.parentItem()
            while parent:
                if parent == item:
                    print("Error: Cannot create cyclic containment.")
                    return False
                parent = parent.parentItem()

            self.contained_items.add(item)
            item.setParentItem(self)  # Manage hierarchy visually
            self.update()  # Update visual indicator if any
            return True
        return False

    def remove_item(self, item: 'ConnectableItem') -> bool:
        if item in self.contained_items:
            self.contained_items.remove(item)
            item.setParentItem(None)  # Unparent
            # Ensure the removed item is added back to the scene
            if self.scene() and item not in self.scene().items():
                self.scene().addItem(item)
            self.update()  # Update visual indicator if any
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

            QTimer.singleShot(0, self.update_connection_points)

            for sys_item in scene.items():
                if isinstance(sys_item, SystemItem) and self in sys_item.members:
                    QTimer.singleShot(0, sys_item.update_bounding_rect)

        return super().itemChange(change, value)

    def remove(self, scene):
        """Removes the item, its children (contained items, CPs, properties), and cleans up."""

        for child_item in list(self.contained_items):
            self.remove_item(child_item)

        parent = self.parentItem()
        if parent and hasattr(parent, 'remove_item'):

            parent.remove_item(self)
        elif parent:

            self.setParentItem(None)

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
        self.setZValue(2.5)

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
            for item in self.scene().items():
                if isinstance(item, SystemItem) and self in item.members:
                    QTimer.singleShot(0, item.update_bounding_rect)
        return QGraphicsItem.itemChange(self, change, value)

    # --- ports ------------------------------------------------------------------------

    def nearest_edge_position(self, scene_pos: QPointF) -> tuple:
        """Relative (x, y) of the point on the border closest to scene_pos."""
        p = self.mapFromScene(scene_pos)
        x = min(max(p.x() / self.width, 0.0), 1.0)
        y = min(max(p.y() / self.height, 0.0), 1.0)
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

    def port_position_for(self, drop_pos: QPointF, source_pos: QPointF) -> tuple:
        """Where a new port goes: at the border if dropped close to it, else on the side facing the source."""
        p = self.mapFromScene(drop_pos)
        distance_to_border = min(p.x(), self.width - p.x(), p.y(), self.height - p.y())
        return self.nearest_edge_position(drop_pos if distance_to_border <= 20 else source_pos)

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
        self.medium = medium
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemSendsScenePositionChanges)
        self.setAcceptHoverEvents(True)
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.connected_to = None
        self.temp_connection = None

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

    def update_appearance(self):
        try:
            color = medium_library[self.medium].get('color')
        except KeyError:
            print(f'Did not find medium {self.medium} in medium_library')
            color = (200, 200, 200)
        medium_color = QColor(*color)
        self.setBrush(QBrush(medium_color))
        self.update()

    def setSize(self, radius: float):
        self.setRect(
            self.pos_x - radius,
            self.pos_y - radius,
            radius * 2,
            radius * 2,
        )
        self.update()

    def hoverEnterEvent(self, event):
        self.setSize(self.hover_size)
        self.update()

    def hoverLeaveEvent(self, event):
        self.setSize(self.default_size)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not event.modifiers() == Qt.ControlModifier:
            scene_pos = self.mapToScene(event.pos())
            self.start_connection(scene_pos)
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.temp_connection:
            scene_pos = self.mapToScene(event.pos())
            self.update_temp_connection(scene_pos)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.temp_connection:
            scene_pos = self.mapToScene(event.pos())
            target = self.find_connection_point_at(scene_pos)

            if target and target is not self:
                self.finalize_connection(target)
            else:
                domain_space = self.find_domain_space_at(scene_pos)
                if domain_space is not None:
                    self.connect_to_domain_space(domain_space, scene_pos)
                else:
                    self.cancel_connection()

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

    def find_connection_point_at(self, scene_pos):
        if not self.scene():
            return None

        items = self.scene().items(scene_pos)

        for item in items:
            if isinstance(item, ConnectionPoint) and item is not self:
                return item

        return None

    def find_domain_space_at(self, scene_pos):
        if not self.scene():
            return None
        for item in self.scene().items(scene_pos):
            if isinstance(item, DomainSpace) and item is not self.connectable:
                return item
        return None

    def connect_to_domain_space(self, domain_space: 'DomainSpace', scene_pos: QPointF):
        """
        Dropping a new connection on a DomainSpace creates a matching connection point on its
        nearest border (outlet -> inlet, inlet -> outlet, bidirectional -> bidirectional) and connects it.
        """
        self.cancel_connection()
        if self.connected_to is not None or not self.scene():
            return
        counterpart = {
            S223.OutletConnectionPoint: S223.InletConnectionPoint,
            S223.InletConnectionPoint: S223.OutletConnectionPoint,
        }.get(self.type_uri, S223.BidirectionalConnectionPoint)

        scene = self.scene()
        new_point = ConnectionPoint(
            connectable=domain_space,
            medium=self.medium,
            type_uri=counterpart,
            position=domain_space.port_position_for(scene_pos, self.mapToScene(QPointF(self.pos_x, self.pos_y))),
        )
        compound = CompoundCommand("Connect to DomainSpace")
        compound.add_command(AddConnectionPointCommand(connection_point=new_point))
        connection = Connection(source=self, target=new_point, type_uri=self._default_connection_type())
        compound.add_command(AddConnectionCommand(connection, scene))
        push_command_to_scene(scene, compound)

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

    def finalize_connection(self, target_point):
        self.cancel_connection()

        if not self._connection_is_possible(target_point):
            return

        scene = self.scene()

        connection = Connection(
            source=self,
            target=target_point,
            type_uri=self._default_connection_type(),
        )

        command = AddConnectionCommand(connection, scene)

        push_command_to_scene(scene, command)

    def cancel_connection(self):
        if self.temp_connection:
            self.scene().removeItem(self.temp_connection)
            self.temp_connection = None

    def remove(self, scene):
        if self.connected_to is not None:
            command = RemoveConnectionCommand(scene, self.connected_to)
            push_command_to_scene(scene, command)

        scene.removeItem(self)


ROUTE_STUB = 15  # length of the straight stub leaving/entering a connection point


def _port_direction(cp: 'ConnectionPoint') -> QPointF:
    """Unit vector (scene coordinates, axis aligned) pointing out of the connectable at this port."""
    rx, ry = cp.relative_x, cp.relative_y
    distances = {(-1, 0): rx, (1, 0): 1 - rx, (0, -1): ry, (0, 1): 1 - ry}
    dx, dy = min(distances, key=distances.get)
    local = QPointF(cp.pos_x, cp.pos_y)
    vector = cp.mapToScene(local + QPointF(dx, dy)) - cp.mapToScene(local)
    if abs(vector.x()) >= abs(vector.y()):
        return QPointF(1 if vector.x() > 0 else -1, 0)
    return QPointF(0, 1 if vector.y() > 0 else -1)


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


class Connection(QGraphicsPathItem):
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
        self.source = source
        self.target = target

        # Routing: orthogonal (default) with one movable middle segment, or a straight line
        self.routing: str = self.ROUTING_ORTHOGONAL
        self.route_mid: Optional[float] = None  # None = automatic (centered)
        self._mid_vertical = True
        self._handle_pos: Optional[QPointF] = None
        self._points: List[QPointF] = []
        self._dragging_mid = False
        self._mid_before_drag: Optional[float] = None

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

    def _endpoints(self):
        source_pos = self.source.mapToScene(QPointF(self.source.pos_x, self.source.pos_y))
        target_pos = self.target.mapToScene(QPointF(self.target.pos_x, self.target.pos_y))
        return source_pos, target_pos

    def route_points(self) -> List[QPointF]:
        """Polyline (scene coordinates) from source to target."""
        source_pos, target_pos = self._endpoints()

        if self.routing == self.ROUTING_STRAIGHT:
            self._handle_pos = None
            return [source_pos, target_pos]

        source_dir = _port_direction(self.source)
        target_dir = _port_direction(self.target)
        a = source_pos + source_dir * ROUTE_STUB
        b = target_pos + target_dir * ROUTE_STUB

        # A horizontal exit normally gets a vertical middle segment (and vice versa). If the target
        # lies behind the exit direction, detour around the items with a middle segment parallel
        # to the exit instead of running back through the symbol.
        horizontal_exit = source_dir.x() != 0
        if horizontal_exit:
            target_ahead = (b.x() - a.x()) * source_dir.x() >= 0
        else:
            target_ahead = (b.y() - a.y()) * source_dir.y() >= 0
        self._mid_vertical = horizontal_exit == target_ahead

        if target_ahead:
            default_mid = (a.x() + b.x()) / 2 if horizontal_exit else (a.y() + b.y()) / 2
        else:
            default_mid = self._detour_coordinate(vertical_detour=horizontal_exit)

        m = self.route_mid if self.route_mid is not None else default_mid
        if self._mid_vertical:
            c1, c2 = QPointF(m, a.y()), QPointF(m, b.y())
        else:
            c1, c2 = QPointF(a.x(), m), QPointF(b.x(), m)

        self._handle_pos = (c1 + c2) / 2
        return _simplify_polyline([source_pos, a, c1, c2, b, target_pos])

    def _detour_coordinate(self, vertical_detour: bool) -> float:
        """y (or x) of a detour segment that passes between or around both connected items."""
        r1 = self.source.connectable.sceneBoundingRect()
        r2 = self.target.connectable.sceneBoundingRect()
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

    def _flow_direction(self) -> int:
        """+1: flow source->target, -1: target->source, 0: bidirectional/unknown."""
        s, t = self.source.type_uri, self.target.type_uri
        if s == S223.OutletConnectionPoint and t == S223.InletConnectionPoint:
            return 1
        if s == S223.InletConnectionPoint and t == S223.OutletConnectionPoint:
            return -1
        return 0

    def update_path(self, width: Optional[int] = None):
        try:
            color = medium_library[self.medium].get('color', None)
        except KeyError:
            color = (200, 200, 200)
        if width is None:
            width = connection_library[self.type_uri].get('width')

        self.prepareGeometryChange()
        self.setPen(QPen(QColor(*color), width, Qt.SolidLine, Qt.FlatCap, Qt.MiterJoin))

        points = self.route_points()
        self._points = points

        path = QPainterPath(points[0])
        for p in points[1:]:
            path.lineTo(p)

        self._draw_arrow(path, points)
        self.setPath(path)

    def _draw_arrow(self, path: QPainterPath, points: List[QPointF]):
        direction = self._flow_direction()
        if direction == 0 or len(points) < 2:
            return

        # Put the arrow in the middle of the longest segment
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
            midpoint.y() + arrow_size * math.sin(angle + math.radians(180 - arrow_angle / 2))
        )
        arrow_point2 = QPointF(
            midpoint.x() + arrow_size * math.cos(angle + math.radians(180 + arrow_angle / 2)),
            midpoint.y() + arrow_size * math.sin(angle + math.radians(180 + arrow_angle / 2))
        )
        arrow_tip = QPointF(
            midpoint.x() + (arrow_size / 2) * math.cos(angle),
            midpoint.y() + (arrow_size / 2) * math.sin(angle)
        )

        path.moveTo(arrow_point1)
        path.lineTo(arrow_tip)
        path.lineTo(arrow_point2)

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

        if self.isSelected() and self._handle_pos is not None:
            s = self.HANDLE_SIZE
            painter.setPen(QPen(QColor(0, 120, 215), 1))
            painter.setBrush(QBrush(Qt.white))
            painter.drawRect(QRectF(self._handle_pos.x() - s / 2, self._handle_pos.y() - s / 2, s, s))

    def _on_handle(self, scene_pos: QPointF) -> bool:
        return (self.isSelected() and self._handle_pos is not None and
                abs(scene_pos.x() - self._handle_pos.x()) <= self.HANDLE_SIZE and
                abs(scene_pos.y() - self._handle_pos.y()) <= self.HANDLE_SIZE)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self._on_handle(event.scenePos()):
            self._dragging_mid = True
            self._mid_before_drag = self.route_mid
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging_mid:
            pos = CanvasProperties.snap_to_grid(event.scenePos())
            self.route_mid = pos.x() if self._mid_vertical else pos.y()
            self.update_path()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._dragging_mid:
            self._dragging_mid = False
            new_value = self.route_mid
            if new_value != self._mid_before_drag and self.scene():
                self.route_mid = self._mid_before_drag
                command = ChangeAttributeCommand([self], 'route_mid', new_value, update_func=lambda c: c.update_path())
                push_command_to_scene(self.scene(), command)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        # Double click resets the route to automatic
        if self.route_mid is not None and self.scene():
            command = ChangeAttributeCommand([self], 'route_mid', None, update_func=lambda c: c.update_path())
            push_command_to_scene(self.scene(), command)
        event.accept()

    def hoverEnterEvent(self, event):
        width = connection_library[self.type_uri].get('width') + 2
        self.update_path(width)

    def hoverMoveEvent(self, event):
        self.setCursor(Qt.SizeHorCursor if self._mid_vertical else Qt.SizeVerCursor) \
            if self._on_handle(event.scenePos()) else self.unsetCursor()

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
        self.setZValue(0)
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
        for member in self.members:
            if not member.scene():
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
        if change == QGraphicsItem.ItemChildAddedChange or \
                change == QGraphicsItem.ItemChildRemovedChange or \
                change == QGraphicsItem.ItemSceneHasChanged:
            QTimer.singleShot(0, self.update_bounding_rect)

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
        self.setZValue(2.8)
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
