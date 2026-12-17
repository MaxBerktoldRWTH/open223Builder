"""Appearance: light / dark / system colour scheme of the user interface.

- `apply_theme(mode)` switches the whole UI at runtime; `apply_saved_theme()` is called once in
  `open223Builder/__main__.py` (setting `appearance/theme`: "system", "light" or "dark").
- Qt >= 6.8: `QStyleHints.setColorScheme`. If the active style ignores it (older Qt, or a style without
  dark support such as "windowsvista"), Fusion with an explicit palette is used instead.
- The drawing paper stays white in every mode (symbols are black-line SVGs, see DEVELOPER_GUIDE
  section 9); only the area around it follows the palette (the view's Base colour).
- Hard-coded colours in widgets: use neutral greys ("gray") or set text and background together.
"""

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor, QPalette, QGuiApplication
from PySide6.QtWidgets import QApplication, QStyleFactory

SETTINGS_KEY = "appearance/theme"
MODES = (("system", "System default"), ("light", "Light"), ("dark", "Dark"))

_original = {}      # style name + palette at start, restored for "system" in the fallback path


def saved_mode() -> str:
    mode = QSettings("EONERC", "open223Builder").value(SETTINGS_KEY, "system")
    return mode if mode in dict(MODES) else "system"


def save_mode(mode: str):
    QSettings("EONERC", "open223Builder").setValue(SETTINGS_KEY, mode)


def is_dark(app=None) -> bool:
    """True if the current UI palette is dark (window background darker than its text)."""
    app = app or QApplication.instance()
    pal = app.palette()
    return pal.color(QPalette.Window).lightness() < pal.color(QPalette.WindowText).lightness()


def _system_is_dark() -> bool:
    hints = QGuiApplication.styleHints()
    scheme = getattr(hints, 'colorScheme', None)
    return scheme is not None and scheme() == Qt.ColorScheme.Dark


def dark_palette() -> QPalette:
    p = QPalette()
    window, base, text = QColor(45, 45, 48), QColor(30, 30, 32), QColor(230, 230, 230)
    disabled = QColor(130, 130, 130)
    for role, color in ((QPalette.Window, window), (QPalette.WindowText, text), (QPalette.Base, base),
                        (QPalette.AlternateBase, QColor(40, 40, 43)), (QPalette.ToolTipBase, QColor(60, 60, 64)),
                        (QPalette.ToolTipText, text), (QPalette.Text, text), (QPalette.Button, window),
                        (QPalette.ButtonText, text), (QPalette.BrightText, QColor(255, 80, 80)),
                        (QPalette.Link, QColor(90, 160, 255)), (QPalette.LinkVisited, QColor(170, 130, 255)),
                        (QPalette.Highlight, QColor(0, 120, 215)), (QPalette.HighlightedText, Qt.white),
                        (QPalette.PlaceholderText, disabled), (QPalette.Light, QColor(75, 75, 80)),
                        (QPalette.Midlight, QColor(60, 60, 64)), (QPalette.Mid, QColor(90, 90, 95)),
                        (QPalette.Dark, QColor(25, 25, 27)), (QPalette.Shadow, QColor(0, 0, 0))):
        p.setColor(role, color)
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, disabled)
    return p


def apply_theme(mode: str, app=None):
    """Switch the UI to `mode` ("system", "light", "dark") and repaint all windows."""
    app = app or QApplication.instance()
    if app is None:
        return
    if not _original:
        _original['style'] = app.style().name()
        _original['forced'] = False
    if _original['forced']:                     # undo an earlier fallback before asking the style again
        app.setStyle(QStyleFactory.create(_original['style']))
        app.setPalette(QPalette())              # empty palette = back to the platform palette
        _original['forced'] = False
    hints = QGuiApplication.styleHints()
    if hasattr(hints, 'setColorScheme'):        # Qt >= 6.8
        scheme = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}.get(mode, Qt.ColorScheme.Unknown)
        hints.setColorScheme(scheme)
        QApplication.processEvents()            # the palette change is delivered as an event
    want_dark = mode == "dark" or (mode == "system" and _system_is_dark())
    if is_dark(app) != want_dark:               # style ignored the request → Fusion + explicit palette
        app.setStyle(QStyleFactory.create("Fusion"))
        app.setPalette(dark_palette() if want_dark else app.style().standardPalette())
        _original['forced'] = True
    for widget in app.topLevelWidgets():
        widget.update()


def apply_saved_theme(app=None):
    apply_theme(saved_mode(), app)
