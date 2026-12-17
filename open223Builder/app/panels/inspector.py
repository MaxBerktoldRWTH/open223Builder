"""
`PropertyPanel` (*Inspector* dock): form for the selection plus the *Datapoints* / *IFC Metadata* tabs.
"""
from PySide6.QtWidgets import QScrollArea, QTabWidget, QVBoxLayout, QWidget

import open223Builder.app.panels.widgets as properties
from open223Builder.app.panels import datapoint_tab, ifc_tab
from open223Builder.app.scene.items import DomainSpace, PhysicalSpace, Property, Selection


class PropertyPanel(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)

        self.tabs = QTabWidget()

        self.connectable_widget = QWidget()
        self.connection_point_widget = QWidget()
        self.connection_widget = QWidget()
        self.system_widget = QWidget()
        self.physical_space_widget = QWidget()
        self.domain_space_widget = QWidget()
        self.property_widget = QWidget()

        self.connectable_layout = QVBoxLayout(self.connectable_widget)
        self.connection_point_layout = QVBoxLayout(self.connection_point_widget)
        self.connection_layout = QVBoxLayout(self.connection_widget)
        self.system_layout = QVBoxLayout(self.system_widget)
        self.physical_space_layout = QVBoxLayout(self.physical_space_widget)
        self.domain_space_layout = QVBoxLayout(self.domain_space_widget)
        self.property_layout = QVBoxLayout(self.property_widget)

        self.connectable_properties = properties.ConnectableProperties()
        self.connection_properties = properties.ConnectionProperties()
        self.connection_point_properties = properties.ConnectionPointProperties()
        self.system_properties = properties.SystemProperties()
        self.physical_space_properties = properties.PhysicalSpaceProperties()
        self.domain_space_properties = properties.DomainSpaceProperties()
        self.property_properties = properties.PropertyProperties()

        self.connectable_layout.addLayout(self.connectable_properties)
        self.connectable_layout.addStretch(1)
        self.connection_point_layout.addLayout(self.connection_point_properties)
        self.connection_point_layout.addStretch(1)
        self.connection_layout.addLayout(self.connection_properties)
        self.connection_layout.addStretch(1)
        self.system_layout.addLayout(self.system_properties)
        self.system_layout.addStretch(1)
        self.physical_space_layout.addLayout(self.physical_space_properties)
        self.physical_space_layout.addStretch(1)
        self.domain_space_layout.addLayout(self.domain_space_properties)
        self.domain_space_layout.addStretch(1)
        self.property_layout.addLayout(self.property_properties)
        self.property_layout.addStretch(1)

        def scrollable(widget):
            # the forms (equipment with the BACtwin checklist in particular) can be taller than the dock
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QScrollArea.NoFrame)
            area.setWidget(widget)
            return area

        self.tabs.addTab(scrollable(self.connectable_widget), "s223.Connectable")
        self.tabs.addTab(scrollable(self.connection_point_widget), "s223.ConnectionPoint")
        self.tabs.addTab(scrollable(self.connection_widget), "s223.Connection")
        self.tabs.addTab(scrollable(self.system_widget), "s223.System")
        self.tabs.addTab(scrollable(self.physical_space_widget), "s223.PhysicalSpace")
        self.tabs.addTab(scrollable(self.domain_space_widget), "s223.DomainSpace")
        self.tabs.addTab(scrollable(self.property_widget), "s223.Property")

        # all datapoints of the selected element as a list + editor (app/panels/datapoint_tab.py)
        self.datapoint_tab = datapoint_tab.DatapointTab()
        self.DATAPOINT_TAB = self.tabs.addTab(self.datapoint_tab, "s223.hasProperty")
        self.tabs.setTabVisible(self.DATAPOINT_TAB, False)

        # IFC origin of the one selected element, read-only (app/panels/ifc_tab.py)
        self.ifc_tab = ifc_tab.IfcMetadataTab()
        self.IFC_TAB = self.tabs.addTab(scrollable(self.ifc_tab), "IFC Metadata")
        self.tabs.setTabVisible(self.IFC_TAB, False)

        layout.addWidget(self.tabs)

        self.setMinimumWidth(250)
        self.setLayout(layout)

    @staticmethod
    def datapoint_owner(selected_items):
        """Element whose datapoints the *Datapoints* tab lists: the one selected element that can own
        properties, else the common parent of the selected properties."""
        owners = [i for i in selected_items if datapoint_tab.can_own_datapoints(i)]
        if len(owners) == 1:
            return owners[0]
        if not owners:
            parents = {getattr(p, 'parent_item', None) for p in selected_items if isinstance(p, Property)}
            if len(parents) == 1:
                parent = parents.pop()
                if parent is not None and datapoint_tab.can_own_datapoints(parent):
                    return parent
        return None

    def refresh_datapoints(self):
        """After a history change (main window)."""
        if self.tabs.isTabVisible(self.IFC_TAB):
            self.ifc_tab.refresh()      # undo/redo may change the reference
        if self.tabs.isTabVisible(self.DATAPOINT_TAB):
            self.datapoint_tab.refresh()
            self.tabs.setTabText(self.DATAPOINT_TAB, self._datapoint_title())

    def _datapoint_title(self):
        owner = self.datapoint_tab.owner
        if owner is None or owner.scene() is None:
            return "s223.hasProperty"
        return f"s223.hasProperty ({datapoint_tab.count(owner)})"

    def update_properties(self, selected_items: Selection):
        datapoints_current = self.tabs.currentIndex() == self.DATAPOINT_TAB
        ifc_current = self.tabs.currentIndex() == self.IFC_TAB
        owner = self.datapoint_owner(selected_items)
        self.datapoint_tab.set_owner(owner)
        self.tabs.setTabVisible(self.DATAPOINT_TAB, owner is not None)
        self.tabs.setTabText(self.DATAPOINT_TAB, self._datapoint_title())
        ifc_owner = ifc_tab.metadata_owner(list(selected_items))
        self.ifc_tab.set_owner(ifc_owner)
        self.tabs.setTabVisible(self.IFC_TAB, ifc_owner is not None)
        self._update_type_tabs(selected_items)
        if owner is not None and datapoints_current and not selected_items.getProperty:
            # the tab stays in front while clicking through equipment
            self.tabs.setCurrentIndex(self.DATAPOINT_TAB)
        elif ifc_owner is not None and ifc_current:
            self.tabs.setCurrentIndex(self.IFC_TAB)

    def _update_type_tabs(self, selected_items: Selection):

        connectables = selected_items.getConnectable
        connections = selected_items.getConnection
        connection_points = selected_items.getConnectionPoint
        systems = selected_items.getSystem
        physical_spaces = selected_items.getPhysicalSpace
        domain_spaces = selected_items.getDomainSpace
        properties = selected_items.getProperty

        equipment = Selection([item for item in connectables if not isinstance(item, (DomainSpace, PhysicalSpace))])

        has_equipment = len(equipment) >= 1
        has_connections = len(connections) >= 1
        has_connection_points = len(connection_points) >= 1
        has_systems = len(systems) >= 1
        has_physical_spaces = len(physical_spaces) >= 1
        has_domain_spaces = len(domain_spaces) >= 1
        has_properties = len(properties) >= 1

        self.connectable_properties.update_properties(equipment)
        # self.tabs.setTabEnabled(0, has_equipment)
        self.tabs.setTabVisible(0, has_equipment)

        self.connection_point_properties.update_properties(connection_points)
        self.tabs.setTabVisible(1, has_connection_points)

        self.connection_properties.update_properties(connections)
        self.tabs.setTabVisible(2, has_connections)

        self.system_properties.update_properties(systems)
        self.tabs.setTabVisible(3, has_systems)

        self.physical_space_properties.update_properties(physical_spaces)
        self.tabs.setTabVisible(4, has_physical_spaces)

        self.domain_space_properties.update_properties(domain_spaces)
        self.tabs.setTabVisible(5, has_domain_spaces)

        self.property_properties.update_properties(properties)
        self.tabs.setTabVisible(6, has_properties)

        if has_properties:
            self.tabs.setCurrentIndex(6)
        elif has_domain_spaces:
            self.tabs.setCurrentIndex(5)
        elif has_equipment:
            self.tabs.setCurrentIndex(0)
        elif has_connection_points:
            self.tabs.setCurrentIndex(1)
        elif has_connections:
            self.tabs.setCurrentIndex(2)
        elif has_systems:
            self.tabs.setCurrentIndex(3)
        elif has_physical_spaces:
            self.tabs.setCurrentIndex(4)
        else:
            pass


# --- Quick fixes for validation findings ------------------------------------------------
