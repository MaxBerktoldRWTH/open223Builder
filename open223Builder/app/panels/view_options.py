"""
Display options popup (toolbar button *Display*, *View → Display Options…*).

One panel with checkboxes instead of separate toolbar toggles and submenus: grid, snapping,
location tags/lines, validation markers and the display layers (app/scene/layers.py).

Every checkbox is bound to a checkable QAction of the main window. The actions stay the single
source of truth (they keep their handlers, shortcuts and QSettings); the panel only mirrors them.
The panel sits in a QMenu via QWidgetAction, so clicking a checkbox does not close the popup.
"""
from typing import Callable, Dict, Sequence, Tuple

from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox, QGridLayout, QGroupBox, QHBoxLayout, QMenu, QPushButton, QToolButton, QVBoxLayout, QWidget,
    QWidgetAction
)


class OptionsPanel(QWidget):
    """Groups of checkboxes bound to checkable actions.

    sections: [(title, [action, ...], columns), ...]
    buttons:  [(text, callback), ...] shown in one row at the bottom
    """

    def __init__(self, sections: Sequence[Tuple[str, Sequence[QAction], int]],
                 buttons: Sequence[Tuple[str, Callable]] = (), parent=None):
        super().__init__(parent)
        self.boxes: Dict[QCheckBox, QAction] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        for title, actions, columns in sections:
            group = QGroupBox(title)
            grid = QGridLayout(group)
            grid.setContentsMargins(8, 4, 8, 4)
            grid.setHorizontalSpacing(16)
            for index, action in enumerate(actions):
                box = self._bind(action)
                grid.addWidget(box, index // columns, index % columns)
            layout.addWidget(group)
        if buttons:
            row = QHBoxLayout()
            for text, callback in buttons:
                button = QPushButton(text)
                button.setAutoDefault(False)
                button.clicked.connect(lambda _=False, cb=callback: (cb(), self.sync()))
                row.addWidget(button)
            row.addStretch(1)
            layout.addLayout(row)

    def _bind(self, action: QAction) -> QCheckBox:
        box = QCheckBox(action.text().replace('&', ''))
        box.setToolTip(action.toolTip())
        shortcut = action.shortcut().toString()
        if shortcut:
            box.setToolTip(f"{action.toolTip()} ({shortcut})")
        box.setChecked(action.isChecked())

        def on_box(checked, a=action):
            if a.isChecked() != checked:
                a.trigger()           # runs the window's handler (triggered and toggled)
            self.sync()               # handlers may refuse or change other options

        box.toggled.connect(on_box)
        action.toggled.connect(lambda _=False: self.sync())
        self.boxes[box] = action
        return box

    def sync(self):
        """Mirror the actions (some handlers change actions with blocked signals)."""
        for box, action in self.boxes.items():
            if box.isChecked() != action.isChecked():
                box.blockSignals(True)
                box.setChecked(action.isChecked())
                box.blockSignals(False)
            box.setEnabled(action.isEnabled())


class OptionsButton(QToolButton):
    """Toolbar button that opens an OptionsPanel as a popup (stays open while clicking checkboxes)."""

    def __init__(self, text: str, panel: OptionsPanel, parent=None):
        super().__init__(parent)
        self.setText(text)
        self.panel = panel
        self.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self)
        holder = QWidgetAction(menu)
        holder.setDefaultWidget(panel)
        menu.addAction(holder)
        menu.aboutToShow.connect(panel.sync)
        self.setMenu(menu)
