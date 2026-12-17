"""
`SystemItem` / `ZoneItem`: dashed frames around their members; `systems_of`.
"""
from __future__ import annotations

from typing import List

import rdflib
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPainterPathStroker, QPen
from PySide6.QtWidgets import QGraphicsItem, QStyle

from open223Builder.core.library import NO_DOMAIN_STYLE, domain_styles
from open223Builder.core.namespaces import BLDG, short_uuid, to_label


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
        self.extra_roles: list[rdflib.URIRef] = []  # further s223:hasRole values; `role` stays the primary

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
        self.extra_roles = []       # zones have no s223:hasRole in 223P; kept for code shared with systems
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


# imported last: these modules import this one (runtime use only, no import cycle at load time)
from open223Builder.app.scene.items.base import Z_SYSTEM, Z_ZONE, call_later  # noqa: E402
from open223Builder.app.scene.items.connectable import ConnectableItem, DomainSpace  # noqa: E402
from open223Builder.app.scene.items.spaces import PhysicalSpace  # noqa: E402
