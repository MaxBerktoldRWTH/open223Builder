import itertools
from typing import Union

from open223Builder.core.namespaces import S223

from PySide6.QtCore import Qt, QPointF, QByteArray, QMimeData, QPoint, QTimer, QRectF, QRect
import logging

log = logging.getLogger(__name__)


class Command:
    # True: changes only the drawing (visu: layout), never the 223P model. The main window then skips
    # model refreshes (trees, datapoint lists, validation) after it – see `layout_only`.
    layout_only = False

    def execute(self):
        try:
            self._execute()
            return True
        except Exception as e:
            log.error(f"Command execution failed: {e}")
            raise e
            return False

    def undo(self):
        try:
            self._undo()
            return True
        except Exception as e:
            log.error(f"Command undo failed: {e}")
            return False

    def redo(self):
        return self.execute()

    def _execute(self):
        pass

    def _undo(self):
        pass


def layout_only(command) -> bool:
    """Does the command (or every part of a CompoundCommand) change only the layout?"""
    if command is None:
        return False
    if isinstance(command, CompoundCommand):
        return bool(command.commands) and all(layout_only(c) for c in command.commands)
    return bool(command.layout_only)


class MoveCommand(Command):
    layout_only = True

    def __init__(self, items, old_position, new_position):

        # self.items = Selection(items).getConnectable
        self.items = items

        offset = new_position - old_position
        self.new_positions = [item.pos() for item in self.items]
        self.old_positions = [item.pos() - offset for item in self.items]

    def _execute(self):
        for i, item in enumerate(self.items):
            item.setPos(self.new_positions[i])

    def _undo(self):
        for i, item in enumerate(self.items):
            item.setPos(self.old_positions[i])


class RotateCommand(Command):
    layout_only = True

    def __init__(self, items, old_rotations, new_rotations):
        self.items = items
        self.old_rotations = old_rotations
        self.new_rotations = new_rotations

    def _execute(self):
        for i, item in enumerate(self.items):
            item.setRotation(self.new_rotations[i])

    def _undo(self):
        for i, item in enumerate(self.items):
            item.setRotation(self.old_rotations[i])


class ResizeCommand(Command):
    layout_only = True

    def __init__(self, item, old_size, new_size):
        self.item = item
        self.old_width, self.old_height = old_size
        self.new_width, self.new_height = new_size

    def _execute(self):
        self.item.prepareGeometryChange()
        self.item.width = self.new_width
        self.item.height = self.new_height

        if hasattr(self.item, 'setTransformOriginPoint'):
            self.item.setTransformOriginPoint(self.item.width / 2, self.item.height / 2)

        if hasattr(self.item, 'update_connection_points'):
            self.item.update_connection_points()
        self.item.update()

    def _undo(self):
        self.item.prepareGeometryChange()
        self.item.width = self.old_width
        self.item.height = self.old_height
        if hasattr(self.item, 'setTransformOriginPoint'):
            self.item.setTransformOriginPoint(self.item.width / 2, self.item.height / 2)
        if hasattr(self.item, 'update_connection_points'):
            self.item.update_connection_points()
        self.item.update()


class AddItemCommand(Command):
    def __init__(self, scene, item):
        self.scene = scene
        self.item = item

    def _execute(self):
        self.scene.addItem(self.item)

    def _undo(self):
        self.scene.removeItem(self.item)


class AddContainedItemCommand(Command):
    """s223:contains (PhysicalSpace -> PhysicalSpace, Equipment -> Equipment). Only the relation, no re-parenting."""

    def __init__(self, container, contained):
        self.container = container
        self.contained = contained

    def _execute(self):
        self.container.add_item(self.contained)

    def _undo(self):
        self.container.remove_item(self.contained)


class RemoveContainedItemCommand(Command):

    def __init__(self, container, contained):
        self.container = container
        self.contained = contained

    def _execute(self):
        self.container.remove_item(self.contained)

    def _undo(self):
        self.container.add_item(self.contained)


class RemoveItemCommand(Command):

    def __init__(
            self,
            scene,
            selection,
    ):

        self.scene = scene

        self.directly_selected = set(selection)

        self.connectables_selected = set(selection.getConnectable)
        self.cps_selected = set(selection.getConnectionPoint)
        self.props_selected = set(selection.getProperty)
        self.conns_selected = set(selection.getConnection)
        self.systems_selected = set(selection.getSystem)
        self.phys_spaces_selected = set(selection.getPhysicalSpace)

        self.cps_implicit = set()
        self.props_implicit_from_connectable = set()
        for conn in self.connectables_selected:
            self.cps_implicit.update(conn.connection_points)
            self.props_implicit_from_connectable.update(conn.properties)

        self.props_implicit_from_cp = set()
        for cp in self.cps_selected | self.cps_implicit:

            if hasattr(cp, 'properties'):
                self.props_implicit_from_cp.update(cp.properties)

        self.conns_implicit = set()
        for cp in self.cps_selected | self.cps_implicit:
            if cp.connected_to:
                self.conns_implicit.add(cp.connected_to)

        self.all_connectables = self.connectables_selected | self.phys_spaces_selected
        self.all_cps = self.cps_selected | self.cps_implicit
        self.all_props = self.props_selected | self.props_implicit_from_connectable | self.props_implicit_from_cp
        self.all_conns = self.conns_selected | self.conns_implicit
        for conn in self.all_conns:                     # properties on pipes/ducts go along
            self.all_props.update(getattr(conn, 'properties', []))
        self.all_systems = self.systems_selected

        self.connection_details = {conn: {'source': conn.source, 'target': conn.target}
                                   for conn in self.all_conns}
        self.property_details = {prop: {'parent': prop.parent_item}
                                 for prop in self.all_props}
        self.cp_details = {cp: {'parent': cp.connectable,
                                'index': (cp.connectable.connection_points.index(cp)
                                          if cp in getattr(cp.connectable, 'connection_points', []) else None)}
                           for cp in self.all_cps}
        self.system_members = {sys: list(sys.members) for sys in self.all_systems}
        # memberships in systems/zones that stay in the scene (ConnectableItem.remove drops them)
        from open223Builder.app.scene.items.groups import systems_of
        self.kept_memberships = [(system, item) for item in self.connectables_selected
                                 for system in systems_of(scene, item) if system not in self.all_systems]

        self.parent_details = {item: item.parentItem() for item in
                               self.all_connectables | self.all_cps | self.all_props}

    def _execute(self):

        for item in self.all_systems:
            if item.scene(): self.scene.removeItem(item)
        for item in self.all_conns:
            if item.scene(): item.remove(self.scene)
        for item in self.all_props:
            if item.scene(): item.remove(self.scene)
        for item in self.all_cps:
            if item.scene(): item.remove(self.scene)
        for item in self.all_connectables:
            if item.scene(): item.remove(self.scene)

    def _undo(self):

        restored_parents = set()
        for item in self.all_connectables:

            original_parent = self.parent_details.get(item)
            if item.scene() is None:
                self.scene.addItem(item)

                if original_parent and original_parent.scene():
                    item.setParentItem(original_parent)
                    if hasattr(original_parent, 'add_item'):
                        original_parent.add_item(item)
            restored_parents.add(item)

        for item in self.all_cps:
            parent_connectable = self.cp_details.get(item, {}).get('parent')
            if item.scene() is None and parent_connectable and parent_connectable.scene():
                item.setParentItem(parent_connectable)
                parent_connectable.add_connection_point(item)
                if item.scene() is None:
                    self.scene.addItem(item)
            restored_parents.add(item)
        # keep the original order of the connection points (removing takes them out of the list)
        restored = sorted(((d['index'], cp, d['parent']) for cp, d in self.cp_details.items()
                           if d['index'] is not None and d['parent'] is not None),
                          key=lambda t: t[0])
        for index, cp, parent in restored:     # ascending: earlier inserts don't shift later targets
            points = parent.connection_points
            if cp in points:
                points.remove(cp)
                points.insert(min(index, len(points)), cp)


        for item, details in self.connection_details.items():
            source = details['source']
            target = details['target']

            if item.scene() is None and source and source.scene() and target and target.scene():

                if source.connected_to is None and target.connected_to is None:
                    item.source = source
                    item.target = target
                    source.connected_to = item
                    target.connected_to = item
                    self.scene.addItem(item)
                    item.update_path()
                else:
                    log.warning(f"Undo Warning: Cannot restore connection {item.inst_uri}, points already connected.")

        # properties after connections: a property may hang on a pipe/duct
        for item in self.all_props:
            parent_item = self.property_details.get(item, {}).get('parent')
            if item.scene() is None and parent_item and parent_item.scene():
                item.setParentItem(parent_item)
                parent_item.add_property(item)
                if item.scene() is None:
                    self.scene.addItem(item)

        for item in self.all_systems:
            if item.scene() is None:
                self.scene.addItem(item)
            item.members.clear()
            original_members = self.system_members.get(item, [])
            for member_item in original_members:
                if member_item.scene():
                    item.add_member(member_item)
            item.update_bounding_rect()

        for system, member in self.kept_memberships:
            if system.scene() is self.scene and member.scene():
                system.add_member(member)


class AddPropertyCommand(Command):

    def __init__(
            self,
            parent_item,
            property,
            link_actuator=True,
    ):
        """link_actuator: an actuatable datapoint on equipment (or its port) also becomes the
        equipment's s223:actuatedByProperty (223P warns otherwise); paste passes False because it
        copies the original relations."""
        self.parent_item = parent_item
        if isinstance(property, dict):
            # property data from AddDatapointDialog / clipboard: create the item now
            from open223Builder.app.scene.items import Property
            property = Property.new(parent=parent_item, prop_data=property)
        self.property = property
        self.link_actuator = link_actuator
        self._linked = None         # equipment that got the actuatedByProperty link

    def _execute(self):
        self.parent_item.add_property(self.property)
        self._linked = None
        if self.link_actuator:
            from open223Builder.app.scene.relation_picker import actuated_equipment
            equipment = actuated_equipment(self.property, self.parent_item)
            uri = getattr(self.property, 'inst_uri', None)
            if equipment is not None and uri is not None and uri not in equipment.actuated_by_uris:
                equipment.actuated_by_uris = tuple(equipment.actuated_by_uris) + (uri,)
                self._linked = equipment

    def _undo(self):
        if self._linked is not None:
            uri = self.property.inst_uri
            self._linked.actuated_by_uris = tuple(u for u in self._linked.actuated_by_uris if u != uri)
            self._linked = None

        if self.property and self.property in self.parent_item.properties:
            self.parent_item.remove_property(self.property)
            # remove_property only updates the list; take the item off the canvas too, otherwise
            # the undone property stays visible and is still saved (execute re-parents it)
            scene = self.property.scene()
            if scene is not None:
                scene.removeItem(self.property)


class MovePropertyAnchorCommand(Command):
    """Property of a connection: anchor fraction along the route and tag position."""
    layout_only = True

    def __init__(self, prop, old_t, old_pos, new_t, new_pos):
        self.prop = prop
        self.old = (old_t, old_pos)
        self.new = (new_t, new_pos)

    def _apply(self, t, pos):
        self.prop.anchor_t = t
        self.prop._anchor_cache = self.prop.parent_item.anchor_point(t)
        self.prop.setPos(pos)
        self.prop.update()

    def _execute(self):
        self._apply(*self.new)

    def _undo(self):
        self._apply(*self.old)


class MovePropertyCommand(Command):
    layout_only = True

    def __init__(self, property_item, new_position, old_position):
        self.property = property_item

        self.new_position = new_position
        self.old_position = old_position

    def _execute(self):
        self.property.setPos(self.new_position)

    def _undo(self):
        self.property.setPos(self.old_position)


class AddConnectionCommand(Command):
    def __init__(self, connection, scene):
        self.scene = scene
        self.connection = connection

    def _execute(self):
        if self.connection.scene() is None:
            self.scene.addItem(self.connection)
        self.connection.source.connected_to = self.connection
        self.connection.target.connected_to = self.connection
        self.connection.update_path()

    def _undo(self):
        if self.connection.scene() is self.scene:
            self.scene.removeItem(self.connection)
        self.connection.source.connected_to = None
        self.connection.target.connected_to = None


class RemoveConnectionCommand(Command):
    def __init__(self, scene, connection):
        self.scene = scene
        self.connection = connection
        self.source = connection.source
        self.target = connection.target
        self.type_uri = connection.type_uri

    def _execute(self):
        self.source.connected_to = None
        self.target.connected_to = None
        self.scene.removeItem(self.connection)

    def _undo(self):
        self.scene.addItem(self.connection)
        self.source.connected_to = self.connection
        self.target.connected_to = self.connection


class AddConnectionPointCommand(Command):
    def __init__(self, connection_point):
        self.connection_point = connection_point

    def _execute(self):

        self.connection_point.connectable.add_connection_point(self.connection_point)

    def _undo(self):
        connectable = self.connection_point.connectable

        if self.connection_point in connectable.connection_points:
            connectable.connection_points.remove(self.connection_point)
            if self.connection_point.scene():
                self.connection_point.scene().removeItem(self.connection_point)


class MovePortCommand(Command):
    """Relative position of a connection point (port). `old` defaults to the current position."""
    layout_only = True

    def __init__(self, point, new, old=None):
        self.point = point
        self.new = tuple(new)
        self.old = tuple(old) if old is not None else (point.relative_x, point.relative_y)

    def _execute(self):
        self.point.set_relative_position(*self.new)

    def _undo(self):
        self.point.set_relative_position(*self.old)


class ChangeAttributeCommand(Command):
    LAYOUT_ATTRIBUTES = {'route_bends', 'routing', 'anchor_t', 'maps_to_bends'}

    def __init__(self, items, attribute_name, new_value, update_func=None):
        self.items = items
        self.attribute_name = attribute_name
        self.layout_only = attribute_name in self.LAYOUT_ATTRIBUTES
        self.new_value = new_value
        self.old_values = [getattr(item, attribute_name) for item in items]
        self.update_func = update_func

    def _execute(self):
        for i, item in enumerate(self.items):
            setattr(item, self.attribute_name, self.new_value)
            if self.update_func:
                self.update_func(item)

    def _undo(self):
        for i, item in enumerate(self.items):
            setattr(item, self.attribute_name, self.old_values[i])
            if self.update_func:
                self.update_func(item)


class ChangeConnectionTypeCommand(Command):
    def __init__(self, connections, new_type_uri):
        self.connections = connections
        self.new_type_uri = new_type_uri
        self.old_type_uris = [conn.type_uri for conn in connections]

    def _execute(self):
        for conn in self.connections:
            conn.type_uri = self.new_type_uri
            conn.update_path()

    def _undo(self):
        for i, conn in enumerate(self.connections):
            conn.type_uri = self.old_type_uris[i]
            conn.update_path()


class ChangeConnectionMediumCommand(Command):
    def __init__(self, connections, new_medium):
        self.connections = connections
        self.new_medium = new_medium
        self.old_media = [(conn.source.medium, conn.target.medium) for conn in connections]

    def _execute(self):
        for conn in self.connections:
            conn.source.medium = self.new_medium
            conn.target.medium = self.new_medium
            conn.update_path()

    def _undo(self):
        for i, conn in enumerate(self.connections):
            conn.source.medium = self.old_media[i][0]
            conn.target.medium = self.old_media[i][1]
            conn.update_path()


AddContainedSpaceCommand = AddContainedItemCommand
RemoveContainedSpaceCommand = RemoveContainedItemCommand


class AddEnclosedSpaceCommand(Command):
    def __init__(self, container: 'PhysicalSpace', enclosed: 'DomainSpace'):
        self.container = container
        self.enclosed = enclosed
        self.enclosed_uri = enclosed.inst_uri

    def _execute(self):
        self.container.enclosed_domain_spaces.add(self.enclosed_uri)
        self.container.update()

    def _undo(self):
        if self.enclosed_uri in self.container.enclosed_domain_spaces:
            self.container.enclosed_domain_spaces.remove(self.enclosed_uri)
            self.container.update()


class RemoveEnclosedSpaceCommand(Command):
    def __init__(self, container: 'PhysicalSpace', enclosed: 'DomainSpace'):
        self.container = container
        self.enclosed = enclosed
        self.enclosed_uri = enclosed.inst_uri

    def _execute(self):
        if self.enclosed_uri in self.container.enclosed_domain_spaces:
            self.container.enclosed_domain_spaces.remove(self.enclosed_uri)
            self.container.update()

    def _undo(self):
        self.container.enclosed_domain_spaces.add(self.enclosed_uri)
        self.container.update()


class ChangeLabelCommand(Command):
    def __init__(self, items, new_label):
        self.items = items
        self.new_label = new_label
        self.old_label = [item.label for item in items]

    def _execute(self):
        for item in self.items:
            item.label = self.new_label

    def _undo(self):
        for i, item in enumerate(self.items):
            item.label = self.old_label[i]


class CreateSystemCommand(Command):
    def __init__(self, scene, system: 'SystemItem'):
        self.scene = scene
        self.system = system
        self.parent = None

    def _execute(self):
        self.scene.addItem(self.system)
        self.system.update_bounding_rect()

    def _undo(self):
        self.scene.removeItem(self.system)


class CompoundCommand(Command):
    def __init__(self, name="Compound Command"):
        self.commands = []
        self.name = name

    def add_command(self, command):
        self.commands.append(command)

    def _execute(self):
        for command in self.commands:
            command.execute()

    def _undo(self):
        for command in reversed(self.commands):
            command.undo()


class MoveItemsCommand(Command):
    """Records a finished drag of several items (positions are already applied)."""
    layout_only = True

    def __init__(self, items, old_positions, new_positions):
        self.items = list(items)
        self.old_positions = list(old_positions)
        self.new_positions = list(new_positions)

    def _execute(self):
        for item, pos in zip(self.items, self.new_positions):
            if item.pos() != pos:
                item.setPos(pos)

    def _undo(self):
        for item, pos in zip(self.items, self.old_positions):
            item.setPos(pos)


class GeometryCommand(Command):
    """Position + size change of a resizable item (PhysicalSpace, DomainSpace)."""
    layout_only = True

    def __init__(self, item, old_geometry, new_geometry):
        self.item = item
        self.old_geometry = old_geometry  # (QPointF pos, width, height)
        self.new_geometry = new_geometry

    def _execute(self):
        self.item.set_geometry(*self.new_geometry)

    def _undo(self):
        self.item.set_geometry(*self.old_geometry)


class OutlineCommand(Command):
    """Polygon outline of a PhysicalSpace changed (vertex moved/added/removed, converted, reset).
    State = (QPointF pos, width, height, outline: list of (fx, fy) fractions or None)."""
    layout_only = True

    def __init__(self, space, old_state, new_state, text="Edit Room Outline"):
        self.item = space
        self.old_state = old_state
        self.new_state = new_state
        self.text = text

    def _execute(self):
        self.item.set_outline_state(*self.new_state)

    def _undo(self):
        self.item.set_outline_state(*self.old_state)


def enclosing_room(item):
    """The PhysicalSpace in the item's scene that s223:encloses this DomainSpace (or None)."""
    scene = item.scene()
    if scene is None:
        return None
    for candidate in scene.items():
        if item.inst_uri in getattr(candidate, 'enclosed_domain_spaces', ()):
            return candidate
    return None


def move_into_room(item, room):
    """Make `room` the (only) PhysicalSpace that encloses the DomainSpace `item` (room=None: none)."""
    scene = item.scene()
    if scene is not None:
        for candidate in scene.items():
            if candidate is not room and hasattr(candidate, 'remove_enclosed_domain_space'):
                candidate.remove_enclosed_domain_space(item)
    if room is not None:
        room.encloses_domain_space(item)


class SetRoomCommand(Command):
    """Set the PhysicalSpace that encloses a DomainSpace (s223:encloses); room=None removes it."""

    def __init__(self, item, room):
        self.item = item
        self.new_room = room
        self.old_room = enclosing_room(item)

    def _execute(self):
        move_into_room(self.item, self.new_room)

    def _undo(self):
        move_into_room(self.item, self.old_room)


class SetVisibleCommand(Command):
    """Show or hide items on the canvas (they stay in the model, e.g. rooms only kept in the space tree)."""

    def __init__(self, items, visible: bool):
        self.items = list(items)
        self.visible = visible
        self.old = [item.isVisible() for item in self.items]

    def _apply(self, values):
        for item, visible in zip(self.items, values):
            if not visible and item.isSelected():
                item.setSelected(False)
            item.setVisible(visible)

    def _execute(self):
        self._apply([self.visible] * len(self.items))

    def _undo(self):
        self._apply(self.old)


class InsertItemsCommand(Command):
    """Adds a group of already created top-level items (imported file, template) in one undo step."""

    def __init__(self, scene, items, name="Insert Items"):
        self.scene = scene
        self.items = list(items)
        self.name = name

    def _execute(self):
        for item in self.items:
            if item.scene() is None:
                self.scene.addItem(item)
        for item in self.items:
            if hasattr(item, 'source') and hasattr(item, 'target'):
                item.source.connected_to = item
                item.target.connected_to = item
                item.update_path()

    def _undo(self):
        for item in self.items:
            if hasattr(item, 'source') and hasattr(item, 'target'):
                item.source.connected_to = None
                item.target.connected_to = None
        for item in self.items:
            if item.scene() is self.scene:
                self.scene.removeItem(item)


# unique per pushed command for the whole session (CommandHistory.state)
_HISTORY_SERIALS = itertools.count(1)


class CommandHistory:
    def __init__(self, max_history=100):
        self.undo_stack = []
        self.redo_stack = []
        self.max_history = max_history
        # Callables invoked after every change (push/undo/redo/clear), e.g. dirty flag, live validation
        self.listeners = []
        # command of the change being notified (None after clear) – listeners may refresh less for
        # layout-only commands (`layout_only`)
        self.last_command = None

    def _notify(self):
        for listener in list(self.listeners):
            try:
                listener()
            except Exception as e:
                log.error(f"CommandHistory listener failed: {e}")

    def state(self):
        """Identifies the current position in the history (used to detect unsaved changes).

        A serial number given on push, never `id()`: CPython reuses the address of a freed command,
        so a new command could look like the saved one and unsaved changes would count as saved."""
        return self.undo_stack[-1]._history_serial if self.undo_stack else None

    def push(self, command):
        if command.execute():
            command._history_serial = next(_HISTORY_SERIALS)
            self.undo_stack.append(command)
            self.redo_stack.clear()

            if len(self.undo_stack) > self.max_history:
                self.undo_stack.pop(0)
            self.last_command = command
            self._notify()
            return True
        return False

    def undo(self):
        if not self.undo_stack:
            return False

        command = self.undo_stack.pop()
        if command.undo():
            self.redo_stack.append(command)
            self.last_command = command
            self._notify()
            return True

        self.undo_stack.append(command)
        return False

    def redo(self):
        if not self.redo_stack:
            return False

        command = self.redo_stack.pop()
        if command.execute():
            self.undo_stack.append(command)
            self.last_command = command
            self._notify()
            return True

        self.redo_stack.append(command)
        return False

    def clear(self):
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.last_command = None
        self._notify()
