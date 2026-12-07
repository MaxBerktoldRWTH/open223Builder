"""
Diagram pages: several diagrams (e.g. "Heating", "Ventilation") of one model.

All items live in ONE QGraphicsScene (one undo history, one save/load, one validation run), as for
the interior sheets (app/scene/sheets.py). Every page is a region of the scene:

    page with slot k:   origin (k * PAGE_STRIDE, 0), size page.width × page.height
    interior sheets:    unchanged, y >= SHEET_BASE_Y (x < PAGE_STRIDE / 2)

The first page ("Main", slot 0) is the former main diagram, so old files keep their coordinates.
Which page a home item is on follows from its position (`PageManager.page_of`); one Canvas tab per
page shows only that page's region.

An element can be shown on several pages: its canvas item (home representation) is on one page,
proxies (app/scene/proxies.py) on the others. A connection is drawn on the page it was drawn on if both
of its ends are shown there, else on the first page that shows both; on every further page that
shows both ends it gets a ProxyConnection; where only one end is shown, a page reference stub
("→ Ventilation: AHU-1") is painted at the port. All of this is derived in `PageManager.refresh()`
after every history change.

File format (layout only, `visu:` predicates, dropped by 'Export → RDF Model with Options' without layout):

    visu:page_ab12 visu:pageLabel "Heating" ; visu:order 1 ; visu:width 3000 ; visu:height 2000 .
    bldg:pump  visu:onPage visu:page_ab12 ; visu:positionX … (relative to the page) .
    bldg:coil  visu:representation [ visu:onPage visu:page_ab12 ; visu:positionX … ; visu:rotation 0 ] .
    bldg:cnx   visu:representation [ visu:onPage visu:page_ab12 ; visu:routeMid … ]   (proxy route)
    bldg:cnx   visu:representation [ visu:onPage visu:page_main ; visu:hidden true ]  (hidden there)

See documentation/PAGES_SPEC.md.
"""
import math
from typing import Dict, List, Optional, Tuple

import rdflib
from rdflib import BNode, Literal
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QPainter, QPen, QColor, QBrush, QFont

from open223Builder.core.namespaces import VISU, short_uuid
from open223Builder.core.library import medium_library
from open223Builder.app.scene.items import (
    CanvasProperties, ConnectableItem, DomainSpace, PhysicalSpace, Connection, SystemItem, ZoneItem,
    _port_direction, port_scene_pos, shift_bends, bends_to_text, bends_from_text,
)
from open223Builder.app.scene.commands import (
    Command, CompoundCommand, MoveItemsCommand, SetVisibleCommand, ChangeAttributeCommand,
)
from open223Builder.app.scene.sheets import SHEET_BASE_Y, FRAME_MARGIN
from open223Builder.app.scene.proxies import ProxyItem, ProxyConnection, is_proxy, model_item

# multiple of all usual grid sizes (5 … 100 px), so page origins stay on the grid
PAGE_STRIDE = 100800
PAGE_NS = str(VISU)
MAIN_PAGE_URI = rdflib.URIRef(PAGE_NS + "page_main")
STUB_LENGTH = 30


def _visu(name: str) -> rdflib.URIRef:
    return rdflib.URIRef(PAGE_NS + name)


# VISU terms of this module (namespaces.VISU is a DefinedNamespace; these are declared there too)
V_PAGE_LABEL = _visu("pageLabel")
V_ORDER = _visu("order")
V_ON_PAGE = _visu("onPage")
V_REPRESENTATION = _visu("representation")
V_MAIN = _visu("mainPage")


def _top(item):
    while item.parentItem() is not None:
        item = item.parentItem()
    return item


def _name(item) -> str:
    label = getattr(item, 'label', '') or ''
    if label:
        return label
    return str(getattr(item, 'type_uri', '')).split('#')[-1] or "element"


class Page:
    """One diagram page. The main page (slot 0) takes its size from the scene's canvas settings."""

    def __init__(self, manager: 'PageManager', uri, label: str, slot: int, order: int,
                 width: Optional[int] = None, height: Optional[int] = None):
        self.manager = manager
        self.uri = uri
        self.label = label
        self.slot = slot
        self.order = order
        self._width = int(width or CanvasProperties.width)
        self._height = int(height or CanvasProperties.height)

    def __repr__(self):
        return f"Page({self.label!r}, slot={self.slot}, order={self.order})"

    @property
    def is_main(self) -> bool:
        return self.slot == 0

    @property
    def origin(self) -> QPointF:
        return QPointF(self.slot * PAGE_STRIDE, 0)

    @property
    def width(self) -> int:
        scene = self.manager.scene
        return int(scene.canvas_width) if self.is_main and hasattr(scene, 'canvas_width') else self._width

    @width.setter
    def width(self, value):
        if self.is_main and hasattr(self.manager.scene, 'canvas_width'):
            self.manager.scene.canvas_width = int(value)
        else:
            self._width = int(value)

    @property
    def height(self) -> int:
        scene = self.manager.scene
        return int(scene.canvas_height) if self.is_main and hasattr(scene, 'canvas_height') else self._height

    @height.setter
    def height(self, value):
        if self.is_main and hasattr(self.manager.scene, 'canvas_height'):
            self.manager.scene.canvas_height = int(value)
        else:
            self._height = int(value)

    def rect(self) -> QRectF:
        o = self.origin
        return QRectF(o.x(), o.y(), self.width, self.height)


class PageManager:
    """Pages of one scene (scene.pages) and the proxies on them."""

    def __init__(self, scene):
        self.scene = scene
        self.reset()

    def reset(self):
        """Back to one empty main page. Call before scene.clear(): drops all proxy references.
        The main page object is kept (the main Canvas refers to it)."""
        main = next((p for p in getattr(self, 'pages', []) if p.is_main), None)
        if main is None:
            main = Page(self, MAIN_PAGE_URI, "Main", 0, 0)
        main.uri, main.label, main.order = MAIN_PAGE_URI, "Main", 0
        self.pages: List[Page] = [main]
        self.proxies: Dict[object, Dict[Page, ProxyItem]] = {}
        self._conn_proxies: Dict[Tuple[Connection, Page], ProxyConnection] = {}
        self.hidden_connections: Dict[Connection, set] = {}
        self.stubs = []          # (page, cp, start, end, text, target element), painted in the foreground
        self._stub_hits = []     # (QRectF, target element, page) for clicks
        self._home_cache = None  # {item: home view} while refresh() runs (nothing moves meanwhile)

    clear = reset

    # --- pages ---------------------------------------------------------------------------------

    @property
    def main(self) -> Page:
        return next(p for p in self.pages if p.is_main)

    def ordered(self) -> List[Page]:
        return sorted(self.pages, key=lambda p: (p.order, p.slot))

    def has_several(self) -> bool:
        return len(self.pages) > 1

    def page_by_uri(self, uri) -> Optional[Page]:
        return next((p for p in self.pages if p.uri == uri), None)

    def new_page(self, label: str, width=None, height=None, uri=None) -> Page:
        """A new page object (not added yet: use AddPageCommand)."""
        slots = {p.slot for p in self.pages}
        slot = max(slots) + 1
        order = max(p.order for p in self.pages) + 1
        return Page(self, uri or rdflib.URIRef(PAGE_NS + "page_" + short_uuid()), label, slot, order,
                    width or CanvasProperties.width, height or CanvasProperties.height)

    def page_at(self, scene_pos: QPointF) -> Optional[Page]:
        """Page whose region contains scene_pos (None on interior sheets / outside any page)."""
        if scene_pos.y() >= SHEET_BASE_Y - FRAME_MARGIN:
            return None
        slot = max(0, int(math.floor(scene_pos.x() / PAGE_STRIDE + 0.5)))
        return next((p for p in self.pages if p.slot == slot), None)

    @staticmethod
    def _region(page: Page, margin: float = 2000) -> QRectF:
        """Scene band of a page slot (see page_at) plus a margin for frames and labels."""
        left = page.origin.x() - PAGE_STRIDE / 2
        top = -PAGE_STRIDE / 2
        return QRectF(left, top, PAGE_STRIDE, SHEET_BASE_Y - top).adjusted(-margin, -margin, margin, 0)

    def page_of(self, item) -> Optional[Page]:
        """Page an item is drawn on (proxies: their page; items on interior sheets: None)."""
        if item is None:
            return None
        if is_proxy(item):
            return item.page
        if isinstance(item, Connection):
            if not hasattr(item, '_drawn_view'):          # not refreshed yet: page of its source
                return self.page_of(item.source.connectable)
            view = self.drawn_view(item)
            return view if isinstance(view, Page) else None
        if isinstance(item, SystemItem):
            members = [m for m in item.members if m.scene() is self.scene]
            return self.page_of(members[0]) if members else None
        top = _top(item)
        if top.scene() is None:
            return None
        if top is not item and is_proxy(top):
            return top.page
        return self.page_at(top.sceneBoundingRect().center())

    def home_view(self, item):
        """Where the home item is drawn: the container whose interior sheet it is on, else its page."""
        cache = self._home_cache if not isinstance(item, Connection) else None
        if cache is not None and item in cache:
            return cache[item]
        sheets = getattr(self.scene, 'sheets', None)
        owner = sheets.sheet_of(item) if sheets is not None else None
        view = owner if owner is not None else self.page_of(item)
        if cache is not None:
            cache[item] = view
        return view

    # --- representations -------------------------------------------------------------------------

    def register(self, proxy: ProxyItem):
        self.proxies.setdefault(proxy.proxy_home, {})[proxy.page] = proxy

    def unregister(self, proxy: ProxyItem):
        by_page = self.proxies.get(proxy.proxy_home, {})
        if by_page.get(proxy.page) is proxy:
            del by_page[proxy.page]
            if not by_page:
                self.proxies.pop(proxy.proxy_home, None)

    def proxy_on(self, element, page) -> Optional[ProxyItem]:
        proxy = self.proxies.get(element, {}).get(page)
        return proxy if proxy is not None and proxy.scene() is self.scene else None

    def proxies_of(self, element) -> List[ProxyItem]:
        """Live proxies of an element, in page order."""
        order = {p: i for i, p in enumerate(self.ordered())}
        found = [p for p in self.proxies.get(element, {}).values()
                 if p.scene() is self.scene and p.page in order]
        return sorted(found, key=lambda p: order[p.page])

    def all_proxies(self) -> List[ProxyItem]:
        return [p for by_page in self.proxies.values() for p in by_page.values()
                if p.scene() is self.scene and p.isVisible()]

    def representation_on(self, element, view):
        """The item that draws `element` on `view` (a Page or a sheet owner), or None."""
        if element is None or element.scene() is not self.scene or view is None:
            return None
        if self.home_view(element) is view:
            return element if element.isVisible() else None
        if isinstance(view, Page):
            proxy = self.proxy_on(element, view)
            return proxy if proxy is not None and proxy.isVisible() else None
        return None

    def representations(self, element) -> list:
        """[(view, item)]: the home item (if drawn) and the proxies of an element."""
        result = []
        if element.scene() is self.scene and element.isVisible():
            view = self.home_view(element)
            if view is not None:
                result.append((view, element))
        for proxy in self.proxies_of(element):
            if proxy.isVisible():
                result.append((proxy.page, proxy))
        return result

    def pages_showing(self, element) -> List[Page]:
        return [view for view, _ in self.representations(element) if isinstance(view, Page)]

    def items_on(self, page: Page) -> list:
        """Top-level representations (home items and proxies) drawn on a page."""
        result = []
        for item in self.scene.items():
            if item.parentItem() is not None or not item.isVisible():
                continue
            if is_proxy(item) and isinstance(item, ProxyItem):
                if item.page is page:
                    result.append(item)
            elif isinstance(item, (ConnectableItem, PhysicalSpace)) and self.page_of(item) is page:
                result.append(item)
        return result

    # --- connections -----------------------------------------------------------------------------

    def drawn_view(self, conn: Connection):
        return getattr(conn, '_drawn_view', None)

    def _drawn_view_for(self, conn: Connection, ordered: List[Page]):
        src, tgt = conn.source.connectable, conn.target.connectable
        candidates = []
        if conn.page in self.pages:
            candidates.append(conn.page)
        hs, ht = self.home_view(src), self.home_view(tgt)
        if hs is ht and hs is not None:
            candidates.append(hs)
        candidates += ordered
        for view in candidates:
            rs, rt = self.representation_on(src, view), self.representation_on(tgt, view)
            if rs is not None and rt is not None:
                return view, rs, rt
        return None, None, None

    def refresh(self):
        """Derive what every page shows: proxy state, where each connection is drawn, connection
        proxies and page reference stubs. Called after every history change."""
        self._home_cache = {}       # home_view is asked ~17 times per connection
        try:
            self._refresh()
        finally:
            self._home_cache = None

    def _refresh(self):
        scene = self.scene
        for element, by_page in list(self.proxies.items()):
            for page, proxy in list(by_page.items()):
                if proxy.scene() is not scene:
                    continue
                alive = element.scene() is scene and page in self.pages
                if proxy.isVisible() != alive:
                    if not alive and proxy.isSelected():
                        proxy.setSelected(False)
                    proxy.setVisible(alive)
                if alive:
                    proxy.setZValue(element.zValue())
                    proxy.refresh_ports()

        ordered = self.ordered()
        wanted = {}
        stubs = []
        connections = [i for i in scene.items() if isinstance(i, Connection)]
        for conn in connections:
            src, tgt = conn.source.connectable, conn.target.connectable
            view, rs, rt = self._drawn_view_for(conn, ordered)
            if view is None and src.isVisible() and tgt.isVisible() and \
                    not (isinstance(self.home_view(src), Page) and isinstance(self.home_view(tgt), Page)):
                # an end inside equipment (interior sheet), the other one elsewhere (e.g. models from
                # other tools): draw as before, one line between the sheets
                conn._drawn_view = self.home_view(src)
                conn.end_reps = None
                if not conn.isVisible():
                    conn.setVisible(True)
            else:
                conn._drawn_view = view
                conn.end_reps = None if view is None else \
                    (rs if is_proxy(rs) else None, rt if is_proxy(rt) else None)
                if conn.isVisible() != (view is not None):
                    if view is None and conn.isSelected():
                        conn.setSelected(False)
                    conn.setVisible(view is not None)
            hidden = self.hidden_connections.get(conn, set())
            for page in ordered:
                if page is conn._drawn_view:
                    continue
                ps, pt = self.representation_on(src, page), self.representation_on(tgt, page)
                if ps is not None and pt is not None:
                    if page not in hidden:
                        wanted[(conn, page)] = (ps if is_proxy(ps) else None, pt if is_proxy(pt) else None)
                    continue
                for end_cp, end_rep, other in ((conn.source, ps, tgt), (conn.target, pt, src)):
                    if end_rep is not None:
                        stubs.append(self._stub(page, end_cp, end_rep, other))

        for key, reps in wanted.items():
            proxy = self._conn_proxies.get(key)
            if proxy is None:
                proxy = self._conn_proxies[key] = ProxyConnection(*key)
            proxy.end_reps = reps
            if proxy.scene() is None:
                scene.addItem(proxy)
            proxy.update_path()
        for key, proxy in list(self._conn_proxies.items()):
            if key not in wanted and proxy.scene() is scene:
                if proxy.isSelected():
                    proxy.setSelected(False)
                scene.removeItem(proxy)
        for conn in connections:
            conn.refresh_path()         # re-routes only connections whose ends/style changed
        self.stubs = stubs

    def _stub(self, page, cp, rep, other):
        rep = rep if is_proxy(rep) else None
        start = port_scene_pos(cp, rep)
        direction = _port_direction(cp, rep)
        end = start + direction * STUB_LENGTH
        where = [p.label for p in self.pages_showing(other)]
        sheets = getattr(self.scene, 'sheets', None)
        owner = sheets.sheet_of(other) if sheets is not None and other.scene() is self.scene else None
        if owner is not None and other.isVisible():
            where.append(f"inside {_name(owner)}")
        text = f"→ {', '.join(where) if where else 'not drawn'}: {_name(other)}"
        return page, cp, start, end, text, other

    def connection_proxies(self, connection=None) -> List[ProxyConnection]:
        return [p for (c, _), p in self._conn_proxies.items()
                if p.scene() is self.scene and (connection is None or c is connection)]

    # --- keeping paths up to date while dragging ---------------------------------------------------

    def _cps(self, element):
        return set(getattr(element, 'connection_points', []))

    def element_moved(self, element):
        """A home item moved: connection proxies that end at it (on its page) follow."""
        if not self._conn_proxies:
            return
        cps = self._cps(element)
        if not cps:
            return
        for (conn, _), proxy in self._conn_proxies.items():
            if proxy.scene() is self.scene and (conn.source in cps or conn.target in cps):
                proxy.update_path()

    def proxy_moved(self, proxy: ProxyItem):
        """A proxy moved/resized/rotated: connections drawn to it follow."""
        for cp in self._cps(proxy.proxy_home):
            conn = cp.connected_to
            if conn is None:
                continue
            if conn.end_reps and proxy in conn.end_reps:
                conn.update_path()
            other = self._conn_proxies.get((conn, proxy.page))
            if other is not None and other.scene() is self.scene:
                other.update_path()

    def element_changed(self, element):
        """Ports / size of the home item changed: its proxies follow."""
        for proxy in self.proxies_of(element):
            proxy.refresh_ports()
            self.proxy_moved(proxy)

    # --- overlays ------------------------------------------------------------------------------

    def paint_overlay(self, painter: QPainter, exposed: QRectF, markers=None, marker_colors=None,
                      items=None):
        """Page reference stubs, 'shown on n pages' badges, system frames of proxies and
        validation badges of proxies (DiagramScene.drawForeground). `items`: optional callable
        returning scene.items(), shared by the overlays of one repaint."""
        if not self.proxies and not self.stubs and not self.has_several():
            return
        painter.save()
        font = QFont()
        font.setPixelSize(10)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        self._stub_hits = []
        stubs = self.stubs if getattr(self.scene, 'show_page_references', True) else []
        for page, cp, start, end, text, other in stubs:
            if not exposed.adjusted(-300, -60, 300, 60).contains(start):
                continue
            try:
                color = QColor(*cp.port_color())     # role color (supply/return) or medium color
            except (KeyError, TypeError, AttributeError):
                color = QColor(120, 120, 120)
            painter.setPen(QPen(color, 2.5, Qt.DashLine))
            painter.drawLine(start, end)
            width = metrics.horizontalAdvance(text) + 10
            box = QRectF(end.x(), end.y() - 8, width, 16)
            if end.x() < start.x():
                box.moveRight(end.x())
            elif end.y() != start.y():
                box.moveLeft(end.x() - width / 2)
                box.moveTop(end.y() - 16 if end.y() < start.y() else end.y())
            painter.setPen(QPen(QColor(70, 70, 70), 1))
            painter.setBrush(QBrush(QColor(255, 255, 240, 235)))
            painter.drawRoundedRect(box, 4, 4)
            painter.setPen(QColor(40, 40, 40))
            painter.drawText(box, Qt.AlignCenter, text)
            self._stub_hits.append((box, other, page))

        # elements shown on several pages: badge with the number of pages
        bold = QFont(font)
        bold.setBold(True)
        painter.setFont(bold)
        for element in list(self.proxies):
            reps = self.representations(element)
            pages = [v for v, _ in reps if isinstance(v, Page)]
            if len(reps) < 2:
                continue
            for view, rep in reps:
                rect = rep.mapRectToScene(QRectF(0, 0, rep.width, rep.height)) if is_proxy(rep) \
                    else rep.sceneBoundingRect()
                if not rect.intersects(exposed):
                    continue
                badge = QRectF(rect.left() - 6, rect.top() - 6, 22, 13)
                painter.setPen(QPen(QColor(0, 90, 170), 1))
                painter.setBrush(QBrush(QColor(225, 238, 255)))
                painter.drawRoundedRect(badge, 4, 4)
                # two overlapping sheets + number of drawings
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(QRectF(badge.left() + 3, badge.top() + 3, 5, 5))
                painter.drawRect(QRectF(badge.left() + 5, badge.top() + 5, 5, 5))
                painter.setPen(QColor(0, 70, 140))
                painter.drawText(QRectF(badge.left() + 10, badge.top(), 11, 13), Qt.AlignCenter, str(len(reps)))

        # validation badges of proxies (home items get theirs from DiagramScene)
        if markers:
            r = 7
            for proxy in self.all_proxies():
                severity = markers.get(getattr(proxy.proxy_home, 'inst_uri', None))
                if severity not in (marker_colors or {}):
                    continue
                rect = proxy.mapRectToScene(QRectF(0, 0, proxy.width, proxy.height))
                anchor = QPointF(rect.right() - 2, rect.top() + 2)
                badge = QRectF(anchor.x() - r, anchor.y() - r, 2 * r, 2 * r)
                painter.setPen(QPen(Qt.white, 1.5))
                painter.setBrush(QBrush(marker_colors[severity]))
                painter.drawEllipse(badge)
                painter.setPen(QPen(Qt.white))
                painter.drawText(badge, Qt.AlignCenter, "!")

        # systems/zones: dashed frame around their members on pages other than the frame's own
        painter.setFont(font)
        # only pages whose region touches the exposed area (a repaint shows one page)
        exposed_pages = [p for p in self.ordered() if self._region(p).intersects(exposed)]
        if not exposed_pages:
            painter.restore()
            return
        all_items = items() if items is not None else self.scene.items()
        for system in [i for i in all_items if isinstance(i, SystemItem) and i.isVisible()]:
            frame_view = getattr(system, 'frame_view', None)
            for page in exposed_pages:
                if page is frame_view:
                    continue
                reps = [self.representation_on(m, page) for m in system.members]
                reps = [r for r in reps if r is not None]
                if not reps:
                    continue
                rect = QRectF()
                for rep in reps:
                    r_ = rep.mapRectToScene(QRectF(0, 0, rep.width, rep.height)) if is_proxy(rep) \
                        else rep.sceneBoundingRect()
                    rect = r_ if rect.isNull() else rect.united(r_)
                rect = rect.adjusted(-system.PADDING, -system.PADDING, system.PADDING, system.PADDING)
                if not rect.intersects(exposed):
                    continue
                pen = QPen(QColor(120, 120, 120), 1, Qt.DotLine)
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(rect)
                painter.setPen(QColor(60, 60, 60))
                painter.drawText(QRectF(rect.left(), rect.top() - 16, max(rect.width(), 200), 14),
                                 Qt.AlignLeft | Qt.AlignVCenter, system.label or "System")
        painter.restore()

    def stub_at(self, scene_pos: QPointF):
        """(target element, page of the stub) of the page reference clicked at scene_pos, or None."""
        for box, target, page in self._stub_hits:
            if box.contains(scene_pos):
                return target, page
        return None

    # --- save / load -------------------------------------------------------------------------

    def page_offset(self, item) -> Optional[Page]:
        """Page whose origin is subtracted from the saved position of a home item (None: main/sheet)."""
        if not self.has_several():
            return None
        page = self.page_of(item)
        return page if page is not None and not page.is_main else None

    def write(self, g: rdflib.Graph, exported: set):
        """Pages, proxies and per-page connection layout (only when there is more than the main page
        or a proxy: files of single-page diagrams stay as before)."""
        main = self.main
        if not self.has_several() and main.label == "Main" and not self.proxies:
            return
        for page in self.pages:
            g.add((page.uri, V_PAGE_LABEL, Literal(page.label)))
            g.add((page.uri, V_ORDER, Literal(int(page.order))))
            if page.is_main:
                g.add((page.uri, V_MAIN, Literal(True)))
            else:
                g.add((page.uri, VISU.width, Literal(int(page.width))))
                g.add((page.uri, VISU.height, Literal(int(page.height))))
        for element, by_page in self.proxies.items():
            if element not in exported:
                continue
            for page, proxy in by_page.items():
                if proxy.scene() is not self.scene or page not in self.pages:
                    continue
                node = BNode()
                pos = proxy.pos() - page.origin
                g.add((element.inst_uri, V_REPRESENTATION, node))
                g.add((node, V_ON_PAGE, page.uri))
                g.add((node, VISU.positionX, Literal(pos.x(), datatype=rdflib.XSD.float)))
                g.add((node, VISU.positionY, Literal(pos.y(), datatype=rdflib.XSD.float)))
                if proxy.resizable:
                    g.add((node, VISU.width, Literal(float(proxy.width), datatype=rdflib.XSD.float)))
                    g.add((node, VISU.height, Literal(float(proxy.height), datatype=rdflib.XSD.float)))
                else:
                    g.add((node, VISU.rotation, Literal(int(proxy.rotation()), datatype=rdflib.XSD.integer)))
        for (conn, page), proxy in self._conn_proxies.items():
            if conn not in exported or proxy.scene() is not self.scene:
                continue
            if proxy.route_bends is None and proxy.routing == conn.routing:
                continue
            node = BNode()
            g.add((conn.inst_uri, V_REPRESENTATION, node))
            g.add((node, V_ON_PAGE, page.uri))
            if proxy.routing != conn.routing:
                g.add((node, VISU.routing, Literal(proxy.routing, datatype=rdflib.XSD.string)))
            if proxy.route_bends is not None:
                bends = shift_bends(proxy.route_bends, -page.origin.x(), 0)
                g.add((node, VISU.routeBends, Literal(bends_to_text(bends), datatype=rdflib.XSD.string)))
        for conn, pages in self.hidden_connections.items():
            if conn not in exported:
                continue
            for page in pages:
                if page in self.pages:
                    node = BNode()
                    g.add((conn.inst_uri, V_REPRESENTATION, node))
                    g.add((node, V_ON_PAGE, page.uri))
                    g.add((node, VISU.hidden, Literal(True)))

    def load(self, g: rdflib.Graph, created_items: dict, connections: dict):
        """Pages and proxies of a file opened with stable IRIs (load_from_turtle, remap_uris=False).
        Positions of items on pages are made absolute; routes are fixed after the proxies exist."""
        nodes = sorted(set(g.subjects(V_PAGE_LABEL, None)), key=lambda n: int(g.value(n, V_ORDER) or 0))
        if not nodes:
            return
        by_uri = {}
        for node in nodes:
            label = str(g.value(node, V_PAGE_LABEL))
            order = int(g.value(node, V_ORDER) or 0)
            if g.value(node, V_MAIN) is not None and bool(g.value(node, V_MAIN).toPython()):
                page = self.main
                page.uri, page.label, page.order = node, label, order
            else:
                page = self.page_by_uri(node)
                if page is None:
                    width, height = g.value(node, VISU.width), g.value(node, VISU.height)
                    page = self.new_page(label, int(float(width)) if width else None,
                                         int(float(height)) if height else None, uri=node)
                    page.order = order
                    self.pages.append(page)
            by_uri[node] = page

        # home items: positions relative to their page
        for subject, _, node in g.triples((None, V_ON_PAGE, None)):
            page = by_uri.get(node)
            if page is None or isinstance(subject, BNode):
                continue
            item = created_items.get(subject)
            if isinstance(item, (ConnectableItem, PhysicalSpace)) and not page.is_main:
                item.setPos(item.pos() + page.origin)
            conn = connections.get(subject)
            if conn is not None:
                conn.page = page

        # proxies and per-page connection layout
        pending = []
        for subject, _, node in g.triples((None, V_REPRESENTATION, None)):
            page = by_uri.get(g.value(node, V_ON_PAGE))
            if page is None:
                continue
            conn = connections.get(subject)
            if conn is not None:
                hidden = g.value(node, VISU.hidden)
                if hidden is not None and bool(hidden.toPython()):
                    self.hidden_connections.setdefault(conn, set()).add(page)
                else:
                    pending.append((conn, page, g.value(node, VISU.routing),
                                    bends_from_text(g.value(node, VISU.routeBends) or ""),
                                    g.value(node, VISU.routeMid)))
                continue
            element = created_items.get(subject)
            if not isinstance(element, (ConnectableItem, PhysicalSpace)):
                continue
            x, y = g.value(node, VISU.positionX), g.value(node, VISU.positionY)
            pos = QPointF(float(x or 0), float(y or 0)) + page.origin
            proxy = ProxyItem(element, page)
            if proxy.resizable:
                width, height = g.value(node, VISU.width), g.value(node, VISU.height)
                if width:
                    proxy.width = float(width)
                if height:
                    proxy.height = float(height)
                proxy.setTransformOriginPoint(proxy.width / 2, proxy.height / 2)
            else:
                rotation = g.value(node, VISU.rotation)
                proxy.setRotation(float(rotation) if rotation is not None else 0)
            proxy.setPos(pos)
            self.scene.addItem(proxy)
            self.register(proxy)
            proxy.refresh_ports()

        # manual routes of connections drawn on a page are relative to the page (x only);
        # the loader set them unshifted. Older files (routeMid) take the automatic orientation
        # of the route where it is drawn, known only after refresh().
        relative = {}
        for subject, conn in connections.items():
            node = g.value(subject, V_ON_PAGE)
            if node in by_uri and not by_uri[node].is_main and conn.route_bends is not None:
                relative[conn] = (by_uri[node], conn.route_bends, g.value(subject, VISU.routeBends) is None)
                conn.route_bends = None
        self.refresh()
        for conn, (page, bends, legacy) in relative.items():
            if legacy:
                conn.update_path()
                bends = (conn._mid_vertical, bends[1])
            conn.route_bends = shift_bends(bends, page.origin.x(), 0)
            conn.update_path()
        for conn, page, routing, bends, mid in pending:
            proxy = self._conn_proxies.get((conn, page))
            if proxy is None:
                continue
            if routing is not None and str(routing) in (Connection.ROUTING_ORTHOGONAL, Connection.ROUTING_STRAIGHT):
                proxy.routing = str(routing)
            proxy.route_bends = None
            proxy.update_path()
            if bends is None and mid is not None:
                bends = (proxy._mid_vertical, (float(mid),))
            if bends is not None:
                proxy.route_bends = shift_bends(bends, page.origin.x(), 0)
                proxy.update_path()


# --- commands --------------------------------------------------------------------------------------

class AddProxyCommand(Command):
    """Show an element on a further page."""

    def __init__(self, scene, proxy: ProxyItem):
        self.scene = scene
        self.proxy = proxy

    def _execute(self):
        if self.proxy.scene() is None:
            self.scene.addItem(self.proxy)
        self.proxy.setVisible(True)
        self.scene.pages.register(self.proxy)
        self.proxy.refresh_ports()

    def _undo(self):
        _detach(self.scene, self.proxy)


class RemoveProxyCommand(Command):
    """Remove an element from one page (the element stays in the model)."""

    def __init__(self, scene, proxy: ProxyItem):
        self.scene = scene
        self.proxy = proxy

    def _execute(self):
        _detach(self.scene, self.proxy)

    def _undo(self):
        AddProxyCommand(self.scene, self.proxy)._execute()


def _detach(scene, proxy):
    if proxy.isSelected():
        proxy.setSelected(False)
    scene.pages.unregister(proxy)
    if proxy.scene() is scene:
        scene.removeItem(proxy)


class ReHomeCommand(Command):
    """The element leaves its home page: its canvas item takes over the place of one of its
    proxies (which is removed)."""

    def __init__(self, scene, home, proxy: ProxyItem):
        self.scene = scene
        self.home = home
        self.proxy = proxy
        self.old = (QPointF(home.pos()), home.rotation(), getattr(home, 'width', 0), getattr(home, 'height', 0),
                    home.isVisible())
        self.new = (QPointF(proxy.pos()), proxy.rotation(), proxy.width, proxy.height)

    def _apply(self, pos, rotation, width, height):
        home = self.home
        if isinstance(home, (PhysicalSpace, DomainSpace)):
            home.set_geometry(pos, width, height)
        else:
            home.setRotation(rotation)
            home.setPos(pos)
            if hasattr(home, 'update_connection_points'):
                home.update_connection_points()

    def _execute(self):
        _detach(self.scene, self.proxy)
        self._apply(*self.new)
        self.home.setVisible(True)

    def _undo(self):
        pos, rotation, width, height, visible = self.old
        self._apply(pos, rotation, width, height)
        self.home.setVisible(visible)
        AddProxyCommand(self.scene, self.proxy)._execute()


class AddPageCommand(Command):
    def __init__(self, manager: PageManager, page: Page):
        self.manager = manager
        self.page = page

    def _execute(self):
        if self.page not in self.manager.pages:
            self.manager.pages.append(self.page)

    def _undo(self):
        if self.page in self.manager.pages:
            self.manager.pages.remove(self.page)


class RemovePageCommand(Command):
    def __init__(self, manager: PageManager, page: Page):
        self.manager = manager
        self.page = page

    def _execute(self):
        if self.page in self.manager.pages and not self.page.is_main:
            self.manager.pages.remove(self.page)

    def _undo(self):
        if self.page not in self.manager.pages:
            self.manager.pages.append(self.page)


class PageOrderCommand(Command):
    def __init__(self, pages: List[Page]):
        """pages: all pages in their new order."""
        self.pages = list(pages)
        self.old = {p: p.order for p in pages}

    def _execute(self):
        for index, page in enumerate(self.pages):
            page.order = index

    def _undo(self):
        for page, order in self.old.items():
            page.order = order


class PageSizeCommand(Command):
    def __init__(self, page: Page, width: int, height: int):
        self.page = page
        self.new = (int(width), int(height))
        self.old = (page.width, page.height)

    def _execute(self):
        self.page.width, self.page.height = self.new

    def _undo(self):
        self.page.width, self.page.height = self.old


class ConnectionHiddenOnPageCommand(Command):
    def __init__(self, manager: PageManager, connection: Connection, page: Page, hidden: bool):
        self.manager = manager
        self.connection = connection
        self.page = page
        self.hidden = hidden
        self.was = page in manager.hidden_connections.get(connection, set())

    def _set(self, hidden):
        pages = self.manager.hidden_connections.setdefault(self.connection, set())
        if hidden:
            pages.add(self.page)
        else:
            pages.discard(self.page)
        if not pages:
            self.manager.hidden_connections.pop(self.connection, None)

    def _execute(self):
        self._set(self.hidden)

    def _undo(self):
        self._set(self.was)


# --- builders (one undo step each) ----------------------------------------------------------------

def elements_of(items) -> list:
    """Model elements behind tree rows / canvas items: systems and zones stand for their members."""
    result = []
    for item in items:
        item = model_item(item)
        if isinstance(item, SystemItem):
            members = sorted(item.members, key=lambda m: (m.pos().y(), m.pos().x()))
            result += [m for m in members if m not in result]
        elif isinstance(item, (ConnectableItem, PhysicalSpace)) and item not in result:
            result.append(item)
    return result


def show_on_page_command(scene, elements, page: Page, scene_pos: QPointF, room_at=None):
    """
    Show elements on a page at scene_pos (cascaded by two grid steps):
    * already shown there → nothing (returned in `existing`);
    * not drawn anywhere → its canvas item is moved there and shown;
    * else → a proxy.
    A DomainSpace that lands on a room box becomes enclosed by that room (room_at(pos) → room).
    Returns (command or None, new representations, existing representations).
    """
    from open223Builder.app.scene import relations
    pages = scene.pages
    compound = CompoundCommand(f"Show on '{page.label}'")
    new_reps, existing = [], []
    step = 2 * CanvasProperties.grid_size
    offset = 0
    elements = sorted(elements, key=lambda e: relations.depth(e, scene) if isinstance(e, PhysicalSpace) else 99)
    for element in elements:
        if element.scene() is not scene:
            continue
        rep = pages.representation_on(element, page)
        if rep is not None:
            existing.append(rep)
            continue
        pos = CanvasProperties.snap_to_grid(scene_pos + QPointF(offset, offset))
        offset += step
        sheets = getattr(scene, 'sheets', None)
        on_sheet = sheets is not None and sheets.sheet_of(element) is not None
        if not element.isVisible() and not on_sheet and not pages.proxies_of(element):
            compound.add_command(MoveItemsCommand([element], [QPointF(element.pos())], [pos]))
            compound.add_command(SetVisibleCommand([element], True))
            new_reps.append(element)
            center = element.sceneBoundingRect().translated(pos - element.pos()).center()
        else:
            proxy = ProxyItem(element, page, pos=pos)
            compound.add_command(AddProxyCommand(scene, proxy))
            new_reps.append(proxy)
            center = proxy.mapRectToScene(proxy.frame_rect()).center()
        if isinstance(element, DomainSpace) and room_at is not None:
            room = room_at(center, exclude=element)
            if room is not None and room not in relations.enclosing_rooms(element, scene):
                compound.add_command(relations.SetContainerCommand(element, room, scene))
    return (compound if compound.commands else None), new_reps, existing


def remove_from_page_command(scene, items):
    """
    Delete on a page: proxies are removed from their page; an element whose canvas item is on a
    page and that is shown on further pages moves its canvas item to the first of those.
    Returns (command or None, items that are on no other page → the caller deletes them from the model).
    """
    pages = scene.pages
    compound = CompoundCommand("Remove from Page")
    rest = []
    sheets = getattr(scene, 'sheets', None)
    for item in items:
        if isinstance(item, ProxyItem):
            compound.add_command(RemoveProxyCommand(scene, item))
            continue
        if isinstance(item, (ConnectableItem, PhysicalSpace)) and item.parentItem() is None:
            on_sheet = sheets is not None and sheets.sheet_of(item) is not None
            proxies = [] if on_sheet else pages.proxies_of(item)
            if proxies:
                compound.add_command(ReHomeCommand(scene, item, proxies[0]))
                continue
        rest.append(item)
    return (compound if compound.commands else None), rest


def delete_page_command(scene, page: Page):
    """Delete a page: its proxies go, elements drawn there move to another page that shows them,
    elements shown nowhere else become 'not drawn' (only in the model / tree)."""
    pages = scene.pages
    compound = CompoundCommand(f"Delete Page '{page.label}'")
    hide = []
    for item in pages.items_on(page):
        if isinstance(item, ProxyItem):
            compound.add_command(RemoveProxyCommand(scene, item))
        else:
            others = [p for p in pages.proxies_of(item) if p.page is not page]
            if others:
                compound.add_command(ReHomeCommand(scene, item, others[0]))
            else:
                hide.append(item)
    if hide:
        compound.add_command(SetVisibleCommand(hide, False))
    compound.add_command(RemovePageCommand(pages, page))
    return compound, len(hide)


def move_to_page_command(scene, items, page: Page):
    """Move canvas items (home representations) to another page, keeping their place relative to
    the page. A proxy of the element on the target page is removed. Routes are reset."""
    pages = scene.pages
    compound = CompoundCommand(f"Move to '{page.label}'")
    moving, old, new = [], [], []
    for item in items:
        if is_proxy(item) or not isinstance(item, (ConnectableItem, PhysicalSpace)) or item.parentItem() is not None:
            continue
        source = pages.page_of(item)
        if source is None or source is page:
            continue
        proxy = pages.proxy_on(item, page)
        if proxy is not None:
            compound.add_command(RemoveProxyCommand(scene, proxy))
        moving.append(item)
        old.append(QPointF(item.pos()))
        new.append(item.pos() - source.origin + page.origin)
    if not moving:
        return None
    compound.add_command(MoveItemsCommand(moving, old, new))
    routed = [cp.connected_to for item in moving for cp in getattr(item, 'connection_points', [])
              if cp.connected_to is not None and cp.connected_to.route_bends is not None]
    if routed:
        compound.add_command(ChangeAttributeCommand(list(dict.fromkeys(routed)), 'route_bends', None,
                                                    update_func=lambda c: c.update_path()))
    return compound
