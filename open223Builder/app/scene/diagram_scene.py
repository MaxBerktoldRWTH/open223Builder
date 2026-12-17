"""
`DiagramScene`: the one QGraphicsScene (grid, sheets, pages, location tags, badges, mapsTo lines).
"""
from typing import Dict, Optional

import rdflib
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsScene

from open223Builder.core.pipeline import ProjectPipeline
from open223Builder.app.scene import canvas_settings, layers, relation_picker, relations
from open223Builder.app.scene.items import (
    CanvasProperties, ConnectableItem, Connection, ConnectionPoint, DomainSpace, PhysicalSpace, Property
)
from open223Builder.app.scene.pages import PageManager
from open223Builder.app.scene.sheets import MapsToLink, SheetManager, paint_sheet
from open223Builder.core import model_io


class DiagramScene(QGraphicsScene):
    """Custom scene to draw location indicator lines in the foreground."""

    MARKER_COLORS = {
        "Violation": QColor(210, 40, 40),
        "Warning": QColor(230, 150, 0),
        "Convention": QColor(122, 61, 184),     # only findings of project conventions (F7)
    }
    MARKER_RADIUS = 7
    OVERLAY_MARGIN = 40     # badges/markers reach this far beyond their item (drawForeground)

    def __init__(self, parent=None):
        super().__init__(parent)
        # PySide6 keeps no Python reference for items added with addItem: once the last Python
        # reference goes, a later parentItem()/items() call can hand out a new Python-owned wrapper
        # that deletes the item (hidden spaces vanished). The scene keeps its top-level items alive.
        self._python_items = set()
        self.show_location_lines = False  # dashed lines equipment -> room (tags are always shown)
        self.show_location_tags = True
        self.show_sensor_lines = False     # sensor relation lines for all items (selected items: always)
        self.show_actuator_lines = False   # actuator relation lines for all items (selected items: always)
        self.relation_pick = None   # running relation_picker.PickMode (pick a target on the canvas)
        self.show_page_references = True   # dashed stubs to connected elements on other pages
        self.show_validation_markers = True
        self.hidden_layers = set()  # display layers switched off (app/scene/layers.py), view only
        self.sheets = SheetManager()  # interior sheets of equipment (drill-down views)
        self.pages = PageManager(self)  # diagram pages and proxies of elements on further pages
        self.hide_overlays = False  # set while exporting
        # size of the main diagram (saved as visu:canvas); grid/frame painted in drawBackground
        self.canvas_width = CanvasProperties.width
        self.canvas_height = CanvasProperties.height
        self.paint_canvas = True    # False for off-screen scenes (thumbnails)
        self.loaded_canvas = None   # canvas settings found by the last load_from_turtle
        self.loaded_project_pipeline = None    # pipeline.ProjectPipeline found by the last load_from_turtle
        self.project_pipeline = ProjectPipeline()   # project rows of the validation pipeline (visu:knowledgeFile)
        # inst_uri -> marker key: "Violation" / "Warning" (223P) or "source:<label>" (further shapes)
        self.validation_markers: Dict[rdflib.URIRef, str] = {}
        self.MARKER_COLORS = dict(DiagramScene.MARKER_COLORS)   # + one colour per further shapes file
        self._reset_model_io()

    def _reset_model_io(self):
        """State of load_from_turtle for models from other tools (core/model_io.py)."""
        self.passthrough = model_io.PassThrough()  # triples the builder does not handle, saved unchanged
        self.flow_hints = {}       # connection IRI -> (connectsFrom, connectsTo) of the last loads
        self.unplaced_items = []   # items loaded without visu:position (input for the auto layout)
        self.load_report = {}

    def set_validation_markers(self, markers: Dict[rdflib.URIRef, str], colors: Optional[Dict[str, str]] = None):
        """`colors`: marker key -> "#rrggbb" for the further shapes files ("source:<label>")."""
        self.validation_markers = markers
        if colors:
            for key, color in colors.items():
                self.MARKER_COLORS[key] = QColor(color)
        self.update()

    def _marker_anchor(self, item) -> Optional[QPointF]:
        """Scene position for the validation badge of an item."""
        if isinstance(item, Connection):
            points = getattr(item, '_points', [])
            if len(points) >= 2:
                i = len(points) // 2
                return (points[i - 1] + points[i]) / 2
            return item.sceneBoundingRect().center()
        rect = item.sceneBoundingRect()
        if isinstance(item, (ConnectionPoint, Property)):
            return rect.topRight()
        return QPointF(rect.right() - 2, rect.top() + 2)

    def _draw_validation_markers(self, painter: QPainter, items=None):
        if not self.validation_markers:
            return
        r = self.MARKER_RADIUS
        font = painter.font()
        font.setBold(True)
        font.setPixelSize(11)
        painter.setFont(font)
        for item in (self.items() if items is None else items):
            severity = self.validation_markers.get(getattr(item, 'inst_uri', None))
            if severity not in self.MARKER_COLORS or not layers.shown(item):
                continue
            anchor = self._marker_anchor(item)
            if anchor is None:
                continue
            badge = QRectF(anchor.x() - r, anchor.y() - r, 2 * r, 2 * r)
            painter.setPen(QPen(Qt.white, 1.5))
            painter.setBrush(QBrush(self.MARKER_COLORS[severity]))
            painter.drawEllipse(badge)
            painter.setPen(QPen(Qt.white))
            painter.drawText(badge, Qt.AlignCenter, "!")

    def drawBackground(self, painter: QPainter, rect):
        super().drawBackground(painter, rect)
        canvas_settings.paint_canvas(painter, self, rect)
        for page in self.pages.pages:
            if not page.is_main:
                canvas_settings.paint_canvas(painter, self, rect, page.rect())
        for owner in self.sheets.owners():
            paint_sheet(painter, self.sheets, owner, rect, CanvasProperties.grid_size)

    # --- mapsTo lines: selectable view items, rebuilt from cp.maps_to ------------------------

    def sync_maps_to_links(self):
        """Create/remove/re-route the MapsToLink items so that they match the cp.maps_to relations."""
        links = self.__dict__.setdefault('_maps_to_links', {})
        wanted = {}
        if self.sheets.owners():
            for item in self.items():
                if isinstance(item, ConnectionPoint) and item.maps_to is not None:
                    wanted[item] = links.get(item)
        for cp, link in list(links.items()):
            if cp not in wanted:
                if link.scene() is self:
                    self.removeItem(link)
                del links[cp]
                if cp.scene() is self:
                    cp.update_appearance()      # mapping removed: own color again
        for cp, link in wanted.items():
            if link is None:
                link = MapsToLink(cp)
                links[cp] = link
            cp.update_appearance()          # port color is shared with the mapsTo partner (port_color)
            visible = link.update_path(self.sheets)
            if visible and link.scene() is None:
                self.addItem(link)
                link.setOpacity(0.0 if 'maps_to' in self.hidden_layers else 1.0)
            elif not visible and link.scene() is self:
                self.removeItem(link)

    def update_maps_to_links(self):
        for link in self.__dict__.get('_maps_to_links', {}).values():
            if link.scene() is self:
                link.update_path(self.sheets)

    def clear(self):
        # drop Python references to the links before Qt deletes them (QGraphicsItems are no QObjects)
        self.__dict__.get('_maps_to_links', {}).clear()
        self.__dict__.get('_system_items', {}).clear()      # items.systems_of registry
        relation_picker.cancel_pick(self)
        self.pages.reset()          # proxies are deleted by Qt below
        self._reset_model_io()
        super().clear()
        self._python_items.clear()

    def addItem(self, item):
        self._python_items.add(item)
        super().addItem(item)

    def removeItem(self, item):
        super().removeItem(item)
        self._python_items.discard(item)

    def drawForeground(self, painter: QPainter, rect):
        super().drawForeground(painter, rect)

        if self.hide_overlays:
            return

        # Performance: this runs on every repaint of every view. Badges and markers sit on or next to
        # their item, so only the items near the exposed area are needed (BSP index query, no
        # sorting of the whole scene). Overlays that span the scene (lines, location tags looking up
        # rooms, system frames on pages) share one full item list per repaint.
        near = self.items(rect.adjusted(-self.OVERLAY_MARGIN, -self.OVERLAY_MARGIN,
                                        self.OVERLAY_MARGIN, self.OVERLAY_MARGIN),
                          Qt.IntersectsItemBoundingRect)
        all_items = None

        def everything():
            nonlocal all_items
            if all_items is None:
                all_items = self.items()
            return all_items

        painter.save()
        cps = [item for item in near if isinstance(item, ConnectionPoint)]
        self._draw_mapped_markers(painter, cps)
        self._draw_container_badges(painter, near)
        if self.show_location_tags:
            self._draw_location_tags(painter, rect, everything)
        painter.restore()

        if self.show_validation_markers:
            painter.save()
            self._draw_validation_markers(painter, near)
            painter.restore()

        # pages: references to other pages, "shown on n pages" badges, frames/badges of proxies
        self.pages.paint_overlay(painter, rect, self.validation_markers if self.show_validation_markers else None,
                                 self.MARKER_COLORS, items=everything)

        if self.show_location_lines:
            painter.save()
            self._draw_location_lines(painter, everything())
            painter.restore()

        # sensor / actuator relation lines and the pick-mode highlight (app/scene/relation_picker.py)
        relation_picker.paint(self, painter, rect, items=everything)

    # --- overlays ------------------------------------------------------------------------

    @staticmethod
    def _tag(painter: QPainter, anchor: QPointF, text: str, color: QColor, align_right=False) -> QRectF:
        font = QFont()
        font.setPixelSize(10)
        painter.setFont(font)
        width = painter.fontMetrics().horizontalAdvance(text) + 18
        left = anchor.x() - width if align_right else anchor.x()
        box = QRectF(left, anchor.y(), width, 15)
        painter.setPen(QPen(color, 1))
        painter.setBrush(QBrush(QColor(255, 255, 255, 230)))
        painter.drawRoundedRect(box, 7, 7)
        # tiny house symbol
        hx, hy = box.left() + 5, box.top() + 4
        house = QPainterPath()
        house.moveTo(hx, hy + 3)
        house.lineTo(hx + 3.5, hy)
        house.lineTo(hx + 7, hy + 3)
        house.lineTo(hx + 6, hy + 3)
        house.lineTo(hx + 6, hy + 7)
        house.lineTo(hx + 1, hy + 7)
        house.lineTo(hx + 1, hy + 3)
        house.closeSubpath()
        painter.setBrush(QBrush(color))
        painter.setPen(Qt.NoPen)
        painter.drawPath(house)
        painter.setPen(color)
        painter.drawText(box.adjusted(14, 0, -3, 0), Qt.AlignVCenter | Qt.AlignLeft, text)
        return box

    def _draw_location_tags(self, painter: QPainter, exposed: QRectF, all_items=None):
        """Room of equipment (hasPhysicalLocation) and DomainSpaces (encloses) as a small tag, unless
        the item is drawn inside that room anyway. `all_items`: callable returning self.items()
        (shared by the overlays of one repaint)."""
        candidates = [i for i in self.items(exposed.adjusted(-200, -50, 200, 50), Qt.IntersectsItemBoundingRect)
                      if isinstance(i, ConnectableItem) and layers.shown(i)]
        if not candidates:
            return
        spaces = {i.inst_uri: i for i in (all_items() if all_items else self.items())
                  if isinstance(i, PhysicalSpace)}
        enclosing = {}
        for space in spaces.values():
            for uri in space.enclosed_domain_spaces:
                enclosing.setdefault(uri, []).append(space)
        for item in candidates:
            if isinstance(item, DomainSpace):
                rooms = enclosing.get(item.inst_uri, [])
            else:
                rooms = [spaces[item.physical_location_uri]] if item.physical_location_uri in spaces else []
            if not rooms:
                continue
            box = item.sceneBoundingRect()
            if not box.intersects(exposed.adjusted(-200, -50, 200, 50)):
                continue
            # rooms the item is drawn inside need no tag
            rooms = [r for r in rooms if not (layers.shown(r) and r.sceneBoundingRect().contains(box.center()))]
            if not rooms:
                continue
            color = QColor(70, 90, 140) if isinstance(item, DomainSpace) else QColor(95, 95, 95)
            text = ", ".join(sorted(relations.display_name(r) for r in rooms))
            self._tag(painter, QPointF(box.left(), box.bottom() + 3), text, color)

    def _draw_container_badges(self, painter: QPainter, items=None):
        """Equipment that contains other equipment gets a small badge (double-click opens it)."""
        font = QFont()
        font.setPixelSize(10)
        font.setBold(True)
        for item in (self.items() if items is None else items):
            if not relations.is_equipment(item) or not layers.shown(item):
                continue
            count =len([c for c in item.contained_items if c.scene() is self])
            if not count:
                continue
            box = item.sceneBoundingRect()
            badge = QRectF(box.right() - 8, box.bottom() - 8, 22, 15)
            painter.setFont(font)
            painter.setPen(QPen(QColor(40, 40, 40), 1))
            painter.setBrush(QBrush(QColor(255, 236, 170)))
            painter.drawRoundedRect(badge, 4, 4)
            painter.drawText(badge, Qt.AlignCenter, f"▸{count}")

    def _draw_mapped_markers(self, painter: QPainter, cps):
        """Ring around connection points that map to a port of their container (s223:mapsTo)."""
        painter.setBrush(Qt.NoBrush)
        for cp in cps:
            if cp.maps_to is None or cp.maps_to.scene() is None or not layers.shown(cp):
                continue
            center = cp.mapToScene(QPointF(cp.pos_x, cp.pos_y))
            painter.setPen(QPen(QColor(40, 40, 40), 1.2, Qt.DotLine))
            painter.drawEllipse(center, 9, 9)

    def _draw_location_lines(self, painter: QPainter, items=None):
        """Dashed line equipment -> room, per page/sheet: only between representations drawn on
        the same view (home item or proxy). Rooms on another page, hidden rooms (tree only, often
        at the origin) and rooms on another interior sheet get no line – otherwise the line would
        cross page regions (e.g. after an IFC import with one page per storey/network)."""
        line_pen = QPen(QColor(120, 120, 120), 1, Qt.DashLine)
        painter.setPen(line_pen)
        painter.setBrush(Qt.NoBrush)
        items = self.items() if items is None else items
        spaces = {i.inst_uri: i for i in items if isinstance(i, PhysicalSpace) and layers.shown(i)}
        for item in items:
            if not (relations.is_equipment(item) and layers.shown(item)):
                continue
            room = spaces.get(item.physical_location_uri)
            if room is None:
                continue
            for view, rep in self.pages.representations(item):
                room_rep = self.pages.representation_on(room, view)
                if room_rep is None or not layers.shown(rep):
                    continue
                painter.drawLine(relation_picker._rect_of(rep).center(),
                                 relation_picker._rect_of(room_rep).center())

    def toggle_location_lines(self):
        """Toggles the visibility of physical location lines and updates the scene."""
        self.show_location_lines = not self.show_location_lines
        self.update()  # Trigger a repaint of the scene foreground/background
