"""
Regenerate the README screenshots (documentation/readme/*.png).

Two parts:
  * first steps (``start_*``): a tiny model built from scratch by script – a valve dropped from the
    Entities browser, a datapoint, a pump connected by a pipe, the Inspector, validation;
  * tour (``tour_*``): BOPTEST *multizone_office_simple_air* (examples/boptest/).

Headless:  source tools/sandbox_env.sh && python tools/readme_screenshots.py [SHOT …]
Validation runs the 223P shapes only (plain_223p_pipeline). Settings live in a temporary folder, so
the user's settings are not touched. Without arguments all shots are taken. The Turtle of the
first-steps model is written to documentation/readme/first_steps.ttl (README excerpt).
"""
import contextlib
import io
import os
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
OUT = os.path.join(REPO, "documentation", "readme")
MODEL = os.path.join(REPO, "examples", "boptest", "multizone_office_simple_air.ttl")
SIZE = (1600, 950)

from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

# Settings in a fresh temporary folder: default pipeline and dock layout every time, the user's
# own settings (QSettings("EONERC", "open223Builder")) are neither read nor changed.
QSettings.setDefaultFormat(QSettings.IniFormat)
QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, tempfile.mkdtemp(prefix="open223-shots-"))


def pump(seconds=0.3):
    end = time.time() + seconds
    while time.time() < end:
        QApplication.processEvents()
        time.sleep(0.02)


def save(widget, name):
    os.makedirs(OUT, exist_ok=True)
    pump(0.2)
    path = os.path.join(OUT, name + ".png")
    widget.grab().save(path)
    print("saved", os.path.relpath(path, REPO))


def wait_for_validation(window, timeout=180):
    done = {"ok": False}
    window.live_validator.results.connect(lambda *_: done.__setitem__("ok", True))
    window.live_validator.run_now()
    end = time.time() + timeout
    while not done["ok"] and time.time() < end:
        pump(0.2)
    pump(0.5)
    return done["ok"]


def run(window, shots, wanted):
    for name in [s for s in shots if not wanted or s in wanted]:
        window._shot_target = None
        window._restore = None
        shots[name](window)
        if window._shot_target is not False:
            save(window._shot_target or window, name)
        if window._restore:
            window._restore()
            pump(0.2)


def plain_223p_pipeline():
    """Validation = the 223P shapes only (Brick and QUDT as used terms); no open223-flow, conventions, REQ.
    Written into the temporary settings before the window reads them; all defaults count as offered, so
    knowledge_ui.load_pipeline does not add them back."""
    from open223Builder.core import pipeline
    from open223Builder.app.dialogs import knowledge_ui
    keep = {pipeline.DEFAULT_SHAPES_PATH, pipeline.BRICK_PATH, pipeline.QUDT_PATH}
    settings = QSettings("EONERC", "open223Builder")
    from dataclasses import replace
    rows = [replace(f, uses={1: f.uses[1]}) for f in pipeline.core_pipeline() if f.path in keep]   # one pass
    knowledge_ui.save_pipeline(settings, rows)
    settings.setValue(knowledge_ui.VERSION_KEY, pipeline.PIPELINE_VERSION)
    settings.setValue(knowledge_ui.OFFERED_KEY, [f.key for f in pipeline.default_pipeline()])
    settings.sync()


def main(argv):
    app = QApplication.instance() or QApplication(sys.argv)  # noqa: F841
    plain_223p_pipeline()
    from open223Builder.app.window import DiagramApplication
    window = DiagramApplication()
    window.resize(*SIZE)
    window.show()
    pump(0.5)
    if not argv or any(a in FIRST_STEPS for a in argv):
        run(window, FIRST_STEPS, [])          # the steps build on each other: always all of them
    if not argv or any(a in TOUR for a in argv):
        window.open_file(MODEL, ask_to_save=False)
        pump(1.0)
        print("validation finished:", wait_for_validation(window))
        run(window, TOUR, argv)
    sys.stdout.flush()
    os._exit(0)          # no "save changes?" question, no waiting for worker threads


# ---------------------------------------------------------------- helpers

def items_of(window, cls_name):
    """Model items whose 223P class ends with `cls_name` (e.g. 'SingleDuctTerminal')."""
    from open223Builder.app.scene.proxies import model_item
    seen = []
    for item in window.canvas.scene.items():
        m = model_item(item)
        uri = str(getattr(m, 'type_uri', '') or '')
        if uri.endswith('#' + cls_name) and m not in seen:
            seen.append(m)
    return sorted(seen, key=lambda i: getattr(i, 'label', '') or '')


def select(window, *items):
    scene = window.canvas.scene
    scene.clearSelection()
    for item in items:
        item.setSelected(True)
    window.panel_selection_changed()
    pump(0.3)


def zoom_on(view, rect_or_item, scale):
    view.resetTransform()
    view.scale(scale, scale)
    center = rect_or_item.sceneBoundingRect().center() if hasattr(rect_or_item, 'sceneBoundingRect') \
        else rect_or_item.center()
    view.centerOn(center)
    pump(0.3)


def docks(window, bottom=None, right=None, left=None):
    """Raise the named docks (None = leave as is; '' = hide the bottom docks)."""
    if bottom is not None:
        for d in (window.validation_dock, window.query_dock):
            d.hide()
        if bottom:
            d = getattr(window, bottom)
            d.show()
            d.raise_()
            window.resizeDocks([d], [280], Qt.Vertical)
    for name in (right, left):
        if name:
            d = getattr(window, name)
            d.show()
            d.raise_()
    pump(0.3)


def inspector_only(window, height=900):
    """Right column = Inspector only (Spaces / datapoint docks hidden until the shot is saved)."""
    hidden = [window.spaces_dock, window.datapoints_dock, window.bactwin_dock]
    for d in hidden:
        d.hide()
    window._restore = lambda: [d.show() for d in hidden] and window.spaces_dock.raise_()
    window.resizeDocks([window.properties_dock], [height], Qt.Vertical)
    window.resizeDocks([window.properties_dock], [560], Qt.Horizontal)
    pump(0.3)


def grab_dialog(window, dialog, name, prepare=None):
    """Show a modal dialog without blocking, grab it, close it."""
    dialog.setModal(False)
    dialog.show()
    pump(0.5)
    if prepare:
        prepare(dialog)
        pump(0.5)
    save(dialog, name)
    dialog.reject()
    pump(0.2)
    window._shot_target = False


def show_datapoint_tab(window, row=0):
    panel = window.property_panel
    panel.tabs.setCurrentIndex(panel.DATAPOINT_TAB)
    pump(0.3)
    tree = panel.datapoint_tab.tree
    for i in range(tree.columnCount()):
        tree.resizeColumnToContents(i)
    if tree.topLevelItemCount():
        tree.setCurrentItem(tree.topLevelItem(min(row, tree.topLevelItemCount() - 1)))
    from PySide6.QtWidgets import QSplitter
    for s in panel.datapoint_tab.findChildren(QSplitter):
        s.setSizes([130, 450])
    pump(0.5)


# ---------------------------------------------------------------- part 1: first steps

FIRST = {}       # items of the first-steps model


def entity_row(window, type_name, search):
    """Filter the Entities browser and select the row of the class (like the user before dragging)."""
    browser = window.entity_dock.widget()
    browser.filter.setText(search)
    pump(0.3)
    tree = browser.tree
    from PySide6.QtWidgets import QTreeWidgetItemIterator
    it = QTreeWidgetItemIterator(tree)
    while it.value():
        row = it.value()
        if str(row.data(0, Qt.UserRole) or '').endswith('#' + type_name):
            tree.setCurrentItem(row)
            tree.scrollToItem(row)
            return row
        it += 1
    return None


def drop(window, type_name, x, y, label):
    """What dropping a class from the Entities browser does (Canvas.dropEvent), without the drag."""
    from open223Builder.core.namespaces import S223
    from open223Builder.app.scene.items import ConnectableItem
    from open223Builder.app.scene.commands import AddItemCommand, ChangeLabelCommand, CompoundCommand
    canvas = window.current_canvas()
    item = ConnectableItem(type_uri=S223[type_name])
    item.load_default_connection_points()
    item.setPos(x, y)
    compound = CompoundCommand("Add Item")
    compound.add_command(AddItemCommand(canvas.scene, item))
    compound.add_command(ChangeLabelCommand([item], label))
    canvas.command_history.push(compound)
    return item


def add_datapoint(window, owner, preset_id, label=None):
    from open223Builder.app.dialogs.add_dialogs import AddDatapointDialog
    from open223Builder.app.scene.commands import AddPropertyCommand
    dialog = AddDatapointDialog(owner, window)
    dialog.select_preset(preset_id)
    if label:
        dialog.label_edit.setText(label)
    window.current_canvas().command_history.push(AddPropertyCommand(owner, dialog.get_property_data()))
    dialog.deleteLater()


def port(item, kind):
    return next(cp for cp in item.connection_points if str(cp.type_uri).endswith('#' + kind))


def save_first_steps_turtle(window):
    """223P part of the first-steps model (layout stripped) for the README excerpt."""
    from open223Builder.app.persistence import scene_to_graph
    from open223Builder.core.rdf_export import strip_layout
    with contextlib.redirect_stdout(io.StringIO()):
        graph = scene_to_graph(window.canvas.scene)
    strip_layout(graph)
    os.makedirs(OUT, exist_ok=True)
    graph.serialize(os.path.join(OUT, "first_steps.ttl"), format="turtle")


def first_view(window, scale=1.6, valve_only=False):
    """Zoom on the valve (x 200) or on valve + pump (x 450)."""
    from PySide6.QtCore import QRectF
    zoom_on(window.current_canvas(), QRectF(200, 180, 50 if valve_only else 300, 100), scale)


# The first-steps shots build the model step by step and run in this order.

def shot_start_add_valve(window):
    """Step 1: Entities filtered to 'valve', a Two Way Valve dropped and selected, Inspector."""
    window.resize(1130, 670)                    # half the area of the other window shots
    pump(0.3)
    docks(window, bottom="", left="entity_dock")
    inspector_only(window)
    window.resizeDocks([window.entity_dock], [230], Qt.Horizontal)
    window.resizeDocks([window.properties_dock], [430], Qt.Horizontal)
    entity_row(window, "TwoWayValve", "valve")
    FIRST['valve'] = drop(window, "TwoWayValve", 200, 200, "Valve")
    select(window, FIRST['valve'])
    wait_for_validation(window)
    window.property_panel.tabs.setCurrentIndex(0)
    first_view(window, scale=3.0, valve_only=True)
    previous = window._restore
    window._restore = lambda: (previous(), window.entity_dock.widget().filter.setText(""), window.resize(*SIZE))


def shot_start_add_datapoint(window):
    """Step 2: Add Datapoint dialog for the valve, 'Valve position command' chosen; then added."""
    from open223Builder.app.dialogs.add_dialogs import AddDatapointDialog
    dialog = AddDatapointDialog(FIRST['valve'], window)
    dialog.resize(1100, 720)
    grab_dialog(window, dialog, "start_add_datapoint", lambda d: d.select_preset("valve_position_command"))
    add_datapoint(window, FIRST['valve'], "valve_position_command")


def shot_start_inspector(window):
    """Step 3: the datapoint tag on the canvas, Inspector tab s223.hasProperty of the valve."""
    docks(window, bottom="", left="entity_dock")
    inspector_only(window)
    wait_for_validation(window)
    select(window, FIRST['valve'])
    show_datapoint_tab(window)
    first_view(window, valve_only=True)


def shot_start_connect(window):
    """Step 4: a pump with an on/off command, connected by a pipe; pipe selected; validation panel."""
    from open223Builder.app.scene.items import Connection
    FIRST['pump'] = drop(window, "Pump", 450, 200, "Pump")
    add_datapoint(window, FIRST['pump'], "on_off_command")
    port(FIRST['valve'], "OutletConnectionPoint").finalize_connection(port(FIRST['pump'], "InletConnectionPoint"))
    pump(0.5)
    print("first steps validation finished:", wait_for_validation(window))
    save_first_steps_turtle(window)
    docks(window, bottom="validation_dock", left="entity_dock")
    inspector_only(window, 600)
    pipe = next(i for i in window.canvas.scene.items() if isinstance(i, Connection))
    select(window, pipe)
    window.property_panel.tabs.setCurrentIndex(2)       # s223.Connection
    first_view(window)


FIRST_STEPS = {
    "start_add_valve": shot_start_add_valve,
    "start_add_datapoint": shot_start_add_datapoint,
    "start_inspector": shot_start_inspector,
    "start_connect": shot_start_connect,
}


# ---------------------------------------------------------------- part 2: BOPTEST tour

def shot_overview(window):
    """Main window: AHU, VAV boxes and plants fitted; the supply fan (the one 223P violation) selected."""
    docks(window, bottom="validation_dock", right="spaces_dock", left="entity_dock")
    window.canvas.scene.clearSelection()
    window._zoom_to_fit()
    pump(0.3)
    fans = items_of(window, "Fan")
    if fans:
        select(window, fans[0])
    wait_for_validation(window)
    window._shot_target = window


def shot_interior(window):
    """Inside the AHU (drill-down sheet with mapsTo ports)."""
    docks(window, bottom="")
    from PySide6.QtWidgets import QDockWidget
    side = [d for d in window.findChildren(QDockWidget) if d.isVisible()]
    for d in side:
        d.hide()
    pump(0.5)
    ahus = items_of(window, "AirHandlingUnit")
    if ahus:
        canvas = window.open_interior(ahus[0])
        pump(0.8)
        from PySide6.QtCore import QRectF
        rect = QRectF()
        for part in ahus[0].contained_items:
            rect = rect.united(part.sceneBoundingRect())
        canvas.fitInView(rect.adjusted(-220, -110, 220, 110), Qt.KeepAspectRatio)    # + frame and port labels
        pump(0.5)
    window._shot_target = window.canvas_tabs

    def back():
        window.canvas_tabs.setCurrentIndex(0)
        for d in side:
            d.show()
    window._restore = back


def shot_spaces(window):
    from PySide6.QtWidgets import QTreeWidget
    docks(window, right="spaces_dock")
    window.properties_dock.hide()
    window._restore = window.properties_dock.show
    pump(0.3)
    for t in window.spaces_dock.widget().findChildren(QTreeWidget):
        t.collapseAll()
        t.expandToDepth(2)
        t.scrollToTop()
    pump(0.3)
    window._shot_target = window.spaces_dock


def shot_datapoints(window):
    """Inspector datapoint tab of the element with the most datapoints (BOPTEST points as Brick/BACnet)."""
    inspector_only(window)
    item = richest(window)
    if item is None:
        return
    window.reveal_item(item)
    select(window, item)
    show_datapoint_tab(window, row=1)
    window._shot_target = window.properties_dock


def richest(window):
    """Equipment with the most datapoints (Property items are Qt children of their owner)."""
    from open223Builder.app.scene.items.property import Property
    from open223Builder.app.scene.proxies import model_item
    best, count = None, 0
    for item in window.canvas.scene.items():
        m = model_item(item)
        if not hasattr(m, 'type_uri') or m is not item or 'Space' in type(m).__name__:
            continue
        n = sum(isinstance(c, Property) for c in m.childItems())
        if n > count:
            best, count = m, n
    return best


def shot_validation(window):
    docks(window, bottom="validation_dock")
    window._shot_target = window.validation_dock


def shot_knowledge(window):
    from open223Builder.app.dialogs import knowledge_ui
    from open223Builder.core import pipeline
    scene = window.canvas.scene
    project = getattr(scene, 'project_pipeline', None) or pipeline.ProjectPipeline()
    dialog = knowledge_ui.KnowledgeGraphsDialog(
        window._effective_files(), model_path=window.current_file or "", parent=window,
        last_passes=window.validator.last_passes, project_override=project.override,
        passes=window._effective_passes())
    tree = dialog.table.tree
    tree.setColumnHidden(tree.columnCount() - 1, True)    # path column (machine-specific)
    dialog.resize(900, 420)
    grab_dialog(window, dialog, "tour_knowledge_graphs")


def shot_query(window):
    from open223Builder.app.panels import query_panel as qp
    from open223Builder.app.panels.query_panel import run_query
    docks(window, bottom="query_dock")
    panel = window.query_panel
    preferred = ("Sensors: observed", "Equipment per room")
    index = 0
    for prefix in preferred:
        i = next(i for i, (t, _) in enumerate(qp.EXAMPLES) if t.startswith(prefix))
        if run_query(panel.graph, qp.EXAMPLES[i][1])[1]:
            index = i
            break
    print("query example:", qp.EXAMPLES[index][0])
    panel.examples.setCurrentIndex(index + 1)
    panel._load_example(index + 1)
    panel.run_query()
    pump(3.0)
    window.query_dock.setMinimumHeight(430)
    pump(0.3)
    window._shot_target = window.query_dock
    window._restore = lambda: window.query_dock.setMinimumHeight(0)


def shot_export(window):
    from open223Builder.core import rdf_export
    from open223Builder.app.dialogs import rdf_export_dialog
    from open223Builder.app.persistence import scene_to_graph
    with contextlib.redirect_stdout(io.StringIO()):
        graph = scene_to_graph(window.canvas.scene)
    dialog = rdf_export_dialog.RdfExportDialog(
        rdf_export_dialog.load_options(window.settings), rdf_export.used_namespaces(graph),
        report_sources=", ".join(window.validator.running_labels), has_selection=False, parent=window)
    grab_dialog(window, dialog, "tour_rdf_export")


TOUR = {
    "tour_overview": shot_overview,
    "tour_interior_ahu": shot_interior,
    "tour_spaces": shot_spaces,
    "tour_datapoints": shot_datapoints,
    "tour_validation": shot_validation,
    "tour_knowledge_graphs": shot_knowledge,
    "tour_query": shot_query,
    "tour_rdf_export": shot_export,
}
SHOTS = {**FIRST_STEPS, **TOUR}


if __name__ == "__main__":
    main(sys.argv[1:])
