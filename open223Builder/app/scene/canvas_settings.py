"""
Canvas settings: size of the main diagram, grid size, grid display and snapping.

- Size and grid size belong to the diagram: stored per scene (`scene.canvas_width/height`,
  `CanvasProperties.grid_size`), saved in the file as `visu:canvas visu:width/height/gridSize`
  and changed with the undoable `CanvasSettingsCommand`.
- Showing the grid and snapping are view preferences (QSettings `canvas/show_grid`,
  `canvas/snap`), not undoable.
- `paint_canvas()` draws paper, grid and frame in `DiagramScene.drawBackground` (no scene items).
"""
from PySide6.QtCore import Qt, QRectF, QLineF, QPointF
from PySide6.QtGui import QPainter, QPen, QColor, QBrush
from PySide6.QtWidgets import (
    QDialog, QFormLayout, QSpinBox, QCheckBox, QHBoxLayout, QPushButton, QLabel, QDialogButtonBox, QWidget,
    QVBoxLayout
)

from open223Builder.app.scene.items import CanvasProperties
from open223Builder.app.scene.commands import Command

MIN_SIZE = 500
MAX_WIDTH = 50000
MAX_HEIGHT = 90000          # interior sheets start at y = 100000 (sheets.py)
CONTENT_MARGIN = 100
GRID_COLOR = QColor(225, 225, 225)
MAJOR_GRID_COLOR = QColor(200, 200, 200)
MAJOR_EVERY = 4             # every 4th grid line is drawn a bit darker


def _round_up(value: float, step: int) -> int:
    step = max(1, int(step))
    return int(-(-int(value) // step) * step)


def required_size(scene, page=None, rect=None):
    """Smallest canvas (w, h) that still holds the content of a page (default: the main diagram).
    rect: the page's content rect if already known (export.page_content_rects)."""
    if rect is None:
        from open223Builder.app.export import content_rect
        rect = content_rect(scene, page=page)
    if rect.isNull():
        return MIN_SIZE, MIN_SIZE
    if page is not None:
        rect = rect.translated(-page.origin)
    grid = CanvasProperties.grid_size
    return (max(MIN_SIZE, _round_up(rect.right() + CONTENT_MARGIN, grid)),
            max(MIN_SIZE, _round_up(rect.bottom() + CONTENT_MARGIN, grid)))


def apply_canvas(scene, width, height, grid_size=None):
    scene.canvas_width = int(width)
    scene.canvas_height = int(height)
    if grid_size:
        CanvasProperties.grid_size = int(grid_size)
    apply_view_rects(scene)
    scene.setSceneRect(0, 0, scene.canvas_width, scene.canvas_height)
    scene.update()


def apply_view_rects(scene):
    """Every view shows its own region: the main diagram, a further page (app/scene/pages.py) or a sheet."""
    for view in scene.views():
        if getattr(view, 'sheet_owner', None) is not None:
            continue
        page = getattr(view, 'page', None)
        if page is None or page.is_main:
            view.setSceneRect(0, 0, scene.canvas_width, scene.canvas_height)
        else:
            view.setSceneRect(page.rect())


def grow_to_content(scene) -> bool:
    """Enlarge (never shrink) the canvas of every page so that its content fits. True if it changed."""
    pages = getattr(scene, 'pages', None)
    rects = None
    if pages is not None:
        from open223Builder.app.export import page_content_rects
        rects = page_content_rects(scene)           # one scan for all pages
    need_w, need_h = required_size(scene, rect=rects.get(pages.main, QRectF()) if rects is not None else None)
    w, h = max(scene.canvas_width, need_w), max(scene.canvas_height, need_h)
    changed = False
    if (w, h) != (scene.canvas_width, scene.canvas_height):
        apply_canvas(scene, w, h)
        changed = True
    if pages is not None:
        for page in pages.pages:
            if page.is_main:
                continue
            need_w, need_h = required_size(scene, page, rect=rects.get(page, QRectF()))
            w, h = min(max(page.width, need_w), MAX_WIDTH), min(max(page.height, need_h), MAX_HEIGHT)
            if (w, h) != (page.width, page.height):
                page.width, page.height = w, h
                changed = True
        if changed:
            apply_view_rects(scene)
    return changed


class CanvasSettingsCommand(Command):
    """Size of a page (default: the main diagram) and the grid size."""

    def __init__(self, scene, width, height, grid_size, page=None):
        self.scene = scene
        self.page = page if page is not None and not page.is_main else None
        self.new = (int(width), int(height), int(grid_size))
        if self.page is None:
            self.old = (scene.canvas_width, scene.canvas_height, CanvasProperties.grid_size)
        else:
            self.old = (self.page.width, self.page.height, CanvasProperties.grid_size)

    def _apply(self, width, height, grid_size):
        if self.page is None:
            apply_canvas(self.scene, width, height, grid_size)
        else:
            self.page.width, self.page.height = width, height
            apply_canvas(self.scene, self.scene.canvas_width, self.scene.canvas_height, grid_size)

    def _execute(self):
        self._apply(*self.new)

    def _undo(self):
        self._apply(*self.old)


def paint_canvas(painter: QPainter, scene, exposed: QRectF, canvas: QRectF = None):
    """Paper, grid and frame of the main diagram (or of the page rectangle `canvas`)."""
    if not getattr(scene, 'paint_canvas', True) or getattr(scene, 'hide_overlays', False):
        return
    if canvas is None:
        canvas = QRectF(0, 0, scene.canvas_width, scene.canvas_height)
    area = canvas.intersected(exposed)
    painter.save()
    if not area.isEmpty():
        painter.fillRect(area, Qt.white)
        grid = CanvasProperties.grid_size
        scale = painter.worldTransform().m11() or 1.0
        if CanvasProperties.show_grid and grid > 0 and grid * scale >= 4:
            minor, major = [], []
            x = int(area.left() // grid) * grid
            while x <= area.right():
                if x >= canvas.left():
                    (major if (x // grid) % MAJOR_EVERY == 0 else minor).append(
                        QLineF(x, area.top(), x, area.bottom()))
                x += grid
            y = int(area.top() // grid) * grid
            while y <= area.bottom():
                if y >= 0:
                    (major if (y // grid) % MAJOR_EVERY == 0 else minor).append(
                        QLineF(area.left(), y, area.right(), y))
                y += grid
            pen = QPen(GRID_COLOR, 0)          # cosmetic: 1 px at every zoom
            painter.setRenderHint(QPainter.Antialiasing, False)   # axis-parallel lines: AA only costs time
            painter.setPen(pen)
            painter.drawLines(minor)
            pen.setColor(MAJOR_GRID_COLOR)
            painter.setPen(pen)
            painter.drawLines(major)
    painter.setPen(QPen(CanvasProperties.frame_color, CanvasProperties.frame_width))
    painter.setBrush(Qt.NoBrush)
    painter.drawRect(canvas)
    painter.restore()


class CanvasSettingsDialog(QDialog):
    """Edit → Canvas Settings…"""

    def __init__(self, scene, parent=None, page=None):
        super().__init__(parent)
        self.page = page if page is not None and not page.is_main else None
        self.setWindowTitle("Canvas Settings" + (f" – {self.page.label}" if self.page else ""))
        self.scene = scene
        self.need_w, self.need_h = required_size(scene, self.page)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        size_row = QWidget()
        size_layout = QHBoxLayout(size_row)
        size_layout.setContentsMargins(0, 0, 0, 0)
        self.width_spin = QSpinBox()
        self.width_spin.setRange(MIN_SIZE, MAX_WIDTH)
        self.width_spin.setSingleStep(250)
        self.width_spin.setSuffix(" px")
        self.width_spin.setValue(self.page.width if self.page else scene.canvas_width)
        self.height_spin = QSpinBox()
        self.height_spin.setRange(MIN_SIZE, MAX_HEIGHT)
        self.height_spin.setSingleStep(250)
        self.height_spin.setSuffix(" px")
        self.height_spin.setValue(self.page.height if self.page else scene.canvas_height)
        size_layout.addWidget(self.width_spin)
        size_layout.addWidget(QLabel("×"))
        size_layout.addWidget(self.height_spin)
        form.addRow("Size (W × H):", size_row)

        presets = QWidget()
        presets_layout = QHBoxLayout(presets)
        presets_layout.setContentsMargins(0, 0, 0, 0)
        for text, (w, h) in (("Small", (2000, 1400)), ("Default", (3000, 2000)),
                             ("Large", (6000, 4000)), ("Extra large", (12000, 8000))):
            button = QPushButton(text)
            button.clicked.connect(lambda _, w=w, h=h: self._set_size(w, h))
            presets_layout.addWidget(button)
        fit = QPushButton("Fit to content")
        fit.setToolTip("Smallest size that holds all elements of the main diagram")
        fit.clicked.connect(lambda: self._set_size(self.need_w, self.need_h))
        presets_layout.addWidget(fit)
        form.addRow("", presets)

        self.size_hint = QLabel()
        self.size_hint.setStyleSheet("color: gray;")
        form.addRow("", self.size_hint)
        self.width_spin.valueChanged.connect(self._update_hint)
        self.height_spin.valueChanged.connect(self._update_hint)

        self.grid_spin = QSpinBox()
        self.grid_spin.setRange(5, 200)
        self.grid_spin.setSingleStep(5)
        self.grid_spin.setSuffix(" px")
        self.grid_spin.setValue(CanvasProperties.grid_size)
        self.grid_spin.setToolTip("Spacing of the grid and of snapping. Existing elements are not moved.")
        form.addRow("Grid size:", self.grid_spin)

        self.show_grid = QCheckBox("Show grid")
        self.show_grid.setChecked(CanvasProperties.show_grid)
        self.snap = QCheckBox("Snap to grid")
        self.snap.setChecked(CanvasProperties.enable_grid)
        form.addRow("", self.show_grid)
        form.addRow("", self.snap)

        self.as_default = QCheckBox("Use size and grid size for new diagrams")
        form.addRow("", self.as_default)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._update_hint()

    def _set_size(self, w, h):
        self.width_spin.setValue(max(w, MIN_SIZE))
        self.height_spin.setValue(max(h, MIN_SIZE))

    def _update_hint(self):
        text = f"Content needs at least {self.need_w} × {self.need_h} px."
        if self.width_spin.value() < self.need_w or self.height_spin.value() < self.need_h:
            text = f"<span style='color:#b36b00'>Too small: content needs {self.need_w} × {self.need_h} px " \
                   f"(will be enlarged).</span>"
        self.size_hint.setText(text)

    def values(self) -> dict:
        return {
            'width': max(self.width_spin.value(), self.need_w),
            'height': max(self.height_spin.value(), self.need_h),
            'grid_size': self.grid_spin.value(),
            'show_grid': self.show_grid.isChecked(),
            'snap': self.snap.isChecked(),
            'as_default': self.as_default.isChecked(),
        }
