"""
Main window `DiagramApplication`: menus, toolbar, status bar, docks and their wiring.

Canvas, scene, persistence and panels live in their own modules (DEVELOPER_GUIDE sections 2-3);
the names below are re-exported here for older scripts.
"""
import contextlib
import io
import os
import re
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, QSettings, QTimer, QUrl, Qt, Signal, qVersion
from PySide6.QtGui import (
    QAction, QActionGroup, QDesktopServices, QDragEnterEvent, QDragMoveEvent, QKeySequence
)
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDockWidget, QFileDialog, QGraphicsItem, QInputDialog, QLabel,
    QMainWindow, QMenu, QMessageBox, QStyle, QTabBar, QTabWidget, QToolButton, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout
)

from open223Builder.app.dialogs import bulk_datapoints, bulk_points, hvac_import, knowledge_ui, shapes_ui
from open223Builder.app.export import content_rect, export_pdf, export_svg
from open223Builder.app.layout import auto_layout
from open223Builder.app.live_validation import LiveValidator
from open223Builder.app.panels import bactwin_ui, view_options
from open223Builder.app.panels.datapoints import DatapointBrowser
from open223Builder.app.panels.entity_browser import EntityBrowser
from open223Builder.app.autosave import Autosaver
from open223Builder.app.panels.inspector import PropertyPanel
from open223Builder.app.panels.points import PointListBrowser, attach_point
from open223Builder.app.panels.query_panel import QueryPanel
from open223Builder.app.panels.spatial import SpaceBrowser
from open223Builder.app.panels.template_thumbnail import render_template_thumbnail
from open223Builder.app.panels.templates import TemplateBrowser
from open223Builder.app.panels.validation_panel import ValidationPanel, find_item_by_uri, quick_fixes_for
from open223Builder.app.persistence import load_from_turtle, save_to_turtle, scene_to_graph
from open223Builder.app.scene import canvas_settings, ifc_link, layers, pages as pagesmod, relations
from open223Builder.app.scene.canvas import Canvas
from open223Builder.app.scene.commands import ChangeAttributeCommand, CompoundCommand, InsertItemsCommand, layout_only
from open223Builder.app.scene.items import (
    CanvasProperties, ConnectableItem, Connection, ConnectionPoint, DomainSpace, PhysicalSpace, Selection,
    SystemItem, shift_bends
)
from open223Builder.app.scene.proxies import is_proxy, model_item
from open223Builder.core.namespaces import to_label
from open223Builder.core import pipeline
from open223Builder.core.validation import MAIN_LABEL, S223Validator

# re-exported for scripts and tests that import them from here (old location)
from open223Builder.app.scene.diagram_scene import DiagramScene  # noqa: F401,E402
from open223Builder.app.util import find_status_bar, popup, push_command_to_scene  # noqa: F401,E402
import logging

log = logging.getLogger(__name__)


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_TEMPLATE_FOLDER = os.path.join(PROJECT_ROOT, "examples", "templates")
MAX_RECENT_FILES = 8


class ClickableLabel(QLabel):
    """Status bar label that reacts to a click (validation badge)."""
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class DiagramApplication(QMainWindow):
    APP_NAME = "open223 Builder"

    def __init__(self):
        super().__init__()
        self.settings = QSettings("EONERC", "open223Builder")
        self._load_canvas_defaults()
        CanvasProperties.show_grid = self.settings.value("canvas/show_grid", True, type=bool)
        CanvasProperties.enable_grid = self.settings.value("canvas/snap", True, type=bool)
        # validation pipeline (core/pipeline.py): app rows from the settings, project rows from the model file
        # (scene.project_pipeline), session rows (<model>.shapes.ttl); combined by _sync_pipeline
        self.app_files = knowledge_ui.load_pipeline(self.settings)
        self.app_passes = knowledge_ui.load_passes(self.settings)      # pass names, on / off
        self._session_files = []
        pipeline.MTIME_TTL = 5.0    # reuse file dates for a few seconds per run; F5 / Reload look again
        self.validator = S223Validator(files=self.app_files, passes=self.app_passes,
                                       skipped_checks=self.settings.value("validation/skipped_checks", [], type=list) or [])

        self.current_file: Optional[str] = None
        self._saved_state = None
        self._findings = []

        self._setup_ui()
        self._set_location_tags(self.settings.value("canvas/show_location_tags", True, type=bool))
        self._set_hidden_layers(self.settings.value("canvas/hidden_layers", [], type=list) or [])
        self._setup_live_validation()
        self.canvas.command_history.listeners.append(self._on_history_changed)
        self._update_title()
        self.autosaver = Autosaver(self)          # app/autosave.py; recovery offered by __main__

        # size when restored from maximized: 80 % of the screen, centered (__main__.py shows it maximized)
        screen = QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            self.resize(int(area.width() * 0.8), int(area.height() * 0.8))
            self.move(area.center() - self.rect().center())
        self.setAcceptDrops(True)
        # after the dock sizes of _setup_space_browser (also queued): default + last panel layout
        QTimer.singleShot(0, self._restore_panel_layout)

    def _output_to_status_bar(self, text: str):
        self.statusBar().showMessage(text, 5000)

    # --- UI setup -------------------------------------------------------------------

    def _setup_ui(self):
        self._setup_entity_browser()
        self._setup_template_browser()
        self._setup_point_browser()
        self._setup_property_panel()
        self._setup_canvas()
        self._setup_space_browser()
        self._setup_validation_panel()
        self._setup_menu_bar()
        self._setup_toolbar()
        self._setup_status_bar()
        self._output_to_status_bar("Ready")

    def _setup_entity_browser(self):
        entity_tree = EntityBrowser()
        self.entity_dock = QDockWidget("Entities", self)
        self.entity_dock.setObjectName("entities_dock")
        self.entity_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.entity_dock.setWidget(entity_tree)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.entity_dock)

    def _setup_template_browser(self):
        folder = self.settings.value("templates/folder", DEFAULT_TEMPLATE_FOLDER, type=str)
        self.template_browser = TemplateBrowser(folder, thumbnail_renderer=render_template_thumbnail)
        self.template_browser.insert_requested.connect(lambda path: self.insert_template(path))
        self.template_browser.folder_change_requested.connect(self._choose_template_folder)
        self.template_browser.save_selection_requested.connect(self.save_selection_as_template)

        self.template_dock = QDockWidget("Templates", self)
        self.template_dock.setObjectName("templates_dock")
        self.template_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.template_dock.setWidget(self.template_browser)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.template_dock)
        self.tabifyDockWidget(self.entity_dock, self.template_dock)
        self.entity_dock.raise_()

    def _setup_point_browser(self):
        self.point_browser = PointListBrowser()
        self.point_browser.load_requested.connect(self._load_point_list_dialog)
        self.point_browser.attach_requested.connect(self._attach_point_to_selection)
        self.points_dock = QDockWidget("Point List (Brick/BACnet)", self)
        self.points_dock.setObjectName("points_dock")
        self.points_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.points_dock.setWidget(self.point_browser)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.points_dock)
        self.tabifyDockWidget(self.entity_dock, self.points_dock)
        self.entity_dock.raise_()
        last = self.settings.value("points/last_file", "", type=str)
        if last and os.path.isfile(last):
            try:
                self.point_browser.load(last)
            except Exception as e:
                log.error(f"Could not reload point list {last}: {e}")

    def _load_point_list_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Load Brick/BACnet point list", self._last_dir(),
                                              "RDF files (*.ttl *.rdf *.n3 *.nt *.jsonld);;All files (*)")
        if not path:
            return
        try:
            self.point_browser.load(path)
        except Exception as e:
            QMessageBox.warning(self, self.APP_NAME, f"Could not read point list:\n{e}")
            return
        self.settings.setValue("points/last_file", path)
        self.point_browser.refresh_usage(self.canvas.scene)
        self.points_dock.show()
        self.points_dock.raise_()
        self._output_to_status_bar(f"Loaded {len(self.point_browser.records)} points from {os.path.basename(path)}")

    def attach_point_to(self, uri: str, target, scene_pos=None):
        record = self.point_browser.record(uri)
        if record is None:
            return
        if target is None:
            self._output_to_status_bar("Drop the point onto equipment, a domain space, a connection point "
                                       "or a pipe/duct.")
            return
        prop, reason = attach_point(self.canvas.scene, record, target, scene_pos)
        if prop is None:
            self._output_to_status_bar(reason)
            return
        self.canvas.scene.clearSelection()
        prop.setSelected(True)
        self._output_to_status_bar(f"Attached point '{record.name}' ({to_label(record.brick_class) if record.brick_class else 'no Brick class'})")

    def _attach_point_to_selection(self, record):
        targets = [i for i in self.canvas.scene.selectedItems()
                   if isinstance(i, (ConnectionPoint, ConnectableItem, Connection)) and not isinstance(i, PhysicalSpace)]
        if len(targets) != 1:
            self._output_to_status_bar("Select one equipment, domain space, connection point or pipe/duct, "
                                       "then double-click the point (or drag it onto the item).")
            return
        self.attach_point_to(record.uri, targets[0])

    def _setup_property_panel(self):
        self.property_panel = PropertyPanel(self)
        self.properties_dock = QDockWidget("Inspector", self)
        self.properties_dock.setObjectName("properties_dock")
        self.properties_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.properties_dock.setWidget(self.property_panel)
        self.addDockWidget(Qt.RightDockWidgetArea, self.properties_dock)

    def _setup_canvas(self):
        self.canvas = Canvas(self.property_panel)  # main page; owns scene and undo history
        self.page_canvases = {self.canvas.scene.pages.main: self.canvas}   # page -> Canvas (app/scene/pages.py)
        self.canvas_tabs = QTabWidget()
        self.canvas_tabs.setDocumentMode(True)
        self.canvas_tabs.setTabsClosable(True)
        self.canvas_tabs.addTab(self.canvas, self.canvas.scene.pages.main.label)
        self._remove_close_button(0)
        self.canvas_tabs.tabCloseRequested.connect(self._close_canvas_tab)
        self.canvas_tabs.currentChanged.connect(lambda _: self.panel_selection_changed())
        bar = self.canvas_tabs.tabBar()
        bar.setContextMenuPolicy(Qt.CustomContextMenu)
        bar.customContextMenuRequested.connect(self._page_tab_menu)
        bar.tabBarDoubleClicked.connect(self._rename_page_at)
        add_button = QToolButton(self)
        add_button.setText("+")
        add_button.setAutoRaise(True)
        add_button.setToolTip("New page (e.g. Heating, Ventilation). Drag elements from the space tree onto it.")
        add_button.clicked.connect(lambda: self.add_page())
        self.canvas_tabs.setCornerWidget(add_button, Qt.TopRightCorner)
        self.setCentralWidget(self.canvas_tabs)

    def _remove_close_button(self, index):
        for side in (QTabBar.LeftSide, QTabBar.RightSide):
            self.canvas_tabs.tabBar().setTabButton(index, side, None)

    # --- diagram pages (app/scene/pages.py) -------------------------------------------------------

    def _sync_page_tabs(self):
        """One tab per page (in page order) in front of the interior tabs."""
        scene = self.canvas.scene
        pages = scene.pages
        wanted = pages.ordered()
        for page, view in list(self.page_canvases.items()):
            if page not in wanted:
                index = self.canvas_tabs.indexOf(view)
                if index >= 0:
                    self.canvas_tabs.removeTab(index)
                del self.page_canvases[page]
                if view is not self.canvas:
                    view.deleteLater()
        if pages.main not in self.page_canvases or self.page_canvases[pages.main] is not self.canvas:
            self.page_canvases[pages.main] = self.canvas
            self.canvas.page = pages.main
        current = self.canvas_tabs.currentWidget()
        for index, page in enumerate(wanted):
            view = self.page_canvases.get(page)
            if view is None:
                view = Canvas(self.property_panel, scene=scene, page=page)
                self.page_canvases[page] = view
            at = self.canvas_tabs.indexOf(view)
            if at < 0:
                self.canvas_tabs.insertTab(index, view, page.label)
                self._remove_close_button(index)
            elif at != index:
                self.canvas_tabs.tabBar().moveTab(at, index)
            self.canvas_tabs.setTabText(index, page.label)
            self.canvas_tabs.setTabToolTip(index, f"Page '{page.label}' – right-click for page options")
            view.page = page
            if not page.is_main:
                view.setSceneRect(page.rect())
        if current is not None and self.canvas_tabs.indexOf(current) >= 0:
            self.canvas_tabs.setCurrentWidget(current)

    def current_page(self):
        view = self.current_canvas()
        return view.page if view.sheet_owner is None else None

    def show_page(self, page, select=None):
        view = self.page_canvases.get(page)
        if view is None:
            self._sync_page_tabs()
            view = self.page_canvases.get(page)
        if view is None:
            return None
        self.canvas_tabs.setCurrentWidget(view)
        if select:
            self.canvas.scene.clearSelection()
            reps = []
            for item in select:
                rep = self.canvas.scene.pages.representation_on(model_item(item), page) or item
                if rep.scene() is not None and rep.isVisible():
                    rep.setSelected(True)
                    reps.append(rep)
            if reps:
                view.centerOn(reps[0])
        return view

    def add_page(self, label: Optional[str] = None):
        """New page (asks for its name). One undo step. Returns the page or None."""
        pages = self.canvas.scene.pages
        if label is None:
            label, ok = QInputDialog.getText(self, "New Page", "Name of the page (e.g. Heating, Ventilation):",
                                             text=f"Page {len(pages.pages) + 1}")
            if not ok or not label.strip():
                return None
        page = pages.new_page(label.strip())
        if not self.canvas.command_history.push(pagesmod.AddPageCommand(pages, page)):
            return None
        self.show_page(page)
        QTimer.singleShot(0, lambda: self._zoom_to_fit())
        self._output_to_status_bar(f"New page '{page.label}': drag elements from the space tree onto it")
        return page

    def _page_at_tab(self, index):
        widget = self.canvas_tabs.widget(index)
        if widget is None or getattr(widget, 'sheet_owner', True) is not None:
            return None
        return widget.page

    def _rename_page_at(self, index):
        page = self._page_at_tab(index)
        if page is not None:
            self.rename_page(page)

    def rename_page(self, page):
        label, ok = QInputDialog.getText(self, "Rename Page", "Name of the page:", text=page.label)
        if ok and label.strip() and label.strip() != page.label:
            self.canvas.command_history.push(ChangeAttributeCommand([page], 'label', label.strip()))

    def move_page(self, page, step: int):
        ordered = self.canvas.scene.pages.ordered()
        index = ordered.index(page)
        target = min(max(index + step, 0), len(ordered) - 1)
        if target == index:
            return
        ordered.insert(target, ordered.pop(index))
        self.canvas.command_history.push(pagesmod.PageOrderCommand(ordered))

    def delete_page(self, page):
        if page.is_main:
            QMessageBox.information(self, "Delete Page", "The first page (former main diagram) cannot be deleted.")
            return
        scene = self.canvas.scene
        command, hidden = pagesmod.delete_page_command(scene, page)
        text = f"Delete page '{page.label}'?\n\nElements also shown on other pages move there."
        if hidden:
            text += f"\n{hidden} element(s) shown only on this page stay in the model but are no longer drawn " \
                    f"(drag them from the space tree onto a page to draw them again)."
        if QMessageBox.question(self, "Delete Page", text) != QMessageBox.Yes:
            return
        self.canvas.command_history.push(command)
        self._output_to_status_bar(f"Deleted page '{page.label}' (Undo restores it)")

    def _page_tab_menu(self, pos):
        bar = self.canvas_tabs.tabBar()
        index = bar.tabAt(pos)
        page = self._page_at_tab(index)
        menu = QMenu(self)
        if page is not None:
            menu.addAction("Rename…").triggered.connect(lambda: self.rename_page(page))
            left = menu.addAction("Move Left")
            left.triggered.connect(lambda: self.move_page(page, -1))
            right = menu.addAction("Move Right")
            right.triggered.connect(lambda: self.move_page(page, 1))
            ordered = self.canvas.scene.pages.ordered()
            left.setEnabled(ordered.index(page) > 0)
            right.setEnabled(ordered.index(page) < len(ordered) - 1)
            menu.addSeparator()
            pages = self.canvas.scene.pages
            hidden = [c for c, on in pages.hidden_connections.items()
                      if page in on and c.scene() is self.canvas.scene]
            if hidden:
                def show_hidden():
                    compound = CompoundCommand("Show Hidden Connections")
                    for connection in hidden:
                        compound.add_command(pagesmod.ConnectionHiddenOnPageCommand(pages, connection, page, False))
                    self.canvas.command_history.push(compound)
                menu.addAction(f"Show Hidden Connections ({len(hidden)})").triggered.connect(show_hidden)
            delete = menu.addAction("Delete Page…")
            delete.setEnabled(not page.is_main)
            delete.triggered.connect(lambda: self.delete_page(page))
            menu.addSeparator()
        menu.addAction("New Page…").triggered.connect(lambda: self.add_page())
        menu.exec(bar.mapToGlobal(pos))

    def _setup_space_browser(self):
        self.space_browser = SpaceBrowser(self)
        self.spaces_dock = QDockWidget("Spaces && Composition", self)
        self.spaces_dock.setObjectName("spaces_dock")
        self.spaces_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.spaces_dock.setWidget(self.space_browser)
        self.addDockWidget(Qt.RightDockWidgetArea, self.spaces_dock)
        self.splitDockWidget(self.spaces_dock, self.properties_dock, Qt.Vertical)
        # all datapoints (s223:Property), tabbed with the space tree
        self.datapoint_browser = DatapointBrowser(self)
        self.datapoints_dock = QDockWidget("Datapoint List", self)
        self.datapoints_dock.setObjectName("datapoints_dock")
        self.datapoints_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.datapoints_dock.setWidget(self.datapoint_browser)
        self.tabifyDockWidget(self.spaces_dock, self.datapoints_dock)
        # BACtwin datapoint templates of the selected equipment (app/panels/bactwin_ui.py), third tab
        self.bactwin_panel = bactwin_ui.BactwinPanel(self)
        self.bactwin_dock = QDockWidget("BACtwin Datapoints", self)
        self.bactwin_dock.setObjectName("bactwin_dock")
        self.bactwin_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.bactwin_dock.setWidget(self.bactwin_panel)
        self.tabifyDockWidget(self.datapoints_dock, self.bactwin_dock)
        self.spaces_dock.raise_()
        # hidden docks skip the rebuild after each edit and catch up when they are shown again
        self.spaces_dock.visibilityChanged.connect(
            lambda shown: shown and self.space_browser.refresh_if_stale())
        self.datapoints_dock.visibilityChanged.connect(
            lambda shown: shown and self.datapoint_browser.refresh_if_stale())
        # dock sizes only stick once the window has its final size
        QTimer.singleShot(0, lambda: self.resizeDocks([self.spaces_dock], [440], Qt.Horizontal))
        QTimer.singleShot(0, lambda: self.resizeDocks([self.spaces_dock, self.properties_dock], [380, 520],
                                                      Qt.Vertical))

    # --- canvases: main diagram + interior views (drill-down into equipment) -------------

    def current_canvas(self) -> 'Canvas':
        widget = self.canvas_tabs.currentWidget() if hasattr(self, 'canvas_tabs') else None
        return widget if isinstance(widget, Canvas) else self.canvas

    def _interior_title(self, owner) -> str:
        chain, current, sheets = [], owner, self.canvas.scene.sheets
        while current is not None and len(chain) < 6:
            chain.append(relations.display_name(current))
            current = sheets.sheet_of(current)
        return " › ".join(reversed(chain))

    def open_interior(self, container, select=None) -> 'Canvas':
        """Show (and create if needed) the drill-down view of an equipment's inside."""
        view = None
        for index in range(self.canvas_tabs.count()):
            widget = self.canvas_tabs.widget(index)
            if getattr(widget, 'sheet_owner', None) is container:
                view = widget
                break
        if view is None:
            view = Canvas(self.property_panel, scene=self.canvas.scene, sheet_owner=container)
            index = self.canvas_tabs.addTab(view, self._interior_title(container))
            self.canvas_tabs.setTabToolTip(index, f"Inside {relations.display_name(container)} (s223:contains)")
            QTimer.singleShot(0, lambda v=view: self._fit_interior(v))
        self.canvas_tabs.setCurrentWidget(view)
        if select:
            self.canvas.scene.clearSelection()
            for item in select:
                item.setSelected(True)
        self.canvas.scene.sync_maps_to_links()
        self.canvas.scene.update()
        return view

    def _fit_interior(self, view):
        """Fit the container frame into the view (after the tab got its real size)."""
        if view.sheet_owner is None or view.sheet_owner.scene() is None:
            return
        rect = view.scene.sheets.paper(view.sheet_owner).adjusted(10, 30, -10, -5)
        view.fitInView(rect, Qt.KeepAspectRatio)
        if view.transform().m11() > 1.0:
            view.resetTransform()
            view.centerOn(rect.center())

    def _close_canvas_tab(self, index: int):
        """Only interior tabs close; pages are deleted via their tab menu."""
        widget = self.canvas_tabs.widget(index)
        if widget is None or getattr(widget, 'sheet_owner', None) is None:
            return
        self.canvas_tabs.removeTab(index)
        widget.deleteLater()

    def _refresh_canvas_tabs(self):
        sheets = self.canvas.scene.sheets
        sheets.refresh(self.canvas.scene)          # papers grow to their content
        for index in reversed(range(self.canvas_tabs.count())):
            widget = self.canvas_tabs.widget(index)
            owner = getattr(widget, 'sheet_owner', None)
            if owner is None:
                continue
            if owner.scene() is None:
                self._close_canvas_tab(index)
            else:
                self.canvas_tabs.setTabText(index, self._interior_title(owner))
                if widget.sceneRect() != sheets.paper(owner):
                    widget.setSceneRect(sheets.paper(owner))

    def _close_interior_tabs(self):
        for index in reversed(range(self.canvas_tabs.count())):
            self._close_canvas_tab(index)

    def reveal_item(self, item, avoid_page=None):
        """Select an element and bring it into view, wherever it is drawn (or only in the space tree).
        Elements shown on several pages: the current page if it shows it, else the first other one
        (avoid_page: not this one, e.g. when following a page reference)."""
        top = item
        while top.parentItem() is not None:
            top = top.parentItem()
        top = model_item(top)
        pages = self.canvas.scene.pages
        reps = pages.representations(top) if top.scene() is self.canvas.scene else []
        if not reps:
            self.space_browser.select_items([top], focus=True)
            return
        current = self.current_page()
        choice = next((r for v, r in reps if v is current and v is not avoid_page), None) \
            or next((r for v, r in reps if v is not avoid_page), None) or reps[0][1]
        if choice is top:
            target = item if not is_proxy(item) else top
            self.reveal_representation(top, select=target)
        else:
            self.reveal_representation(choice)

    def reveal_representation(self, rep, select=None):
        """Show the tab that draws `rep` (home item or proxy), select it and center it."""
        pages = self.canvas.scene.pages
        if is_proxy(rep):
            view = self.show_page(rep.page)
        else:
            owner = self.canvas.scene.sheets.sheet_of(rep)
            if owner is not None:
                view = self.open_interior(owner)
            else:
                view = self.show_page(pages.page_of(rep) or pages.main)
        if view is None:
            return
        self.canvas_tabs.setCurrentWidget(view)
        self.canvas.scene.clearSelection()
        target = select if select is not None else rep
        target.setSelected(True)
        view.centerOn(target)

    def panel_selection(self) -> Selection:
        """What the property panel shows: the canvas selection, else the space tree selection."""
        selected = self.canvas.scene.selectedItems()
        if selected:
            # proxies on further pages stand for their elements (app/scene/proxies.py)
            return Selection(list(dict.fromkeys(model_item(i) for i in selected)))
        return Selection(self.space_browser.selected_model_items())

    def panel_selection_changed(self):
        if not hasattr(self, 'space_browser'):
            return
        if self.canvas.scene.selectedItems():
            self.space_browser.sync_from_scene()
            if hasattr(self, 'datapoint_browser'):
                self.datapoint_browser.sync_from_scene()
        selection = self.panel_selection()
        self.property_panel.update_properties(selection)
        if hasattr(self, 'bactwin_panel'):
            self.bactwin_panel.set_selection(list(selection))

    def _setup_validation_panel(self):
        self.validation_panel = ValidationPanel(self.canvas.scene, self)
        self.validation_dock = QDockWidget("223P Validation", self)
        self.validation_dock.setObjectName("validation_dock")
        self.validation_dock.setAllowedAreas(Qt.BottomDockWidgetArea | Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.validation_dock.setWidget(self.validation_panel)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.validation_dock)
        self.validation_dock.hide()
        self.validation_panel.validate_button.clicked.connect(self._validate_model)
        self.validation_panel.settings_button.clicked.connect(self._validation_settings_dialog)
        self.validation_panel.knowledge_button.clicked.connect(self._knowledge_graphs_dialog)
        self.validation_panel.source_colors = self._source_colors()

        # reasoned graph + SPARQL (app/panels/query_panel.py); the graph comes with every validation run
        self.query_panel = QueryPanel(reveal=self._reveal_uri, refresh=self.live_validator_run_now, parent=self)
        self.query_dock = QDockWidget("Reasoned Graph (SPARQL)", self)
        self.query_dock.setObjectName("query_dock")
        self.query_dock.setAllowedAreas(Qt.BottomDockWidgetArea | Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.query_dock.setWidget(self.query_panel)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.query_dock)
        self.tabifyDockWidget(self.validation_dock, self.query_dock)
        self.query_dock.hide()
        self._model_revision = 0      # +1 per history change; marks the reasoned graph as outdated
        self.query_panel.set_model_token(0)

    def _reveal_uri(self, uri) -> bool:
        item = find_item_by_uri(self.canvas.scene, uri)
        if item is None:
            return False
        self.reveal_item(item)
        return True

    def live_validator_run_now(self):
        """Validation run (also refreshes the reasoned graph); works with live validation switched off."""
        self.live_validator.run_now()

    def _setup_toolbar(self):
        """Main toolbar, grouped left to right: file · history · import · view · model · validation
        """
        toolbar = self.addToolBar("Main Toolbar")
        toolbar.setObjectName("tools_toolbar")
        toolbar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        style = self.style()

        def icon_only(action, icon):
            action.setIcon(style.standardIcon(icon))
            toolbar.addAction(action)
            toolbar.widgetForAction(action).setToolButtonStyle(Qt.ToolButtonIconOnly)

        icon_only(self.new_action, QStyle.SP_FileIcon)
        icon_only(self.open_action, QStyle.SP_DialogOpenButton)
        icon_only(self.save_action, QStyle.SP_DialogSaveButton)
        toolbar.addSeparator()
        icon_only(self.undo_action, QStyle.SP_ArrowBack)
        icon_only(self.redo_action, QStyle.SP_ArrowForward)
        toolbar.addSeparator()
        toolbar.addAction(self.import_ifc_action)
        toolbar.addSeparator()
        toolbar.addAction(self.zoom_fit_action)
        self.zoom_combo = QComboBox()
        self.zoom_combo.setEditable(True)
        self.zoom_combo.setToolTip("Zoom of the current canvas (Ctrl + mouse wheel)")
        self.zoom_combo.addItems(["25 %", "50 %", "75 %", "100 %", "150 %", "200 %"])
        self.zoom_combo.setMinimumContentsLength(6)
        self.zoom_combo.activated.connect(lambda _=0: self._set_zoom_text(self.zoom_combo.currentText()))
        self.zoom_combo.lineEdit().returnPressed.connect(lambda: self._set_zoom_text(self.zoom_combo.currentText()))
        toolbar.addWidget(self.zoom_combo)

        # one popup with checkboxes for all display options (app/panels/view_options.py)
        panel = view_options.OptionsPanel(
            [("Grid", [self.show_grid_action, self.snap_action], 2),
             ("Locations", [self.location_tags_action, self.location_line_action,
                            self.sensor_line_action, self.actuator_line_action], 2),
             ("Pages", [self.page_refs_action], 1),
             ("Validation", [self.markers_action], 1),
             ("Layers (view only, not saved in the model)", list(self.layer_actions.values()), 2)],
            [("Show All Layers", lambda: self._set_hidden_layers([])),
             ("Diagram Settings…", lambda: (self.display_button.menu().hide(), self._canvas_settings_dialog()))])
        self.display_button = view_options.OptionsButton("Display", panel, self)
        self.display_button.setToolTip("Grid, location tags/lines, page references, validation markers "
                                       "and display layers (Ctrl+Shift+O)")
        toolbar.addWidget(self.display_button)
        toolbar.addSeparator()
        toolbar.addAction(self.group_action)
        layout_button = QToolButton()
        layout_button.setText("Auto Layout")
        layout_button.setToolTip("Arrange elements automatically")
        layout_button.setPopupMode(QToolButton.InstantPopup)
        layout_button.setMenu(self.auto_layout_menu)
        toolbar.addWidget(layout_button)
        toolbar.addSeparator()
        self.validate_action.setIcon(style.standardIcon(QStyle.SP_MediaPlay))
        toolbar.addAction(self.validate_action)
        toolbar.addAction(self.live_validation_action)

    def _set_zoom_text(self, text: str):
        try:
            percent = float(text.replace('%', '').strip())
        except ValueError:
            self._update_view_info()
            return
        percent = min(max(percent, 5.0), 800.0)
        view = self.current_canvas()
        view.resetTransform()
        view.scale(percent / 100.0, percent / 100.0)
        self._update_view_info()

    def _create_display_actions(self):
        """Checkable actions behind the *Display* popup; not in a menu, but their shortcuts work."""
        def make(text, tip, checked, handler, shortcut=None):
            action = QAction(text, self)
            action.setToolTip(tip)
            action.setCheckable(True)
            action.setChecked(checked)
            action.toggled.connect(handler)
            if shortcut:
                action.setShortcut(shortcut)
            self.addAction(action)
            return action

        scene = self.canvas.scene
        self.show_grid_action = make("Show grid", "Draw the grid on the canvas",
                                     CanvasProperties.show_grid, self._set_show_grid)
        self.snap_action = make("Snap to grid", "Snap items to the grid while moving",
                                CanvasProperties.enable_grid, self._set_snap)
        self.location_tags_action = make("Location tags", "Room tag at equipment and domain spaces not drawn "
                                         "inside their room", scene.show_location_tags, self._set_location_tags)
        self.location_line_action = make("Location lines", "Dashed lines from equipment to its room",
                                         scene.show_location_lines, self._set_location_lines, "Ctrl+L")
        sensor_lines = self.settings.value("canvas/show_sensor_lines", False, type=bool)
        scene.show_sensor_lines = sensor_lines
        self.sensor_line_action = make("Sensor lines", "Lines from every sensor to its observation location, "
                                       "reference location and observed datapoint (selected sensors: always)",
                                       sensor_lines, lambda on: self._set_relation_lines('sensor', on))
        actuator_lines = self.settings.value("canvas/show_actuator_lines", False, type=bool)
        scene.show_actuator_lines = actuator_lines
        self.actuator_line_action = make("Actuator lines", "Lines from every actuator to the equipment it "
                                         "actuates and its commanding datapoints (selected actuators: always)",
                                         actuator_lines, lambda on: self._set_relation_lines('actuator', on))
        page_refs = self.settings.value("canvas/show_page_references", True, type=bool)
        scene.show_page_references = page_refs
        self.page_refs_action = make("Page references", "Dashed stubs to connected elements on other pages",
                                     page_refs, self._set_page_references)
        markers = self.settings.value("validation/markers", True, type=bool)
        scene.show_validation_markers = markers
        self.markers_action = make("Validation markers", "Red/orange (223P) and violet (conventions) badges "
                                   "on elements with findings", markers, self._toggle_markers)
        self.layer_actions = {}
        for key, text in layers.LAYERS:
            self.layer_actions[key] = make(text, "Show this element type on the canvas", True,
                                           lambda _=False: self._set_hidden_layers(
                                               [k for k, a in self.layer_actions.items() if not a.isChecked()]))
        show_all = QAction("Show All Layers", self)
        show_all.setShortcut("Ctrl+Shift+A")
        show_all.triggered.connect(lambda: self._set_hidden_layers([]))
        self.addAction(show_all)

    def _action(self, text, handler, shortcut=None, tip=None, checkable=False) -> QAction:
        """A window-wide action (shortcut works everywhere); shared by menus, toolbar and context menus."""
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        if tip:
            action.setToolTip(tip)
            action.setStatusTip(tip)
        action.setCheckable(checkable)
        action.triggered.connect(lambda checked=False: handler(checked) if checkable else handler())
        return action

    def _setup_menu_bar(self):
        """Menu bar: File · Edit · View · Model · Arrange · Datapoints · Validate · Help
        Every action of the context menus and panel
        buttons is reachable here as well, with its shortcut."""
        menu_bar = self.menuBar()
        act = self._action
        canvas = self.current_canvas

        # actions also used by the toolbar
        self.new_action = act("New", self._new_canvas, "Ctrl+N", "New diagram")
        self.open_action = act("Open…", self._open_dialog, "Ctrl+O", "Open a diagram (Turtle)")
        self.save_action = act("Save", self._save, "Ctrl+S", "Save the diagram")
        self.undo_action = act("Undo", self._undo, "Ctrl+Z", "Undo the last change")
        self.redo_action = act("Redo", self._redo, "Ctrl+Y", "Redo")
        self.import_ifc_action = act("Import IFC…", lambda: hvac_import.import_hvac_dialog(self), "Ctrl+I",
                                     "New project from an IFC model, or merge a 223 Turtle file")
        self.group_action = act("Group", lambda: canvas().group_selection(), "Ctrl+G",
                                "Group the selection: equipment → system, domain spaces → zone")

        # File
        file_menu = menu_bar.addMenu("&File")
        file_menu.addAction(self.new_action)
        file_menu.addAction(self.open_action)
        self.recent_menu = file_menu.addMenu("Open Recent")
        self.recent_menu.aboutToShow.connect(self._populate_recent_menu)
        file_menu.addAction(act("Start Window…", self._start_window, None,
                                "New project, recent files and examples with previews"))
        file_menu.addSeparator()
        file_menu.addAction(self.save_action)
        file_menu.addAction(act("Save As…", self._save_as, "Ctrl+Shift+S"))
        file_menu.addSeparator()
        import_menu = file_menu.addMenu("Import")
        import_menu.addAction(self.import_ifc_action)
        import_menu.addAction(act("Point List (Brick/BACnet)…", self._load_point_list_dialog))
        export_menu = file_menu.addMenu("Export")
        export_menu.addAction(act("Diagram as SVG…", lambda: self._export_diagram("svg")))
        export_menu.addAction(act("Diagram as PDF…", lambda: self._export_diagram("pdf")))
        export_menu.addAction(act("All Pages as PDF…", lambda: self._export_diagram("pdf", all_pages=True)))
        export_menu.addSeparator()
        export_menu.addAction(act("RDF Model with Options…", self._export_rdf, "Ctrl+Shift+X"))
        export_menu.addAction(act("Reasoned Graph…", self.query_panel._save_graph,
                                  tip="Model + 223P inferences of the last validation run"))
        file_menu.addSeparator()
        file_menu.addAction(act("Diagram Settings…", self._canvas_settings_dialog,
                                tip="Canvas size and grid of the current page"))
        file_menu.addSeparator()
        file_menu.addAction(act("Exit", self.close, "Ctrl+Q"))

        # Edit
        edit_menu = menu_bar.addMenu("&Edit")
        edit_menu.addAction(self.undo_action)
        edit_menu.addAction(self.redo_action)
        edit_menu.addSeparator()
        edit_menu.addAction(act("Copy", lambda: canvas()._copy_selected_items(), "Ctrl+C"))
        edit_menu.addAction(act("Paste", lambda: canvas()._paste_items(), "Ctrl+V"))
        edit_menu.addAction(act("Paste as Reference", lambda: canvas()._paste_as_reference(), "Ctrl+Shift+V",
                                "Show the copied elements (not copies) on this page"))
        edit_menu.addSeparator()
        edit_menu.addAction(act("Delete", lambda: canvas()._delete_selected_items(), "Delete",
                                "Delete; elements shown on several pages are only removed from this page"))
        edit_menu.addAction(act("Delete from Model", lambda: canvas()._delete_selected_items(from_model=True),
                                "Shift+Delete", "Delete the elements with all their drawings"))
        edit_menu.addSeparator()
        edit_menu.addAction(self._canvas_key(act("Select All", lambda: canvas()._select_all_items(), "Ctrl+A")))
        edit_menu.addAction(act("Find Element…", self._find_element_dialog, "Ctrl+F",
                                "Find by label, IRI or IFC GlobalId"))
        edit_menu.addSeparator()
        edit_menu.addAction(act("Preferences…", self._preferences_dialog, "Ctrl+,",
                                "Application settings: light / dark theme"))

        # View
        view_menu = menu_bar.addMenu("&View")
        self.zoom_fit_action = act("Zoom to Fit", self._zoom_to_fit, "Ctrl+0")
        view_menu.addAction(self.zoom_fit_action)
        view_menu.addAction(act("Zoom In", self._zoom_in, "Ctrl++"))
        view_menu.addAction(act("Zoom Out", self._zoom_out, "Ctrl+-"))
        view_menu.addAction(act("Reset Zoom (100 %)", self._reset_zoom, "Ctrl+1"))
        view_menu.addSeparator()
        self._create_display_actions()
        view_menu.addAction(act("Display Options…", lambda: self.display_button.showMenu(), "Ctrl+Shift+O"))
        view_menu.addAction(self.show_grid_action)
        view_menu.addAction(self.snap_action)
        view_menu.addSeparator()
        goto_menu = view_menu.addMenu("Go to")
        goto_menu.addAction(act("Main Page", lambda: self.canvas_tabs.setCurrentIndex(0), "Ctrl+Shift+E"))
        goto_menu.addAction(act("Inside Selected Equipment", self._open_inside_selected, "Ctrl+E"))
        goto_menu.addSeparator()
        goto_menu.addAction(act("Next Tab", lambda: self._step_tab(1), "Ctrl+Tab"))
        goto_menu.addAction(act("Previous Tab", lambda: self._step_tab(-1), "Ctrl+Shift+Tab"))
        view_menu.addSeparator()
        panels = view_menu.addMenu("Panels")
        for title, docks in (("Library", (self.entity_dock, self.template_dock, self.points_dock)),
                             ("Model", (self.spaces_dock, self.datapoints_dock)),
                             ("Inspector", (self.properties_dock, self.bactwin_dock)),
                             ("Analysis", (self.validation_dock, self.query_dock))):
            panels.addSection(title)
            for dock in docks:
                panels.addAction(dock.toggleViewAction())
        self.datapoints_dock.toggleViewAction().setShortcut("Ctrl+Shift+D")
        self.query_dock.toggleViewAction().setShortcut("Ctrl+Shift+Q")
        view_menu.addAction(act("Reset Panel Layout", self.reset_panel_layout,
                                tip="Restore the default arrangement of all panels"))

        # Model
        self.model_menu = menu_bar.addMenu("&Model")
        self.model_menu.aboutToShow.connect(self._populate_model_menu)
        self._model_static = [
            self.group_action,
            None,
            act("Open Inside", self._open_inside_selected),
            "composition",
            None,
            act("New Page…", lambda: self.add_page()),
            "pages",
            None,
            act("Save Selection as Template…", self.save_selection_as_template),
        ]
        self._populate_model_menu()

        # Arrange
        arrange_menu = menu_bar.addMenu("&Arrange")
        arrange_menu.addAction(self._canvas_key(act("Rotate 90°", lambda: canvas()._rotate_selected_items_90(), "R")))
        routing = arrange_menu.addMenu("Routing")
        routing.addAction(act("Orthogonal", lambda: canvas().set_selected_routing(Connection.ROUTING_ORTHOGONAL)))
        routing.addAction(act("Straight Line", lambda: canvas().set_selected_routing(Connection.ROUTING_STRAIGHT)))
        routing.addSeparator()
        routing.addAction(act("Reset Route", lambda: canvas().reset_routes()))
        arrange_menu.addSeparator()
        self.auto_layout_menu = arrange_menu.addMenu("Auto Layout")
        self.auto_layout_menu.addAction(act("Unplaced Items", lambda: auto_layout.run_auto_layout(self, "unplaced"),
                                            "Ctrl+Shift+L"))
        self.auto_layout_menu.addAction(act("Selection", lambda: auto_layout.run_auto_layout(self, "selection")))
        self.auto_layout_menu.addAction(act("Everything", lambda: auto_layout.run_auto_layout(self, "all")))

        # Datapoints
        data_menu = menu_bar.addMenu("&Datapoints")
        data_menu.addAction(act("Add Datapoint to Selection…", lambda: canvas().add_datapoint_to_selection()))
        data_menu.addAction(act("Add Datapoints to Many Elements…",
                                lambda: bulk_datapoints.bulk_datapoints_dialog(self), "Ctrl+Shift+B"))
        data_menu.addAction(act("BACnet References in Bulk…", lambda: bulk_points.bulk_points_dialog(self)))
        data_menu.addSeparator()
        data_menu.addAction(act("Load Point List (Brick/BACnet)…", self._load_point_list_dialog))
        bactwin_menu = data_menu.addMenu("BACtwin Datapoints on Drop")
        bactwin_menu.setToolTip("What happens when equipment with a BACtwin template is dropped on the canvas")
        group = QActionGroup(self)
        for mode, text in (("ask", "Ask (hint bar)"), ("auto", "Add defaults automatically"), ("never", "Do nothing")):
            action = bactwin_menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(bactwin_ui.on_drop_mode() == mode)
            action.triggered.connect(lambda _=False, m=mode: bactwin_ui.set_on_drop_mode(m))
            group.addAction(action)
        data_menu.addSeparator()
        data_menu.addAction(act("Show Datapoint List", lambda: self._raise_dock(self.datapoints_dock)))
        data_menu.addAction(act("Show BACtwin Template", lambda: self._raise_dock(self.bactwin_dock)))

        # Validate
        validation_menu = menu_bar.addMenu("&Validate")
        self.validate_action = act("Validate", self._validate_model, "F5",
                                   "Validate against all enabled shapes files (F5)")
        validation_menu.addAction(self.validate_action)
        self.live_validation_action = QAction("Live", self)
        self.live_validation_action.setCheckable(True)
        self.live_validation_action.setChecked(self.settings.value("validation/live", True, type=bool))
        self.live_validation_action.setToolTip("Live validation: validate automatically after every change")
        self.live_validation_action.toggled.connect(self._toggle_live_validation)
        live_menu_action = act("Live Validation", self.live_validation_action.setChecked, checkable=True)
        live_menu_action.setChecked(self.live_validation_action.isChecked())
        self.live_validation_action.toggled.connect(live_menu_action.setChecked)
        validation_menu.addAction(live_menu_action)
        validation_menu.addSeparator()
        validation_menu.addAction(act("Show Findings", lambda: self._raise_dock(self.validation_dock)))
        validation_menu.addAction(act("Save Validation Report…", lambda: self.validation_panel.save_report(
            model_path=self.current_file or ""), tip="Save the findings of the last run (.ttl, .csv, .md)"))
        validation_menu.addAction(act("Copy Findings to Clipboard", lambda: self.validation_panel.copy_to_clipboard(),
                                      tip="Selected findings (none selected: all shown) as tab-separated text"))
        validation_menu.addAction(act("Query Reasoned Graph…", self._show_query_panel))
        validation_menu.addSeparator()
        self.knowledge_graphs_action = act("Knowledge Graphs…", self._knowledge_graphs_dialog, "Ctrl+Shift+F5",
                                           "Validation pipeline: knowledge files, the pass each runs in and the passes it is data for")
        validation_menu.addAction(self.knowledge_graphs_action)
        self.validation_settings_action = act("Validation Settings…", self._validation_settings_dialog, "Ctrl+F5",
                                              "Live validation, canvas markers, shown severities")
        validation_menu.addAction(self.validation_settings_action)

        # Help
        help_menu = menu_bar.addMenu("&Help")
        help_menu.addAction(act("Keyboard Shortcuts…", self._shortcuts_dialog, "Ctrl+/"))
        help_menu.addAction(act("223P Cheat Sheet", self._open_cheat_sheet))
        help_menu.addAction(act("Datapoints, Brick and BACnet", self._datapoint_help))
        help_menu.addSeparator()
        help_menu.addAction(act(f"About {self.APP_NAME}", self._about_dialog))

        for action in self.findChildren(QAction):
            if not action.shortcut().isEmpty() and action.parent() is self \
                    and action.shortcutContext() != Qt.WidgetShortcut:
                self.addAction(action)       # shortcuts also work while a dock has the focus

    @staticmethod
    def _canvas_key(action: QAction) -> QAction:
        """Shortcut shown in the menu but handled by Canvas.keyPressEvent only, so the key keeps its
        normal meaning in trees and text fields (R, Ctrl+A)."""
        action.setShortcutContext(Qt.WidgetShortcut)
        return action

    def _populate_model_menu(self):
        """The Model menu is rebuilt each time it opens: its composition and page entries depend on the
        selection (same entries as the canvas context menu)."""
        menu = self.model_menu
        menu.clear()
        view = self.current_canvas()
        selected = Selection(view.scene.selectedItems())
        equipment = Selection([i for i in selected.getConnectable if not isinstance(i, (DomainSpace, PhysicalSpace))])
        self.group_action.setText(view.group_action_text() or "Group")
        for entry in self._model_static:
            if entry is None:
                menu.addSeparator()
            elif entry == "composition":
                view._add_composition_menu(menu, selected, equipment, selected.getPhysicalSpace,
                                           selected.getDomainSpace)
            elif entry == "pages":
                view._add_pages_menu(menu)
            else:
                menu.addAction(entry)

    def _raise_dock(self, dock):
        dock.show()
        dock.raise_()

    def _step_tab(self, step: int):
        count = self.canvas_tabs.count()
        if count:
            self.canvas_tabs.setCurrentIndex((self.canvas_tabs.currentIndex() + step) % count)

    # --- panel layout (dock state) ---------------------------------------------------------

    DOCK_STATE_VERSION = 3      # bump when docks are added, renamed or regrouped (3: Automation dock removed)

    def _restore_panel_layout(self):
        """Called once the window has its size: remember the default arrangement (Reset Panel Layout),
        then restore the user's last one."""
        self._default_dock_state = self.saveState(self.DOCK_STATE_VERSION)
        state = self.settings.value("window/state")
        if state is not None:
            self.restoreState(state, self.DOCK_STATE_VERSION)

    def reset_panel_layout(self):
        state = getattr(self, '_default_dock_state', None)
        if state is not None:
            self.restoreState(state, self.DOCK_STATE_VERSION)
            self.validation_dock.hide()
            self.query_dock.hide()
        self._output_to_status_bar("Panel layout reset")

    def _save_panel_layout(self):
        self.settings.setValue("window/state", self.saveState(self.DOCK_STATE_VERSION))

    # --- find, help ------------------------------------------------------------------------

    def _find_element_dialog(self):
        text, ok = QInputDialog.getText(self, "Find Element", "Label, IRI or IFC GlobalId:")
        text = text.strip()
        if not ok or not text:
            return
        scene = self.canvas.scene
        item = ifc_link.items_by_global_id(scene).get(text)
        if item is None:
            needle = text.lower()
            hits = {}
            for candidate in scene.items():
                uri = getattr(candidate, 'inst_uri', None)
                if uri is None or is_proxy(candidate):
                    continue
                label = getattr(candidate, 'label', '') or ''
                if needle in label.lower() or str(uri).lower().endswith(needle) or needle == str(uri).lower():
                    hits[f"{label or to_label(uri)}  ({to_label(getattr(candidate, 'type_uri', '') or '')})"] = candidate
            if not hits:
                QMessageBox.information(self, "Find Element", f"Nothing found for '{text}'.")
                return
            if len(hits) == 1:
                item = next(iter(hits.values()))
            else:
                names = sorted(hits)
                choice, ok = QInputDialog.getItem(self, "Find Element", f"{len(names)} matches:", names, 0, False)
                if not ok:
                    return
                item = hits[choice]
        self.reveal_item(item)

    def _shortcuts_dialog(self):
        rows = []
        for top in self.menuBar().actions():
            menu = top.menu()
            if menu is None:
                continue
            stack = [(menu, top.text().replace('&', ''))]
            while stack:
                current, path = stack.pop(0)
                for action in current.actions():
                    if action.menu() is not None:
                        stack.append((action.menu(), f"{path} › {action.text()}"))
                    elif not action.isSeparator() and not action.shortcut().isEmpty():
                        rows.append((path, action.text().replace('&&', '&'),
                                     action.shortcut().toString(QKeySequence.NativeText)))
        rows += [("Canvas", "Move port", "Shift+drag"), ("Canvas", "Zoom", "Ctrl+Wheel"),
                 ("Canvas", "Move selection", "Arrow keys (Shift = 5 steps)"),
                 ("Canvas", "Show all layers", "Ctrl+Shift+A"), ("Canvas", "Location lines", "Ctrl+L")]
        dialog = QDialog(self)
        dialog.setWindowTitle("Keyboard Shortcuts")
        layout = QVBoxLayout(dialog)
        table = QTreeWidget()
        table.setHeaderLabels(["Menu", "Action", "Shortcut"])
        table.setRootIsDecorated(False)
        for row in rows:
            table.addTopLevelItem(QTreeWidgetItem(list(row)))
        for column in range(3):
            table.resizeColumnToContents(column)
        layout.addWidget(table)
        dialog.resize(640, 560)
        dialog.exec()

    def _open_cheat_sheet(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                            "documentation", "ASHRAE-223-Cheat-Sheet.md")
        if not os.path.isfile(path) or not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            QMessageBox.information(self, "223P Cheat Sheet", f"Cheat sheet not found:\n{path}")

    DATAPOINT_HELP = (
        "<h3>One datapoint = one RDF node</h3>"
        "<p>A <b>datapoint</b> is a 223P property (<code>s223:Property</code> and subclasses) on equipment, "
        "a DomainSpace, a connection point or a pipe/duct. The same node can carry two more views:</p>"
        "<ul>"
        "<li><b>Brick point</b> – an extra <code>rdf:type brick:&lt;Point class&gt;</code> plus "
        "<code>brick:hasUnit</code>. Brick tools see a point, 223P tools a property – it is the same IRI.</li>"
        "<li><b>BACnet reference</b> – one node typed <code>s223:BACnetExternalReference</code> and "
        "<code>ref:BACnetReference</code>, linked with both <code>s223:</code> and "
        "<code>ref:hasExternalReference</code>.</li></ul>"
        "<pre>bldg:p1 a s223:QuantifiableObservableProperty, brick:Water_Temperature_Sensor ;\n"
        "    qudt:hasUnit unit:DEG_C ; brick:hasUnit unit:DEG_C ;\n"
        "    s223:hasExternalReference _:r ; ref:hasExternalReference _:r .</pre>"
        "<p><b>Consistency:</b> the Brick class must fit the 223P fields – Observable → Sensor/Status/Alarm, "
        "Actuatable → Command (Setpoint with <i>Aspect-Setpoint</i>), same quantity kind and medium. "
        "The Inspector shows a badge; <i>Fill 223P fields from Brick class</i> aligns them.</p>"
        "<p><b>Add Datapoint…</b> offers predefined types (fitting ones first) and every Brick point class; "
        "a type fills all three parts at once. Words used in the app: <i>datapoint</i> = this node, "
        "<i>223P class</i> = its s223 type, <i>Brick class</i> = its Brick type, <i>point</i> = an entry of an "
        "imported point list that is not in the model yet.</p>")

    def _datapoint_help(self):
        box = QMessageBox(self)
        box.setWindowTitle("Datapoints, Brick and BACnet")
        box.setTextFormat(Qt.RichText)
        box.setText(self.DATAPOINT_HELP)
        box.exec()

    def _about_dialog(self):
        from PySide6 import __version__ as pyside_version
        QMessageBox.about(self, f"About {self.APP_NAME}",
                          f"<b>{self.APP_NAME}</b><br>Editor for ASHRAE 223P models.<br><br>"
                          f"E.ON ERC, RWTH Aachen University<br>Qt {qVersion()} · PySide6 {pyside_version}")

    # --- status bar --------------------------------------------------------------------------

    def _setup_status_bar(self):
        """Right side of the status bar: page · zoom · element count, validation badge (click → findings),
        live validation toggle."""
        bar = self.statusBar()
        self.view_info = QLabel()
        self.view_info.setToolTip("Current page, zoom and number of elements in the model")
        bar.addPermanentWidget(self.view_info)
        self.validation_status = ClickableLabel()
        self.validation_status.setToolTip("223P validation result – click to show the findings")
        self.validation_status.clicked.connect(lambda: self._raise_dock(self.validation_dock))
        self.validation_status.setText("223P: not validated yet")
        bar.addPermanentWidget(self.validation_status)
        live = QToolButton()
        live.setDefaultAction(self.live_validation_action)
        live.setAutoRaise(True)
        bar.addPermanentWidget(live)
        self._element_count = 0
        self._view_timer = QTimer(self)
        self._view_timer.timeout.connect(self._update_view_info)
        self._view_timer.start(400)      # zoom also changes by mouse wheel; reading it is cheap
        self.canvas_tabs.currentChanged.connect(lambda _: self._update_view_info())

    def _update_view_info(self):
        if not hasattr(self, 'view_info'):
            return
        view = self.current_canvas()
        zoom = round(view.transform().m11() * 100)
        if view.sheet_owner is not None:
            where = f"Inside {relations.display_name(view.sheet_owner)}"
        else:
            page = view.page or self.canvas.scene.pages.main
            where = f"Page: {page.label}"
        text = f"{where} · {self._element_count} elements · {zoom} %"
        if text != self.view_info.text():
            self.view_info.setText(text)
        if hasattr(self, 'zoom_combo') and not self.zoom_combo.lineEdit().hasFocus():
            if self.zoom_combo.currentText() != f"{zoom} %":
                self.zoom_combo.setEditText(f"{zoom} %")

    def _count_elements(self):
        self._element_count = sum(1 for i in self.canvas.scene.items()
                                  if getattr(i, 'inst_uri', None) is not None and i.parentItem() is None
                                  and not is_proxy(i))
        self._update_view_info()

    # --- Live validation ---------------------------------------------------------------

    def _setup_live_validation(self):
        self.live_validator = LiveValidator(self.validator, self._quiet_scene_graph, parent=self,
                                            token_provider=lambda: self._model_revision)
        self.live_validator.started.connect(lambda: self.validation_status.setText("223P: validating…"))
        self.live_validator.results.connect(self._on_validation_results)
        self.live_validator.reasoned.connect(self.query_panel.set_graph)
        self.live_validator.error.connect(self._on_validation_error)
        for box in (self.validation_panel.show_violation, self.validation_panel.show_warning):
            box.toggled.connect(self._on_severity_filter_changed)
        self.live_validator.enabled = self.live_validation_action.isChecked()
        self.live_validator.warm_up()
        if not self.live_validator.enabled:
            self.validation_status.setText("223P: live validation off")

    def _quiet_scene_graph(self):
        self._sync_pipeline()
        with contextlib.redirect_stdout(io.StringIO()):
            return scene_to_graph(self.canvas.scene)

    def _effective_files(self):
        """App rows + project rows of the model (or only those when it overrides) + session rows."""
        return pipeline.effective_pipeline(self.app_files, getattr(self.canvas.scene, 'project_pipeline', None),
                                           self._session_files)

    def _effective_passes(self):
        return pipeline.effective_passes(self.app_passes, getattr(self.canvas.scene, 'project_pipeline', None))

    def _sync_pipeline(self):
        """Pipeline of the current model -> validator (read by the worker per run)."""
        files, passes = self._effective_files(), self._effective_passes()
        key = lambda fs, ps: pipeline.encode_files(fs) + [f.path for f in fs if f.session_only] + \
            pipeline.encode_passes(ps)
        if key(files, passes) != key(self.validator.files, self.validator.passes):
            self.validator.set_files(files, passes)

    def _validate_model(self):
        self.validation_dock.show()
        pipeline.forget_mtimes()    # a manual run always sees edited knowledge files
        self.live_validator.run_now()

    def _show_query_panel(self):
        self.query_dock.show()
        self.query_dock.raise_()
        if self.query_panel.graph is None or self.query_panel.is_outdated():
            self.live_validator.run_now()

    def _toggle_live_validation(self, enabled: bool):
        self.settings.setValue("validation/live", enabled)
        self.live_validator.set_enabled(enabled)
        if not enabled:
            self._markers_live = False      # severity filter toggles must not bring stale badges back
            self.canvas.scene.set_validation_markers({})
            self.validation_status.setText("223P: live validation off")

    def _toggle_markers(self, enabled: bool):
        self.canvas.scene.show_validation_markers = bool(enabled)
        self.settings.setValue("validation/markers", bool(enabled))
        self.canvas.scene.update()

    def _source_colors(self) -> dict:
        """label -> colour of every row that runs as shapes (default violet; 223P keeps red / orange)."""
        colors = self.validator.source_colors()
        return {label: colors.get(label, knowledge_ui.DEFAULT_COLOR)
                for label in self.validator.running_labels if label != MAIN_LABEL}

    def _on_validation_results(self, findings, elapsed):
        self._findings = findings
        self._markers_live = True
        self._refresh_validation_markers()

        counts = self.validation_panel.show_findings(findings, elapsed)
        colors = self._source_colors()
        main = [f for f in findings if f.source == MAIN_LABEL]
        violations = sum(f.severity == "Violation" for f in main)
        warnings = sum(f.severity == "Warning" for f in main)
        color = "#c82828" if violations else ("#c88200" if warnings else "#2a8a2a")
        text = f"<span style='color:{color}'>223P: {violations} violation(s), {warnings} warning(s)</span>"
        for label in self.validator.running_labels:
            if label == MAIN_LABEL:
                continue
            n = sum(f.source == label and f.severity in ("Violation", "Warning") for f in findings)
            text += f" | <span style='color:{colors.get(label, knowledge_ui.DEFAULT_COLOR)}'>{label}: {n}</span>"
        self.validation_status.setText(text)

    def _on_severity_filter_changed(self, _checked=False):
        """Panel *Show violations / warnings* also hides/shows the canvas badges and item tooltips."""
        if getattr(self, '_markers_live', False):
            self._refresh_validation_markers()

    def _refresh_validation_markers(self):
        """Canvas badges + item tooltips from `self._findings`, limited to the severities shown in the panel."""
        findings = self._findings
        panel = self.validation_panel
        shown = {"Violation": panel.show_violation.isChecked(), "Warning": panel.show_warning.isChecked()}
        # badge: worst 223P finding (red/orange); only findings of further shapes -> badge in that file's colour
        colors = self._source_colors()
        markers, messages = {}, {}
        rank = lambda key: {"Violation": 0, "Warning": 1}.get(key, 2)
        for finding in findings:
            if not shown.get(finding.severity, False) or finding.focus_node is None:
                continue
            uri = finding.focus_node
            if finding.source == MAIN_LABEL:
                marker = finding.severity
            else:
                marker = f"source:{finding.source}" if finding.source in colors else "Convention"
            if uri not in markers or rank(marker) < rank(markers[uri]):
                markers[uri] = marker
            prefix = finding.severity if finding.source == MAIN_LABEL else f"{finding.source} {finding.severity}"
            messages.setdefault(uri, []).append(f"{prefix}: {finding.message.replace('s223: ', '', 1)}")
            for linked in finding.linked:       # a room-book row's finding also marks the linked room
                if linked not in markers:
                    markers[linked] = marker
                messages.setdefault(linked, []).append(
                    f"{prefix} ({finding.focus_label or to_label(uri)}): {finding.message}")

        scene = self.canvas.scene
        self.validation_panel.source_colors = colors
        scene.set_validation_markers(markers, {f"source:{label}": c for label, c in colors.items()})
        for item in scene.items():
            uri = getattr(item, 'inst_uri', None)
            if uri is None:
                continue
            if uri in messages:
                item.setToolTip("\n".join(messages[uri][:8]))
            elif item.toolTip():
                item.setToolTip("")

    def _on_validation_error(self, message):
        self.validation_panel.show_error(message)
        self.validation_status.setText("<span style='color:#c82828'>223P: validation error</span>")
        self._output_to_status_bar(f"Validation failed: {message}")

    def quick_fixes_for_item(self, item) -> list:
        uri = getattr(item, 'inst_uri', None)
        fixes = []
        for finding in self._findings:
            if finding.focus_node == uri:
                fixes.extend(quick_fixes_for(finding, item, self.canvas.scene))
        # de-duplicate by label
        unique = {}
        for label, fix in fixes:
            unique.setdefault(label, fix)
        return list(unique.items())

    def _validation_settings_dialog(self):
        """One window for live validation, markers, shown severities and the shapes files."""
        panel = self.validation_panel
        dialog = shapes_ui.ValidationSettingsDialog(
            self.validator.running_labels, live=self.live_validation_action.isChecked(),
            markers=self.markers_action.isChecked(), show_info=panel.show_info.isChecked(),
            show_violation=panel.show_violation.isChecked(), show_warning=panel.show_warning.isChecked(),
            parent=self, knowledge_callback=self._knowledge_graphs_dialog,
            skipped_checks=self.validator.skipped_checks)
        if dialog.exec() != QDialog.Accepted:
            return
        v = dialog.values()
        if set(v['skipped_checks']) != set(self.validator.skipped_checks):
            self.settings.setValue("validation/skipped_checks", list(v['skipped_checks']))
            self.validator.set_skipped_checks(v['skipped_checks'])
            self.live_validator.warm_up()
            if not v['validate_now'] and self.live_validation_action.isChecked():
                self.live_validator.schedule()
        self.markers_action.setChecked(v['markers'])
        panel.show_violation.setChecked(v['show_violation'])
        panel.show_warning.setChecked(v['show_warning'])
        panel.show_info.setChecked(v['show_info'])
        self.live_validation_action.setChecked(v['live'])    # schedules a run when switched on
        if v['validate_now']:
            self._validate_model()

    def _knowledge_graphs_dialog(self):
        """*Validate → Knowledge Graphs…*: the pipeline table; app rows -> settings, project rows -> model (undoable)."""
        scene = self.canvas.scene
        project = getattr(scene, 'project_pipeline', None) or pipeline.ProjectPipeline()
        dialog = knowledge_ui.KnowledgeGraphsDialog(
            self._effective_files(), model_path=self.current_file or "", parent=self,
            last_passes=self.validator.last_passes, project_override=project.override,
            passes=self._effective_passes())
        if dialog.exec() != QDialog.Accepted:
            return
        v = dialog.values()
        files = [f for f in v['files'] if not f.session_only]
        self._session_files = [f for f in v['files'] if f.session_only]
        changed = False
        app_files = [f for f in files if not f.project]
        if not v['project_override'] and pipeline.encode_files(app_files) != pipeline.encode_files(self.app_files):
            self.app_files = app_files
            knowledge_ui.save_pipeline(self.settings, self.app_files)
            changed = True
        if not v['project_override'] and pipeline.encode_passes(v['passes']) != pipeline.encode_passes(self.app_passes):
            self.app_passes = list(v['passes'])
            knowledge_ui.save_passes(self.settings, self.app_passes)
            changed = True
        new_project = pipeline.ProjectPipeline(tuple(f for f in files if f.project), bool(v['project_override']),
                                               tuple(v['passes']) if v['project_override'] else ())
        if pipeline.encode_files(new_project.files) != pipeline.encode_files(project.files) or \
                new_project.override != project.override or \
                pipeline.encode_passes(new_project.passes) != pipeline.encode_passes(project.passes):
            # project data: one undo step, marks the model modified, triggers live validation
            self.canvas.command_history.push(ChangeAttributeCommand([scene], 'project_pipeline', new_project))
            changed = True
        self._sync_pipeline()
        self.validation_panel.source_colors = self._source_colors()
        if changed:
            self.live_validator.warm_up()
            self._output_to_status_bar(f"Validating with: {', '.join(self.validator.running_labels)}")
        if v['validate_now']:
            self._validate_model()
        elif changed and self.live_validation_action.isChecked():
            self.live_validator.schedule()

    def _use_model_shapes(self, model_path):
        """<model>.shapes.ttl next to the opened model is validated as well (session only)."""
        extra = knowledge_ui.model_shapes_for(model_path)
        self._session_files = [extra] if extra is not None else []
        self._sync_pipeline()
        self.live_validator.warm_up()

    # --- Document state -------------------------------------------------------------

    def is_modified(self) -> bool:
        return self.canvas.command_history.state() != self._saved_state

    def _mark_saved(self):
        self._saved_state = self.canvas.command_history.state()
        self._update_title()
        if getattr(self, 'autosaver', None) is not None:
            self.autosaver.discard()

    def recover_autosave(self, path: str, original: Optional[str]) -> bool:
        """Open an autosave of a crashed session as an unsaved model that remembers its original file."""
        last_dir = self.settings.value("files/last_dir", "", type=str)
        if not self.open_file(path, ask_to_save=False):
            return False
        self._remove_recent_file(os.path.abspath(path))
        if last_dir:
            self.settings.setValue("files/last_dir", last_dir)
        self.current_file = original if original and os.path.isdir(os.path.dirname(original)) else None
        self._saved_state = object()      # sentinel: counts as modified until saved
        self._update_title()
        # offer_recovery deletes the orphan next: write this session's autosave now, else a second crash
        # before the first edit would lose the recovered work (history state None == autosaver's None)
        if getattr(self, 'autosaver', None) is not None:
            self.autosaver._saved_state = object()
            self.autosaver.autosave()
        self._output_to_status_bar("Recovered unsaved changes – save to keep them")
        return True

    def open_example(self, path: str) -> bool:
        """Open a bundled example as an untitled copy: Save asks for a new file, the example stays untouched and
        stays out of the recent files / last folder."""
        last_dir = self.settings.value("files/last_dir", "", type=str)
        if not self.open_file(path):
            return False
        self._remove_recent_file(os.path.abspath(path))
        if last_dir:
            self.settings.setValue("files/last_dir", last_dir)
        self.current_file = None
        self._update_title()
        self._output_to_status_bar(f"Opened example {os.path.basename(path)} – Save As to keep a copy")
        return True

    def _start_window(self):
        """File → Start Window… (app/dialogs/start_dialog.py)."""
        from open223Builder.app.dialogs.start_dialog import show_start_dialog
        show_start_dialog(self)

    def _update_title(self):
        name = os.path.basename(self.current_file) if self.current_file else "Untitled"
        self.setWindowTitle(f"{name}[*] — {self.APP_NAME}")
        self.setWindowModified(self.is_modified())

    def _on_history_changed(self):
        # keep connections attached after undo/redo of moves, resizes and re-parenting
        scene = self.canvas.scene
        if layout_only(self.canvas.command_history.last_command):
            self._on_layout_changed()
            return
        relations.refresh_z_order(scene)
        scene.pages.refresh()       # proxies, where connections are drawn, page references (also re-routes)
        self._sync_page_tabs()
        self._refresh_canvas_tabs()
        scene.sync_maps_to_links()
        layers.apply(scene)                       # new / restored items follow the display layers
        self.space_browser.refresh()
        self.datapoint_browser.refresh()
        self.property_panel.refresh_datapoints()
        self.point_browser.refresh_usage(scene)
        self.bactwin_panel.refresh()
        canvas_settings.grow_to_content(scene)   # elements moved/inserted beyond the edge
        scene.update()
        self._update_title()
        self._count_elements()
        self._model_revision += 1
        self.query_panel.set_model_token(self._model_revision)
        self.live_validator.schedule()

    def _on_layout_changed(self):
        """Cheap path of _on_history_changed for layout-only commands (moves, rotation, resize, routes,
        port and tag positions): the 223P model is unchanged, so trees, datapoint lists, element count
        and validation are not refreshed."""
        scene = self.canvas.scene
        scene.pages.refresh()       # proxies and connection routes follow the moved elements
        self._refresh_canvas_tabs()   # interior sheets grow to their content
        scene.sync_maps_to_links()
        canvas_settings.grow_to_content(scene)
        scene.update()
        self._update_title()
    def _open_inside_selected(self):
        equipment = [model_item(i) for i in self.canvas.scene.selectedItems()
                     if relations.is_equipment(model_item(i))]
        if len(equipment) == 1:
            self.open_interior(equipment[0])
        else:
            self._output_to_status_bar("Select one piece of equipment to open its inside.")

    def _maybe_save(self) -> bool:
        """Ask to save unsaved changes. Returns False if the user cancelled."""
        if not self.is_modified():
            return True
        answer = QMessageBox.warning(
            self, self.APP_NAME, "The diagram has unsaved changes.\nDo you want to save them?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if answer == QMessageBox.Save:
            return self._save()
        return answer == QMessageBox.Discard

    def closeEvent(self, event):
        if self._maybe_save():
            self._save_panel_layout()
            self.autosaver.shutdown()
            self.live_validator.shutdown()
            self.query_panel.shutdown()
            event.accept()
        else:
            event.ignore()

    def _clear_canvas(self):
        self._close_interior_tabs()
        self.canvas.command_history.clear()
        self.canvas.scene.clearSelection()
        # drop every Python-side reference to items before Qt deletes them (QGraphicsItems are no
        # QObjects; a dangling reference crashes instead of raising)
        self.space_browser.clear()
        self.datapoint_browser.clear()
        self.bactwin_panel.clear()
        self.canvas.scene.sheets.clear()
        self.property_panel.update_properties(Selection([]))
        self.canvas.scene.clear()             # also resets the pages (one main page)
        self._sync_page_tabs()
        self.canvas.scene.set_validation_markers({})
        self._load_canvas_defaults()
        self.canvas.scene.canvas_width = CanvasProperties.width
        self.canvas.scene.canvas_height = CanvasProperties.height
        self.canvas._draw_grid()
        self.canvas.scene.project_pipeline = pipeline.ProjectPipeline()   # project rows belong to the cleared model
        self._findings = []

    # --- File actions -----------------------------------------------------------------

    def _last_dir(self) -> str:
        return self.settings.value("files/last_dir", os.getcwd(), type=str)

    def _new_canvas(self):
        if not self._maybe_save():
            return
        self._clear_canvas()
        self.current_file = None
        self._mark_saved()
        self.validation_panel.show_findings([], 0.0)
        self._output_to_status_bar("New diagram")

    def _open_dialog(self):
        if not self._maybe_save():
            return
        filepath, _ = QFileDialog.getOpenFileName(
            self, "Open Diagram", self._last_dir(), "Turtle Files (*.ttl *.turtle);;All Files (*)")
        if filepath:
            self.open_file(filepath, ask_to_save=False)

    def open_file(self, filepath: str, ask_to_save: bool = True) -> bool:
        if ask_to_save and not self._maybe_save():
            return False
        if not os.path.isfile(filepath):
            QMessageBox.warning(self, "Open", f"File not found:\n{filepath}")
            self._remove_recent_file(filepath)
            return False

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self._clear_canvas()
            # the loader is chatty (one line per element); large models load much faster without it
            with contextlib.redirect_stdout(io.StringIO()):
                success = load_from_turtle(self.canvas.scene, filepath, remap_uris=False)
        finally:
            QApplication.restoreOverrideCursor()

        if not success:
            # the canvas was already cleared (possibly half-loaded): never let Save write it over the previous file
            self.current_file = None
            self._saved_state = object()      # sentinel: never equal to a history state -> counts as modified
            self._update_title()
            QMessageBox.warning(self, "Open", f"Could not load the diagram from:\n{filepath}")
            return False

        loaded = self.canvas.scene.loaded_canvas or {}
        canvas_settings.apply_canvas(self.canvas.scene,
                                     loaded.get('width', self.canvas.scene.canvas_width),
                                     loaded.get('height', self.canvas.scene.canvas_height),
                                     loaded.get('grid_size'))
        canvas_settings.grow_to_content(self.canvas.scene)
        self.canvas.scene.project_pipeline = self.canvas.scene.loaded_project_pipeline or pipeline.ProjectPipeline()
        project_files = self.canvas.scene.project_pipeline.files
        missing = [f.path for f in project_files if not os.path.exists(f.path)]
        self.current_file = filepath
        self._use_model_shapes(filepath)
        self.canvas.command_history.clear()       # also creates the page tabs (_on_history_changed)
        self.canvas_tabs.setCurrentWidget(self.canvas)
        layers.apply(self.canvas.scene)
        self.space_browser.refresh()
        self.datapoint_browser.refresh()
        self._mark_saved()
        self._add_recent_file(filepath)
        self.settings.setValue("files/last_dir", os.path.dirname(filepath))
        self._zoom_to_fit()
        self.live_validator.schedule()
        report = self.canvas.scene.load_report or {}
        notes = []
        if report.get('unplaced'):
            notes.append(f"{report['unplaced']} item(s) without layout")
        if report.get('not_drawn'):
            notes.append(f"{report['not_drawn']} element(s) not drawn, kept unchanged in the file")
        if project_files:
            notes.append(f"{len(project_files)} project knowledge file(s)"
                         + (f", {len(missing)} missing" if missing else ""))
        self._output_to_status_bar(f"Opened {os.path.basename(filepath)}" + (f" – {'; '.join(notes)}" if notes else ""))
        return True

    def _save(self) -> bool:
        if not self.current_file:
            return self._save_as()
        return self._write_file(self.current_file)

    def _save_as(self) -> bool:
        suggested = self.current_file or os.path.join(self._last_dir(), "diagram.ttl")
        filepath, _ = QFileDialog.getSaveFileName(
            self, "Save Diagram As", suggested, "Turtle Files (*.ttl *.turtle);;All Files (*)")
        if not filepath:
            return False
        if not os.path.splitext(filepath)[1]:
            filepath += ".ttl"
        if self._write_file(filepath):
            self.current_file = filepath
            self._add_recent_file(filepath)
            self.settings.setValue("files/last_dir", os.path.dirname(filepath))
            self._update_title()
            return True
        return False

    def _write_file(self, filepath: str) -> bool:
        with contextlib.redirect_stdout(io.StringIO()):
            ok = save_to_turtle(self.canvas.scene, filepath)
        if ok:
            self._mark_saved()
            self._output_to_status_bar(f"Saved {os.path.basename(filepath)}")
        else:
            QMessageBox.warning(self, "Save Error", f"Could not save the diagram to:\n{filepath}")
        return ok

    # Recent files
    def _recent_files(self) -> list:
        files = self.settings.value("files/recent", [], type=list)
        return [f for f in files if isinstance(f, str)]

    def _add_recent_file(self, filepath: str):
        filepath = os.path.abspath(filepath)
        files = [f for f in self._recent_files() if os.path.abspath(f) != filepath]
        self.settings.setValue("files/recent", ([filepath] + files)[:MAX_RECENT_FILES])

    def _remove_recent_file(self, filepath: str):
        self.settings.setValue("files/recent", [f for f in self._recent_files() if f != filepath])

    def _populate_recent_menu(self):
        self.recent_menu.clear()
        files = self._recent_files()
        if not files:
            self.recent_menu.addAction("(none)").setEnabled(False)
            return
        for i, path in enumerate(files, start=1):
            action = self.recent_menu.addAction(f"&{i}  {os.path.basename(path)}")
            action.setToolTip(path)
            action.setStatusTip(path)
            action.triggered.connect(lambda _=False, p=path: self.open_file(p))
        self.recent_menu.addSeparator()
        self.recent_menu.addAction("Clear List", lambda: self.settings.setValue("files/recent", []))

    # --- Export ---------------------------------------------------------------------------

    def _export_diagram(self, kind: str, all_pages: bool = False):
        base = os.path.splitext(self.current_file)[0] if self.current_file else os.path.join(self._last_dir(), "diagram")
        filters = {"svg": "SVG Image (*.svg)", "pdf": "PDF Document (*.pdf)"}
        filepath, _ = QFileDialog.getSaveFileName(self, f"Export Diagram as {kind.upper()}", f"{base}.{kind}",
                                                  filters[kind])
        if not filepath:
            return
        if not filepath.lower().endswith(f".{kind}"):
            filepath += f".{kind}"
        title = os.path.splitext(os.path.basename(self.current_file or "diagram"))[0]
        page = self.current_page()            # interior tabs: the main page
        if all_pages:
            ok = export_pdf(self.canvas.scene, filepath, title, pages=self.canvas.scene.pages.ordered())
        elif kind == "svg":
            ok = export_svg(self.canvas.scene, filepath, title, page=page)
        else:
            ok = export_pdf(self.canvas.scene, filepath, title, page=page)
        if ok:
            self._output_to_status_bar(f"Exported {os.path.basename(filepath)}")
        else:
            QMessageBox.information(self, "Export", "Nothing to export, the canvas is empty.")

    def _export_validator(self) -> S223Validator:
        """Own validator for exports (the live one runs in another thread); prepared shapes are kept."""
        if getattr(self, '_export_validator_instance', None) is None:
            self._export_validator_instance = S223Validator()
        self._export_validator_instance.set_files(self._effective_files())
        return self._export_validator_instance

    def _export_rdf(self):
        """Options dialog (app/dialogs/rdf_export_dialog.py) -> file dialog -> rdf_export.write_export."""
        from open223Builder.core import rdf_export
        from open223Builder.app.dialogs import rdf_export_dialog
        scene = self.canvas.scene
        selected = list(dict.fromkeys(model_item(i) for i in scene.selectedItems()))
        selected = [i for i in selected if getattr(i, 'inst_uri', None) is not None]
        with contextlib.redirect_stdout(io.StringIO()):
            graph = scene_to_graph(scene)
        labels = ", ".join(self.validator.running_labels)
        dialog = rdf_export_dialog.RdfExportDialog(
            rdf_export_dialog.load_options(self.settings), rdf_export.used_namespaces(graph),
            report_sources=labels, has_selection=bool(selected), parent=self)
        if dialog.exec() != QDialog.Accepted:
            return
        options = dialog.options()
        rdf_export_dialog.save_options(self.settings, options)
        if options.selection_only and selected:
            with contextlib.redirect_stdout(io.StringIO()):
                graph = scene_to_graph(scene, only_items=selected)

        label, _fmt, ext = rdf_export.FORMATS[options.fmt]
        base = os.path.splitext(self.current_file)[0] if self.current_file else os.path.join(self._last_dir(), "diagram")
        suffix = "" if options.layout else "_model"
        filepath, _ = QFileDialog.getSaveFileName(self, "Export RDF Model", f"{base}{suffix}{ext}",
                                                  f"{label.split(' (')[0]} (*{ext});;All Files (*)")
        if not filepath:
            return
        filepath = rdf_export.export_path(filepath, options)
        needs_validator = (options.reason or options.hierarchy or options.report
                           or (options.ontology_mode == "inline" and options.ontologies.get("qudt")))
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            info = rdf_export.write_export(graph, options, filepath,
                                           self._export_validator() if needs_validator else None)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Export", f"Could not export the model:\n{e}")
            return
        QApplication.restoreOverrideCursor()
        text = f"Exported {info['total']} triples to {os.path.basename(filepath)}"
        if options.reason:
            text += f" ({info['inferred']} inferred)"
        if 'report_path' in info:
            text += f"; report with {info['findings']} finding(s): {os.path.basename(info['report_path'])}"
        self._output_to_status_bar(text)

    # --- Templates / import -----------------------------------------------------------

    def insert_file(self, filepath: str, scene_pos: Optional[QPointF] = None, name: str = "Insert",
                    into=None) -> list:
        """
        Load a Turtle file into the current canvas with fresh URIs as one undoable step.
        If scene_pos is given, the inserted content's top-left corner is placed there.
        into: equipment whose interior sheet receives the content (its equipment becomes contained).
        """
        scene = self.canvas.scene
        before = set(scene.items())
        with contextlib.redirect_stdout(io.StringIO()):
            ok = load_from_turtle(scene, filepath, remap_uris=True)
        new_items = [i for i in scene.items() if i not in before]
        top_level = [i for i in new_items if i.parentItem() is None]
        if not ok or not top_level:
            QMessageBox.warning(self, name, f"Nothing could be loaded from:\n{filepath}")
            return []

        # content without visu: positions (e.g. generated BuildingMOTIF templates) gets a first layout
        new_set = set(new_items)
        unplaced = [i for i in auto_layout.targets_for(scene, "unplaced") if i in new_set]
        if unplaced:
            auto_layout.place_now(scene, unplaced)

        sheets = scene.sheets
        movable = [i for i in top_level if isinstance(i, (ConnectableItem, PhysicalSpace))
                   and sheets.sheet_of(i) is None]
        on_main = set(movable)
        if scene_pos is not None and movable:
            bbox = QRectF()
            for item in movable:
                bbox = bbox.united(item.sceneBoundingRect())
            delta = CanvasProperties.snap_to_grid(scene_pos) - CanvasProperties.snap_to_grid(bbox.topLeft())
            for item in movable:
                item.moveBy(delta.x(), delta.y())
            for item in top_level:
                if isinstance(item, Connection) and item.source.connectable in on_main:
                    item.route_bends = shift_bends(item.route_bends, delta.x(), delta.y())

        for item in top_level:
            if isinstance(item, Connection):
                item.update_path()
            elif isinstance(item, SystemItem):
                item.update_bounding_rect()

        command = InsertItemsCommand(scene, top_level, name=name)
        if into is not None:
            command = CompoundCommand(name)
            command.add_command(InsertItemsCommand(scene, top_level, name=name))
            for item in movable:
                if relations.is_equipment(item):
                    command.add_command(relations.SetContainerCommand(item, into, scene))
        self.canvas.command_history.push(command)
        scene.clearSelection()
        for item in top_level:
            if item.flags() & QGraphicsItem.ItemIsSelectable:
                item.setSelected(True)
        self._output_to_status_bar(f"{name}: {os.path.basename(filepath)} ({len(movable)} element(s))")
        return top_level

    def insert_template(self, filepath: str, scene_pos: Optional[QPointF] = None, into=None):
        view = self.current_canvas()
        if scene_pos is None:
            scene_pos = view.mapToScene(view.viewport().rect().center())
            into = view.sheet_owner
        return self.insert_file(filepath, scene_pos, name="Insert Template", into=into)

    def save_selection_as_template(self):
        selected = self.canvas.scene.selectedItems()
        if not selected:
            QMessageBox.information(self, "Save Template", "Select the elements you want to save as a template first.")
            return
        folder = self.template_browser.folder
        if not folder or not os.path.isdir(folder):
            self._choose_template_folder()
            folder = self.template_browser.folder
            if not folder or not os.path.isdir(folder):
                return
        folder = self.template_browser.save_folder          # <folder>/my_templates if it exists
        name, ok = QInputDialog.getText(self, "Save Template", "Template name:")
        if not ok or not name.strip():
            return
        filename = re.sub(r"[^\w\-]+", "_", name.strip()).strip("_").lower() + ".ttl"
        filepath = os.path.join(folder, filename)
        if os.path.exists(filepath):
            answer = QMessageBox.question(self, "Save Template",
                                          f"A template '{filename}' already exists. Overwrite it?")
            if answer != QMessageBox.Yes:
                return
        with contextlib.redirect_stdout(io.StringIO()):
            graph = scene_to_graph(self.canvas.scene, only_items=selected)
        try:
            graph.serialize(destination=filepath, format="turtle")
        except Exception as e:
            QMessageBox.warning(self, "Save Template", f"Could not save the template:\n{e}")
            return
        self.template_browser.refresh()
        self.template_dock.show()
        self.template_dock.raise_()
        self._output_to_status_bar(f"Saved template {filename}")

    def _choose_template_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose Template Folder",
                                                  self.template_browser.folder or PROJECT_ROOT)
        if folder:
            self.settings.setValue("templates/folder", folder)
            self.template_browser.set_folder(folder)

    # --- View ------------------------------------------------------------------------------

    def _set_location_tags(self, show: bool):
        self.canvas.scene.show_location_tags = bool(show)
        self.settings.setValue("canvas/show_location_tags", bool(show))
        if hasattr(self, 'location_tags_action') and self.location_tags_action.isChecked() != bool(show):
            self.location_tags_action.setChecked(bool(show))
        self.canvas.scene.update()

    def _set_hidden_layers(self, hidden):
        """Display layers switched off (app/scene/layers.py). View preference, kept in QSettings."""
        scene = self.canvas.scene
        layers.apply(scene, hidden)
        hidden = sorted(scene.hidden_layers)
        self.settings.setValue("canvas/hidden_layers", hidden)
        for key, action in getattr(self, 'layer_actions', {}).items():
            if action.isChecked() == (key in hidden):
                action.blockSignals(True)
                action.setChecked(key not in hidden)
                action.blockSignals(False)
        if hasattr(self, 'display_button'):
            self.display_button.setText(f"Display ({len(hidden)} hidden)" if hidden else "Display")
            self.display_button.panel.sync()

    def _load_canvas_defaults(self):
        """Size and grid size for new diagrams (Canvas Settings → 'Use … for new diagrams')."""
        CanvasProperties.width = self.settings.value("canvas/width", 3000, type=int)
        CanvasProperties.height = self.settings.value("canvas/height", 2000, type=int)
        CanvasProperties.grid_size = self.settings.value("canvas/grid_size", 25, type=int)

    def _preferences_dialog(self):
        """Edit → Preferences… (app/dialogs/preferences.py)."""
        from open223Builder.app.dialogs.preferences import PreferencesDialog
        if PreferencesDialog(self).exec() == QDialog.Accepted:
            self.autosaver.apply_settings()

    def _canvas_settings_dialog(self):
        scene = self.canvas.scene
        page = self.current_page()
        dialog = canvas_settings.CanvasSettingsDialog(scene, self, page=page)
        if dialog.exec() != QDialog.Accepted:
            return
        v = dialog.values()
        CanvasProperties.show_grid = v['show_grid']
        CanvasProperties.enable_grid = v['snap']
        self.settings.setValue("canvas/show_grid", v['show_grid'])
        self.settings.setValue("canvas/snap", v['snap'])
        self.show_grid_action.setChecked(v['show_grid'])
        self.snap_action.setChecked(v['snap'])
        size = (page.width, page.height) if page is not None else (scene.canvas_width, scene.canvas_height)
        if (v['width'], v['height'], v['grid_size']) != size + (CanvasProperties.grid_size,):
            self.canvas.command_history.push(
                canvas_settings.CanvasSettingsCommand(scene, v['width'], v['height'], v['grid_size'], page=page))
        if v['as_default']:
            self.settings.setValue("canvas/width", v['width'])
            self.settings.setValue("canvas/height", v['height'])
            self.settings.setValue("canvas/grid_size", v['grid_size'])
        scene.update()
        self._output_to_status_bar(f"Canvas {scene.canvas_width} × {scene.canvas_height} px, "
                                   f"grid {CanvasProperties.grid_size} px")

    def _set_show_grid(self, show: bool):
        CanvasProperties.show_grid = bool(show)
        self.settings.setValue("canvas/show_grid", bool(show))
        self.canvas.scene.update()

    def _set_snap(self, snap: bool):
        CanvasProperties.enable_grid = bool(snap)
        self.settings.setValue("canvas/snap", bool(snap))

    def _set_page_references(self, show: bool):
        self.canvas.scene.show_page_references = bool(show)
        self.settings.setValue("canvas/show_page_references", bool(show))
        self.canvas.scene.update()

    def _set_relation_lines(self, group: str, show: bool):
        setattr(self.canvas.scene, f"show_{group}_lines", bool(show))
        self.settings.setValue(f"canvas/show_{group}_lines", bool(show))
        self.canvas.scene.update()

    def _set_location_lines(self, show: bool):
        self.canvas.scene.show_location_lines = bool(show)
        self.canvas.scene.update()
        self._output_to_status_bar(f"Location lines {'shown' if show else 'hidden'}")

    def _undo(self):
        if self.canvas.command_history.undo():
            self._output_to_status_bar("Undo")
            self.canvas.update()

    def _redo(self):
        if self.canvas.command_history.redo():
            self._output_to_status_bar("Redo")
            self.canvas.update()

    def _zoom_in(self):
        self.current_canvas().scale(1.2, 1.2)

    def _zoom_out(self):
        self.current_canvas().scale(1 / 1.2, 1 / 1.2)

    def _reset_zoom(self):
        self.current_canvas().resetTransform()

    def _zoom_to_fit(self):
        view = self.current_canvas()
        if view.sheet_owner is not None:
            self._fit_interior(view)
            return
        else:
            rect = content_rect(view.scene, page=view.page)
        if rect.isNull():
            view.resetTransform()
            if view.page is not None:
                view.centerOn(view.page.rect().center())
            return
        view.fitInView(rect, Qt.KeepAspectRatio)
        if view.transform().m11() > 2.0:  # don't zoom in too far on tiny diagrams
            view.resetTransform()
            view.scale(2.0, 2.0)
            view.centerOn(rect.center())

    # --- Drag & drop of .ttl files onto the window opens them ------------------------------

    @staticmethod
    def _turtle_file_from(event) -> Optional[str]:
        mime_data = event.mimeData()
        if mime_data.hasUrls():
            for url in mime_data.urls():
                if url.isLocalFile() and url.toLocalFile().lower().endswith(('.ttl', '.turtle')):
                    return url.toLocalFile()
        return None

    def dragEnterEvent(self, event: QDragEnterEvent):
        if self._turtle_file_from(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent):
        if self._turtle_file_from(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        path = self._turtle_file_from(event)
        if path:
            event.acceptProposedAction()
            self.open_file(path)
        else:
            event.ignore()
