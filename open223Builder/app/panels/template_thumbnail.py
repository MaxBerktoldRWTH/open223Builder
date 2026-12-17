"""
Preview image of a template file (used by the template browser).
"""
import contextlib
import logging

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap

from open223Builder.app.export import content_rect
from open223Builder.app.layout import auto_layout
from open223Builder.app.persistence import load_from_turtle
from open223Builder.app.scene.diagram_scene import DiagramScene


@contextlib.contextmanager
def _quiet_loading():
    """Silence load warnings/errors of the open223Builder loggers while a preview is
    rendered – template data issues are reported when the template is inserted, not
    once per thumbnail at start-up. Thumbnails render on the GUI thread only."""
    previous = logging.root.manager.disable
    logging.disable(logging.ERROR)
    try:
        yield
    finally:
        logging.disable(previous)


def render_template_thumbnail(path: str, size) -> QPixmap:
    """Render a Turtle file into a small preview image."""
    scene = DiagramScene()
    scene.show_location_lines = False
    scene.paint_canvas = False
    with _quiet_loading():
        load_from_turtle(scene, path, remap_uris=False)
    unplaced = auto_layout.targets_for(scene, "unplaced")   # templates without visu: positions
    if unplaced:
        auto_layout.place_now(scene, unplaced)
    rect = content_rect(scene)
    pixmap = QPixmap(size)
    pixmap.fill(Qt.white)
    if not rect.isNull():
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        scene.render(painter, QRectF(pixmap.rect()).adjusted(4, 4, -4, -4), rect, Qt.KeepAspectRatio)
        painter.end()
    scene.clear()
    return pixmap
