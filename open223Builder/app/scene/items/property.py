"""
`Property` (datapoint tag) and its `PropertyLeader`.
"""
from __future__ import annotations

import math
from typing import Optional, Union

import rdflib
from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem, QStyle

from open223Builder.app.scene.commands import MovePropertyAnchorCommand, MovePropertyCommand, S223
from open223Builder.core.brick import ExternalReference
from open223Builder.core.namespaces import BLDG, short_uuid
import logging

log = logging.getLogger(__name__)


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
        property.extra_aspects = list(prop_data.get('extra_aspects') or [])
        property.enumeration_kind = prop_data.get('enumeration_kind')
        # s223:hasRole is not defined for properties in 223P; roles read from a file are only carried along
        if prop_data.get('role') or prop_data.get('extra_roles'):
            property.role = prop_data.get('role')
            property.extra_roles = list(prop_data.get('extra_roles') or [])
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
            log.warning(f"Warning: Property type {property_type} not in allowed list. Defaulting to s223:Property.")
            property_type = S223.Property

        self.parent_item = parent_item
        self._property_type = property_type or S223.Property
        self.inst_uri = inst_uri if inst_uri else BLDG[short_uuid()]
        self._label: str = str()
        self._comment: str = str()

        self._aspect = None
        self.extra_aspects: list = []      # further s223:hasAspect values read from a file (kept, not edited)
        # s223:hasEnumerationKind (EnumerableProperty, e.g. s223:Binary-OnOff); Inspector row 'Enumeration kind'
        self.enumeration_kind: Optional[rdflib.URIRef] = None
        self._external_reference: Optional[ExternalReference] = None
        self._brick_class: Optional[rdflib.URIRef] = None
        self._internal_reference: Optional[rdflib.URIRef] = None
        # qudt:isDeltaQuantity true: the value is a difference (differential sensor with
        # s223:hasReferenceLocation); only written for quantifiable properties
        self.delta_quantity: bool = False
        self._value = str()
        self._medium = None
        # origin in a datapoint template, e.g. "AGG_PPE_E1_AMEV1/HZV.MOT.SB~01" (core/bactwin.py)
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
            log.warning(f"Warning: Invalid property type {value}. Keeping {self._property_type}.")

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
        if value is not None and value.is_empty() and not value.node:
            value = None        # an empty reference node from a file is kept (the link to it would be lost)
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
        # only IRIs are valid (223P: sh:class s223:Property); literals are dropped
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
            log.warning(f"Warning: Invalid type for unit: {type(value)}. Expected URIRef or None.")

    @property
    def quantity_kind(self) -> Optional[rdflib.URIRef]:
        return self._quantity_kind

    @quantity_kind.setter
    def quantity_kind(self, value: Optional[rdflib.URIRef]):
        if value is None or isinstance(value, rdflib.URIRef):
            self._quantity_kind = value
        else:
            log.warning(f"Warning: Invalid type for quantity_kind: {type(value)}. Expected URIRef or None.")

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


# imported last: these modules import this one (runtime use only, no import cycle at load time)
from open223Builder.app.scene.items.base import CanvasProperties, push_command_to_scene  # noqa: E402
from open223Builder.app.scene.items.connectable import ConnectableItem, DomainSpace  # noqa: E402
from open223Builder.app.scene.items.connection import Connection  # noqa: E402
from open223Builder.app.scene.items.ports import ConnectionPoint  # noqa: E402
