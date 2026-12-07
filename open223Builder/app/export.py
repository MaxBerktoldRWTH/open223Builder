"""Export the canvas as SVG or PDF (only the diagram content, without grid, frame and overlays)."""

from PySide6.QtCore import QRectF, QSizeF, QMarginsF, Qt, QSize
from PySide6.QtGui import QPainter, QPdfWriter, QPageSize
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import QGraphicsItem, QGraphicsLineItem, QGraphicsRectItem

from open223Builder.app.scene.items import (
    ConnectableItem, PhysicalSpace, Connection, SystemItem,
)

EXPORT_MARGIN = 20


def content_rect(scene, sheet_owner=None, page=None) -> QRectF:
    """
    Bounding rectangle of the diagram content (ignores grid lines and the canvas frame).
    Only items on one page (default: the main diagram) or on the given equipment's interior sheet.
    """
    rect = QRectF()
    sheets = getattr(scene, 'sheets', None)
    pages = getattr(scene, 'pages', None)
    if pages is not None and sheet_owner is None:
        return page_content_rects(scene).get(page or pages.main, QRectF())
    for item in scene.items():
        if item.parentItem() is not None or not item.isVisible() or item.opacity() <= 0:
            continue
        if getattr(item, 'proxy_home', None) is not None:          # proxy on a further page
            if sheet_owner is not None or pages is None or item.page is not page:
                continue
            rect = rect.united(item.sceneBoundingRect())
            continue
        if not isinstance(item, (ConnectableItem, PhysicalSpace, Connection, SystemItem)):
            continue
        if sheets is not None:
            anchor = item.source if isinstance(item, Connection) else item
            if isinstance(item, SystemItem):
                members = [m for m in item.members if m.scene() is scene]
                anchor = members[0] if members else None
            if anchor is None or sheets.sheet_of(anchor) is not sheet_owner:
                continue
        if pages is not None and sheet_owner is None:
            if isinstance(item, SystemItem):
                view = getattr(item, 'frame_view', None)
                if not (view is page or (view is None and page.is_main)):
                    continue
            elif pages.page_of(item) is not page:
                continue
        rect = rect.united(item.sceneBoundingRect())
    return _with_margin(rect)


def _with_margin(rect: QRectF) -> QRectF:
    if rect.isNull():
        return rect
    # extra space on top: system labels are drawn above their bounding box
    return rect.adjusted(-EXPORT_MARGIN, -EXPORT_MARGIN - 20, EXPORT_MARGIN, EXPORT_MARGIN)


def page_content_rects(scene) -> dict:
    """{page: content rect} for all pages in one scan of the scene (content_rect of each page;
    grow_to_content runs after every edit). Items on interior sheets are left out."""
    pages = scene.pages
    sheets = getattr(scene, 'sheets', None)
    main = pages.main
    rects = {}

    def add(page, item):
        if page is not None:
            r = item.sceneBoundingRect()
            rects[page] = rects[page].united(r) if page in rects else r

    for item in scene.items():
        if item.parentItem() is not None or not item.isVisible() or item.opacity() <= 0:
            continue
        if getattr(item, 'proxy_home', None) is not None:          # proxy on a further page
            add(item.page, item)
            continue
        if not isinstance(item, (ConnectableItem, PhysicalSpace, Connection, SystemItem)):
            continue
        if sheets is not None:
            anchor = item.source if isinstance(item, Connection) else item
            if isinstance(item, SystemItem):
                members = [m for m in item.members if m.scene() is scene]
                anchor = members[0] if members else None
            if anchor is None or sheets.sheet_of(anchor) is not None:
                continue
        if isinstance(item, SystemItem):
            view = getattr(item, 'frame_view', None)
            add(main if view is None else view, item)
        else:
            add(pages.page_of(item), item)
    return {page: _with_margin(rect) for page, rect in rects.items()}


class _CleanRender:
    """Context manager: hides grid/frame, selection and overlays while rendering."""

    def __init__(self, scene):
        self.scene = scene
        self.hidden = []
        self.selected = []

    def __enter__(self):
        self.selected = list(self.scene.selectedItems())
        self.scene.clearSelection()
        for item in self.scene.items():
            if item.parentItem() is None and isinstance(item, (QGraphicsLineItem, QGraphicsRectItem)) \
                    and item.isVisible():
                item.hide()
                self.hidden.append(item)
        if hasattr(self.scene, 'hide_overlays'):
            self.scene.hide_overlays = True
        # cached items would be written as pixmaps: render symbols as vectors while exporting
        self.cached = [(item, item.cacheMode()) for item in self.scene.items()
                       if item.cacheMode() != QGraphicsItem.NoCache]
        for item, _ in self.cached:
            item.setCacheMode(QGraphicsItem.NoCache)
        return self

    def __exit__(self, *exc):
        for item, mode in getattr(self, 'cached', ()):
            item.setCacheMode(mode)
        for item in self.hidden:
            item.show()
        for item in self.selected:
            item.setSelected(True)
        if hasattr(self.scene, 'hide_overlays'):
            self.scene.hide_overlays = False
        self.scene.update()
        return False


def export_svg(scene, filepath: str, title: str = "open223 Builder diagram", page=None) -> bool:
    source = content_rect(scene, page=page)
    if source.isNull():
        return False

    generator = QSvgGenerator()
    generator.setFileName(filepath)
    generator.setSize(QSize(int(source.width()), int(source.height())))
    generator.setViewBox(QRectF(0, 0, source.width(), source.height()))
    generator.setTitle(title)
    generator.setDescription("Exported from open223 Builder")

    with _CleanRender(scene):
        painter = QPainter(generator)
        painter.setRenderHint(QPainter.Antialiasing)
        scene.render(painter, QRectF(0, 0, source.width(), source.height()), source)
        painter.end()
    return True


def export_pdf(scene, filepath: str, title: str = "open223 Builder diagram", page=None, pages=None) -> bool:
    """One PDF page with the diagram (page: which diagram page), or with `pages` one PDF page per
    diagram page (empty ones skipped)."""
    if pages is None:
        pages = [page]
    sources = [(p, content_rect(scene, page=p)) for p in pages]
    sources = [(p, r) for p, r in sources if not r.isNull()]
    if not sources:
        return False

    writer = QPdfWriter(filepath)
    writer.setTitle(title)
    writer.setCreator("open223 Builder")
    writer.setResolution(300)
    writer.setPageMargins(QMarginsF(0, 0, 0, 0))

    with _CleanRender(scene):
        painter = None
        for index, (_, source) in enumerate(sources):
            # each page exactly the size of its diagram (1 scene unit = 1 pt)
            writer.setPageSize(QPageSize(QSizeF(source.width(), source.height()), QPageSize.Point, "Diagram"))
            if painter is None:
                painter = QPainter(writer)
                painter.setRenderHint(QPainter.Antialiasing)
            else:
                writer.newPage()
            target = QRectF(0, 0, writer.width(), writer.height())
            scene.render(painter, target, source, Qt.KeepAspectRatio)
        painter.end()
    return True
