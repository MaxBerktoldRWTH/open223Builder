"""
Main window organisation (documentation/UI_LAYOUT_PROPOSAL.md, phase 1): menu order, context menu
sections, smart Group (Ctrl+G), shortcuts, status bar and panel layout reset.

Run from the project root:  python -m unittest tests.test_ui_layout -v
"""
import contextlib
import io
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtGui import QAction  # noqa: E402
from PySide6.QtWidgets import QApplication, QMenu  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.app.window import DiagramApplication  # noqa: E402
from open223Builder.app.scene.items import ConnectableItem, DomainSpace, PhysicalSpace, Connection  # noqa: E402

EXAMPLE = os.path.join(ROOT, "tests", "data", "office_ahu.ttl")


def texts(menu: QMenu):
    return [a.text() for a in menu.actions() if not a.isSeparator()]


def sections(menu: QMenu):
    """Action texts grouped by separators."""
    result, current = [], []
    for action in menu.actions():
        if action.isSeparator():
            if current:
                result.append(current)
            current = []
        else:
            current.append(action.text())
    if current:
        result.append(current)
    return result


class UiLayoutTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.win = DiagramApplication()
        cls.win.live_validator.enabled = False
        with contextlib.redirect_stdout(io.StringIO()):
            cls.win.open_file(EXAMPLE, ask_to_save=False)

    @classmethod
    def tearDownClass(cls):
        cls.win.live_validator.shutdown()
        cls.win.query_panel.shutdown()

    def select(self, items):
        scene = self.win.canvas.scene
        scene.clearSelection()
        for item in items:
            item.setSelected(True)

    def items(self, kind, visible=True):
        return [i for i in self.win.canvas.scene.items()
                if type(i) is kind and (i.isVisible() or not visible)]

    def context_menu(self):
        menu = QMenu()
        self.win.canvas.populate_context_menu(menu, QPointF(0, 0))
        return menu

    def test_menu_order(self):
        titles = [a.text().replace('&', '') for a in self.win.menuBar().actions()]
        self.assertEqual(titles, ["File", "Edit", "View", "Model", "Arrange", "Datapoints", "Validate", "Help"])

    def test_no_shortcut_is_used_twice(self):
        seen = {}
        for action in self.win.findChildren(QAction):
            key = action.shortcut().toString()
            if key:
                seen.setdefault(key, set()).add(action.text())
        self.assertEqual({k: v for k, v in seen.items() if len(v) > 1}, {})

    def test_group_text_follows_the_selection(self):
        canvas = self.win.canvas
        self.select(self.items(ConnectableItem)[:2])
        self.assertEqual(canvas.group_action_text(), "Group as System")
        self.select(self.items(DomainSpace)[:1])
        self.assertEqual(canvas.group_action_text(), "Group as Zone")
        self.select(self.items(PhysicalSpace)[:1])
        self.assertEqual(canvas.group_action_text(), "")

    def test_context_menu_sections_in_fixed_order(self):
        self.select(self.items(ConnectableItem)[:1])
        groups = sections(self.context_menu())
        flat = [t for g in groups for t in g]
        order = [flat.index(t) for t in ("Rotate 90°", "Group as System", "Copy", "Delete", "Save Selection as Template…")]
        self.assertEqual(order, sorted(order))
        self.assertIn("Add Datapoint…", flat)
        self.assertNotIn("Create System from Selection", flat)

    def test_connection_context_menu_has_routing_submenu(self):
        self.select(self.items(Connection)[:1])
        menu = self.context_menu()
        routing = next(a.menu() for a in menu.actions() if a.text() == "Routing")
        self.assertEqual(texts(routing), ["Orthogonal", "Straight Line", "Reset Route"])

    def test_empty_selection_offers_clipboard_only(self):
        self.select([])
        self.win.canvas.clipboard = {'items': [], 'connections': []}
        flat = [t for g in sections(self.context_menu()) for t in g]
        self.assertEqual(flat, ["Paste", "Select All"])

    def test_context_entries_are_also_in_the_menus(self):
        """Every static context menu entry is reachable from the menu bar (discoverability rule)."""
        menu_texts = set()
        stack = [a.menu() for a in self.win.menuBar().actions()]
        self.win._populate_model_menu()
        while stack:
            menu = stack.pop()
            for action in menu.actions():
                if action.menu() is not None:
                    stack.append(action.menu())
                menu_texts.add(action.text().rstrip('.…'))
        for text in ("Rotate 90°", "Copy", "Paste", "Paste as Reference", "Select All", "Delete from Model",
                     "Save Selection as Template", "Orthogonal", "Straight Line", "Reset Route", "Open Inside"):
            self.assertIn(text, menu_texts)

    def test_status_bar_shows_page_count_and_zoom(self):
        self.win._update_view_info()
        text = self.win.view_info.text()
        self.assertIn("Page:", text)
        self.assertIn("elements", text)
        self.assertTrue(text.endswith("%"))
        self.win._set_zoom_text("50 %")
        self.assertAlmostEqual(self.win.current_canvas().transform().m11(), 0.5)

    def test_reset_panel_layout(self):
        self.win._restore_panel_layout()
        self.win.spaces_dock.hide()
        self.win.reset_panel_layout()
        self.assertFalse(self.win.spaces_dock.isHidden())
        self.assertTrue(self.win.validation_dock.isHidden())


if __name__ == "__main__":
    unittest.main()
