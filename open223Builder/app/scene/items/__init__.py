"""
Canvas items (QGraphicsItems) and their helpers; one module per item kind (DEVELOPER_GUIDE section 4).

Import order matters: `base` first (the other modules import its mixins at load time), the
remaining cross references are imported at the end of each module. Everything is re-exported here,
so `from open223Builder.app.scene.items import Connection` works as before the split.
"""
from open223Builder.app.scene.items.base import (  # noqa: F401
    CanvasProperties, EdgeResizeMixin, Selection, Z_DOMAIN_SPACE, Z_PHYSICAL_SPACE, Z_SYSTEM, Z_ZONE,
    call_later, push_command_to_scene, resolve_ports, resolve_svg, split_camel_case,
)
from open223Builder.app.scene.items.routing import (  # noqa: F401
    LEADER_MAX, LEADER_MIN, LEADER_TYPES, ROUTE_HANDLE_MIN, ROUTE_MAGNET, ROUTE_STUB, ROUTING_STRAIGHT,
    Route, RouteEditMixin, _port_direction, add_flow_arrow, begin_segment_drag, bend_vertical, bends_corners,
    bends_from_text, bends_to_text, compute_route, connection_pen, drawn_route, flow_direction,
    normalize_bends, orthogonal_route, perpendicular_offset, polyline_direction, polyline_fraction,
    polyline_point, port_scene_pos, route_segments, shift_bends, snap_bend, snap_on_polyline,
)
from open223Builder.app.scene.items.spaces import (  # noqa: F401
    PhysicalSpace, SpaceQuantity,
)
from open223Builder.app.scene.items.property import (  # noqa: F401
    Property, PropertyLeader, leader_pen,
)
from open223Builder.app.scene.items.connectable import (  # noqa: F401
    ConnectableItem, DomainSpace,
)
from open223Builder.app.scene.items.ports import (  # noqa: F401
    ConnectionPoint, PORT_MAGNET, PORT_SIDES, highlight_drag_target, port_on_side, port_side,
    snap_port_position,
)
from open223Builder.app.scene.items.connection import (  # noqa: F401
    Connection,
)
from open223Builder.app.scene.items.groups import (  # noqa: F401
    SystemItem, ZoneItem, systems_of,
)
