"""
Small Qt helpers shared by the canvas, panels and the main window.
"""
from PySide6.QtWidgets import QMainWindow, QMessageBox, QWidget

# Single definition lives with the items; re-exported here for panels and the window.
from open223Builder.app.scene.items.base import push_command_to_scene  # noqa: F401


def popup(window_title: str, text: str):
    msg = QMessageBox()
    msg.setWindowTitle(window_title)
    msg.setText(text)
    msg.setIcon(QMessageBox.Information)
    msg.setStandardButtons(QMessageBox.Ok)
    msg.exec()


def find_status_bar(item):
    if isinstance(item, QMainWindow):
        return item.statusBar()
    elif isinstance(item, QWidget):
        return find_status_bar(item.parent())
