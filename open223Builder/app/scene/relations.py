"""
Composition relations of the 223P model, independent of how the items are drawn.

    s223:contains             PhysicalSpace -> PhysicalSpace   PhysicalSpace.contained_items (items)
    s223:contains             Equipment -> Equipment           ConnectableItem.contained_items (items)
    s223:encloses             PhysicalSpace -> DomainSpace     PhysicalSpace.enclosed_domain_spaces (URIs);
                                                               a DomainSpace may be enclosed by several rooms
                                                               (e.g. one HVAC space over an open-plan area)
    s223:hasPhysicalLocation  Equipment -> PhysicalSpace       ConnectableItem.physical_location_uri
    s223:mapsTo               ConnectionPoint -> ConnectionPoint  ConnectionPoint.maps_to (inner -> container)
    s223:pairedConnectionPoint ConnectionPoint <-> ConnectionPoint ConnectionPoint.paired_with (symmetric,
                                                               same equipment; set_pairing_command)

Relations are soft references: they are stored on the objects and only count for items that are in
the scene. Deleting an item therefore needs no clean-up, and undo restores its relations for free.
Nothing here uses Qt parent/child nesting; spatial relations are edited in the space tree and the
property panel, equipment composition on interior sheets (see sheets.py).
"""
from typing import Iterable, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF

from open223Builder.app.scene.sheets import FRAME_MARGIN

from open223Builder.app.scene.items import (
    PhysicalSpace, ConnectableItem, DomainSpace, Connection, ConnectionPoint, CanvasProperties, SystemItem,
    Z_PHYSICAL_SPACE, shift_bends,
)
from open223Builder.app.scene.commands import (
    Command, CompoundCommand, MoveItemsCommand, ChangeAttributeCommand,
    AddEnclosedSpaceCommand, RemoveEnclosedSpaceCommand,
)
from open223Builder.core.media import media_compatible
from open223Builder.core.namespaces import S223


# --- queries -----------------------------------------------------------------------------------

def is_equipment(item) -> bool:
    return isinstance(item, ConnectableItem) and not isinstance(item, DomainSpace)


def model_items(scene) -> list:
    return [i for i in scene.items() if isinstance(i, (PhysicalSpace, ConnectableItem))]


def physical_spaces(scene) -> List[PhysicalSpace]:
    return [i for i in scene.items() if isinstance(i, PhysicalSpace)]


def domain_spaces(scene) -> List[DomainSpace]:
    return [i for i in scene.items() if isinstance(i, DomainSpace)]


def equipment(scene) -> List[ConnectableItem]:
    return [i for i in scene.items() if is_equipment(i)]


def find_by_uri(scene, uri):
    if uri is None or scene is None:
        return None
    for item in scene.items():
        if getattr(item, 'inst_uri', None) == uri:
            return item
    return None


def _is_member(container, item) -> bool:
    if isinstance(item, DomainSpace):
        return item.inst_uri in getattr(container, 'enclosed_domain_spaces', ())
    return item in getattr(container, 'contained_items', ())


def containers_of(item, scene=None) -> list:
    """All items that contain (or, for a DomainSpace, enclose) the item. Normally zero or one."""
    scene = scene or item.scene()
    if scene is None:
        return []
    return [c for c in model_items(scene) if c is not item and _is_member(c, item)]


def container_of(item, scene=None):
    found = containers_of(item, scene)
    return found[0] if found else None


def children_of(container, scene=None) -> list:
    """Items in the scene that the container contains or encloses."""
    scene = scene or container.scene()
    if scene is None:
        return []
    result = [i for i in getattr(container, 'contained_items', ()) if i.scene() is scene]
    uris = getattr(container, 'enclosed_domain_spaces', ())
    if uris:
        result += [ds for ds in domain_spaces(scene) if ds.inst_uri in uris]
    return result


def ancestors(item, scene=None) -> list:
    chain, current, seen = [], container_of(item, scene), {item}
    while current is not None and current not in seen:
        chain.append(current)
        seen.add(current)
        current = container_of(current, scene)
    return chain


def descendants(item, scene=None) -> list:
    result, todo, seen = [], list(children_of(item, scene)), {item}
    while todo:
        child = todo.pop()
        if child in seen:
            continue
        seen.add(child)
        result.append(child)
        todo.extend(children_of(child, scene))
    return result


def location_of(item, scene=None) -> Optional[PhysicalSpace]:
    """Room of an equipment (hasPhysicalLocation) or of a DomainSpace (encloses)."""
    scene = scene or item.scene()
    if isinstance(item, DomainSpace):
        return container_of(item, scene)
    found = find_by_uri(scene, getattr(item, 'physical_location_uri', None))
    return found if isinstance(found, PhysicalSpace) else None


def located_equipment(space, scene=None) -> list:
    scene = scene or space.scene()
    return [e for e in equipment(scene) if e.physical_location_uri == space.inst_uri]


def depth(item, scene=None) -> int:
    return len(ancestors(item, scene))


def can_contain(container, item, scene=None) -> Tuple[bool, str]:
    """Is `container contains/encloses item` allowed by 223P and free of cycles?"""
    if container is None:
        return True, ""
    if container is item:
        return False, "An element cannot contain itself."
    if isinstance(container, PhysicalSpace):
        if not isinstance(item, (PhysicalSpace, DomainSpace)):
            return False, "A PhysicalSpace contains PhysicalSpaces and encloses DomainSpaces."
    elif is_equipment(container):
        if not is_equipment(item):
            return False, "Equipment can only contain equipment."
    else:
        return False, "Only PhysicalSpaces and equipment can contain other elements."
    if container in descendants(item, scene):
        return False, "This would create a cycle."
    return True, ""


def display_name(item) -> str:
    if item is None:
        return "—"
    type_name = str(getattr(item, 'type_uri', '')).split('#')[-1]
    return item.label or f"{type_name} {str(item.inst_uri).split('#')[-1]}"


def refresh_z_order(scene):
    """Nested rooms are drawn above their containers (Qt nesting no longer does this).
    One scan of the scene: container_of per room would scan it once per room and level."""
    items = model_items(scene)
    container = {}                                   # item -> first container (as container_of)
    for c in items:
        for child in getattr(c, 'contained_items', ()):
            if child is not c:
                container.setdefault(child, c)
    for space in items:
        if not isinstance(space, PhysicalSpace):
            continue
        level, current, seen = 0, container.get(space), {space}
        while current is not None and current not in seen and level < 9:
            level += 1
            seen.add(current)
            current = container.get(current)
        z = Z_PHYSICAL_SPACE + level * 0.04
        if space.zValue() != z:
            space.setZValue(z)


# --- commands ----------------------------------------------------------------------------------

def _attach(container, item):
    if isinstance(item, DomainSpace):
        container.encloses_domain_space(item)
    else:
        container.add_item(item)


def _detach(container, item):
    if isinstance(item, DomainSpace):
        container.remove_enclosed_domain_space(item)
    else:
        container.remove_item(item)


class SetContainerCommand(Command):
    """
    Make `container` the only container of `item` (s223:contains, or s223:encloses for a
    DomainSpace); container=None removes the item from all containers. Layout is not touched.
    To give a DomainSpace an additional room, use add_room_command.
    """

    def __init__(self, item, container, scene=None):
        self.item = item
        self.container = container
        self.old = containers_of(item, scene)

    def _execute(self):
        for old in self.old:
            _detach(old, self.item)
        if self.container is not None:
            _attach(self.container, self.item)

    def _undo(self):
        if self.container is not None:
            _detach(self.container, self.item)
        for old in self.old:
            _attach(old, self.item)


def set_container_command(items: Iterable, container, scene) -> Tuple[Optional[Command], str]:
    """One undoable step that puts all items into `container` (spatial relations only)."""
    compound = CompoundCommand("Set Container")
    for item in items:
        ok, reason = can_contain(container, item, scene)
        if not ok:
            return None, reason
        if container is not None and _is_member(container, item) and len(containers_of(item, scene)) == 1:
            continue
        if container is None and not containers_of(item, scene):
            continue
        compound.add_command(SetContainerCommand(item, container, scene))
    return (compound if compound.commands else None), ""


def enclosing_rooms(domain_space, scene=None) -> List[PhysicalSpace]:
    """All PhysicalSpaces that s223:encloses the DomainSpace (223P allows several)."""
    return [c for c in containers_of(domain_space, scene) if isinstance(c, PhysicalSpace)]


def add_room_command(domain_spaces: Iterable, room, scene) -> Optional[Command]:
    """Let `room` enclose the DomainSpaces as well (keeps their other rooms)."""
    compound = CompoundCommand(f"Enclose in {display_name(room)}")
    for ds in domain_spaces:
        if isinstance(ds, DomainSpace) and isinstance(room, PhysicalSpace) \
                and ds.inst_uri not in room.enclosed_domain_spaces:
            compound.add_command(AddEnclosedSpaceCommand(room, ds))
    return compound if compound.commands else None


def remove_room_command(domain_spaces: Iterable, room) -> Optional[Command]:
    """`room` no longer encloses the DomainSpaces (their other rooms stay)."""
    compound = CompoundCommand(f"Remove from {display_name(room)}")
    for ds in domain_spaces:
        if isinstance(ds, DomainSpace) and ds.inst_uri in getattr(room, 'enclosed_domain_spaces', ()):
            compound.add_command(RemoveEnclosedSpaceCommand(room, ds))
    return compound if compound.commands else None


def set_location_command(items: Iterable, space) -> Optional[Command]:
    uri = space.inst_uri if space is not None else None
    targets = [i for i in items if is_equipment(i) and i.physical_location_uri != uri]
    return ChangeAttributeCommand(targets, 'physical_location_uri', uri) if targets else None


# --- s223:pairedConnectionPoint ----------------------------------------------------------------

def can_pair(a, b) -> bool:
    """223P: pairedConnectionPoint is symmetric; an inlet pairs with an outlet or bidirectional point,
    an outlet with an inlet or bidirectional point, a bidirectional point with any connection point.
    Its definition adds "shares the same Medium" (checked here as compatible media), and the builder
    only pairs connection points of the same equipment (the flow path through it, e.g. a heat exchanger)."""
    if a is None or b is None or a is b or a.connectable is not b.connectable:
        return False
    bidirectional = S223.BidirectionalConnectionPoint
    if bidirectional not in (a.type_uri, b.type_uri) and \
            {a.type_uri, b.type_uri} != {S223.InletConnectionPoint, S223.OutletConnectionPoint}:
        return False
    return a.medium is None or b.medium is None or media_compatible(a.medium, b.medium)


def pairing_candidates(cp) -> list:
    """Connection points of the same equipment that `cp` may be paired with (its current partner included)."""
    options = [other for other in getattr(cp.connectable, 'connection_points', []) if can_pair(cp, other)]
    partner = getattr(cp, 'paired_with', None)
    if partner is not None and partner not in options and partner is not cp:
        options.append(partner)
    return options


class SetPairingCommand(Command):
    """Set (or clear, partner=None) s223:pairedConnectionPoint of `cp`, keeping it symmetric: the old
    partners of both points are unpaired first. Undo restores every touched point."""

    def __init__(self, cp, partner):
        self.cp = cp
        self.partner = partner
        touched = [cp, cp.paired_with, partner, getattr(partner, 'paired_with', None)]
        self.old = {}
        for point in touched:
            if point is not None and point not in self.old:
                self.old[point] = point.paired_with

    @staticmethod
    def _unpair(point):
        old = point.paired_with
        if old is not None and old.paired_with is point:
            old.paired_with = None
        point.paired_with = None

    def _execute(self):
        self._unpair(self.cp)
        if self.partner is not None:
            self._unpair(self.partner)
            self.partner.paired_with = self.cp
            self.cp.paired_with = self.partner

    def _undo(self):
        for point, value in self.old.items():
            point.paired_with = value


def set_pairing_command(cp, partner) -> Optional[Command]:
    """Command pairing `cp` with `partner` (None clears it), or None if nothing would change."""
    if partner is cp:
        return None
    if cp.paired_with is partner and (partner is None or partner.paired_with is cp):
        return None
    return SetPairingCommand(cp, partner)


# --- equipment composition: moving between sheets ---------------------------------------------

def _connections_of(items) -> Tuple[set, set]:
    """(connections inside the item set, connections leaving it)."""
    inside, leaving = set(), set()
    items = set(items)
    for item in items:
        for cp in getattr(item, 'connection_points', []):
            conn = cp.connected_to
            if conn is None:
                continue
            other = conn.target if conn.source is cp else conn.source
            (inside if other.connectable in items else leaving).add(conn)
    return inside, leaving


def _relocate(compound: CompoundCommand, items: list, target_top_left: QPointF):
    """Move the items (keeping their arrangement) so their bounding box starts at target_top_left."""
    if not items:
        return
    left = min(i.pos().x() for i in items)
    top = min(i.pos().y() for i in items)
    delta = CanvasProperties.snap_to_grid(target_top_left - QPointF(left, top))
    compound.add_command(MoveItemsCommand(items, [QPointF(i.pos()) for i in items],
                                          [i.pos() + delta for i in items]))
    inside, _ = _connections_of(items)
    for conn in inside:
        if conn.route_bends is not None:
            compound.add_command(ChangeAttributeCommand(
                [conn], 'route_bends', shift_bends(conn.route_bends, delta.x(), delta.y()),
                update_func=lambda c: c.update_path()))


def _clear_maps(compound: CompoundCommand, items: list):
    mapped = [cp for item in items for cp in getattr(item, 'connection_points', []) if cp.maps_to is not None]
    if mapped:
        compound.add_command(ChangeAttributeCommand(mapped, 'maps_to', None))


def _check_movable(items: list, scene) -> str:
    if not items or not all(is_equipment(i) for i in items):
        return "Only equipment can be moved into other equipment."
    _, leaving = _connections_of(items)
    if leaving:
        return ("The selection is connected to elements that stay where they are. Remove those connections "
                "first; inside the container, use the ports on the frame (s223:mapsTo) instead.")
    return ""


def move_into_command(items: list, container, scene) -> Tuple[Optional[Command], str]:
    """Contain the items in `container` and draw them on its interior sheet (one undo step)."""
    items = [i for i in items if i is not container]
    reason = _check_movable(items, scene)
    if reason:
        return None, reason
    for item in items:
        ok, why = can_contain(container, item, scene)
        if not ok:
            return None, why
    sheets = scene.sheets
    frame = sheets.frame(container)
    # place below whatever is already on the sheet
    occupied = [i.sceneBoundingRect() for i in model_items(scene)
                if sheets.sheet_of(i) is container and i not in items]
    top = max([r.bottom() for r in occupied], default=frame.top() + 75) + 75
    # the sheet grows downwards (sheets.SheetManager.paper); stay inside the sheet's band
    height = max(i.sceneBoundingRect().bottom() for i in items) - min(i.pos().y() for i in items)
    top = min(top, sheets.band(container)[1] - FRAME_MARGIN - height)
    compound = CompoundCommand(f"Move into {display_name(container)}")
    _relocate(compound, items, QPointF(frame.left() + 100, top))
    _clear_maps(compound, items)
    for item in items:
        compound.add_command(SetContainerCommand(item, container, scene))
    return compound, ""


def move_out_command(items: list, scene) -> Tuple[Optional[Command], str]:
    """Take items out of the container whose sheet they are on, onto the sheet one level up."""
    reason = _check_movable(items, scene)
    if reason:
        return None, reason
    sheets = scene.sheets
    owners = {sheets.sheet_of(i) for i in items}
    if len(owners) != 1 or None in owners:
        return None, "Select elements inside one container."
    owner = owners.pop()
    # one level up = the sheet the owner is drawn on (not its model container: the two can differ,
    # and the items must end up contained by the container whose sheet they are drawn on)
    parent = sheets.sheet_of(owner)
    if parent is not None and not is_equipment(parent):
        parent = None
    for item in items:
        ok, why = can_contain(parent, item, scene)
        if not ok:
            return None, why
    compound = CompoundCommand(f"Move out of {display_name(owner)}")
    anchor = owner.sceneBoundingRect()
    _relocate(compound, items, QPointF(anchor.right() + 100, anchor.top()))
    _clear_maps(compound, items)
    for item in items:
        compound.add_command(SetContainerCommand(item, parent, scene))
    return compound, ""


def interior_items(container, scene) -> list:
    """Everything drawn on the container's sheet and, recursively, on sheets of items there."""
    sheets = scene.sheets
    if not sheets.has_sheet(container):
        return []
    result = []
    for item in model_items(scene):
        if sheets.sheet_of(item) is container:
            result.append(item)
            result.extend(interior_items(item, scene))
    return result


def place_contained_on_sheets(scene, items: Iterable = None):
    """
    Files without layout for contained equipment (older versions, other tools): draw contained
    equipment that is still on the main diagram on its container's sheet, in a grid.
    """
    sheets = scene.sheets
    counters = {}
    for container in [i for i in (items if items is not None else equipment(scene)) if is_equipment(i)]:
        for child in sorted(container.contained_items, key=lambda c: (c.pos().y(), c.pos().x())):
            if child.scene() is not scene or sheets.sheet_of(child) is container:
                continue
            index = counters.get(container, 0)
            counters[container] = index + 1
            child.setPos(sheets.free_position(container, index))
