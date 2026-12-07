"""
Entity browser (left dock): palette of 223P classes to drag onto the canvas.
"""
from PySide6.QtCore import QByteArray, QMimeData, QPoint, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QDrag, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QCheckBox, QLineEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from open223Builder.app.scene.items import resolve_svg, split_camel_case
from open223Builder.core.library import svg_library
from open223Builder.core.catalog import PALETTE_ROOTS, load_catalog
from open223Builder.core.library import connectable_library
from open223Builder.core.namespaces import S223


def _type_icon(type_uri, size: int = 18) -> QIcon:
    """Small icon of a class: its symbol (or the inherited one), else a generic box."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    svg = resolve_svg(type_uri) if type_uri not in (S223.PhysicalSpace, S223.DomainSpace) else None
    if svg:
        renderer = QSvgRenderer(QByteArray(svg.encode()))
        view = renderer.viewBoxF()
        scale = (size - 2) / max(view.width(), view.height(), 1)
        w, h = view.width() * scale, view.height() * scale
        renderer.render(painter, QRectF((size - w) / 2, (size - h) / 2, w, h))
    else:
        dashed = type_uri == S223.DomainSpace or load_catalog().is_a(type_uri, 'DomainSpace')
        painter.setPen(QPen(QColor(90, 90, 90), 1, Qt.DashLine if dashed else Qt.SolidLine))
        painter.setBrush(QBrush(QColor(235, 235, 235)))
        painter.drawRoundedRect(QRectF(2, 3, size - 4, size - 6), 3, 3)
    painter.end()
    return QIcon(pixmap)


class EntityBrowser(QWidget):
    """
    Palette of all 223P classes (Equipment, Junction, DomainSpace, PhysicalSpace) built from the
    ontology. Classes with a hand-drawn symbol are shown in bold; the others get a generic box.
    """

    def __init__(self, parent: QWidget = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter classes…")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        layout.addWidget(self.filter)

        self.tree = _EntityTree()
        layout.addWidget(self.tree)

        self.only_symbols = QCheckBox("Only classes with symbol")
        self.only_symbols.toggled.connect(lambda _: self._apply_filter(self.filter.text()))
        layout.addWidget(self.only_symbols)

        self._populate()

    def _populate(self):
        catalog = load_catalog()
        self.tree.clear()
        bold = QFont()
        bold.setBold(True)

        def add(parent_widget, name, depth=0):
            type_uri = S223[name]
            item = QTreeWidgetItem(parent_widget)
            item.setText(0, split_camel_case(name))
            item.setIcon(0, _type_icon(type_uri))
            item.setData(0, Qt.UserRole, type_uri)
            comment = catalog.comment(type_uri)
            item.setToolTip(0, f"s223:{name}\n\n{comment}" if comment else f"s223:{name}")
            has_symbol = type_uri in svg_library or name in ('PhysicalSpace', 'DomainSpace')
            item.setData(0, Qt.UserRole + 1, has_symbol)
            if has_symbol:
                item.setFont(0, bold)
            if depth < 12:
                for child in catalog.children.get(name, []):
                    add(item, child, depth + 1)
            return item

        if not catalog.classes:
            # Ontology not available: fall back to the hand-made library
            self._populate_from_library()
            return

        for root in PALETTE_ROOTS:
            if root in catalog.classes:
                top = add(self.tree, root)
                top.setExpanded(root != 'Equipment')
        equipment = self.tree.topLevelItem(0)
        if equipment is not None:
            equipment.setExpanded(True)

    def _populate_from_library(self):
        def add_items_recursively(parent_item, items_dict):
            for item_name, item_value in items_dict.items():
                tree_item = QTreeWidgetItem(parent_item)
                tree_item.setText(0, item_name)
                if not isinstance(item_value, dict):
                    tree_item.setData(0, Qt.UserRole, item_value)
                    tree_item.setData(0, Qt.UserRole + 1, True)
                else:
                    add_items_recursively(tree_item, item_value)

        add_items_recursively(self.tree, connectable_library)
        self.tree.expandAll()

    def _apply_filter(self, text: str):
        text = text.strip().lower().replace(" ", "")
        only_symbols = self.only_symbols.isChecked()

        def visit(item) -> bool:
            child_visible = False
            for i in range(item.childCount()):
                child_visible |= visit(item.child(i))
            name = item.text(0).lower().replace(" ", "")
            matches = (not text or text in name) and (not only_symbols or item.data(0, Qt.UserRole + 1))
            visible = matches or child_visible
            item.setHidden(not visible)
            if (text or only_symbols) and child_visible:
                item.setExpanded(True)
            return visible

        for i in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(i))


class _EntityTree(QTreeWidget):

    def __init__(self, parent: QWidget = None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setDragEnabled(True)
        self.setIconSize(QSize(18, 18))

    def mouseMoveEvent(self, event):
        if event.buttons() != Qt.LeftButton:
            return

        item = self.currentItem()
        if not item:
            return

        entity = item.data(0, Qt.UserRole)
        if not entity:
            return

        drag = QDrag(self)
        mime_data = QMimeData()
        mime_data.setText(str(entity))
        mime_data.setData("application/type_uri", QByteArray(str(entity).encode()))
        drag.setMimeData(mime_data)

        is_space = load_catalog().is_a(entity, 'PhysicalSpace') or load_catalog().is_a(entity, 'DomainSpace') \
            or entity in (S223.PhysicalSpace, S223.DomainSpace)
        svg = None if is_space else resolve_svg(entity)
        if svg:
            renderer = QSvgRenderer(QByteArray(svg.encode()))
            pixmap = QPixmap(renderer.defaultSize())
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            renderer.render(painter)
            painter.end()
        else:
            pixmap = QPixmap(100, 70)
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            painter.setPen(QPen(Qt.black, 1, Qt.DashLine if is_space else Qt.SolidLine))
            painter.setBrush(QBrush(QColor(240, 240, 240, 160)))
            painter.drawRoundedRect(QRectF(5, 5, 90, 60), 6, 6)
            painter.drawText(QRect(5, 5, 90, 60), Qt.AlignCenter | Qt.TextWordWrap,
                             split_camel_case(str(entity).split('#')[-1]))
            painter.end()
        drag.setPixmap(pixmap)
        drag.setHotSpot(QPoint(pixmap.width() // 2, pixmap.height() // 2))
        drag.exec(Qt.CopyAction)
