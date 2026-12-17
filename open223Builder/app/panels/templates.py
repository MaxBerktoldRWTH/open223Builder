"""
Template browser: reusable sub-models (Turtle files) that can be dragged onto the canvas.

The template folder may contain subfolders; each one is shown as a collapsible group (one level,
e.g. `my_templates/`, `nrel/`). Templates saved with "+" go to `my_templates/` when it exists.
"""

import os
from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import Qt, QSize, QMimeData, QByteArray, Signal
from PySide6.QtGui import QDrag, QIcon, QPixmap, QPainter, QColor, QFont
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem, QToolButton, QLabel, QListView,
    QAbstractItemView
)
import logging

log = logging.getLogger(__name__)

TEMPLATE_MIME = "application/x-open223-template"
THUMBNAIL_SIZE = QSize(120, 90)
TEMPLATE_EXTENSIONS = (".ttl", ".turtle")
MY_TEMPLATES = "my_templates"           # subfolder that receives new templates ("+")
GROUP_ROLE = Qt.UserRole + 1            # header items: folder of the group


def template_display_name(path: str) -> str:
    stem = os.path.splitext(os.path.basename(path))[0]
    return stem.replace("_", " ").replace("-", " ").strip().capitalize()


def group_display_name(folder: str) -> str:
    """'my_templates' -> 'My templates', short names like 'nrel' -> 'NREL'."""
    name = os.path.basename(os.path.normpath(folder))
    if len(name) <= 4 and name.isalnum():
        return name.upper()
    return name.replace("_", " ").replace("-", " ").strip().capitalize()


def template_groups(folder: str) -> List[Tuple[str, List[str]]]:
    """[(group folder, [template paths])]: the folder itself first (if it has templates), then each
    subfolder with templates, sorted. Hidden folders and __pycache__ are skipped."""
    if not folder or not os.path.isdir(folder):
        return []

    def files_in(path):
        return [os.path.join(path, f) for f in sorted(os.listdir(path), key=str.lower)
                if f.lower().endswith(TEMPLATE_EXTENSIONS) and os.path.isfile(os.path.join(path, f))]

    groups = []
    own = files_in(folder)
    if own:
        groups.append((folder, own))
    for name in sorted(os.listdir(folder), key=str.lower):
        sub = os.path.join(folder, name)
        if os.path.isdir(sub) and not name.startswith((".", "_")):
            files = files_in(sub)
            if files:
                groups.append((sub, files))
    return groups


def save_folder(folder: str) -> str:
    """Where "+" stores a new template: <folder>/my_templates if it exists, else the folder."""
    mine = os.path.join(folder, MY_TEMPLATES)
    return mine if os.path.isdir(mine) else folder


class _TemplateList(QListWidget):
    """List that starts a drag carrying the template path."""

    def startDrag(self, supported_actions):
        item = self.currentItem()
        if item is None or not item.data(Qt.UserRole):
            return
        path = item.data(Qt.UserRole)
        mime = QMimeData()
        mime.setData(TEMPLATE_MIME, QByteArray(path.encode()))
        mime.setText(path)
        drag = QDrag(self)
        drag.setMimeData(mime)
        icon = item.icon()
        if not icon.isNull():
            drag.setPixmap(icon.pixmap(THUMBNAIL_SIZE))
        drag.exec(Qt.CopyAction)


class TemplateBrowser(QWidget):
    """
    Shows all *.ttl files of a folder and its subfolders (one collapsible group per subfolder)
    with a rendered preview.

    Drag a template onto the canvas, or double-click it to insert it in the visible area.
    Click a group header to collapse or expand it.
    """

    insert_requested = Signal(str)          # template path
    folder_change_requested = Signal()
    save_selection_requested = Signal()

    def __init__(self, folder: str, thumbnail_renderer: Optional[Callable[[str, QSize], QPixmap]] = None,
                 parent=None):
        super().__init__(parent)
        self.folder = folder
        self.thumbnail_renderer = thumbnail_renderer
        self._thumbnail_cache = {}  # (path, mtime) -> QPixmap
        self.collapsed = set()      # group folders shown collapsed

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        buttons = QHBoxLayout()
        self.folder_label = QLabel()
        self.folder_label.setStyleSheet("color: gray;")
        buttons.addWidget(self.folder_label, 1)

        save_btn = QToolButton()
        save_btn.setText("+")
        save_btn.setToolTip("Save the current selection as a new template")
        save_btn.clicked.connect(self.save_selection_requested.emit)
        buttons.addWidget(save_btn)

        refresh_btn = QToolButton()
        refresh_btn.setText("⟳")
        refresh_btn.setToolTip("Reload templates")
        refresh_btn.clicked.connect(self.refresh)
        buttons.addWidget(refresh_btn)

        folder_btn = QToolButton()
        folder_btn.setText("…")
        folder_btn.setToolTip("Choose template folder")
        folder_btn.clicked.connect(self.folder_change_requested.emit)
        buttons.addWidget(folder_btn)
        layout.addLayout(buttons)

        self.list = _TemplateList()
        self.list.setViewMode(QListView.ListMode)
        self.list.setIconSize(THUMBNAIL_SIZE)
        self.list.setSpacing(4)
        self.list.setMovement(QListView.Static)
        self.list.setWordWrap(True)
        self.list.setDragEnabled(True)
        self.list.setDragDropMode(QAbstractItemView.DragOnly)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.itemDoubleClicked.connect(self._on_double_click)
        self.list.itemClicked.connect(self._on_click)
        layout.addWidget(self.list)

        hint = QLabel("Drag onto the canvas or double-click to insert.")
        hint.setStyleSheet("color: gray;")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.refresh()

    def set_folder(self, folder: str):
        self.folder = folder
        self.refresh()

    def _thumbnail(self, path: str) -> QPixmap:
        key = (path, os.path.getmtime(path))
        if key not in self._thumbnail_cache:
            pixmap = None
            if self.thumbnail_renderer:
                try:
                    pixmap = self.thumbnail_renderer(path, THUMBNAIL_SIZE)
                except Exception as e:
                    log.error(f"Could not render template preview for {path}: {e}")
            if pixmap is None or pixmap.isNull():
                pixmap = QPixmap(THUMBNAIL_SIZE)
                pixmap.fill(QColor(245, 245, 245))
                painter = QPainter(pixmap)
                painter.drawText(pixmap.rect(), Qt.AlignCenter, "no preview")
                painter.end()
            self._thumbnail_cache[key] = pixmap
        return self._thumbnail_cache[key]

    @property
    def save_folder(self) -> str:
        return save_folder(self.folder)

    def refresh(self):
        self.list.clear()
        if not self.folder or not os.path.isdir(self.folder):
            self.folder_label.setText("No template folder")
            return
        self.folder_label.setText(os.path.basename(os.path.normpath(self.folder)))
        self.folder_label.setToolTip(self.folder)

        groups = template_groups(self.folder)
        with_headers = len(groups) > 1 or (groups and groups[0][0] != self.folder)
        for group, paths in groups:
            if with_headers:
                self._add_header(group, len(paths))
            for path in paths:
                item = QListWidgetItem(QIcon(self._thumbnail(path)), template_display_name(path))
                item.setData(Qt.UserRole, path)
                item.setData(GROUP_ROLE, group)
                item.setToolTip(path)
                self.list.addItem(item)
                item.setHidden(with_headers and group in self.collapsed)

    def _add_header(self, group: str, count: int):
        name = group_display_name(group) if group != self.folder else "Templates"
        arrow = "▸" if group in self.collapsed else "▾"
        header = QListWidgetItem(f"{arrow} {name} ({count})")
        header.setData(GROUP_ROLE, group)
        header.setFlags(Qt.ItemIsEnabled)                  # not selectable, not draggable
        font = QFont(header.font())
        font.setBold(True)
        header.setFont(font)
        header.setToolTip(group)
        self.list.addItem(header)

    def _on_click(self, item: QListWidgetItem):
        if item.data(Qt.UserRole):
            return
        group = item.data(GROUP_ROLE)
        if group is None:
            return
        # toggled in place: rebuilding the list here would delete the item inside its own signal
        self.collapsed.symmetric_difference_update({group})
        collapsed = group in self.collapsed
        text = item.text()
        item.setText(("▸" if collapsed else "▾") + text[1:])
        for i in range(self.list.count()):
            row = self.list.item(i)
            if row.data(Qt.UserRole) and row.data(GROUP_ROLE) == group:
                row.setHidden(collapsed)

    def _on_double_click(self, item: QListWidgetItem):
        path = item.data(Qt.UserRole)
        if path:
            self.insert_requested.emit(path)
