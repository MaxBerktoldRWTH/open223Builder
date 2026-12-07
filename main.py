import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication
from open223Builder.app.window import DiagramApplication
from open223Builder.app.theme import apply_saved_theme

RESOURCES = Path(__file__).resolve().parent / "open223Builder" / "data" / "icons"


def app_icon() -> QIcon:
    """Application icon: multi-size .ico on Windows, SVG/PNG elsewhere."""
    icon = QIcon()
    for name in ("app_icon.ico", "app_icon.svg", "app_icon.png"):
        path = RESOURCES / name
        if path.exists():
            icon.addFile(str(path))
    return icon


if __name__ == "__main__":

    if sys.platform == "win32":
        # Own taskbar identity, otherwise Windows shows the python.exe icon.
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("EONERC.open223Builder")
        except Exception:
            pass

    app = QApplication(sys.argv)
    app.setWindowIcon(app_icon())  # inherited by the main window and all dialogs
    apply_saved_theme(app)        # Edit → Preferences… (system / light / dark)
    diagram_app = DiagramApplication()
    diagram_app.showMaximized()   # not show(): a later show() would undo the maximized state

    sys.exit(app.exec())
