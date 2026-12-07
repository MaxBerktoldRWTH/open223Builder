"""Appearance: light/dark switch at runtime, Preferences dialog preview and cancel (no settings written)."""
import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from open223Builder.app import theme  # noqa: E402
from open223Builder.app.dialogs.preferences import PreferencesDialog  # noqa: E402


class ThemeTest(unittest.TestCase):

    def tearDown(self):
        theme.apply_theme("light")

    def test_switch_dark_and_light(self):
        theme.apply_theme("dark")
        self.assertTrue(theme.is_dark())
        theme.apply_theme("light")
        self.assertFalse(theme.is_dark())
        theme.apply_theme("dark")
        self.assertTrue(theme.is_dark())

    def test_dialog_previews_and_cancel_restores(self):
        theme.apply_theme("light")
        dialog = PreferencesDialog()
        dialog._old_mode = "light"
        dialog.theme_combo.setCurrentIndex(dialog.theme_combo.findData("dark"))
        self.assertTrue(theme.is_dark())
        dialog.reject()
        self.assertFalse(theme.is_dark())


if __name__ == "__main__":
    unittest.main()
