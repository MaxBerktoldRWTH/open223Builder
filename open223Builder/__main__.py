"""
GUI entry point: `open223-builder` (console script), `python -m open223Builder` or `python main.py`.
"""
import os
import sys


def app_icon():
    """Application icon: multi-size .ico on Windows, SVG/PNG elsewhere."""
    from PySide6.QtGui import QIcon
    from open223Builder.core.paths import ICONS_DIR

    icon = QIcon()
    for name in ("app_icon.ico", "app_icon.svg", "app_icon.png"):
        path = os.path.join(ICONS_DIR, name)
        if os.path.exists(path):
            icon.addFile(path)
    return icon


LOG_DIR = os.path.join(os.path.expanduser("~"), ".open223builder")
LOG_FILE = os.path.join(LOG_DIR, "open223builder.log")


def setup_logging():
    """Console: warnings (level from $OPEN223_LOG, e.g. DEBUG). File ~/.open223builder/open223builder.log:
    INFO and above, rotated at 1 MB – attach it to bug reports."""
    import logging
    from logging.handlers import RotatingFileHandler

    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    console = logging.StreamHandler()
    console.setLevel(os.environ.get("OPEN223_LOG", "WARNING").upper())
    console.setFormatter(fmt)
    root.addHandler(console)
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        file = RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=2, encoding="utf-8")
        file.setLevel(logging.INFO)
        file.setFormatter(fmt)
        root.addHandler(file)
    except OSError:
        pass
    for noisy in ("rdflib", "PIL", "matplotlib"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def main() -> int:
    setup_logging()
    if sys.platform == "win32":
        # Own taskbar identity, otherwise Windows shows the python.exe icon.
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("EONERC.open223Builder")
        except Exception:
            pass

    from PySide6.QtWidgets import QApplication
    from open223Builder.app.window import DiagramApplication
    from open223Builder.app.theme import apply_saved_theme

    app = QApplication(sys.argv)
    app.setWindowIcon(app_icon())  # inherited by the main window and all dialogs
    apply_saved_theme(app)        # Edit → Preferences… (system / light / dark)
    window = DiagramApplication()
    window.showMaximized()        # not show(): a later show() would undo the maximized state
    from PySide6.QtCore import QTimer
    from open223Builder.app.autosave import offer_recovery
    from open223Builder.app.dialogs.start_dialog import show_at_startup, show_start_dialog

    def startup():
        if offer_recovery(window):                          # autosaves of crashed sessions come first
            return
        if show_at_startup(window.settings):                # new / recent / examples (File → Start Window…)
            show_start_dialog(window)

    QTimer.singleShot(0, startup)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
