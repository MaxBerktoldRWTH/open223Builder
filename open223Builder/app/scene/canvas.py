"""
`Canvas`: QGraphicsView per tab (main page, further pages, equipment interior sheets).

Mouse/keyboard interaction, drag & drop, copy/paste, context menus.
"""
import dataclasses
import math

import rdflib
from PySide6.QtCore import QPointF, QRectF, QTimer, Qt
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QApplication, QDialog, QGraphicsItem, QGraphicsLineItem, QGraphicsView, QMenu

from open223Builder.app.dialogs.add_dialogs import AddDatapointDialog
from open223Builder.app.panels import bactwin_ui
from open223Builder.app.panels.points import POINT_MIME
from open223Builder.app.panels.spatial import ELEMENT_MIME, SPACE_MIME
from open223Builder.app.panels.templates import TEMPLATE_MIME
from open223Builder.app.scene import canvas_settings, layers, pages as pagesmod, relation_picker, relations
from open223Builder.app.scene.commands import (
    AddConnectionCommand, AddConnectionPointCommand, AddItemCommand, AddPropertyCommand,
    ChangeAttributeCommand, CommandHistory, CompoundCommand, CreateSystemCommand, MoveItemsCommand,
    MovePortCommand, RemoveItemCommand, RotateCommand, SetRoomCommand, SetVisibleCommand
)
from open223Builder.app.scene.diagram_scene import DiagramScene
from open223Builder.app.scene.items import (
    CanvasProperties, ConnectableItem, Connection, ConnectionPoint, DomainSpace, PhysicalSpace, Property,
    Selection, SystemItem, ZoneItem, shift_bends
)
from open223Builder.app.scene.pages import Page
from open223Builder.app.scene.proxies import ProxyConnection, ProxyItem, model_item
from open223Builder.app.scene.sheets import MapsToLink, port_text
from open223Builder.app.util import find_status_bar, popup, push_command_to_scene
from open223Builder.core.catalog import load_catalog
from open223Builder.core.library import NO_DOMAIN_STYLE, domain_default_media, domain_styles
from open223Builder.core.namespaces import S223, to_label
import logging

log = logging.getLogger(__name__)


class Canvas(QGraphicsView):

    def contextMenuEvent(self, event):
        if getattr(self, '_suppress_context_menu', False):     # right click ended a pick
            self._suppress_context_menu = False
            event.accept()
            return
        menu = QMenu(self)
        self.populate_context_menu(menu, self.mapToScene(event.pos()))
        while menu.actions() and menu.actions()[-1].isSeparator():
            menu.removeAction(menu.actions()[-1])
        if menu.actions():
            menu.exec(event.globalPos())
        else:
            super().contextMenuEvent(event)

    def populate_context_menu(self, menu: QMenu, click: QPointF):
        """Canvas context menu, always in the same section order (empty sections disappear):
        quick fixes · element · model · pages · clipboard · delete · template
        """
        selected = Selection(self.scene.selectedItems())
        window = self.window()
        equipment = Selection([item for item in selected.getConnectable
                               if not isinstance(item, (DomainSpace, PhysicalSpace))])
        physical_spaces = selected.getPhysicalSpace
        domain_spaces = selected.getDomainSpace
        connections = selected.getConnection

        # 1. quick fixes first: the most relevant entry when the element has findings
        if len(selected) == 1 and hasattr(window, 'quick_fixes_for_item'):
            fixes = window.quick_fixes_for_item(selected[0])
            if fixes:
                fix_menu = menu.addMenu("Quick Fixes (223P)")
                for label, fix in fixes:
                    fix_menu.addAction(label).triggered.connect(fix)
                menu.addSeparator()

        # 2. the element itself
        if equipment:
            rotate_action = menu.addAction("Rotate 90°")
            rotate_action.setShortcut("R")
            rotate_action.triggered.connect(self._rotate_selected_items_90)
        if len(selected) == 1 and isinstance(selected[0], DomainSpace):
            self._add_port_menu(menu, selected[0])
        if self.datapoint_target() is not None:
            menu.addAction("Add Datapoint…").triggered.connect(lambda: self.add_datapoint_to_selection(click))
        if connections:
            routing = menu.addMenu("Routing")
            routing.addAction("Orthogonal").triggered.connect(
                lambda: self._set_connection_routing(connections, Connection.ROUTING_ORTHOGONAL))
            routing.addAction("Straight Line").triggered.connect(
                lambda: self._set_connection_routing(connections, Connection.ROUTING_STRAIGHT))
            routing.addSeparator()
            routing.addAction("Reset Route").triggered.connect(lambda: self.reset_routes(connections))
        if len(selected) == 1 and isinstance(selected[0], PhysicalSpace):
            self._add_outline_menu(menu, selected[0], click)
        menu.addSeparator()

        # 3. model relations: grouping, composition, spaces
        group_text = self.group_action_text()
        if group_text:
            group_action = menu.addAction(group_text)
            group_action.setShortcut("Ctrl+G")
            group_action.triggered.connect(self.group_selection)
        if len(selected) == 1 and isinstance(selected[0], PhysicalSpace):
            room = selected[0]
            menu.addAction("Add Domain Spaces…").triggered.connect(lambda: self._add_domain_spaces_to_room(room))
        self._add_composition_menu(menu, selected, equipment, physical_spaces, domain_spaces)
        menu.addSeparator()

        # 4. pages
        self._add_pages_menu(menu)
        menu.addSeparator()

        # 5. clipboard
        if selected:
            copy_action = menu.addAction("Copy")
            copy_action.setShortcut("Ctrl+C")
            copy_action.triggered.connect(self._copy_selected_items)
        paste_action = menu.addAction("Paste")
        paste_action.setShortcut("Ctrl+V")
        paste_action.triggered.connect(lambda: self._paste_items())
        if self.sheet_owner is None and self.clipboard.get('items'):
            reference = menu.addAction("Paste as Reference")
            reference.setShortcut("Ctrl+Shift+V")
            reference.triggered.connect(self._paste_as_reference)
        select_all_action = menu.addAction("Select All")
        select_all_action.setShortcut("Ctrl+A")
        select_all_action.triggered.connect(self._select_all_items)
        menu.addSeparator()

        # 6. delete
        if selected:
            several_pages = self.sheet_owner is None and len(self.scene.pages.pages) > 1
            delete_action = menu.addAction("Delete from Page" if several_pages else "Delete")
            delete_action.setShortcut("Delete")
            delete_action.triggered.connect(self._delete_selected_items)
            model_delete = menu.addAction("Delete from Model")
            model_delete.setShortcut("Shift+Delete")
            model_delete.triggered.connect(lambda: self._delete_selected_items(True))
            menu.addSeparator()

        # 7. template
        if selected and hasattr(window, 'save_selection_as_template'):
            menu.addAction("Save Selection as Template…").triggered.connect(window.save_selection_as_template)

    # --- actions shared by the context menu and the main menus ---------------------------

    def group_action_text(self) -> str:
        """Ctrl+G groups DomainSpaces into a zone, equipment into a system ('' = nothing to group)."""
        connectables = Selection(self.scene.selectedItems()).getConnectable
        domain_spaces = [i for i in connectables if isinstance(i, DomainSpace)]
        if domain_spaces and len(domain_spaces) == len(connectables):
            return "Group as Zone"
        if any(not isinstance(i, (DomainSpace, PhysicalSpace)) for i in connectables):
            return "Group as System"
        return ""

    def group_selection(self):
        if not self.group_action_text():
            self._status("Select equipment (→ system) or domain spaces of one domain (→ zone) to group.")
            return
        self._create_system_from_selection()

    def reset_routes(self, connections=None):
        """Automatic route for the given (default: selected) connections and mapsTo lines."""
        if connections is None:
            selected = self.scene.selectedItems()
            connections = list(Selection(selected).getConnection) + \
                [i for i in selected if isinstance(i, MapsToLink)]
        connections = [c for c in connections if c.route_bends is not None]
        if connections:
            push_command_to_scene(self.scene, ChangeAttributeCommand(
                connections, 'route_bends', None, update_func=lambda c: c.update_path()))

    def set_selected_routing(self, routing):
        connections = Selection(self.scene.selectedItems()).getConnection
        if connections:
            self._set_connection_routing(connections, routing)
        else:
            self._status("Select one or more connections first.")

    def datapoint_target(self):
        """The one selected element that can own datapoints (equipment, DomainSpace, port, pipe/duct)."""
        targets = list(dict.fromkeys(
            model_item(i) for i in self.scene.selectedItems()
            if isinstance(model_item(i), (ConnectableItem, ConnectionPoint, Connection))
            and not isinstance(model_item(i), PhysicalSpace)))
        return targets[0] if len(targets) == 1 else None

    def add_datapoint_to_selection(self, scene_pos=None):
        target = self.datapoint_target()
        if target is None:
            self._status("Select one equipment, domain space, connection point or pipe/duct first.")
            return
        if isinstance(target, Connection):
            self.add_property_to_connection(target, scene_pos)
            return
        dialog = AddDatapointDialog(target, self)
        if dialog.exec() == QDialog.Accepted:
            self.command_history.push(AddPropertyCommand(target, dialog.get_property_data()))
            self._status("Added datapoint to " + relations.display_name(target))

    # --- DomainSpaces & zones -----------------------------------------------------------

    def _create_zone(self, domain_spaces):
        domains = {ds.domain for ds in domain_spaces}
        if len(domains) > 1:
            popup(window_title="Create Zone",
                  text="A zone groups DomainSpaces of one domain (s223:hasDomain).\n"
                       "Select DomainSpaces with the same domain.")
            return
        zone = ZoneItem(members=list(domain_spaces))
        rooms = {room.label for room in (relations.container_of(ds, self.scene) for ds in domain_spaces)
                 if room is not None}
        domain_name = domain_styles.get(zone.domain, NO_DOMAIN_STYLE)[1]
        zone.label = f"{domain_name} Zone" if len(rooms) != 1 else f"{rooms.pop()} {domain_name} Zone"
        if push_command_to_scene(self.scene, CreateSystemCommand(self.scene, zone)):
            self.scene.clearSelection()
            zone.setSelected(True)
            find_status_bar(self).showMessage(f"Created zone with {len(domain_spaces)} domain space(s)")

    def _add_domain_space_port(self, domain_space, type_uri, medium):
        side = {S223.InletConnectionPoint: 'l', S223.OutletConnectionPoint: 'r'}.get(type_uri, 'b')
        point = ConnectionPoint(connectable=domain_space, medium=medium, type_uri=type_uri,
                                position=domain_space.free_edge_position(side))
        push_command_to_scene(self.scene, AddConnectionPointCommand(connection_point=point))

    def _add_port_menu(self, menu, domain_space):
        port_menu = menu.addMenu("Add Port")
        default_medium = domain_default_media.get(domain_space.domain, S223['Fluid-Air'])
        media = [default_medium] + [m for m in (S223['Fluid-Air'], S223['Fluid-Water'], S223['EM-Light'],
                                                S223['Constituent-Electricity']) if m != default_medium]
        names = {
            S223.InletConnectionPoint: "Inlet (e.g. supply air)",
            S223.OutletConnectionPoint: "Outlet (e.g. return/exhaust air)",
            S223.BidirectionalConnectionPoint: "Bidirectional (e.g. radiator, luminaire)",
        }
        for index, medium in enumerate(media):
            if index == 1:
                port_menu.addSeparator()
            target = port_menu if index == 0 else port_menu.addMenu(to_label(medium).split('.', 1)[-1])
            for cp_type, text in names.items():
                label = f"{text} · {to_label(medium).split('.', 1)[-1]}" if index == 0 else text
                target.addAction(label).triggered.connect(
                    lambda _=False, t=cp_type, m=medium: self._add_domain_space_port(domain_space, t, m))

    def _add_domain_spaces_to_room(self, room):
        from open223Builder.app.panels.spatial import ask_domains, domain_spaces_command
        domains, zones = ask_domains(self, f"Add Domain Spaces to '{room.label}'")
        if not domains:
            return
        compound, created = domain_spaces_command(self.scene, [room], domains, room.pos())
        if push_command_to_scene(self.scene, compound):
            if zones:
                for ds in created:
                    self._create_zone([ds])
            self.scene.clearSelection()
            for ds in created:
                if ds.isVisible():
                    ds.setSelected(True)

    def _set_connection_routing(self, connections, routing):
        command = ChangeAttributeCommand(list(connections), 'routing', routing,
                                         update_func=lambda c: c.update_path())
        push_command_to_scene(self.scene, command)

    # --- composition (contains / encloses / location / sheets) ----------------------------

    def _status(self, text: str):
        bar = find_status_bar(self)
        if bar is not None:
            bar.showMessage(text, 5000)

    def _push_or_explain(self, command, reason: str, title: str) -> bool:
        if command is None:
            if reason:
                popup(window_title=title, text=reason)
            return False
        return bool(self.command_history.push(command))

    def _add_composition_menu(self, menu, selected, equipment, physical_spaces, domain_spaces):
        window = self.window()
        sheets = self.scene.sheets
        only_equipment = len(equipment) >= 1 and len(equipment) == len(selected)

        if len(equipment) == 1 and len(selected) == 1:
            menu.addSeparator()
            open_action = menu.addAction("Open Inside")
            open_action.setToolTip("Show and edit the equipment it contains (s223:contains)")
            open_action.triggered.connect(lambda: window.open_interior(equipment[0]))

        if only_equipment:
            here = {sheets.sheet_of(i) for i in equipment}
            if len(here) == 1:
                owner = next(iter(here))
                excluded = set(equipment)
                for item in equipment:
                    excluded.update(relations.ancestors(item, self.scene))
                candidates = [c for c in relations.equipment(self.scene)
                              if c not in excluded and sheets.sheet_of(c) is owner and c.isVisible()]
                if candidates:
                    into_menu = menu.addMenu("Move Into")
                    for candidate in sorted(candidates, key=relations.display_name)[:40]:
                        into_menu.addAction(relations.display_name(candidate)).triggered.connect(
                            lambda _=False, c=candidate: self._move_into(list(equipment), c))
                if owner is not None:
                    menu.addAction(f"Move Out of '{relations.display_name(owner)}'").triggered.connect(
                        lambda: self._move_out(list(equipment)))

        if len(physical_spaces) >= 2 and len(selected) == len(physical_spaces):
            container = physical_spaces[0]
            menu.addSeparator()
            menu.addAction(f"Set '{container.label}' to contain {len(physical_spaces) - 1} other space(s)") \
                .triggered.connect(lambda: self._set_spaces_container(physical_spaces[1:], container))
        elif len(physical_spaces) == 1 and domain_spaces and len(selected) == 1 + len(domain_spaces):
            container = physical_spaces[0]
            menu.addSeparator()
            menu.addAction(f"Set '{container.label}' to enclose {len(domain_spaces)} domain space(s)") \
                .triggered.connect(lambda: self._set_spaces_container(domain_spaces, container))

        spaces = [i for i in selected if isinstance(i, (PhysicalSpace, DomainSpace))]
        if spaces and len(spaces) == len(selected):
            menu.addSeparator()
            if hasattr(window, 'space_browser'):
                menu.addAction("Show in Space Tree").triggered.connect(
                    lambda: window.space_browser.select_items(spaces, focus=True))
            hideable = [i for i in spaces if not any(cp.connected_to for cp in getattr(i, 'connection_points', []))]
            if hideable:
                menu.addAction("Hide from Canvas (keep in model)").triggered.connect(
                    lambda: self.command_history.push(SetVisibleCommand(hideable, False)))

        links = [i for i in self.scene.selectedItems() if isinstance(i, MapsToLink)]
        if links:
            menu.addSeparator()
            menu.addAction("Reset Route").triggered.connect(lambda: self.reset_routes(links))
            menu.addAction("Remove mapsTo").triggered.connect(self._delete_selected_items)

        points = selected.getConnectionPoint
        if len(points) == 1 and len(selected) == 1 and points[0].maps_to is not None:
            menu.addSeparator()
            menu.addAction("Remove mapsTo").triggered.connect(lambda: points[0].map_to(None))

    def _set_spaces_container(self, items, container):
        command, reason = relations.set_container_command(items, container, self.scene)
        if self._push_or_explain(command, reason, "Containment"):
            self._status(f"'{relations.display_name(container)}' now contains {len(items)} element(s)")

    def _move_into(self, items, container):
        command, reason = relations.move_into_command(items, container, self.scene)
        if self._push_or_explain(command, reason, "Move Into"):
            self._status(f"Moved {len(items)} element(s) into '{relations.display_name(container)}'")
            window = self.window()
            if hasattr(window, 'open_interior'):
                window.open_interior(container, select=items)

    def _move_out(self, items):
        command, reason = relations.move_out_command(items, self.scene)
        if self._push_or_explain(command, reason, "Move Out"):
            self._status(f"Moved {len(items)} element(s) out")
            window = self.window()
            if hasattr(window, 'reveal_item'):
                window.reveal_item(items[0])

    def _point_target_at(self, view_pos):
        """Connection point, else pipe/duct, else equipment / domain space under the cursor (point drops)."""
        items = self.scene.items(self.mapToScene(view_pos))
        for item in items:
            if isinstance(item, ConnectionPoint):
                return item
        for item in items:
            if isinstance(item, Connection):
                return item
        for item in items:
            if isinstance(item, Property):
                continue
            if isinstance(item, ConnectableItem):
                return item
        return None

    def add_property_to_connection(self, connection, scene_pos=None):
        """AddDatapointDialog for a pipe/duct; the tag hangs at the clicked point of the route."""
        dialog = AddDatapointDialog(connection, self)
        if dialog.exec() != QDialog.Accepted:
            return
        data = dialog.get_property_data()
        if scene_pos is not None:
            data['anchor_t'] = connection.fraction_at(scene_pos)
        data['position_x'], data['position_y'] = 20, -20
        self.command_history.push(AddPropertyCommand(connection, data))
        self._status("Added datapoint to " + (connection.label or to_label(connection.type_uri)))

    def dropEvent(self, event):

        if event.mimeData().hasFormat(ELEMENT_MIME):
            # elements dragged from the space tree: show them on this page (proxies, app/scene/pages.py)
            event.setDropAction(Qt.CopyAction)
            event.accept()
            window = self.window()
            if self.sheet_owner is not None or not hasattr(window, 'space_browser'):
                return
            uris = event.mimeData().data(ELEMENT_MIME).data().decode().split("\n")
            add = bool(event.keyboardModifiers() & Qt.ControlModifier)
            message = window.space_browser.drop_on_page(uris, self.mapToScene(event.position().toPoint()), self.page,
                                                        self.room_at, add)
            if message:
                self._status(message)
            self.setFocus()
            return

        if event.mimeData().hasFormat(SPACE_MIME):
            # hidden spaces dragged from the space tree (spatial.SpaceBrowser.drop_on_canvas)
            event.setDropAction(Qt.CopyAction)
            event.accept()
            window = self.window()
            if self.sheet_owner is not None or not hasattr(window, 'space_browser'):
                return
            uris = event.mimeData().data(SPACE_MIME).data().decode().split("\n")
            add = bool(event.keyboardModifiers() & Qt.ControlModifier)
            message = window.space_browser.drop_on_canvas(uris, self.mapToScene(event.position().toPoint()), self.room_at, add)
            if message:
                self._status(message)
            self.setFocus()
            return

        if event.mimeData().hasFormat(POINT_MIME):
            uri = event.mimeData().data(POINT_MIME).data().decode()
            window = self.window()
            if hasattr(window, 'attach_point_to'):
                window.attach_point_to(uri, self._point_target_at(event.position().toPoint()), self.mapToScene(event.position().toPoint()))
            event.acceptProposedAction()
            return

        if event.mimeData().hasFormat(TEMPLATE_MIME):
            path = event.mimeData().data(TEMPLATE_MIME).data().decode()
            window = self.window()
            if hasattr(window, 'insert_template'):
                window.insert_template(path, self.mapToScene(event.position().toPoint()), into=self.sheet_owner)
            event.acceptProposedAction()
            return

        if event.mimeData().hasFormat("application/type_uri"):
            type_uri_str = event.mimeData().data("application/type_uri").data().decode()
            type_uri = rdflib.URIRef(type_uri_str)

            pos = self.mapToScene(event.position().toPoint())

            catalog = load_catalog()
            is_space = type_uri in (S223.PhysicalSpace, S223.DomainSpace) or \
                catalog.is_a(type_uri, 'PhysicalSpace') or catalog.is_a(type_uri, 'DomainSpace')
            if self.sheet_owner is not None and is_space:
                self._status("Spaces cannot be inside equipment. Add them on the main diagram or in the space tree.")
                event.ignore()
                return
            if type_uri == S223.PhysicalSpace or catalog.is_a(type_uri, 'PhysicalSpace'):
                item = PhysicalSpace(type_uri=type_uri)
            elif type_uri == S223.DomainSpace or catalog.is_a(type_uri, 'DomainSpace'):
                item = DomainSpace()
            else:
                item = ConnectableItem(type_uri=type_uri)
                item.load_default_connection_points()

            item.setPos(pos.x(), pos.y())
            compound = CompoundCommand("Add Item")
            compound.add_command(AddItemCommand(self.scene, item))
            if isinstance(item, DomainSpace):
                room = self.room_at(item.sceneBoundingRect().center(), exclude=item)
                if room is not None:
                    compound.add_command(SetRoomCommand(item, room))
            if self.sheet_owner is not None:
                compound.add_command(relations.SetContainerCommand(item, self.sheet_owner, self.scene))
            self.command_history.push(compound)

            self.scene.clearSelection()
            item.setSelected(True)

            if type(item) is ConnectableItem:      # equipment (not spaces): offer BACtwin datapoints
                bactwin_ui.on_equipment_dropped(self, item, on_choose=self._show_bactwin_section)

            event.acceptProposedAction()

    def _show_bactwin_section(self, item):
        """'Choose…' in the drop hint: select the item and bring the BACtwin Datapoints tab to front."""
        self.scene.clearSelection()
        item.setSelected(True)
        window = self.window()
        dock = getattr(window, 'bactwin_dock', None)
        if dock is not None:
            dock.show()
            dock.raise_()
            window.bactwin_panel.section.setFocus()

    def _add_outline_menu(self, menu, room: PhysicalSpace, scene_pos: QPointF):
        """Room outline entries: convert to polygon / reset to rectangle, add / remove a vertex."""
        def push(cmd):
            if cmd is not None:
                push_command_to_scene(self.scene, cmd)
        if not room.outline:
            menu.addAction("Edit Outline as Polygon").triggered.connect(
                lambda: push(room.convert_to_polygon_command()))
            return
        local = room.mapFromScene(scene_pos)
        vertex = room.vertex_at(local)
        if vertex >= 0:
            action = menu.addAction("Remove Vertex")
            action.setEnabled(len(room.outline) > 3)
            action.triggered.connect(lambda: push(room.remove_vertex_command(vertex)))
        else:
            edge = room.edge_at(local)
            if edge >= 0:
                menu.addAction("Add Vertex Here").triggered.connect(
                    lambda: push(room.insert_vertex_command(scene_pos, edge)))
        menu.addAction("Reset Outline to Rectangle").triggered.connect(
            lambda: push(room.reset_to_rectangle_command()))

    def room_at(self, scene_pos: QPointF, exclude=None):
        """Top-most PhysicalSpace at a scene position (rooms nested in rooms win)."""
        for item in self.scene.items(scene_pos):
            if isinstance(item, PhysicalSpace) and item is not exclude and item.isVisible():
                return item
            home = getattr(item, 'proxy_home', None)    # a room drawn on a further page
            if isinstance(home, PhysicalSpace) and home is not exclude and item.isVisible():
                return home
        return None

    def __init__(self, property_panel, scene: 'DiagramScene' = None, sheet_owner=None, page=None):
        """
        scene=None: the main canvas, which creates the scene and the undo history.
        scene + sheet_owner: an interior view of the same scene showing only sheet_owner's sheet.
        scene + page: a further diagram page (app/scene/pages.py) of the same scene.
        """
        super().__init__()
        self.sheet_owner = sheet_owner

        if scene is None:
            self.scene = DiagramScene(self)
            self.command_history = CommandHistory()
            self.scene.command_history = self.command_history
        else:
            self.scene = scene
            self.command_history = scene.command_history
        self.setScene(self.scene)

        self.setRenderHint(QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setAcceptDrops(True)

        self.property_panel = property_panel
        self.scene.selectionChanged.connect(self._handle_selection_changed)

        self.update_timer = QTimer(self)
        self.update_timer.setInterval(100)
        self.update_timer.setSingleShot(True)
        self.update_timer.timeout.connect(self._update_property_panel)
        self.update_timer.start()

        self.page = None
        if sheet_owner is None:
            self.page = page if page is not None else self.scene.pages.main
        if sheet_owner is not None:
            self.scene.sheets.rect(sheet_owner)         # allocate first, so refresh() measures it
            self.scene.sheets.refresh(self.scene)
            self.setSceneRect(self.scene.sheets.paper(sheet_owner))
        elif self.page.is_main:
            self._draw_grid()
        else:
            self.setSceneRect(self.page.rect())

    # one clipboard for all canvases (main diagram and interior views)
    _clipboard = {'items': [], 'connections': []}

    @property
    def clipboard(self):
        return Canvas._clipboard

    @clipboard.setter
    def clipboard(self, value):
        Canvas._clipboard = value

    def toggle_grid(self, enable: bool):
        """Toolbar 'Toggle Grid': shows the grid and snaps to it (both separately in Canvas Settings)."""
        CanvasProperties.enable_grid = enable
        CanvasProperties.show_grid = enable
        self.scene.update()

    def _draw_grid(self):
        """Apply the scene's canvas size (grid and frame are painted in DiagramScene.drawBackground)."""
        canvas_settings.apply_canvas(self.scene, self.scene.canvas_width, self.scene.canvas_height)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and relation_picker.active_pick(self.scene) is not None:
            relation_picker.cancel_pick(self.scene)
            event.accept()
            return
        if event.key() in self._ARROW_KEYS and self._nudge_selection(event):
            event.accept()
            return
        if event.key() == Qt.Key_Z and event.modifiers() == Qt.ControlModifier:
            success = self.command_history.undo()
            if success:
                self.update()
                find_status_bar(self).showMessage("Undo")

        elif event.key() == Qt.Key_Y and event.modifiers() == Qt.ControlModifier:
            success = self.command_history.redo()
            if success:
                self.update()
                find_status_bar(self).showMessage("Redo")
        elif event.key() == Qt.Key_A and event.modifiers() == Qt.ControlModifier:
            self._select_all_items()
        elif event.key() == Qt.Key_R and event.modifiers() == Qt.NoModifier:
            self._rotate_selected_items_90()
        elif event.key() == Qt.Key_C and event.modifiers() == Qt.ControlModifier:
            self._copy_selected_items()
        elif event.key() == Qt.Key_V and event.modifiers() == (Qt.ControlModifier | Qt.ShiftModifier):
            self._paste_as_reference()
        elif event.key() == Qt.Key_V and event.modifiers() == Qt.ControlModifier:
            self._paste_items()
        elif event.key() == Qt.Key_Delete and event.modifiers() & Qt.ShiftModifier:
            self._delete_selected_items(from_model=True)
        elif event.key() == Qt.Key_Delete:
            self._delete_selected_items()
        elif event.key() == Qt.Key_P and event.modifiers() == Qt.ControlModifier:
            log.debug("%s", [item for item in self.scene.items() if
                   isinstance(item, (ConnectableItem, Connection, ConnectionPoint))])
        else:
            super().keyPressEvent(event)

    # --- arrow keys move the selection --------------------------------------------------------

    _ARROW_KEYS = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}

    @staticmethod
    def nudge_step(shift: bool = False) -> float:
        """One arrow-key step: a grid cell while snapping is on, else 1 px; Shift = 5 steps."""
        step = CanvasProperties.grid_size if CanvasProperties.enable_grid and CanvasProperties.grid_size > 0 else 1
        return step * (5 if shift else 1)

    def _nudge_selection(self, event) -> bool:
        """Arrow key: move the selected items (rooms carry their content, like a drag). Presses
        until the key is released – also a held key – become one undo step via _finish_move."""
        if event.modifiers() & ~(Qt.ShiftModifier | Qt.KeypadModifier):
            return False
        if QApplication.mouseButtons() != Qt.NoButton or getattr(self, '_port_drag', None) is not None:
            return False
        if relation_picker.active_pick(self.scene) is not None:
            return False
        if not getattr(self, '_key_moving', False):
            selected = self.scene.selectedItems()
            start = {item: QPointF(item.pos()) for item in selected
                     if item.flags() & QGraphicsItem.ItemIsMovable and not isinstance(item, Property)}
            if not start:
                return False
            self._move_start = start
            self._carried = self._items_carried_by_rooms(start)
            self._drag_connections = self._attached_connections(list(start) + list(self._carried))
            self._drag_bends = self._bends_moving_with({**start, **self._carried})
            self._key_delta = QPointF(0, 0)
            self._key_moving = True
        dx, dy = self._ARROW_KEYS[event.key()]
        step = self.nudge_step(bool(event.modifiers() & Qt.ShiftModifier))
        self._key_delta += QPointF(dx * step, dy * step)
        for item, pos in self._move_start.items():
            item.setPos(pos + self._key_delta)          # snapping (itemChange) applies as for a drag
        for item, pos in self._carried.items():
            item.setPos(pos + self._key_delta)
        start = {**self._move_start, **self._carried}
        before = QPointF(next(iter(self._move_start)).pos())
        self._keep_on_sheet(start)
        self._key_delta += next(iter(self._move_start)).pos() - before   # pushed back: don't drift on
        self._shift_drag_bends(start)
        for conn in self._drag_connections:
            if conn.scene() is self.scene:
                conn.update_path()
        return True

    def _finish_key_move(self):
        if getattr(self, '_key_moving', False):
            self._key_moving = False
            self._finish_move()

    def keyReleaseEvent(self, event):
        if event.key() in self._ARROW_KEYS and not event.isAutoRepeat() and getattr(self, '_key_moving', False):
            self._finish_key_move()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        self._finish_key_move()
        super().focusOutEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(ELEMENT_MIME):
            if self.sheet_owner is None:
                event.acceptProposedAction()
            else:
                self._status("Elements are shown on pages, not inside equipment. Drop them on a page tab.")
                event.ignore()
            return
        if event.mimeData().hasFormat("application/type_uri") or event.mimeData().hasFormat(TEMPLATE_MIME) \
                or event.mimeData().hasFormat(POINT_MIME):
            event.acceptProposedAction()
        elif event.mimeData().hasFormat(SPACE_MIME):
            if self.sheet_owner is None:
                event.acceptProposedAction()
            else:
                self._status("Spaces cannot be inside equipment. Drop them on the main diagram.")
                event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(ELEMENT_MIME) or event.mimeData().hasFormat(SPACE_MIME):
            if self.sheet_owner is None:
                event.acceptProposedAction()
            else:
                event.ignore()
            return
        if event.mimeData().hasFormat(POINT_MIME):
            # only over something a point can be attached to
            if self._point_target_at(event.position().toPoint()) is not None:
                event.acceptProposedAction()
            else:
                event.ignore()
            return
        if event.mimeData().hasFormat("application/type_uri") or event.mimeData().hasFormat(TEMPLATE_MIME):
            event.acceptProposedAction()

    # --- Middle mouse button pans the canvas ---------------------------------------

    # --- pick mode (relation_picker): click a target for hasObservationLocation / hasPhysicalLocation ---

    def _pick_tolerance(self) -> float:
        scale = self.transform().m11() or 1.0
        return relation_picker.PICK_TOLERANCE / scale

    def _pick_press(self, event) -> bool:
        mode = relation_picker.active_pick(self.scene)
        if mode is None or event.button() == Qt.MiddleButton:
            return False
        if event.button() == Qt.LeftButton:
            mode.click(self.mapToScene(event.position().toPoint()), self._pick_tolerance())
        else:
            mode.cancel()
            self._suppress_context_menu = True
        self._pick_swallow_release = True
        event.accept()
        return True

    def mousePressEvent(self, event):
        self._finish_key_move()
        if self._pick_press(event):
            return
        if event.button() == Qt.MiddleButton:
            self._pan_start = event.position().toPoint()
            self.viewport().setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        if event.button() == Qt.LeftButton and self.sheet_owner is not None and self._start_port_drag(event):
            return
        if event.button() == Qt.LeftButton and self.sheet_owner is None:
            hit = self.scene.pages.stub_at(self.mapToScene(event.position().toPoint()))
            if hit is not None and hasattr(self.window(), 'reveal_item'):
                self.window().reveal_item(hit[0], avoid_page=hit[1])
                event.accept()
                return
        super().mousePressEvent(event)
        # Remember where the selected items were, so a drag becomes one undoable command
        self._move_start = {}
        self._carried = {}
        if event.button() == Qt.LeftButton:
            selected = self.scene.selectedItems()
            if not any(getattr(item, 'resizing', False) for item in selected):
                self._move_start = {
                    item: QPointF(item.pos()) for item in selected
                    if item.flags() & QGraphicsItem.ItemIsMovable and not isinstance(item, Property)
                }
                self._carried = self._items_carried_by_rooms(self._move_start)
        self._drag_connections = self._attached_connections(list(self._move_start) + list(self._carried))
        self._drag_bends = self._bends_moving_with({**self._move_start, **self._carried})

    def _bends_moving_with(self, start: dict) -> dict:
        """Manually routed connections whose both ends are moved: {connection: (bends, source, target)}.
        Bends are scene coordinates, so they have to move along with the items."""
        found = {}
        for conn in self._attached_connections(list(start)):
            if not isinstance(conn, Connection) or conn.route_bends is None:
                continue
            a, b = conn.source.connectable, conn.target.connectable
            if a in start and b in start:
                found[conn] = (conn.route_bends, a, b)
        return found

    @staticmethod
    def _common_delta(a, b, start):
        """Delta both ends were moved by, or None when they moved differently."""
        da, db = a.pos() - start[a], b.pos() - start[b]
        if abs(da.x() - db.x()) < 0.5 and abs(da.y() - db.y()) < 0.5:
            return da
        return None

    def _shift_drag_bends(self, start: dict):
        """During a drag: manual routes between moved items follow them."""
        for conn, (bends, a, b) in getattr(self, '_drag_bends', {}).items():
            delta = self._common_delta(a, b, start)
            conn.route_bends = bends if delta is None else shift_bends(bends, delta.x(), delta.y())

    def _keep_on_sheet(self, start: dict):
        """Interior view: items dragged past the sheet's band would vanish from every view – push back."""
        if self.sheet_owner is None or not start:
            return
        box = QRectF()
        for item in start:
            box = box.united(item.sceneBoundingRect())
        shift = self.scene.sheets.clamp_delta(self.sheet_owner, box)
        if shift:
            grid = CanvasProperties.grid_size or 1
            shift = math.ceil(shift / grid) * grid if shift > 0 else math.floor(shift / grid) * grid
            for item in start:
                item.setPos(item.pos() + QPointF(0, shift))

    @staticmethod
    def _attached_connections(items) -> list:
        """Connections ending at the given items (proxies: at their home element). Only these
        need a new route while the items are dragged – not every connection of the model."""
        found = {}
        for item in items:
            element = model_item(item)
            for cp in getattr(element, 'connection_points', ()):
                conn = cp.connected_to
                if conn is not None:
                    found[id(conn)] = conn
        return list(found.values())

    def _items_carried_by_rooms(self, moving) -> dict:
        """
        Rooms behave like frames: items drawn completely inside a dragged PhysicalSpace move along.
        This is only layout; the 223P relations are not changed by it.
        """
        rooms = [i for i in moving if isinstance(i, PhysicalSpace) or
                 isinstance(getattr(i, 'proxy_home', None), PhysicalSpace)]
        if not rooms:
            return {}
        carried = {}
        for item in self.scene.items():
            if item in moving or item.parentItem() is not None or not item.isVisible():
                continue
            if not isinstance(item, (ConnectableItem, PhysicalSpace, ProxyItem)):
                continue
            box = item.sceneBoundingRect()
            if any(room.contains_scene_rect(box) if isinstance(room, PhysicalSpace)
                   else room.sceneBoundingRect().contains(box) for room in rooms):
                carried[item] = QPointF(item.pos())
        return carried

    def mouseMoveEvent(self, event):
        if getattr(self, '_pan_start', None) is not None:
            delta = event.position().toPoint() - self._pan_start
            self._pan_start = event.position().toPoint()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            event.accept()
            return
        mode = relation_picker.active_pick(self.scene)
        if mode is not None:
            mode.hover(self.mapToScene(event.position().toPoint()), self._pick_tolerance())
            event.accept()
            return
        if getattr(self, '_port_drag', None) is not None:
            self._update_port_drag(self.mapToScene(event.position().toPoint()))
            event.accept()
            return
        super().mouseMoveEvent(event)
        if event.buttons() & Qt.LeftButton:
            carried = getattr(self, '_carried', None)
            if carried:
                room = next(i for i in self._move_start if isinstance(i, PhysicalSpace) or
                            isinstance(getattr(i, 'proxy_home', None), PhysicalSpace))
                delta = room.pos() - self._move_start[room]
                for item, start in carried.items():
                    item.setPos(start + delta)
            start = {**(getattr(self, '_move_start', None) or {}), **(carried or {})}
            self._keep_on_sheet(start)
            self._shift_drag_bends(start)
            for conn in getattr(self, '_drag_connections', ()):
                if conn.scene() is self.scene:
                    conn.update_path()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MiddleButton and getattr(self, '_pan_start', None) is not None:
            self._pan_start = None
            self.viewport().unsetCursor()
            mode = relation_picker.active_pick(self.scene)
            if mode is not None:
                mode.hover(self.mapToScene(event.position().toPoint()), self._pick_tolerance())
            event.accept()
            return
        if getattr(self, '_pick_swallow_release', False):
            self._pick_swallow_release = False
            event.accept()
            return
        if event.button() == Qt.LeftButton and getattr(self, '_port_drag', None) is not None:
            self._finish_port_drag(self.mapToScene(event.position().toPoint()))
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton:
            self._finish_move()

    def mouseDoubleClickEvent(self, event):
        """Double-click on equipment opens its inside (drill-down into s223:contains)."""
        if relation_picker.active_pick(self.scene) is not None:
            event.accept()
            return
        if event.button() == Qt.LeftButton:
            item = self.itemAt(event.position().toPoint())
            while item is not None and not isinstance(item, (ConnectableItem, Connection, ProxyItem)):
                item = item.parentItem()
            item = model_item(item)
            if relations.is_equipment(item) and hasattr(self.window(), 'open_interior'):
                self.window().open_interior(item)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    # --- ports on an interior sheet: drag port -> inner connection point = s223:mapsTo ----------

    def _start_port_drag(self, event) -> bool:
        scene_pos = self.mapToScene(event.position().toPoint())
        owner, port = self.scene.sheets.port_at(scene_pos)
        if port is None or owner is not self.sheet_owner:
            return False
        if event.modifiers() & Qt.ShiftModifier:
            # Shift+drag a port on the frame: move it along the frame (= the container's port)
            self._port_drag = (port, None, (port.relative_x, port.relative_y))
            self.viewport().setCursor(Qt.SizeAllCursor)
            event.accept()
            return True
        start = self.scene.sheets.port_point(port)
        line = QGraphicsLineItem(start.x(), start.y(), scene_pos.x(), scene_pos.y())
        line.setPen(QPen(Qt.black, 2, Qt.DashLine))
        self.scene.addItem(line)
        self._port_drag = (port, line, None)
        event.accept()
        return True

    def _update_port_drag(self, scene_pos):
        port, line, _ = self._port_drag
        if line is None:
            port.set_relative_position(*self.scene.sheets.frame_position(self.sheet_owner, scene_pos))
            return
        start = self.scene.sheets.port_point(port)
        line.setLine(start.x(), start.y(), scene_pos.x(), scene_pos.y())

    def _finish_port_drag(self, scene_pos):
        port, line, old = self._port_drag
        self._port_drag = None
        if line is None:
            self.viewport().unsetCursor()
            new = (port.relative_x, port.relative_y)
            if new != old:
                self.command_history.push(MovePortCommand(port, new, old))
                self._status(f"Moved port '{port_text(port)}' of {relations.display_name(port.connectable)}")
            return
        self.scene.removeItem(line)
        for item in self.scene.items(scene_pos):
            if isinstance(item, ConnectionPoint) and item.connectable is not port.connectable:
                if not item.can_map_to(port):
                    self._status("mapsTo needs the same kind of connection point (inlet/outlet/bidirectional) "
                                 "and a compatible medium.")
                elif item.map_to(port):
                    self._status(f"{relations.display_name(item.connectable)} mapsTo port of "
                                 f"{relations.display_name(port.connectable)}")
                return

    def _finish_move(self):
        direct = dict(getattr(self, '_move_start', None) or {})
        start = dict(direct)
        start.update(getattr(self, '_carried', None) or {})
        drag_bends = getattr(self, '_drag_bends', None) or {}
        self._move_start = {}
        self._carried = {}
        self._drag_connections = []
        self._drag_bends = {}
        moved = [item for item, pos in start.items() if item.scene() is self.scene and item.pos() != pos]
        for conn, (bends, _, _) in drag_bends.items():
            conn.route_bends = bends            # the command below applies the shifted bends (undoable)
        if not moved:
            return

        compound = CompoundCommand("Move")
        compound.add_command(MoveItemsCommand(moved, [start[i] for i in moved], [QPointF(i.pos()) for i in moved]))
        # manual routes between moved items move with them (bends are scene coordinates)
        for conn, (bends, a, b) in drag_bends.items():
            delta = self._common_delta(a, b, start)
            if conn.scene() is self.scene and delta is not None and (delta.x() or delta.y()):
                compound.add_command(ChangeAttributeCommand(
                    [conn], 'route_bends', shift_bends(bends, delta.x(), delta.y()),
                    update_func=lambda c: c.update_path()))

        # A DomainSpace dropped onto a room becomes enclosed by it. Dropping it elsewhere keeps its room:
        # where a space is drawn is layout, the room is a model relation (see the space tree).
        for item in moved:
            if isinstance(item, DomainSpace) and item in direct:
                room = self.room_at(item.sceneBoundingRect().center(), exclude=item)
                if room is not None and room not in relations.enclosing_rooms(item, self.scene):
                    # SetContainerCommand restores *all* previous rooms on undo (SetRoomCommand only one)
                    compound.add_command(relations.SetContainerCommand(item, room, self.scene))

        self.command_history.push(compound)     # the history refresh re-routes the connections (pages.refresh)

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            zoom_factor = 1.1
            if event.angleDelta().y() > 0:
                self.scale(zoom_factor, zoom_factor)
            else:
                self.scale(1.0 / zoom_factor, 1.0 / zoom_factor)
            event.accept()
        else:
            super().wheelEvent(event)

    def _handle_selection_changed(self):
        # All canvases share one scene: only the visible one refreshes the property panel,
        # otherwise every open tab would rebuild it once per selection change.
        window = self.window()
        if hasattr(window, 'current_canvas') and window.current_canvas() is not self:
            return
        self.update_timer.start()

    def _update_property_panel(self):
        window = self.window()
        if hasattr(window, 'panel_selection'):
            window.panel_selection_changed()
        else:
            self.property_panel.update_properties(Selection(self.scene.selectedItems()))

    def _find_connection_point_index(self, cp):
        for i, item_data in enumerate(self.clipboard['items']):
            if hasattr(cp, 'connectable') and cp.connectable == item_data.get('original'):
                for j, cp_data in enumerate(item_data['connection_points']):
                    if cp_data.get('original') == cp:
                        return (i, j)
        return None

    def _create_system_from_selection(self):
        selection = Selection(self.scene.selectedItems())
        selected_connectable = selection.getConnectable

        domain_spaces = [i for i in selected_connectable if isinstance(i, DomainSpace)]
        if domain_spaces and len(domain_spaces) == len(selected_connectable):
            self._create_zone(domain_spaces)
            return
        selected_connectable = Selection([i for i in selected_connectable if not isinstance(i, DomainSpace)])

        try:
            system = SystemItem(members=selected_connectable)
        except ValueError as e:
            popup(text=str(e), window_title="Error")
            return

        command = CreateSystemCommand(self.scene, system)
        push_command_to_scene(self.scene, command)

    def _delete_selected_items(self, from_model: bool = False):
        """
        Delete. On pages (app/scene/pages.py): an element shown on further pages is only removed from this
        page (proxies; a canvas item hands over to one of its proxies). from_model=True (Shift+Delete,
        'Delete from Model'): the element is deleted with all its drawings.
        """
        selected_items = self.scene.selectedItems()

        if not selected_items:
            return
        proxy_connections = [i for i in selected_items if isinstance(i, ProxyConnection)]
        if proxy_connections:
            # a connection drawn on a further page: hide it there (or delete the connection itself)
            selected_items = [i for i in selected_items if not isinstance(i, ProxyConnection)]
            if from_model:
                selected_items += [p.proxy_home for p in proxy_connections if p.proxy_home not in selected_items]
            else:
                compound = CompoundCommand("Hide Connection on Page")
                for proxy in proxy_connections:
                    compound.add_command(pagesmod.ConnectionHiddenOnPageCommand(
                        self.scene.pages, proxy.proxy_home, proxy.page, True))
                self.command_history.push(compound)
                self._status(f"Hidden {len(proxy_connections)} connection(s) on this page")
                if not selected_items:
                    return
        if from_model:
            selected_items = list(dict.fromkeys(model_item(i) if isinstance(i, ProxyItem) else i
                                                for i in selected_items))
        else:
            command, rest = pagesmod.remove_from_page_command(self.scene, selected_items)
            if command is not None:
                self.command_history.push(command)
                self._status("Removed from this page (still in the model and on its other pages)")
            selected_items = [i for i in rest if i.scene() is self.scene]
            if not selected_items:
                return
        links = [i for i in selected_items if isinstance(i, MapsToLink)]
        selected_items = [i for i in selected_items if not isinstance(i, MapsToLink)]
        # deleting a container deletes what is drawn inside it, too (also when mapsTo lines are selected)
        extra = []
        for item in selected_items:
            if relations.is_equipment(item):
                extra += [i for i in relations.interior_items(item, self.scene) if i not in selected_items]
        selected_items = list(selected_items) + list(dict.fromkeys(extra))
        if links:
            # a mapsTo line is a relation, not an element: deleting it clears cp.maps_to
            unmap = ChangeAttributeCommand([l.cp for l in links], 'maps_to', None,
                                           update_func=lambda cp: self.scene.update())
            if not selected_items:
                self.command_history.push(unmap)
                self._status(f"Removed {len(links)} mapsTo relation(s)")
                return
            compound = CompoundCommand("Delete")
            compound.add_command(unmap)
            compound.add_command(RemoveItemCommand(self.scene, Selection(selected_items)))
            self.command_history.push(compound)
            self.update()
            return

        command = RemoveItemCommand(self.scene, Selection(selected_items))
        self.command_history.push(command)
        self.update()

    def _copy_selected_items(self):
        # proxies stand for their elements (paste creates new elements; Ctrl+Shift+V shows the same ones)
        selected_items = list(dict.fromkeys(model_item(i) if isinstance(i, ProxyItem) else i
                                            for i in self.scene.selectedItems()))
        # interiors come along: equipment drawn on the sheet of copied equipment, and their connections
        sheets = self.scene.sheets
        interior = []
        for item in list(selected_items):
            if relations.is_equipment(item):
                interior += [d for d in relations.descendants(item, self.scene)
                             if relations.is_equipment(d) and d not in selected_items
                             and sheets.sheet_of(d) is relations.container_of(d, self.scene)]
        interior = list(dict.fromkeys(interior))
        if interior:
            inside, _ = relations._connections_of(interior)
            selected_items += interior + [c for c in inside if c not in selected_items]
        copied = set(selected_items)
        self.clipboard = {'items': [], 'connections': []}

        original_item_to_clipboard_index = {}

        original_cp_to_clipboard_index = {}

        original_prop_to_clipboard_info = {}

        clipboard_item_index = 0

        for item in selected_items:
            item_data = None
            is_copyable_item = False

            if isinstance(item, ConnectableItem):

                current_item_clipboard_idx = clipboard_item_index

                item_data = {
                    'type': 'ConnectableItem', 'type_uri': item.type_uri,
                    'pos_x': item.x(), 'pos_y': item.y(), 'rotation': item.rotation(),
                    'label': item.label, 'comment': item.comment, 'role': item.role,
                    'extra_roles': list(getattr(item, 'extra_roles', [])),
                    'connection_points': [], 'properties': [],
                    'original': item
                }
                if isinstance(item, DomainSpace):
                    item_data['width'] = item.width
                    item_data['height'] = item.height
                    item_data['domain'] = getattr(item, 'domain', None)

                for j, cp in enumerate(item.connection_points):
                    cp_data = {
                        'medium': cp.medium, 'type_uri': cp.type_uri,
                        'relative_x': cp.relative_x, 'relative_y': cp.relative_y,
                        'label': cp.label, 'comment': cp.comment, 'role': cp.role, 'original': cp,
                        'extra_roles': list(cp.extra_roles),
                        'properties': []
                    }

                    original_cp_to_clipboard_index[cp] = (current_item_clipboard_idx, j)

                    for p_idx, prop in enumerate(cp.properties):
                        prop_data_copy = self._copy_property_data(prop)
                        cp_data['properties'].append(prop_data_copy)
                        original_prop_to_clipboard_info[prop] = {
                            'parent_type': 'cp',
                            'parent_idx': (current_item_clipboard_idx, j),
                            'prop_idx': p_idx
                        }
                    item_data['connection_points'].append(cp_data)

                for p_idx, prop in enumerate(item.properties):
                    prop_data_copy = self._copy_property_data(prop)
                    item_data['properties'].append(prop_data_copy)
                    original_prop_to_clipboard_info[prop] = {
                        'parent_type': 'connectable',
                        'parent_idx': current_item_clipboard_idx,
                        'prop_idx': p_idx
                    }

                is_copyable_item = True

            elif isinstance(item, PhysicalSpace):

                current_item_clipboard_idx = clipboard_item_index

                item_data = {
                    'type': 'PhysicalSpace', 'type_uri': item.type_uri,
                    'pos_x': item.x(), 'pos_y': item.y(),
                    'width': item.width, 'height': item.height,
                    'outline': list(item.outline) if item.outline else None,
                    'label': item.label, 'comment': item.comment,
                    # quantities are copied, the IFC reference is not (a copy is no IFC entity)
                    'quantities': [q.copy() for q in item.quantities],
                    'original': item
                }
                is_copyable_item = True

            if is_copyable_item and item_data:
                # composition / location (restored among the pasted items, see _paste_relations)
                item_data['containers'] = relations.containers_of(item, self.scene)
                item_data['location'] = getattr(item, 'physical_location_uri', None)
                container = relations.container_of(item, self.scene)
                item_data['sheet_of'] = container if container in copied and sheets.sheet_of(item) is container \
                    else None
                original_item_to_clipboard_index[item] = clipboard_item_index
                self.clipboard['items'].append(item_data)
                clipboard_item_index += 1

        for item in selected_items:
            if isinstance(item, Connection):
                source_cp = item.source
                target_cp = item.target

                if source_cp in original_cp_to_clipboard_index and target_cp in original_cp_to_clipboard_index:
                    connection_data = {
                        'type': 'Connection',

                        'source_index': original_cp_to_clipboard_index[source_cp],
                        'target_index': original_cp_to_clipboard_index[target_cp],
                        'type_uri': item.type_uri,
                        'label': item.label, 'comment': item.comment, 'role': item.role,
                        'extra_roles': list(item.extra_roles),
                        'routing': item.routing, 'route_bends': item.route_bends,
                        'properties': [self._copy_property_data(p) for p in item.properties],
                        'original': item,
                    }
                    self.clipboard['connections'].append(connection_data)

        if self.clipboard['items']:
            copied_items_count = len(self.clipboard['items'])
            copied_connections_count = len(self.clipboard['connections'])
            msg = f"Copied {copied_items_count} item(s)"
            if copied_connections_count > 0:
                msg += f" and {copied_connections_count} connection(s)"
            msg += "..."
            find_status_bar(self).showMessage(msg)
        else:
            find_status_bar(self).showMessage("Nothing copyable selected")

    def _copy_property_data(self, prop: Property) -> dict:
        pos = prop.pos()
        if isinstance(prop.parent_item, Connection):
            pos = prop.parent_item.property_offset(prop)
        return {
            'property_type': prop.property_type, 'identifier': prop.identifier,
            'position_x': pos.x(),
            'position_y': pos.y(),
            'anchor_t': prop.anchor_t,
            'label': prop.label, 'comment': prop.comment, 'aspect': prop.aspect,
            'extra_aspects': list(getattr(prop, 'extra_aspects', None) or []),
            'enumeration_kind': getattr(prop, 'enumeration_kind', None),
            'role': getattr(prop, 'role', None),        # only set on properties read from a file
            'extra_roles': list(getattr(prop, 'extra_roles', None) or []),
            # own reference node for the copy (a shared node would merge two datapoints' references)
            'external_reference': dataclasses.replace(prop.external_reference, node=None)
            if prop.external_reference is not None else None,
            'brick_class': prop.brick_class,
            'internal_reference': prop.internal_reference, 'delta_quantity': prop.delta_quantity,
            'value': prop.value,
            'medium': prop.medium,
            'unit': prop.unit,
            'quantity_kind': prop.quantity_kind,
            'template_ref': getattr(prop, 'template_ref', ""),
            'original': prop
        }

    def _paste_items(self):
        if not self.clipboard['items']:
            find_status_bar(self).showMessage("Clipboard is empty")
            return

        self.scene.clearSelection()
        paste_offset = CanvasProperties.grid_size
        # Items copied on another sheet (e.g. inside equipment) are pasted into the visible one
        # (interior content of copied equipment keeps its place relative to the container's sheet)
        top_items = [d for d in self.clipboard['items'] if d.get('sheet_of') is None]
        positions = [QPointF(d['pos_x'], d['pos_y']) for d in top_items]
        sheet_rect = self.sceneRect()
        if positions and not all(sheet_rect.contains(p) for p in positions):
            left = min(p.x() for p in positions)
            top = min(p.y() for p in positions)
            target = self.mapToScene(self.viewport().rect().center())
            shift = CanvasProperties.snap_to_grid(target - QPointF(left, top))
            for d in top_items:
                d['pos_x'] += shift.x() - paste_offset
                d['pos_y'] += shift.y() - paste_offset
            for d in self.clipboard['connections']:     # manual routes move with their items
                if self.clipboard['items'][d['source_index'][0]].get('sheet_of') is None:
                    d['route_bends'] = shift_bends(d.get('route_bends'), shift.x() - paste_offset,
                                                   shift.y() - paste_offset)
        compound_command = CompoundCommand("Paste Items")
        new_items_map = {}
        new_cps_map = {}
        new_props_map = {}      # original property / connection -> pasted one (sensor/actuator relations)

        for i, item_data in enumerate(self.clipboard['items']):
            original_item = item_data['original']
            new_item = None
            item_type = item_data.get('type')

            if item_type == 'ConnectableItem':
                if isinstance(original_item, DomainSpace):
                    new_item = DomainSpace(type_uri=item_data['type_uri'])
                    new_item.width = item_data.get('width', 150)
                    new_item.height = item_data.get('height', 100)
                    if item_data.get('domain') is not None:
                        new_item.domain = item_data['domain']
                else:

                    try:
                        new_item = ConnectableItem(type_uri=item_data['type_uri'])
                    except KeyError:
                        log.warning(f"Paste Warning: SVG not found for {item_data['type_uri']}. Skipping item.")
                        continue

                new_item.setPos(item_data['pos_x'] + paste_offset, item_data['pos_y'] + paste_offset)
                new_item.setRotation(item_data['rotation'])

            elif item_type == 'PhysicalSpace':
                new_item = PhysicalSpace(type_uri=item_data.get('type_uri'))   # keeps e.g. OutdoorPhysicalSpace
                new_item.width = item_data.get('width', 200)
                new_item.height = item_data.get('height', 150)
                new_item.outline = item_data.get('outline')
                new_item.quantities = [q.copy() for q in item_data.get('quantities', [])]
                new_item.setPos(item_data['pos_x'] + paste_offset, item_data['pos_y'] + paste_offset)

            else:
                log.warning(f"Paste Warning: Unknown item type '{item_type}' in clipboard.")
                continue

            new_item.label = item_data.get('label', '')
            new_item.comment = item_data.get('comment', '')
            if not isinstance(new_item, PhysicalSpace):
                new_item.role = item_data.get('role', None)
                new_item.extra_roles = list(item_data.get('extra_roles') or [])

            add_item_command = AddItemCommand(self.scene, new_item)

            if add_item_command.execute():
                compound_command.add_command(add_item_command)
                new_items_map[original_item] = new_item
            else:
                log.error(f"Error adding pasted item {new_item.label} to scene.")

        # interior content: same place on the copied container's sheet as on the original's
        sheets = self.scene.sheets
        sheet_shift = {}            # original container -> offset from its sheet to its copy's sheet
        for item_data in self.clipboard['items']:
            owner, new_item = item_data.get('sheet_of'), new_items_map.get(item_data['original'])
            if owner is None or new_item is None or new_items_map.get(owner) is None:
                continue
            if owner not in sheet_shift:
                sheet_shift[owner] = sheets.rect(new_items_map[owner]).topLeft() - sheets.rect(owner).topLeft()
            new_item.setPos(item_data['pos_x'] + sheet_shift[owner].x(), item_data['pos_y'] + sheet_shift[owner].y())

        for i, item_data in enumerate(self.clipboard['items']):
            original_item = item_data['original']
            new_item = new_items_map.get(original_item)
            if not new_item or not isinstance(new_item, ConnectableItem):
                continue

            default_cps_map = {}
            if hasattr(new_item, 'connection_points'):
                for cp in new_item.connection_points:
                    key = (cp.relative_x, cp.relative_y, str(cp.medium), str(cp.type_uri))
                    default_cps_map[key] = cp

            for j, cp_data in enumerate(item_data.get('connection_points', [])):
                original_cp = cp_data['original']
                key = (cp_data['relative_x'], cp_data['relative_y'],
                       str(cp_data['medium']), str(cp_data['type_uri']))
                new_cp = None

                if key in default_cps_map:
                    new_cp = default_cps_map[key]

                    new_cp.label = cp_data.get('label', '')
                    new_cp.comment = cp_data.get('comment', '')
                    new_cp.role = cp_data.get('role')
                    new_cp.extra_roles = list(cp_data.get('extra_roles') or [])

                    del default_cps_map[key]
                else:
                    connection_point = ConnectionPoint(
                        connectable=new_item,
                        medium=cp_data['medium'],
                        type_uri=cp_data['type_uri'],
                        position=(cp_data['relative_x'], cp_data['relative_y']),
                    )
                    add_cp_cmd = AddConnectionPointCommand(connection_point=connection_point)

                    if add_cp_cmd.execute():
                        new_cp = add_cp_cmd.connection_point
                        new_cp.label = cp_data.get('label', '')
                        new_cp.comment = cp_data.get('comment', '')
                        new_cp.role = cp_data.get('role')
                        new_cp.extra_roles = list(cp_data.get('extra_roles') or [])
                        compound_command.add_command(add_cp_cmd)
                    else:
                        log.error(f"Error creating pasted CP for {new_item.label}")

                if new_cp:
                    new_cps_map[original_cp] = new_cp

                    for prop_data in cp_data.get('properties', []):

                        property = Property.new(prop_data=prop_data, parent=new_cp)
                        new_props_map[prop_data.get('original')] = property
                        add_prop_cmd = AddPropertyCommand(parent_item=new_cp, property=property,
                                                          link_actuator=False)

                        if add_prop_cmd.execute():
                            compound_command.add_command(add_prop_cmd)
                        else:
                            log.error(f"Error creating pasted property for CP {new_cp.inst_uri}")

            for prop_data in item_data.get('properties', []):

                property = Property.new(prop_data=prop_data, parent=new_item)
                new_props_map[prop_data.get('original')] = property
                add_prop_cmd = AddPropertyCommand(parent_item=new_item, property=property,
                                                  link_actuator=False)

                if add_prop_cmd.execute():
                    compound_command.add_command(add_prop_cmd)
                else:
                    log.error(f"Error creating pasted property for {new_item.label}")

        for conn_data in self.clipboard['connections']:
            if conn_data['type'] == 'Connection':
                source_item_idx, source_cp_idx = conn_data['source_index']
                target_item_idx, target_cp_idx = conn_data['target_index']

                original_source_cp = None
                original_target_cp = None

                try:

                    original_source_cp = self.clipboard['items'][source_item_idx]['connection_points'][source_cp_idx][
                        'original']
                    original_target_cp = self.clipboard['items'][target_item_idx]['connection_points'][target_cp_idx][
                        'original']
                except (IndexError, KeyError, TypeError) as e:

                    log.debug(f"Paste Error: Could not find original CP data object in clipboard structure for connection. Indices: src({source_item_idx},{source_cp_idx}), tgt({target_item_idx},{target_cp_idx}). Error: {e}")
                    continue

                new_source_cp = new_cps_map.get(original_source_cp)
                new_target_cp = new_cps_map.get(original_target_cp)

                if new_source_cp and new_target_cp:

                    if not new_source_cp.connected_to and not new_target_cp.connected_to:
                        connection = Connection(
                            source=new_source_cp,
                            target=new_target_cp,
                            type_uri=conn_data['type_uri'],
                        )

                        add_conn_cmd = AddConnectionCommand(
                            scene=self.scene, connection=connection,
                        )

                        if add_conn_cmd.execute():
                            new_conn = add_conn_cmd.connection
                            new_conn.label = conn_data.get('label', '')
                            new_conn.comment = conn_data.get('comment', '')
                            new_conn.role = conn_data.get('role')
                            new_conn.extra_roles = list(conn_data.get('extra_roles') or [])
                            new_conn.routing = conn_data.get('routing', Connection.ROUTING_ORTHOGONAL)
                            owner = self.clipboard['items'][source_item_idx].get('sheet_of')
                            dx, dy = (sheet_shift[owner].x(), sheet_shift[owner].y()) if owner in sheet_shift \
                                else (paste_offset, paste_offset)
                            new_conn.route_bends = shift_bends(conn_data.get('route_bends'), dx, dy)
                            new_conn.update_path()
                            compound_command.add_command(add_conn_cmd)
                            new_props_map[conn_data.get('original')] = new_conn
                            for prop_data in conn_data.get('properties', []):
                                prop_cmd = AddPropertyCommand(parent_item=new_conn, property=prop_data)
                                new_props_map[prop_data.get('original')] = prop_cmd.property
                                if prop_cmd.execute():
                                    compound_command.add_command(prop_cmd)
                        else:
                            log.error(f"Error creating pasted connection command between {new_source_cp.inst_uri} and {new_target_cp.inst_uri}")
                    else:
                        log.debug(f"Skipping pasted connection: Points {new_source_cp.inst_uri} or {new_target_cp.inst_uri} already connected.")
                else:

                    missing = []
                    if not new_source_cp: missing.append(f"source (original: {original_source_cp})")
                    if not new_target_cp: missing.append(f"target (original: {original_target_cp})")
                    log.debug(f"Paste Error: Could not find new {' and '.join(missing)} CP(s) in new_cps_map. Skipping connection.")

        # sensor / actuator relations among the pasted elements (targets outside the copy are dropped)
        uri_map = {o.inst_uri: n.inst_uri for o, n in list(new_items_map.items()) + list(new_cps_map.items())
                   + list(new_props_map.items()) if o is not None and n is not None}
        for original_item, new_item in new_items_map.items():
            if isinstance(new_item, ConnectableItem):
                relation_picker.copy_relations(original_item, new_item, uri_map)
        # s223:hasInternalReference: a copied target is replaced by its copy, others are kept
        for original_prop, new_prop in new_props_map.items():
            if isinstance(original_prop, Property) and isinstance(new_prop, Property) \
                    and original_prop.internal_reference is not None:
                new_prop.internal_reference = uri_map.get(original_prop.internal_reference,
                                                          original_prop.internal_reference)
        inside_copy = self._paste_relations(compound_command, new_items_map, new_cps_map, uri_map)

        if self.sheet_owner is not None:
            for new_item in new_items_map.values():
                if relations.is_equipment(new_item) and new_item not in inside_copy:
                    command = relations.SetContainerCommand(new_item, self.sheet_owner, self.scene)
                    command.execute()
                    compound_command.add_command(command)

        if self.command_history.push(compound_command):

            for original_item, new_item in new_items_map.items():
                is_child_of_pasted = False
                if new_item.parentItem():
                    for _, pasted_parent in new_items_map.items():
                        if new_item.parentItem() == pasted_parent:
                            is_child_of_pasted = True;
                            break
                if not is_child_of_pasted and sheets.sheet_of(new_item) is self.sheet_owner:
                    new_item.setSelected(True)
            find_status_bar(self).showMessage(f"Pasted {len(new_items_map)} items.")
        else:
            find_status_bar(self).showMessage("Paste failed")

    def _paste_relations(self, compound, new_items_map: dict, new_cps_map: dict, uri_map: dict) -> set:
        """
        Composition among the pasted copies: contains / encloses between copied elements, mapsTo and
        pairedConnectionPoint between copied connection points; hasPhysicalLocation points to the copied
        room, else stays on the original room. Relations to elements outside the copy are not duplicated
        (a copy is not put into the original's container). Returns the copies that got a container.
        """
        from open223Builder.app.scene.commands import AddEnclosedSpaceCommand
        inside_copy = set()
        for item_data in self.clipboard['items']:
            new_item = new_items_map.get(item_data['original'])
            if new_item is None:
                continue
            location = item_data.get('location')
            if location is not None and hasattr(new_item, 'physical_location_uri'):
                new_item.physical_location_uri = uri_map.get(location, location)
            for container in item_data.get('containers') or []:
                new_container = new_items_map.get(container)
                if new_container is None:
                    continue
                if isinstance(new_item, DomainSpace):
                    command = AddEnclosedSpaceCommand(new_container, new_item)
                elif relations.can_contain(new_container, new_item, self.scene)[0]:
                    command = relations.SetContainerCommand(new_item, new_container, self.scene)
                else:
                    continue
                if command.execute():
                    compound.add_command(command)
                    inside_copy.add(new_item)
        for original_cp, new_cp in new_cps_map.items():
            if original_cp.maps_to in new_cps_map:
                new_cp.maps_to = new_cps_map[original_cp.maps_to]
                bends = getattr(original_cp, 'maps_to_bends', None)
                if bends is not None:   # manual mapsTo route: moved with the copy's interior sheet
                    delta = self.scene.sheets.rect(new_cp.maps_to.connectable).topLeft() - \
                        self.scene.sheets.rect(original_cp.maps_to.connectable).topLeft()
                    new_cp.maps_to_bends = shift_bends(bends, delta.x(), delta.y())
            if original_cp.paired_with in new_cps_map:
                new_cp.paired_with = new_cps_map[original_cp.paired_with]
        return inside_copy

    # --- pages (app/scene/pages.py) --------------------------------------------------------------

    def _add_pages_menu(self, menu):
        """Show on / move to / remove from pages, for the selected elements and their proxies."""
        if self.sheet_owner is not None:
            return
        pages = self.scene.pages
        selected = self.scene.selectedItems()
        reps = [i for i in selected if isinstance(i, (ConnectableItem, PhysicalSpace, ProxyItem))
                and i.parentItem() is None]
        elements = list(dict.fromkeys(model_item(i) for i in reps))
        proxy_connections = [i for i in selected if isinstance(i, ProxyConnection)]
        if not elements and not proxy_connections:
            return
        menu.addSeparator()
        others = [p for p in pages.ordered() if p is not self.page]
        if elements:
            show_menu = menu.addMenu("Show on Page")
            for page in others:
                missing = [e for e in elements if pages.representation_on(e, page) is None]
                action = show_menu.addAction(page.label + ("" if missing else "  (already shown)"))
                action.setEnabled(bool(missing))
                action.triggered.connect(lambda _=False, p=page, m=missing: self._show_on_page(m, p))
            if others:
                show_menu.addSeparator()
            show_menu.addAction("New Page…").triggered.connect(lambda: self._show_on_new_page(elements))
            homes = [i for i in reps if not isinstance(i, ProxyItem)]
            if homes and others:
                move_menu = menu.addMenu("Move to Page")
                for page in others:
                    move_menu.addAction(page.label).triggered.connect(
                        lambda _=False, p=page, h=homes: self._move_to_page(h, p))
            shown_elsewhere = [e for e in elements if len(pages.representations(e)) > 1]
            if shown_elsewhere:
                goto = menu.addMenu("Go to")
                for element in shown_elsewhere[:1]:
                    for view, rep in pages.representations(element):
                        if isinstance(view, Page) and view is not self.page:
                            goto.addAction(view.label).triggered.connect(
                                lambda _=False, r=rep: self.window().reveal_representation(r))
        if proxy_connections:
            menu.addAction("Hide Connection on this Page").triggered.connect(self._delete_selected_items)

    def _show_on_page(self, elements, page, scene_pos=None):
        pages = self.scene.pages
        if scene_pos is None:
            center = self.mapToScene(self.viewport().rect().center())
            scene_pos = center - (self.page.origin if self.page is not None else QPointF()) + page.origin
            scene_pos = QPointF(min(max(scene_pos.x(), page.origin.x() + 50), page.origin.x() + page.width - 100),
                                min(max(scene_pos.y(), 50), page.height - 100))
        command, new, existing = pagesmod.show_on_page_command(self.scene, elements, page, scene_pos, self.room_at)
        if command is not None and self.command_history.push(command):
            self._status(f"Shown {len(new)} element(s) on '{page.label}'")
            window = self.window()
            if hasattr(window, 'show_page'):
                window.show_page(page, select=new)

    def _show_on_new_page(self, elements):
        window = self.window()
        if not hasattr(window, 'add_page'):
            return
        page = window.add_page()
        if page is not None:
            self._show_on_page(elements, page, page.origin + QPointF(200, 200))

    def _move_to_page(self, items, page):
        command = pagesmod.move_to_page_command(self.scene, items, page)
        if command is not None and self.command_history.push(command):
            self._status(f"Moved {len(items)} element(s) to '{page.label}'")
            window = self.window()
            if hasattr(window, 'show_page'):
                window.show_page(page, select=items)

    def _paste_as_reference(self):
        """Ctrl+Shift+V: show the copied elements (not copies) on this page."""
        if self.sheet_owner is not None:
            self._status("Paste as reference works on pages, not inside equipment.")
            return
        originals = [d.get('original') for d in self.clipboard.get('items', [])]
        originals = [o for o in originals if o is not None and o.scene() is self.scene]
        if not originals:
            self._status("Copy elements first (Ctrl+C), then paste them as reference (Ctrl+Shift+V).")
            return
        pages = self.scene.pages
        target = CanvasProperties.snap_to_grid(self.mapToScene(self.viewport().rect().center()))
        left = min(o.pos().x() for o in originals)
        top = min(o.pos().y() for o in originals)
        compound = CompoundCommand("Paste as Reference")
        new = []
        for element in originals:
            pos = target + QPointF(element.pos().x() - left, element.pos().y() - top)
            command, reps, _ = pagesmod.show_on_page_command(self.scene, [element], self.page, pos)
            if command is not None:
                compound.add_command(command)
                new += reps
        if compound.commands and self.command_history.push(compound):
            self.scene.clearSelection()
            for rep in new:
                rep.setSelected(True)
            self._status(f"Shown {len(new)} element(s) on '{self.page.label}'")
        else:
            self._status("The copied elements are already shown on this page.")

    def _select_all_items(self):
        """Selects all selectable items in the scene."""
        self.scene.clearSelection()
        sheets = self.scene.sheets
        pages = self.scene.pages
        for item in self.scene.items():
            if item.flags() & QGraphicsItem.ItemIsSelectable and layers.shown(item) \
                    and sheets.sheet_of(item) is self.sheet_owner \
                    and (self.sheet_owner is not None or pages.page_of(item) is self.page):
                item.setSelected(True)
        find_status_bar(self).showMessage("Selected all items")

    def _rotate_selected_items_90(self):
        """Rotates selected ConnectableItems by 90 degrees."""
        selected_items = Selection(self.scene.selectedItems()).getConnectable + \
            [i for i in self.scene.selectedItems() if isinstance(i, ProxyItem) and not i.resizable]
        if not selected_items:
            return

        old_rotations = [item.rotation() for item in selected_items]
        new_rotations = [(item.rotation() + 90) % 360 for item in selected_items]

        command = RotateCommand(selected_items, old_rotations, new_rotations)
        if push_command_to_scene(self.scene, command):
            find_status_bar(self).showMessage("Rotated selected items 90°")

            if len(selected_items) == 1 and hasattr(self.property_panel, 'connectable_properties'):
                self.property_panel.connectable_properties.rotation.setText(f"{selected_items[0].rotation()}")
