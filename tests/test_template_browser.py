"""
Template browser (app/panels/templates.py): subfolders as collapsible groups, new templates go to
my_templates/, previews of templates without layout are laid out.

Run from the project root:  python -m unittest tests.test_template_browser -v
"""
import os
import shutil
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.app.panels import templates  # noqa: E402
from open223Builder.app.panels.templates import TemplateBrowser  # noqa: E402

TEMPLATES = os.path.join(ROOT, "examples", "templates")
TTL = "@prefix s223: <http://data.ashrae.org/standard223#> .\n<http://example.org/building#f> a s223:Fan .\n"


class GroupTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        for rel in ("top.ttl", "my_templates/a.ttl", "my_templates/b.ttl", "nrel/fan.ttl",
                    "nrel/REPORT.md", "_hidden/x.ttl", "empty/readme.txt"):
            path = os.path.join(self.dir, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(TTL)

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_groups(self):
        groups = templates.template_groups(self.dir)
        self.assertEqual([os.path.basename(g) for g, _ in groups],
                         [os.path.basename(self.dir), "my_templates", "nrel"])
        self.assertEqual([os.path.basename(p) for p in groups[1][1]], ["a.ttl", "b.ttl"])
        self.assertEqual(templates.group_display_name("nrel"), "NREL")
        self.assertEqual(templates.group_display_name("my_templates"), "My templates")

    def test_save_folder(self):
        self.assertEqual(templates.save_folder(self.dir), os.path.join(self.dir, "my_templates"))
        shutil.rmtree(os.path.join(self.dir, "my_templates"))
        self.assertEqual(templates.save_folder(self.dir), self.dir)

    def test_browser_headers_and_collapse(self):
        browser = TemplateBrowser(self.dir)
        rows = [browser.list.item(i) for i in range(browser.list.count())]
        headers = [r for r in rows if not r.data(Qt.UserRole)]
        self.assertEqual(len(headers), 3)
        self.assertFalse(headers[0].flags() & Qt.ItemIsDragEnabled)
        self.assertEqual(len(rows) - len(headers), 4)
        nrel_header = next(h for h in headers if "NREL" in h.text())
        browser._on_click(nrel_header)                       # collapse
        hidden = [browser.list.item(i) for i in range(browser.list.count())
                  if browser.list.item(i).isHidden()]
        self.assertEqual([os.path.basename(r.data(Qt.UserRole)) for r in hidden], ["fan.ttl"])
        emitted = []
        browser.insert_requested.connect(emitted.append)
        browser._on_double_click(nrel_header)               # a header inserts nothing
        self.assertEqual(emitted, [])

    def test_flat_folder_has_no_headers(self):
        browser = TemplateBrowser(os.path.join(self.dir, "my_templates"))
        self.assertTrue(all(browser.list.item(i).data(Qt.UserRole) for i in range(browser.list.count())))


class BundledTemplatesTest(unittest.TestCase):
    def test_bundled_layout(self):
        names = [os.path.basename(g) for g, _ in templates.template_groups(TEMPLATES)]
        self.assertEqual(names, ["my_templates", "nrel"])
        self.assertEqual(templates.save_folder(TEMPLATES), os.path.join(TEMPLATES, "my_templates"))

    def test_preview_of_unplaced_template_is_laid_out(self):
        from open223Builder.app.window import render_template_thumbnail
        pixmap = render_template_thumbnail(os.path.join(TEMPLATES, "nrel", "makeup-air-unit.ttl"),
                                           templates.THUMBNAIL_SIZE)
        self.assertFalse(pixmap.isNull())
        image = pixmap.toImage()
        white = image.pixel(0, 0)
        drawn = sum(1 for x in range(0, image.width(), 3) for y in range(0, image.height(), 3)
                    if image.pixel(x, y) != white)
        self.assertGreater(drawn, 20)


if __name__ == "__main__":
    unittest.main()
