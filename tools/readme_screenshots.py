"""
Regenerate the README screenshots (documentation/readme/*.png) from examples/open223/nist-bdg1-1.ttl.

Headless:  source tools/sandbox_env.sh && python tools/readme_screenshots.py [SHOT …]
Needs ../open223-flow (or $OPEN223_FLOW_DIR) for the flow inferences. Uses a throwaway QSettings scope
so the user's settings are not touched. Without arguments all shots are taken.
"""
import os
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
OUT = os.path.join(REPO, "documentation", "readme")
MODEL = os.path.join(REPO, "examples", "open223", "nist-bdg1-1.ttl")
SIZE = (1700, 1000)

from PySide6.QtCore import QCoreApplication, QSettings, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

QCoreApplication.setOrganizationName("EONERC-screenshots")
QSettings.setDefaultFormat(QSettings.IniFormat)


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


def main(argv):
    app = QApplication.instance() or QApplication(sys.argv)
    from open223Builder.app.window import DiagramApplication
    window = DiagramApplication()
    window.resize(*SIZE)
    window.show()
    pump(0.5)
    window.open_file(MODEL, ask_to_save=False)
    pump(1.0)
    print("validation finished:", wait_for_validation(window))
    wanted = [s for s in SHOTS if not argv or s in argv]
    for name in wanted:
        window._shot_target = None
        window._restore = None
        SHOTS[name](window)
        if name not in DIALOG_SHOTS:
            save(window._shot_target or window, name)
        if window._restore:
            window._restore()
            pump(0.2)
    window.close()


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


def page(window, label):
    for p in window.canvas.scene.pages.pages:
        if p.label == label:
            return p
    return window.canvas.scene.pages.main


def select(window, item, page_label=None):
    scene = window.canvas.scene
    scene.clearSelection()
    if page_label:
        window.show_page(page(window, page_label), select=[item])
    else:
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
            window.resizeDocks([d], [300], Qt.Vertical)
    for name in (right, left):
        if name:
            d = getattr(window, name)
            d.show()
            d.raise_()
    pump(0.3)


def grab_dialog(dialog, name, prepare=None):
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


from PySide6.QtCore import Qt  # noqa: E402


# ---------------------------------------------------------------- shots

def shot_overview(window):
    """Main window: Air page, a VAV selected, Inspector, Spaces tree, validation panel."""
    docks(window, bottom="validation_dock", right="spaces_dock", left="entity_dock")
    vavs = items_of(window, "SingleDuctTerminal")
    ahus = items_of(window, "AirHandlingUnit")
    window.show_page(page(window, "Air"))
    if vavs:
        select(window, vavs[0], "Air")
    if ahus:
        zoom_on(window.current_canvas(), ahus[0], 0.55)
    window._shot_target = window


def richest(window):
    """Equipment with the most datapoints (Property items are Qt children of their owner)."""
    from open223Builder.app.scene.items.property import Property
    from open223Builder.app.scene.proxies import model_item
    best, count = None, -1
    for item in window.canvas.scene.items():
        m = model_item(item)
        if not hasattr(m, 'type_uri') or m is not item:
            continue
        n = sum(isinstance(c, Property) for c in m.childItems())
        if n > count and 'Space' not in type(m).__name__:
            best, count = m, n
    return best


def shot_pages(window):
    """Canvas of the Hydronic page, fitted."""
    docks(window, bottom="")
    window.show_page(page(window, "Hydronic"))
    window.canvas.scene.clearSelection()
    window._zoom_to_fit()
    pump(0.5)
    window._shot_target = window.canvas_tabs


def shot_electrical(window):
    window.show_page(page(window, "Electrical"))
    window.canvas.scene.clearSelection()
    window._zoom_to_fit()
    pump(0.5)
    window._shot_target = window.canvas_tabs


def shot_interior(window):
    """Inside the AHU (drill-down sheet with mapsTo ports)."""
    docks(window, bottom="")
    ahus = items_of(window, "AirHandlingUnit")
    if ahus:
        window.open_interior(ahus[0])
        pump(0.8)
    window._shot_target = window.canvas_tabs


def shot_spaces(window):
    from PySide6.QtWidgets import QTreeWidget
    docks(window, right="spaces_dock")
    window.properties_dock.hide()
    window._restore = window.properties_dock.show
    pump(0.3)
    for t in window.spaces_dock.widget().findChildren(QTreeWidget):
        t.collapseAll()
        t.expandToDepth(1)
        top = t.topLevelItem(0)
        for i in range(top.childCount() if top else 0):
            child = top.child(i)
            for j in range(child.childCount()):
                child.child(j).setExpanded(j < 2)
        t.scrollToTop()
    pump(0.3)
    window._shot_target = window.spaces_dock


def shot_datapoints(window):
    """Inspector *Datapoints* tab of a VAV."""
    hidden = [window.spaces_dock, window.datapoints_dock, window.bactwin_dock]
    for d in hidden:
        d.hide()
    window._restore = lambda: [d.show() for d in hidden] and window.spaces_dock.raise_()
    item = richest(window)
    window.reveal_item(item)
    select(window, item)
    panel = window.property_panel
    panel.tabs.setCurrentIndex(panel.DATAPOINT_TAB)
    pump(0.3)
    window.resizeDocks([window.properties_dock], [900], Qt.Vertical)
    tree = panel.datapoint_tab.tree
    for i in range(tree.columnCount()):
        tree.resizeColumnToContents(i)
    if tree.topLevelItemCount():
        tree.setCurrentItem(tree.topLevelItem(1 if tree.topLevelItemCount() > 1 else 0))
    from PySide6.QtWidgets import QSplitter
    for s in panel.datapoint_tab.findChildren(QSplitter):
        s.setSizes([130, 450])
    pump(0.5)
    window._shot_target = window.properties_dock


def shot_add_datapoint(window):
    from open223Builder.app.dialogs.add_dialogs import AddDatapointDialog
    vavs = items_of(window, "SingleDuctTerminal")
    if not vavs:
        return
    dialog = AddDatapointDialog(vavs[0], window)
    grab_dialog(dialog, "add_datapoint", lambda d: d.search.setText("discharge air temp"))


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
    grab_dialog(dialog, "knowledge_graphs")


def shot_query(window):
    from open223Builder.app.panels import query_panel as qp
    docks(window, bottom="query_dock")
    panel = window.query_panel
    from open223Builder.app.panels.query_panel import run_query
    preferred = ("Flow: terminal units supplied", "Flow: rooms reached", "Flow: coils on each",
                 "Sensors: observed", "Equipment per room")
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
    window.resizeDocks([window.query_dock], [420], Qt.Vertical)
    pump(0.3)
    window._shot_target = window.query_dock


def shot_export(window):
    from open223Builder.core import rdf_export
    from open223Builder.app.dialogs import rdf_export_dialog
    from open223Builder.app.persistence import scene_to_graph
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        graph = scene_to_graph(window.canvas.scene)
    dialog = rdf_export_dialog.RdfExportDialog(
        rdf_export_dialog.load_options(window.settings), rdf_export.used_namespaces(graph),
        report_sources=", ".join(window.validator.running_labels), has_selection=False, parent=window)
    grab_dialog(dialog, "rdf_export")
    window._shot_target = False


SHOTS = {
    "overview": shot_overview,
    "page_electrical": shot_electrical,
    "interior_ahu": shot_interior,
    "spaces": shot_spaces,
    "datapoints": shot_datapoints,
    "add_datapoint": shot_add_datapoint,
    "validation": shot_validation,
    "knowledge_graphs": shot_knowledge,
    "query": shot_query,
    "rdf_export": shot_export,
}
DIALOG_SHOTS = {"add_datapoint", "knowledge_graphs", "rdf_export"}


if __name__ == "__main__":
    main(sys.argv[1:])
