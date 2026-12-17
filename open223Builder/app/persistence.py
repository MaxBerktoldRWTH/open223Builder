"""
Save / load: canvas items <-> RDF graph (223P model + `visu:` layout).

`scene_to_graph`, `load_from_turtle`, `save_to_turtle` (DEVELOPER_GUIDE section 6).
"""

import rdflib
from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QGraphicsScene
from rdflib import Literal

from open223Builder.core import pipeline
from open223Builder.app.dialogs import knowledge_ui
from open223Builder.app.scene import relation_picker, relations
from open223Builder.app.scene.items import CanvasProperties, ConnectableItem, Connection, ConnectionPoint, DomainSpace, PhysicalSpace, Property, SpaceQuantity, SystemItem, ZoneItem, bends_from_text, bends_to_text, shift_bends
from open223Builder.core.library import svg_library
from open223Builder.core import bactwin, brick as brickmod, model_io, polygon as polygon_util
from open223Builder.core.catalog import load_catalog
from open223Builder.core.media import media_compatible
from open223Builder.core.namespaces import BLDG, QUDT, RDF, RDFS, REF, S223, VISU, bind_namespaces, short_uuid
from open223Builder.ifc import reference as ifcmod
import logging

log = logging.getLogger(__name__)


def save_to_turtle(scene: QGraphicsScene, filepath: str) -> bool:
    """Serialize the scene to a Turtle file. Returns True on success."""
    g = scene_to_graph(scene)
    project = getattr(scene, 'project_pipeline', None)        # project rows of the validation pipeline
    if project is not None:
        for value in pipeline.encode_files(project.files, base=filepath):
            g.add((VISU.canvas, VISU.knowledgeFile, Literal(value)))
        if project.override:
            g.add((VISU.canvas, VISU.pipelineOverride, Literal(True)))
            for value in pipeline.encode_passes(project.passes):
                g.add((VISU.canvas, VISU.pipelinePass, Literal(value)))
    try:
        g.serialize(destination=filepath, format="turtle")
        log.debug(f"Canvas saved successfully to {filepath} with {len(g)} triples.")
        return True
    except Exception as e:
        log.error(f"Error saving canvas to {filepath}: {e}")
        log.debug("traceback", exc_info=True)
        return False


def _top_level(item):
    while item.parentItem() is not None:
        item = item.parentItem()
    return item


def _connection_ends(uri_a, uri_b, connection_points, hint=None):
    """
    (source, target) CP IRIs of a loaded connection: the outlet side first, else the side of the
    equipment named by s223:connectsFrom (flow hint), else the given order (sorted, deterministic).
    """
    a, b = connection_points.get(uri_a), connection_points.get(uri_b)
    if a is None or b is None:
        return uri_a, uri_b
    if a.type_uri == S223.InletConnectionPoint or b.type_uri == S223.OutletConnectionPoint:
        return uri_b, uri_a
    if a.type_uri == S223.OutletConnectionPoint or b.type_uri == S223.InletConnectionPoint:
        return uri_a, uri_b
    src = hint[0] if hint else None
    if src is not None and getattr(b.connectable, 'inst_uri', None) == src:
        return uri_b, uri_a
    return uri_a, uri_b


def _loadable_pair(a, b) -> bool:
    """
    Connections in files are accepted a bit more loosely than drawn ones: a bidirectional
    connection point may meet an inlet or outlet (223P allows it; models from other tools use it).
    """
    bidirectional = S223.BidirectionalConnectionPoint
    if (a.type_uri == bidirectional) == (b.type_uri == bidirectional):
        return False          # both or none bidirectional: _connection_is_possible decides
    return media_compatible(a.medium, b.medium)


# Roles that decide the supply/return colors (library.role_color): preferred as primary `role` on load
_COLOR_ROLES = (S223['Role-Supply'], S223['Role-Return'])


def item_roles(item) -> list:
    """All s223:hasRole values of an item: the primary `role` first, then `extra_roles` (no duplicates)."""
    roles = []
    for role in [getattr(item, 'role', None)] + list(getattr(item, 'extra_roles', None) or []):
        if role is not None and role not in roles:
            roles.append(role)
    return roles


def split_roles(roles) -> tuple:
    """(primary, extra roles) for the s223:hasRole values read from a file. RDF keeps no order, so the
    primary is chosen deterministically: Role-Supply / Role-Return first (they color pipes and ports),
    else the alphabetically first role; the rest stay in `extra_roles` (sorted)."""
    roles = sorted({r for r in roles if isinstance(r, rdflib.URIRef)}, key=str)
    if not roles:
        return None, []
    primary = next((r for r in roles if r in _COLOR_ROLES), roles[0])
    return primary, [r for r in roles if r != primary]


def _read_roles(g, subject) -> tuple:
    return split_roles(g.objects(subject, S223.hasRole))


def _value_node(prop):
    """
    RDF node for s223:hasValue. The value read from a file (any datatype, or an IRI such as an
    enumeration value) is written back unchanged while it was not edited; otherwise a number
    becomes xsd:float, 'true'/'false' xsd:boolean, anything else a plain string.
    """
    loaded = getattr(prop, 'loaded_value', None)
    if loaded is not None and str(loaded) == str(prop.value):
        return loaded
    text = str(prop.value).strip()
    try:
        float(text)
        return Literal(text, datatype=rdflib.XSD.float)
    except ValueError:
        pass
    if text.lower() in ('true', 'false'):
        return Literal(text.lower() == 'true')
    return Literal(text)


def scene_to_graph(scene: QGraphicsScene, only_items=None) -> rdflib.Graph:
    """
    Build the RDF graph (s223 model + VISU layout) for the canvas.

    only_items: optional collection of selected items. If given, only these items, their
    connection points/properties, connections between them and systems among them are exported.
    """
    sheets = getattr(scene, 'sheets', None)
    if only_items is None:
        all_items = list(scene.items())
    else:
        selected = {_top_level(i) for i in only_items}
        # a selected container takes everything drawn inside it along
        for item in list(selected):
            if sheets is not None and relations.is_equipment(item):
                selected.update(relations.interior_items(item, scene))
        all_items = []
        for item in scene.items():
            if isinstance(item, Connection):
                if _top_level(item.source) in selected and _top_level(item.target) in selected:
                    all_items.append(item)
            elif isinstance(item, SystemItem):
                if item in selected:
                    all_items.append(item)
            elif _top_level(item) in selected:
                all_items.append(item)

    g = rdflib.Graph()
    bind_namespaces(g)

    if only_items is None and hasattr(scene, 'canvas_width'):
        # canvas settings of the diagram (layout only, dropped by 'Export → RDF Model with Options' without layout)
        g.add((VISU.canvas, VISU.width, Literal(int(scene.canvas_width))))
        g.add((VISU.canvas, VISU.height, Literal(int(scene.canvas_height))))
        g.add((VISU.canvas, VISU.gridSize, Literal(int(CanvasProperties.grid_size))))

    processed_uris = set()  # Keep track of URIs whose details have been fully saved
    exported = set(all_items)
    exported_uris = {getattr(i, 'inst_uri', None) for i in exported} - {None}
    space_uris = {i.inst_uri for i in all_items if isinstance(i, PhysicalSpace)}

    pages = getattr(scene, 'pages', None) if only_items is None else None

    def add_layout(item_uri, item, pos):
        """Position (relative to its interior sheet or page, if it is on one) and visibility."""
        owner = sheets.sheet_of(item) if sheets is not None else None
        if owner is not None:
            pos = pos - sheets.rect(owner).topLeft()
            if owner in exported:       # selection without its container: sheet-relative, no dangling link
                g.add((item_uri, VISU.onSheet, owner.inst_uri))
        elif pages is not None:
            page = pages.page_offset(item)
            if page is not None:
                pos = pos - page.origin
                g.add((item_uri, VISU.onPage, page.uri))
        g.add((item_uri, VISU.positionX, Literal(pos.x(), datatype=rdflib.XSD.float)))
        g.add((item_uri, VISU.positionY, Literal(pos.y(), datatype=rdflib.XSD.float)))
        if not item.isVisible():
            g.add((item_uri, VISU.hidden, Literal(True)))

    def add_common_properties(item_uri, item):

        if hasattr(item, "label") and item.label:
            g.add((item_uri, RDFS.label, Literal(item.label, datatype=rdflib.XSD.string)))
        if hasattr(item, "comment") and item.comment:
            g.add((item_uri, RDFS.comment, Literal(item.comment, datatype=rdflib.XSD.string)))
        if getattr(item, "supports_role", True):
            for role in item_roles(item):       # primary role + extra_roles
                g.add((item_uri, S223.hasRole, role))
        # Add type triple here as well for consistency
        if hasattr(item, "type_uri") and item.type_uri:
            g.add((item_uri, RDF.type, item.type_uri))
        elif isinstance(item, PhysicalSpace):
            g.add((item_uri, RDF.type, S223.PhysicalSpace))
        elif isinstance(item, SystemItem):
            g.add((item_uri, RDF.type, S223.System))

    def save_property_details(prop: Property):
        prop_uri = prop.inst_uri
        if prop_uri in processed_uris:
            return  # Already processed

        g.add((prop_uri, RDF.type, prop.property_type))  # Ensure type is saved
        add_common_properties(prop_uri, prop)

        # Add Property-specific details (on a pipe/duct: offset from the anchor point + anchor)
        pos = prop.pos()
        if isinstance(prop.parent_item, Connection):
            pos = prop.parent_item.property_offset(prop)
            g.add((prop_uri, VISU.anchor, Literal(round(prop.anchor_t, 6), datatype=rdflib.XSD.float)))
        g.add((prop_uri, VISU.positionX, Literal(pos.x(), datatype=rdflib.XSD.float)))
        g.add((prop_uri, VISU.positionY, Literal(pos.y(), datatype=rdflib.XSD.float)))
        g.add((prop_uri, VISU.identifier, Literal(prop.identifier, datatype=rdflib.XSD.string)))

        if prop.aspect:
            g.add((prop_uri, S223.hasAspect, prop.aspect))
        for aspect in getattr(prop, 'extra_aspects', ()):
            g.add((prop_uri, S223.hasAspect, aspect))       # 223P allows several aspects (e.g. Delta + Setpoint)
        if getattr(prop, 'enumeration_kind', None):
            g.add((prop_uri, S223.hasEnumerationKind, prop.enumeration_kind))
            for triple in bactwin.enumeration_kind_triples(prop.enumeration_kind):
                g.add(triple)       # BACtwin multi-state kinds are defined in the model itself
        if getattr(prop, 'template_ref', ""):
            g.add((prop_uri, VISU.template, Literal(prop.template_ref, datatype=rdflib.XSD.string)))
        if prop.brick_class:
            # Brick view of the same node (see core/brick.py)
            g.add((prop_uri, RDF.type, prop.brick_class))
            if prop.unit:
                g.add((prop_uri, brickmod.BRICK.hasUnit, rdflib.URIRef(prop.unit)))
        if prop.external_reference:
            brickmod.write_reference(g, prop_uri, prop.external_reference, brick=True)
        if prop.internal_reference and prop.internal_reference in exported_uris:
            g.add((prop_uri, S223.hasInternalReference, prop.internal_reference))   # another Property
        if prop.delta_quantity and "Quantifiable" in str(prop.property_type):
            g.add((prop_uri, QUDT.isDeltaQuantity, Literal(True)))
        if prop.value:
            g.add((prop_uri, S223.hasValue, _value_node(prop)))
        if prop.medium:
            g.add((prop_uri, S223.ofMedium, rdflib.URIRef(prop.medium)))  # 223P: ofMedium on properties
        if prop.unit:
            g.add((prop_uri, QUDT.hasUnit, rdflib.URIRef(prop.unit)))
        if prop.quantity_kind:
            g.add((prop_uri, QUDT.hasQuantityKind, rdflib.URIRef(prop.quantity_kind)))

        processed_uris.add(prop_uri)

    def save_connection_point_details(cp: ConnectionPoint):
        cp_uri = cp.inst_uri
        if cp_uri in processed_uris:
            return  # Already processed

        g.add((cp_uri, RDF.type, cp.type_uri))  # Ensure type is saved
        add_common_properties(cp_uri, cp)  # Save label, comment, role if they exist

        # Link back to parent (ConnectableItem) - Essential relationship
        if cp.connectable:
            g.add((cp_uri, S223.isConnectionPointOf, cp.connectable.inst_uri))

        # Add ConnectionPoint-specific details
        if cp.medium:
            g.add((cp_uri, S223.hasMedium, cp.medium))

        target = getattr(cp, 'maps_to', None)
        if target is not None and target.scene() is not None and target.connectable in exported:
            g.add((cp_uri, S223.mapsTo, target.inst_uri))
            bends = getattr(cp, 'maps_to_bends', None)
            if bends is not None and sheets is not None:   # manual mapsTo route, sheet-relative
                origin = sheets.rect(target.connectable).topLeft()
                g.add((cp_uri, VISU.mapsToRouteBends,
                       Literal(bends_to_text(shift_bends(bends, -origin.x(), -origin.y())),
                               datatype=rdflib.XSD.string)))

        paired = getattr(cp, 'paired_with', None)
        if paired is not None and paired.scene() is not None and paired.connectable in exported:
            g.add((cp_uri, S223.pairedConnectionPoint, paired.inst_uri))

        g.add((cp_uri, VISU.relativeX, Literal(cp.relative_x, datatype=rdflib.XSD.float)))
        g.add((cp_uri, VISU.relativeY, Literal(cp.relative_y, datatype=rdflib.XSD.float)))

        # Process properties belonging to this connection point
        if hasattr(cp, "properties"):
            for prop in cp.properties:
                # Add the link from CP to Property
                g.add((cp_uri, S223.hasProperty, prop.inst_uri))
                # Save the property details (will check processed_uris internally)
                save_property_details(prop)

        processed_uris.add(cp_uri)  # Mark as processed

    # --- Main Saving Logic ---

    # Pass 1: Process ConnectableItems (Equipment and DomainSpaces)
    log.debug("Saving: Processing ConnectableItems...")
    for item in all_items:
        if isinstance(item, ConnectableItem) and item.inst_uri not in processed_uris:
            item_uri = item.inst_uri
            log.debug(f"  Saving ConnectableItem: {item_uri}")
            add_common_properties(item_uri, item)  # Adds RDF.type, label, comment, role

            # Add visual properties
            add_layout(item_uri, item, item.pos())
            g.add((item_uri, VISU.rotation, Literal(item.rotation(), datatype=rdflib.XSD.integer)))
            if isinstance(item, DomainSpace):
                g.add((item_uri, VISU.width, Literal(float(item.width), datatype=rdflib.XSD.float)))
                g.add((item_uri, VISU.height, Literal(float(item.height), datatype=rdflib.XSD.float)))
                if getattr(item, 'domain', None):
                    g.add((item_uri, S223.hasDomain, item.domain))

            # Equipment -> PhysicalSpace location
            if getattr(item, 'physical_location_uri', None) in space_uris:
                g.add((item_uri, S223.hasPhysicalLocation, item.physical_location_uri))
            if getattr(item, 'ifc_reference', None) is not None:
                ifcmod.write_ifc_reference(g, item_uri, item.ifc_reference)

            # s223 requires exactly one medium on a Junction: use the most common medium of its connection points
            if item.type_uri == S223.Junction:
                cp_media = [cp.medium for cp in getattr(item, 'connection_points', []) if cp.medium]
                if cp_media:
                    g.add((item_uri, S223.hasMedium, max(set(cp_media), key=cp_media.count)))

            # Add link to contained items (ConnectableItem -> ConnectableItem)
            if hasattr(item, "contained_items"):
                # Ensure contained items are ConnectableItems (not Domain/Physical)
                valid_contained = [ci for ci in item.contained_items if ci in exported and
                                   isinstance(ci, ConnectableItem) and not isinstance(ci, (DomainSpace, PhysicalSpace))]
                for contained_item in valid_contained:
                    g.add((item_uri, S223.contains, contained_item.inst_uri))

            # Process Connection Points belonging to this item
            if hasattr(item, "connection_points"):
                for cp in item.connection_points:
                    # Add the link from ConnectableItem to ConnectionPoint
                    g.add((item_uri, S223.hasConnectionPoint, cp.inst_uri))
                    # Save the connection point details (checks processed_uris internally)
                    save_connection_point_details(cp)

            # Process Properties belonging directly to this item
            if hasattr(item, "properties"):
                for prop in item.properties:
                    # Add the link from ConnectableItem to Property
                    g.add((item_uri, S223.hasProperty, prop.inst_uri))
                    # Save the property details (checks processed_uris internally)
                    save_property_details(prop)

            processed_uris.add(item_uri)

            if hasattr(item, 'observation_location_uri') and item.observation_location_uri:
                # Check if the target exists in the scene (optional but good practice)
                target_exists = False
                for potential_target in all_items:
                    if hasattr(potential_target,
                               'inst_uri') and potential_target.inst_uri == item.observation_location_uri:
                        if isinstance(potential_target, (ConnectableItem, Connection, ConnectionPoint)):
                            target_exists = True
                            break
                if target_exists:
                    g.add((item_uri, S223.hasObservationLocation, item.observation_location_uri))
                    log.debug(f"    Added s223:hasObservationLocation: {item_uri} -> {item.observation_location_uri}")
                else:
                    log.debug(f"    Warning: Observation location target {item.observation_location_uri} for {item_uri} not found in scene. Relationship not saved.")

            # sensor / actuator relations (only to targets that are exported as well)
            for predicate, uri in relation_picker.saved_relations(item):
                if uri in exported_uris:
                    g.add((item_uri, predicate, uri))
                else:
                    log.debug(f"    Warning: {predicate} target {uri} of {item_uri} not exported. Relationship not saved.")

    # Pass 2: Process PhysicalSpaces
    log.debug("Saving: Processing PhysicalSpaces...")
    for item in all_items:
        if isinstance(item, PhysicalSpace) and item.inst_uri not in processed_uris:
            item_uri = item.inst_uri
            log.debug(f"  Saving PhysicalSpace: {item_uri}")
            add_common_properties(item_uri, item)  # Adds RDF.type, label, comment, role

            # Add visual properties
            add_layout(item_uri, item, item.pos())
            g.add((item_uri, VISU.width, Literal(float(item.width), datatype=rdflib.XSD.float)))
            g.add((item_uri, VISU.height, Literal(float(item.height), datatype=rdflib.XSD.float)))
            if item.outline:
                g.add((item_uri, VISU.outline, Literal(polygon_util.to_text(item.outline))))

            # Add link to contained items (PhysicalSpace -> PhysicalSpace)
            if hasattr(item, "contained_items"):
                # Ensure contained items are PhysicalSpaces
                valid_contained = [ci for ci in item.contained_items if isinstance(ci, PhysicalSpace) and ci in exported]
                for contained_item in valid_contained:
                    g.add((item_uri, S223.contains, contained_item.inst_uri))

            # Add link to enclosed DomainSpaces
            if hasattr(item, "enclosed_domain_spaces"):
                existing = {getattr(i, 'inst_uri', None) for i in all_items if isinstance(i, DomainSpace)}
                for domain_space_uri in item.enclosed_domain_spaces:
                    if domain_space_uri in existing:
                        g.add((item_uri, S223.encloses, domain_space_uri))

            # origin in an IFC model (Brick ref:IFCReference) and model-only quantities
            if item.ifc_reference is not None:
                ifcmod.write_ifc_reference(g, item_uri, item.ifc_reference)
            for quantity in item.quantities:
                q_uri = quantity.inst_uri
                g.add((item_uri, S223.hasProperty, q_uri))
                g.add((q_uri, RDF.type, S223.QuantifiableProperty))
                if quantity.label:
                    g.add((q_uri, RDFS.label, Literal(quantity.label, datatype=rdflib.XSD.string)))
                g.add((q_uri, S223.hasValue, Literal(quantity.value, datatype=rdflib.XSD.float)))
                if quantity.unit:
                    g.add((q_uri, QUDT.hasUnit, rdflib.URIRef(quantity.unit)))
                if quantity.quantity_kind:
                    g.add((q_uri, QUDT.hasQuantityKind, rdflib.URIRef(quantity.quantity_kind)))

            processed_uris.add(item_uri)  # Mark PhysicalSpace as processed

    # Pass 3: Process Connections
    log.debug("Saving: Processing Connections...")
    for item in all_items:
        if isinstance(item, Connection) and item.inst_uri not in processed_uris:
            conn_uri = item.inst_uri
            log.debug(f"  Saving Connection: {conn_uri}")
            add_common_properties(conn_uri, item)  # Adds RDF.type, label, comment, role
            if item.source and item.source.medium:
                g.add((conn_uri, S223.hasMedium, item.source.medium))
            if getattr(item, 'ifc_reference', None) is not None:
                ifcmod.write_ifc_reference(g, conn_uri, item.ifc_reference)

            # Add connection-specific links
            if item.source and item.target:
                g.add((conn_uri, S223.connectsAt, item.source.inst_uri))
                g.add((conn_uri, S223.connectsAt, item.target.inst_uri))
                # Also add the inverse connectsThrough properties
                g.add((item.source.inst_uri, S223.connectsThrough, conn_uri))
                g.add((item.target.inst_uri, S223.connectsThrough, conn_uri))
                # drawn orientation: the loader would otherwise derive source/target from the CP
                # types or URI order, which flips the route bends and the property anchors
                g.add((conn_uri, VISU.routeSource, item.source.inst_uri))
            else:
                log.warning(f"Warning: Connection {conn_uri} is missing source or target. Links not saved.")

            if getattr(item, 'routing', Connection.ROUTING_ORTHOGONAL) != Connection.ROUTING_ORTHOGONAL:
                g.add((conn_uri, VISU.routing, Literal(item.routing, datatype=rdflib.XSD.string)))
            conn_page = None
            if pages is not None and pages.has_several():
                conn_page = pages.page_of(item)
                if conn_page is not None and not conn_page.is_main:
                    g.add((conn_uri, VISU.onPage, conn_page.uri))
                else:
                    conn_page = None
            if getattr(item, 'route_bends', None) is not None:
                bends = item.route_bends
                owner = sheets.sheet_of(item.source) if sheets is not None else None
                if owner is not None:
                    origin = sheets.rect(owner).topLeft()
                    bends = shift_bends(bends, -origin.x(), -origin.y())
                    if owner in exported:
                        g.add((conn_uri, VISU.onSheet, owner.inst_uri))
                elif conn_page is not None:
                    bends = shift_bends(bends, -conn_page.origin.x(), 0)
                g.add((conn_uri, VISU.routeBends, Literal(bends_to_text(bends), datatype=rdflib.XSD.string)))

            for prop in getattr(item, 'properties', []):     # properties of the pipe/duct itself
                g.add((conn_uri, S223.hasProperty, prop.inst_uri))
                save_property_details(prop)

            processed_uris.add(conn_uri)  # Mark Connection as processed

    # Pass 3b: Zones (groups of DomainSpaces)
    for item in all_items:
        if isinstance(item, ZoneItem) and item.inst_uri not in processed_uris:
            zone_uri = item.inst_uri
            g.add((zone_uri, RDF.type, S223.Zone))
            if item.label:
                g.add((zone_uri, RDFS.label, Literal(item.label, datatype=rdflib.XSD.string)))
            if item.comment:
                g.add((zone_uri, RDFS.comment, Literal(item.comment, datatype=rdflib.XSD.string)))
            if item.domain:
                g.add((zone_uri, S223.hasDomain, item.domain))
            for member in item.members:
                if member in exported:          # relations only to exported items (selection export)
                    g.add((zone_uri, S223.hasDomainSpace, member.inst_uri))
            processed_uris.add(zone_uri)

    # Pass 4: Process Systems
    log.debug("Saving: Processing Systems...")
    for item in all_items:
        if isinstance(item, SystemItem) and not isinstance(item, ZoneItem) and item.inst_uri not in processed_uris:
            sys_uri = item.inst_uri
            log.debug(f"  Saving System: {sys_uri}")
            add_common_properties(sys_uri, item)  # Adds RDF.type, label, comment, role

            # Add links to members
            if hasattr(item, "members"):
                for member in item.members:
                    if member not in exported:  # relations only to exported items (selection export)
                        continue
                    # Ensure member is a valid type before linking
                    if isinstance(member, ConnectableItem) and not isinstance(member, (DomainSpace, PhysicalSpace)):
                        g.add((sys_uri, S223.hasMember, member.inst_uri))
                    else:
                        log.warning(f"Warning: System {sys_uri} contains invalid member type {type(member)} ({member.inst_uri}). Link not saved.")

            processed_uris.add(sys_uri)  # Mark System as processed

    # Final check: Ensure all CPs and Properties were processed (e.g., if orphaned)
    # This shouldn't be necessary with the current logic but can be a safety check.
    log.debug("Saving: Final check for orphaned CPs/Properties...")
    for item in all_items:
        if isinstance(item, ConnectionPoint):
            save_connection_point_details(item)  # Will do nothing if already processed
        elif isinstance(item, Property):
            save_property_details(item)  # Will do nothing if already processed

    # Diagram pages, proxies of elements on further pages (layout only, app/scene/pages.py)
    if pages is not None:
        pages.write(g, exported)

    # Triples from loaded files that the builder does not handle itself (see core/model_io.py)
    model_io.passthrough_of(scene).write_to(g, include_orphans=only_items is None)

    return g


def _recentre_on_nominal_box(item, width, height):
    """Equipment with visu:width/height (nominal box of an imported layout, e.g. open223-ifc): keep the
    box centre for the real symbol size, then snap to the grid so the ports stay on it."""
    if width is None or height is None:
        return
    try:
        w, h = float(width), float(height)
    except ValueError:
        return
    rect = item.boundingRect()
    if abs(rect.width() - w) < 0.5 and abs(rect.height() - h) < 0.5:
        return
    pos = item.pos() + QPointF((w - rect.width()) / 2, (h - rect.height()) / 2)
    item.setPos(CanvasProperties.snap_to_grid(pos))


def load_from_turtle(scene: QGraphicsScene, filepath: str, remap_uris: bool = True):
    """
    Load a Turtle file into the scene (adds to what is already there).

    remap_uris=True gives every bldg: instance a fresh URI (import / template insertion, avoids
    collisions). Use False when opening a model so its URIs stay stable.
    """
    def replace_uris_in_namespace(graph, namespace_uri):
        namespace_uri = str(namespace_uri)
        new_graph = rdflib.Graph()
        uri_map = {}

        log.debug(f"Replacing URIs in namespace: {namespace_uri}")

        # First pass: build mapping dictionary
        for s, p, o in graph:
            for node in (s, p, o):
                if isinstance(node, rdflib.URIRef) and str(node).startswith(namespace_uri):
                    if node not in uri_map:
                        uri_map[node] = rdflib.URIRef(f"{namespace_uri}{short_uuid()}")
                        log.debug(f"Mapping: {node} -> {uri_map[node]}")
        # reference nodes (BACnet points, IFC references) belong to one datapoint / element each:
        # an inserted copy gets its own node even if the IRI is outside bldg: (e.g. from a point list)
        for predicate in (S223.hasExternalReference, REF.hasExternalReference):
            for node in graph.objects(None, predicate):
                if isinstance(node, rdflib.URIRef) and node not in uri_map:
                    uri_map[node] = rdflib.URIRef(f"{namespace_uri}{short_uuid()}")

        log.debug(f"Found {len(uri_map)} URIs to replace")

        # Second pass: construct new graph with replaced URIs
        for s, p, o in graph:
            new_graph.add((uri_map.get(s, s), uri_map.get(p, p), uri_map.get(o, o)))

        # Print all replacements
        for k, v in uri_map.items():
            log.debug(f"Replaced {k} with {v}")

        return new_graph

    g = rdflib.Graph()

    try:
        log.debug("Parsing Turtle file...")
        g.parse(filepath, format="turtle")
        log.debug(f"Parsed graph with {len(g)} triples")

        # Canvas settings (applied by DiagramApplication.open_file, not on import/templates)
        canvas = {}
        for key, pred in (('width', VISU.width), ('height', VISU.height), ('grid_size', VISU.gridSize)):
            value = g.value(VISU.canvas, pred)
            if value is not None:
                try:
                    canvas[key] = int(float(value))
                except ValueError:
                    pass
        scene.loaded_canvas = canvas or None
        # project rows of the validation pipeline (applied by open_file, like the canvas settings); older files:
        # visu:instanceFile = data in passes 1–2
        files = pipeline.decode_files([str(o) for o in g.objects(VISU.canvas, VISU.knowledgeFile)], base=filepath,
                                      project=True)
        files += [pipeline.KnowledgeFile(knowledge_ui.resolve_instance_path(str(o), filepath),
                                         uses=pipeline.uses_all(pipeline.DATA), project=True)
                  for o in sorted(g.objects(VISU.canvas, VISU.instanceFile), key=str)]
        override = any(str(o).lower() == "true" for o in g.objects(VISU.canvas, VISU.pipelineOverride))
        passes = pipeline.decode_passes([str(o) for o in g.objects(VISU.canvas, VISU.pipelinePass)])
        scene.loaded_project_pipeline = pipeline.ProjectPipeline(tuple(files), override, tuple(passes))

        # Replace URIs in the specified namespace
        if remap_uris:
            g = replace_uris_in_namespace(g, BLDG)

        # derived 223 relations (connected*, cnx, connectsFrom/To) are not stored; the flow
        # direction of connections is kept in memory for the auto layout
        hints = getattr(scene, 'flow_hints', None)
        if hints is None:
            hints = scene.flow_hints = {}
        hints.update(model_io.flow_hints(g))
        unplaced = []            # items without visu:positionX/Y (models from other tools)
        created_props = []       # IRIs of properties/quantities built from the file

        created_items = {}  # Stores URI -> QGraphicsItem instance mapping
        connections = {}  # Stores URI -> Connection (parents of pipe/duct properties)
        connection_points = {}  # Stores URI -> ConnectionPoint instance mapping
        domain_spaces = {}  # Stores URI -> DomainSpace instance mapping (subset of created_items)

        log.debug("First pass: Creating PhysicalSpace and ConnectableItems...")
        components_created = 0

        # --- Pass 1: Create Physical Spaces ---
        physical_space_types = {S223.PhysicalSpace} | {
            S223[name] for name in load_catalog().classes if load_catalog().is_a(S223[name], 'PhysicalSpace')}
        physical_space_triples = [t for t in g.triples((None, RDF.type, None)) if t[2] in physical_space_types]
        for subject, p, o in physical_space_triples:
            log.debug(f"Creating PhysicalSpace: {subject}")
            physical_space = PhysicalSpace(inst_uri=subject, type_uri=o)
            x = g.value(subject, VISU.positionX)
            y = g.value(subject, VISU.positionY)
            width = g.value(subject, VISU.width)
            height = g.value(subject, VISU.height)
            if x is not None and y is not None:
                physical_space.setPos(float(x), float(y))
            else:
                unplaced.append(physical_space)
            if width: physical_space.width = float(width)
            if height: physical_space.height = float(height)
            outline = g.value(subject, VISU.outline)
            if outline is not None:
                physical_space.outline = polygon_util.from_text(outline)
            label = g.value(subject, RDFS.label)
            comment = g.value(subject, RDFS.comment)
            if label: physical_space.label = str(label)
            if comment: physical_space.comment = str(comment)
            if g.value(subject, S223.hasRole) is not None:
                log.warning(f"Warning: dropped s223:hasRole of PhysicalSpace {subject} (not defined in 223P)")
            physical_space.ifc_reference = ifcmod.read_ifc_reference(g, subject)
            if g.value(subject, VISU.hidden) is not None and bool(g.value(subject, VISU.hidden).toPython()):
                physical_space.setVisible(False)
            scene.addItem(physical_space)
            created_items[subject] = physical_space
            components_created += 1

        # --- Pass 1b: Create Connectable Items (Equipment & Domain Spaces) ---
        for subject, p, o in g.triples((None, RDF.type, None)):
            item_type = o
            # Skip if already created, or if it's a type handled in later passes
            if (subject in created_items or
                    item_type in physical_space_types or  # Already handled
                    item_type == S223.Zone or  # Handled after the systems
                    item_type in ConnectionPoint.allowed_types or  # Handled in Pass 3
                    item_type in Connection.allowed_types or  # Handled in Pass 4
                    item_type == S223.System or  # Handled in Pass 7 (NEW)
                    item_type in Property.allowed_types):  # Handled in Pass 6
                continue

            if item_type == S223.DomainSpace:
                log.debug(f"Creating DomainSpace: {subject}")
                connectable = DomainSpace(inst_uri=subject)
                domain_spaces[subject] = connectable  # Keep track specifically
                width = g.value(subject, VISU.width)
                height = g.value(subject, VISU.height)
                if width: connectable.width = float(width)
                if height: connectable.height = float(height)
                domain = g.value(subject, S223.hasDomain)
                if isinstance(domain, rdflib.URIRef):
                    connectable.domain = domain
                # DomainSpace doesn't load default CPs

            elif item_type in svg_library or load_catalog().is_a(item_type, 'Equipment') \
                    or load_catalog().is_a(item_type, 'Junction'):  # Equipment (symbol or generic box)
                log.debug(f"Creating ConnectableItem (Equipment): {subject} of type {item_type}")
                connectable = ConnectableItem(type_uri=item_type, inst_uri=subject)
                # Load default CPs first, then remove them before adding saved ones
                default_cps = connectable.connection_points.copy()
                for cp in default_cps:
                    # Don't remove from scene here, just from the item's list
                    connectable.connection_points.remove(cp)
                    # We don't add default CPs to the scene initially when loading
            else:
                log.debug(f"Skipping unknown item type: {item_type} for subject {subject}")
                continue  # Skip to next triple if type is not recognized

            # --- Common setup for created ConnectableItem ---
            if connectable:

                obs_loc_uri = g.value(subject, S223.hasObservationLocation)
                if obs_loc_uri and isinstance(obs_loc_uri, rdflib.URIRef):
                    connectable.observation_location_uri = obs_loc_uri
                    log.debug(f"  Found observation location link: {subject} -> {obs_loc_uri}")
                relation_picker.load_relations(g, subject, connectable)   # observes, reference, actuators

                connectable.ifc_reference = ifcmod.read_ifc_reference(g, subject) \
                    or ifcmod.reference_from_identifier(g, subject)

                location_uri = g.value(subject, S223.hasPhysicalLocation)
                if location_uri and isinstance(location_uri, rdflib.URIRef):
                    connectable.physical_location_uri = location_uri
                    log.debug(f"  Found physical location link: {subject} -> {location_uri}")

                x = g.value(subject, VISU.positionX)
                y = g.value(subject, VISU.positionY)
                rotation = g.value(subject, VISU.rotation)
                if x is not None and y is not None:
                    connectable.setPos(float(x), float(y))
                    if not isinstance(connectable, DomainSpace):
                        _recentre_on_nominal_box(connectable, g.value(subject, VISU.width),
                                                 g.value(subject, VISU.height))
                else:
                    unplaced.append(connectable)
                if rotation is not None:
                    connectable.setRotation(float(rotation))

                label = g.value(subject, RDFS.label)
                comment = g.value(subject, RDFS.comment)
                role, extra_roles = _read_roles(g, subject)
                if label:
                    connectable.label = str(label)
                if comment:
                    connectable.comment = str(comment)
                if role and not connectable.supports_role:
                    log.warning(f"Warning: dropped s223:hasRole of Junction {subject} (not defined in 223P)")
                elif role:
                    connectable.role = role
                    connectable.extra_roles = extra_roles
                if g.value(subject, VISU.hidden) is not None and bool(g.value(subject, VISU.hidden).toPython()):
                    connectable.setVisible(False)

                scene.addItem(connectable)
                created_items[subject] = connectable
                components_created += 1

        log.debug(f"Created {components_created} component items (PhysicalSpace, ConnectableItem, DomainSpace)")

        log.debug("Second pass: Processing container relationships (contains, encloses)...")
        relationships_processed = 0
        # --- Pass 2: Process 'contains' (Physical->Physical, Equipment->Equipment) ---
        for subject, p, o in g.triples((None, S223.contains, None)):
            if subject in created_items and o in created_items:
                container = created_items[subject]
                contained = created_items[o]

                # Check for valid containment types
                valid_containment = False
                if isinstance(container, PhysicalSpace) and isinstance(contained, PhysicalSpace):
                    valid_containment = True
                elif isinstance(container, ConnectableItem) and not isinstance(container, DomainSpace) and \
                        isinstance(contained, ConnectableItem) and not isinstance(contained, DomainSpace):
                    # Equipment containing Equipment
                    valid_containment = True

                if valid_containment and container in relations.descendants(contained, scene):
                    # a cycle (A contains B contains A) would hide both from the trees
                    log.warning(f"Warning: dropped 'contains' {subject} -> {o}: it would create a cycle")
                elif valid_containment:
                    if container.add_item(contained):
                        relationships_processed += 1
                else:
                    log.warning(f"Warning: Invalid 'contains' relationship between {type(container)} ({subject}) and {type(contained)} ({o})")
            else:
                missing = [str(i) for i in (subject, o) if i not in created_items]
                log.warning(f"Warning: Items not found for 'contains': {missing}")

        # --- Pass 2b: Process 'encloses' (Physical -> Domain) ---
        for subject, p, o in g.triples((None, S223.encloses, None)):
            if subject in created_items and o in domain_spaces:  # Check specific domain_spaces dict
                container = created_items[subject]
                domain_space = domain_spaces[o]
                if isinstance(container, PhysicalSpace):
                    # Use the item's method if it exists, otherwise update the set directly
                    container.encloses_domain_space(domain_space)
                    log.debug(f"Creating 'encloses' relationship: {container.inst_uri} encloses {domain_space.inst_uri}")
                    container.update()  # Update visual if needed
                    relationships_processed += 1
                else:
                    log.warning(f"Warning: 'encloses' subject {container.inst_uri} is not a PhysicalSpace")
            else:
                missing = []
                if subject not in created_items: missing.append(f"container {subject}")
                if o not in domain_spaces: missing.append(f"domain space {o}")
                log.warning(f"Warning: Items not found for 'encloses': {missing}")
        log.debug(f"Processed {relationships_processed} container relationships")

        # --- Pass 2c: layout on interior sheets (positions are relative to the sheet) ---
        sheets = getattr(scene, 'sheets', None)
        sheet_origin = {}  # subject -> QPointF origin of its sheet
        if sheets is not None:
            for subject, _, owner_uri in g.triples((None, VISU.onSheet, None)):
                owner = created_items.get(owner_uri)
                if owner is None:
                    continue
                origin = sheets.rect(owner).topLeft()
                sheet_origin[subject] = origin
                item = created_items.get(subject)
                if item is not None:
                    item.setPos(item.pos() + origin)
            # files without sheet layout: contained equipment goes onto its container's sheet
            relations.place_contained_on_sheets(
                scene, [i for i in created_items.values() if relations.is_equipment(i)])

        log.debug("Third pass: Processing connection points...")
        connection_points_processed = 0
        cp_data = {}  # Temporarily store CP data before creating objects
        # Gather all CP data first
        for subject, p, o in g.triples((None, RDF.type, None)):
            if o in ConnectionPoint.allowed_types:
                parent_uri = g.value(subject, S223.isConnectionPointOf)
                if parent_uri:
                    # Store all relevant data found in the graph
                    cp_data[subject] = {
                        'type_uri': o,
                        'parent_uri': parent_uri,
                        'medium': g.value(subject, S223.hasMedium),
                        'rel_x': g.value(subject, VISU.relativeX),
                        'rel_y': g.value(subject, VISU.relativeY),
                        'side': g.value(subject, VISU.portSide),     # hint, only used without rel_x/y
                        'label': g.value(subject, RDFS.label),
                        'comment': g.value(subject, RDFS.comment),
                        'roles': _read_roles(g, subject),    # (primary, extra roles)
                    }
                else:
                    log.warning(f"Warning: Connection point {subject} is missing 's223:isConnectionPointOf' parent link.")

        # Now create the CP objects
        ports_without_layout = {}   # parent -> CPs without visu:relativeX/Y (other tools, IFC import)
        for cp_uri, data in cp_data.items():
            parent_uri = data['parent_uri']
            if parent_uri in created_items:
                parent = created_items[parent_uri]
                # Ensure parent is a ConnectableItem (not PhysicalSpace)
                if isinstance(parent, ConnectableItem):
                    medium = data['medium']
                    # Provide defaults if relative positions are missing
                    rel_x = float(data['rel_x']) if data['rel_x'] is not None else 0.5
                    rel_y = float(data['rel_y']) if data['rel_y'] is not None else 0.5

                    log.debug(f"Creating connection point {cp_uri} for {parent_uri} at ({rel_x}, {rel_y})")
                    try:
                        cp = ConnectionPoint(
                            connectable=parent,  # Parent is the ConnectableItem instance
                            medium=medium,
                            type_uri=data['type_uri'],
                            inst_uri=cp_uri,
                            position=(rel_x, rel_y)  # Initial position tuple
                        )
                        # Set attributes from loaded data
                        if data['label']: cp.label = str(data['label'])
                        if data['comment']: cp.comment = str(data['comment'])
                        if data['roles'][0] is not None:
                            cp.role, cp.extra_roles = data['roles']

                        log.debug(f"Adding connection point {cp_uri} to parent {parent_uri}")

                        if not cp.scene():
                            scene.addItem(cp)

                        cp.update_position()  # Ensure visual position is correct

                        connection_points[cp_uri] = cp  # Store for connection pass
                        connection_points_processed += 1
                        if data['rel_x'] is None or data['rel_y'] is None:
                            if data['side'] is not None:
                                cp.side_hint = str(data['side'])     # port_layout; not saved
                            ports_without_layout.setdefault(parent, []).append(cp)
                    except Exception as e:
                        log.error(f"Error creating ConnectionPoint {cp_uri}: {e}")
                        log.debug("traceback", exc_info=True)
                else:
                    log.debug(f"Parent component {parent_uri} for CP {cp_uri} is not a ConnectableItem (it's a {type(parent)}). Skipping CP.")
            else:
                log.debug(f"Parent component {parent_uri} not found in created_items for connection point {cp_uri}. Skipping CP.")
        log.debug(f"Processed {connection_points_processed} connection points")
        from open223Builder.app.layout import port_layout
        for parent, ports in ports_without_layout.items():
            port_layout.place_loaded_ports(parent, ports)   # on the border instead of the middle

        # s223:mapsTo (inner connection point -> connection point of the containing equipment)
        for inner_uri, _, outer_uri in g.triples((None, S223.mapsTo, None)):
            if inner_uri in connection_points and outer_uri in connection_points:
                inner, outer = connection_points[inner_uri], connection_points[outer_uri]
                inner.maps_to = outer
                bends = bends_from_text(g.value(inner_uri, VISU.mapsToRouteBends) or "")
                if bends is not None and sheets is not None:
                    origin = sheets.rect(outer.connectable).topLeft()
                    inner.maps_to_bends = shift_bends(bends, origin.x(), origin.y())

        # s223:pairedConnectionPoint (symmetric: one direction in the file is enough)
        for a_uri, _, b_uri in g.triples((None, S223.pairedConnectionPoint, None)):
            if a_uri in connection_points and b_uri in connection_points:
                connection_points[a_uri].paired_with = connection_points[b_uri]
                connection_points[b_uri].paired_with = connection_points[a_uri]

        log.debug("Fourth pass: Creating connections...")
        connections_created = 0
        # Iterate through connection types
        for subject, p, o in g.triples((None, RDF.type, None)):
            if o in Connection.allowed_types:
                connects_at_uris = sorted(g.objects(subject, S223.connectsAt), key=str)
                if len(connects_at_uris) >= 2:
                    cp_uri1, cp_uri2 = _connection_ends(connects_at_uris[0], connects_at_uris[1],
                                                        connection_points, hints.get(subject))
                    if g.value(subject, VISU.routeSource) == cp_uri2:   # saved drawn orientation wins
                        cp_uri1, cp_uri2 = cp_uri2, cp_uri1

                    # Check if both connection points were successfully created
                    if cp_uri1 in connection_points and cp_uri2 in connection_points:
                        source_cp = connection_points[cp_uri1]
                        target_cp = connection_points[cp_uri2]

                        # Check if points are already connected (important for loading)
                        if not source_cp.connected_to and not target_cp.connected_to:
                            # Check if connection is possible (optional, but good practice)
                            if source_cp._connection_is_possible(target_cp) or _loadable_pair(source_cp, target_cp):
                                try:
                                    log.debug(f"Creating connection {subject} between {cp_uri1} and {cp_uri2}")
                                    connection = Connection(source=source_cp, target=target_cp, type_uri=o,
                                                            inst_uri=subject)

                                    # Load common properties
                                    label = g.value(subject, RDFS.label)
                                    comment = g.value(subject, RDFS.comment)
                                    role, extra_roles = _read_roles(g, subject)
                                    if label: connection.label = str(label)
                                    if comment: connection.comment = str(comment)
                                    if role:
                                        connection.role, connection.extra_roles = role, extra_roles
                                    connection.ifc_reference = ifcmod.read_ifc_reference(g, subject) \
                                        or ifcmod.reference_from_identifier(g, subject)
                                    routing = g.value(subject, VISU.routing)
                                    if routing is not None and str(routing) in (Connection.ROUTING_ORTHOGONAL, Connection.ROUTING_STRAIGHT):
                                        connection.routing = str(routing)
                                    origin = sheet_origin.get(subject)
                                    bends = bends_from_text(g.value(subject, VISU.routeBends) or "")
                                    if bends is not None and origin is not None:
                                        bends = shift_bends(bends, origin.x(), origin.y())
                                    connection.route_bends = bends
                                    connection.update_path()

                                    scene.addItem(connection)
                                    connections[subject] = connection
                                    connections_created += 1
                                except ValueError as ve:
                                    log.error(f"Error creating connection {subject}: Invalid connection type or setup - {ve}")
                                except Exception as e:
                                    log.error(f"Error creating connection {subject}: {e}")
                                    log.debug("traceback", exc_info=True)
                            else:
                                log.warning(f"Warning: Skipping connection {subject}. Connection between {cp_uri1} ({source_cp.type_uri}, {source_cp.medium}) and {cp_uri2} ({target_cp.type_uri}, {target_cp.medium}) is not allowed.")
                        else:
                            connected_uris = []
                            if source_cp.connected_to: connected_uris.append(str(cp_uri1))
                            if target_cp.connected_to: connected_uris.append(str(cp_uri2))
                            log.warning(f"Warning: Cannot create connection {subject} - one or both points ({', '.join(connected_uris)}) already connected.")
                    else:
                        missing_cps = [str(cp) for cp in [cp_uri1, cp_uri2] if cp not in connection_points]
                        log.warning(f"Warning: Skipping connection {subject}. Required connection points not found: {missing_cps}")
                else:
                    log.warning(f"Warning: Connection {subject} has fewer than two 's223:connectsAt' points.")
        log.debug(f"Created {connections_created} connections")

        log.debug("Fifth pass: Mapping all properties and their parent relationships...")
        property_map = {}  # Stores URI -> property data dict
        property_parent_map = {}  # Stores prop_uri -> parent_uri

        # Gather all property data first
        for prop_uri, _, prop_type in g.triples((None, RDF.type, None)):
            if prop_type in Property.allowed_types:
                # several rdf:types (223 super classes, brick:*): keep the most specific 223 type
                known = property_map.get(prop_uri)
                if known is not None:
                    if Property.allowed_types.index(prop_type) > Property.allowed_types.index(known['type']):
                        known['type'] = prop_type
                    continue
                brick_classes = brickmod.brick_types(g, prop_uri)
                qudt_unit = g.value(prop_uri, QUDT.hasUnit)
                brick_unit = g.value(prop_uri, brickmod.BRICK.hasUnit)
                if qudt_unit is not None and brick_unit is not None and qudt_unit != brick_unit:
                    log.error(f"Error: unit mismatch on {prop_uri}: qudt:hasUnit {qudt_unit} != brick:hasUnit {brick_unit}")
                property_map[prop_uri] = {
                    'uri': prop_uri,
                    'type': prop_type,
                    'label': g.value(prop_uri, RDFS.label),
                    'comment': g.value(prop_uri, RDFS.comment),
                    'roles': _read_roles(g, prop_uri),   # not 223P for properties; carried along
                    'aspect': sorted(g.objects(prop_uri, S223.hasAspect)),   # first = Inspector aspect, rest kept
                    'enumeration_kind': g.value(prop_uri, S223.hasEnumerationKind),
                    'external_reference': brickmod.read_reference(g, prop_uri),
                    'brick_class': brick_classes[0] if brick_classes else None,
                    'internal_reference': g.value(prop_uri, S223.hasInternalReference),
                    'delta_quantity': str(g.value(prop_uri, QUDT.isDeltaQuantity)).lower() in ("true", "1"),
                    'value': g.value(prop_uri, S223.hasValue),
                    'medium': g.value(prop_uri, S223.ofMedium),
                    'unit': qudt_unit if qudt_unit is not None else brick_unit,
                    'quantity_kind': g.value(prop_uri, QUDT.hasQuantityKind),
                    'position_x': g.value(prop_uri, VISU.positionX),
                    'position_y': g.value(prop_uri, VISU.positionY),
                    'identifier': g.value(prop_uri, VISU.identifier),
                    'template_ref': g.value(prop_uri, VISU.template),
                    'parent_found': False,  # Flag to track if parent link exists
                    'parent_uri': None
                }
                # Provide defaults for visual properties if missing
                if property_map[prop_uri]['position_x'] is None:
                    property_map[prop_uri]['position_x'] = 0
                if property_map[prop_uri]['position_y'] is None:
                    property_map[prop_uri]['position_y'] = 0
                if property_map[prop_uri]['identifier'] is None:
                    property_map[prop_uri]['identifier'] = ''

        # Find the parent for each property using s223:hasProperty
        for parent_uri, _, prop_uri in g.triples((None, S223.hasProperty, None)):
            if prop_uri in property_map:
                property_parent_map[prop_uri] = parent_uri
                property_map[prop_uri]['parent_uri'] = parent_uri
                property_map[prop_uri]['parent_found'] = True

        log.debug(f"Found {len(property_map)} potential properties, {len(property_parent_map)} with direct s223:hasProperty links.")

        log.debug("Sixth pass: Creating Property instances...")
        properties_created = 0

        # Create Property objects and attach them
        for prop_uri, prop_data in property_map.items():
            if not prop_data['parent_found']:
                log.warning(f"Warning: Property {prop_uri} has no parent with s223:hasProperty relationship. Skipping.")
                continue

            parent_uri = prop_data['parent_uri']
            parent_object = None

            # Find the parent instance (can be ConnectableItem or ConnectionPoint)
            if parent_uri in created_items:
                # Check if it's a ConnectableItem (excluding PhysicalSpace)
                potential_parent = created_items[parent_uri]
                if isinstance(potential_parent, ConnectableItem):
                    parent_object = potential_parent
                elif isinstance(potential_parent, PhysicalSpace) and prop_data['value'] is not None:
                    # properties of a room are model-only quantities (not drawn)
                    try:
                        value = float(prop_data['value'])
                    except (TypeError, ValueError):
                        log.warning(f"Warning: non-numeric value on {prop_uri}, skipped.")
                        continue
                    potential_parent.quantities.append(SpaceQuantity(
                        str(prop_data['label']) if prop_data['label'] else "", value,
                        prop_data['unit'], prop_data['quantity_kind'], inst_uri=prop_uri))
                    created_props.append(prop_uri)
                    properties_created += 1
                    continue

            elif parent_uri in connection_points:
                parent_object = connection_points[parent_uri]

            elif parent_uri in connections:
                parent_object = connections[parent_uri]

            if not parent_object:
                log.error(f"Error: Parent object instance for URI {parent_uri} not found for property {prop_uri}. Skipping.")
                continue

            # Parent object must be ConnectableItem, ConnectionPoint or Connection
            if not isinstance(parent_object, (ConnectableItem, ConnectionPoint, Connection)):
                log.error(f"Error: Parent {parent_uri} (type: {type(parent_object)}) is not a valid type (ConnectableItem or ConnectionPoint) for property {prop_uri}. Skipping.")
                continue

            try:
                # print(f"Creating property {prop_uri} for parent {parent_uri}")

                position = QPointF(float(prop_data['position_x']), float(prop_data['position_y']))
                identifier = str(prop_data['identifier'])  # Already defaulted in pass 5

                # Create the Property instance
                prop = Property(
                    parent_item=parent_object,  # The actual QGraphicsItem instance
                    property_type=prop_data['type'],
                    inst_uri=prop_uri,
                    identifier=identifier,
                    unit=prop_data.get('unit'),
                    quantity_kind=prop_data.get('quantity_kind')
                )

                if isinstance(parent_object, Connection):
                    anchor = g.value(prop_uri, VISU.anchor)
                    has_layout = g.value(prop_uri, VISU.positionX) is not None
                    parent_object.place_property(prop, float(anchor) if anchor is not None else 0.5,
                                                 position if has_layout else None)
                else:
                    prop.setPos(position)

                # Set other attributes from loaded data
                if prop_data['label']: prop.label = str(prop_data['label'])
                if prop_data['comment']: prop.comment = str(prop_data['comment'])
                if prop_data['roles'][0] is not None:
                    prop.role, prop.extra_roles = prop_data['roles']
                if prop_data['aspect']:
                    # Files saved by older versions used the invalid URI s223:s223.Aspect-X
                    aspects = [rdflib.URIRef(str(a).replace(str(S223) + 's223.', str(S223)))
                               if str(a).startswith(str(S223) + 's223.') else a for a in prop_data['aspect']]
                    prop.aspect, prop.extra_aspects = aspects[0], aspects[1:]
                if prop_data['enumeration_kind']: prop.enumeration_kind = prop_data['enumeration_kind']
                if prop_data.get('template_ref'): prop.template_ref = str(prop_data['template_ref'])
                ref = prop_data['external_reference']
                if ref is not None and ref.protocol == "legacy":
                    log.debug(f"Converted plain-string external reference of {prop_uri} to a BACnet reference")
                    ref = brickmod.legacy_to_bacnet(ref)
                prop.external_reference = ref
                prop.brick_class = prop_data['brick_class']
                prop.internal_reference = prop_data['internal_reference']   # literals are dropped
                prop.delta_quantity = prop_data.get('delta_quantity', False)
                if prop_data['value'] is not None:
                    prop.value = str(prop_data['value'])
                    prop.loaded_value = prop_data['value']   # written back unchanged (_value_node)
                if prop_data['medium']: prop.medium = prop_data['medium']
                # QUDT already set via constructor

                # Debug print attributes
                # print(f'  Property {prop_uri} attributes:')
                # print(f'    - label: {prop.label}')
                # print(f'    - comment: {prop.comment}')
                # ... etc ...

                # Add to scene if not already added by parenting
                if parent_object.scene() and not prop.scene():
                    scene.addItem(prop)

                # Ensure position is calculated correctly after adding to scene/parent
                # prop.update_position()

                # parent_class = parent_object.__class__.__name__
                # prop_class = prop.__class__.__name__
                # print(f"  Successfully created {prop_class} {prop_uri} for parent {parent_class} {parent_uri}")
                # print(f"  Property position: relative ({prop.relative_x}, {prop.relative_y}), scene pos: ({prop.scenePos().x()}, {prop.scenePos().y()})")

                created_props.append(prop_uri)
                properties_created += 1

            except Exception as e:
                log.error(f"Error creating Property instance {prop_uri}: {e}")
                log.debug("traceback", exc_info=True)

        log.debug(f"Created {properties_created} properties")

        # --- Pass 7: Create System Items ---
        log.debug("Seventh pass: Creating System items...")
        systems_created = 0
        for subject, p, o in g.triples((None, RDF.type, S223.System)):
            if subject in created_items:  # Should not happen if logic is correct, but check anyway
                log.warning(f"Warning: System {subject} seems to be already created as another type ({type(created_items[subject])}). Skipping.")
                continue

            log.debug(f"Creating System: {subject}")
            # Create SystemItem instance, initially with no members
            system_item = SystemItem(members=[], inst_uri=subject)

            # Load common properties
            label = g.value(subject, RDFS.label)
            comment = g.value(subject, RDFS.comment)
            role, extra_roles = _read_roles(g, subject)
            if label: system_item.label = str(label)
            if comment: system_item.comment = str(comment)
            if role:
                system_item.role, system_item.extra_roles = role, extra_roles

            # Find and add members
            members_added_count = 0
            for member_uri in g.objects(subject, S223.hasMember):
                if member_uri in created_items:
                    member_item = created_items[member_uri]
                    # Ensure member is a ConnectableItem and NOT Domain/PhysicalSpace
                    if isinstance(member_item, ConnectableItem) and not isinstance(member_item,
                                                                                   (DomainSpace, PhysicalSpace)):
                        if system_item.add_member(member_item):  # add_member updates the set
                            # print(f"  Added member {member_uri} to system {subject}")
                            members_added_count += 1
                        else:
                            log.warning(f"Warning: Failed to add member {member_uri} to system {subject} (already member?).")
                    else:
                        log.warning(f"Warning: Member {member_uri} for system {subject} is not a valid ConnectableItem type (it's {type(member_item)}). Skipping member.")
                else:
                    log.warning(f"Warning: Member item {member_uri} not found in created_items for system {subject}. Skipping member.")

            log.debug(f"  Added {members_added_count} members to system {subject}")

            # Add the system item to the scene
            scene.addItem(system_item)
            created_items[subject] = system_item  # Add to lookup map

            # Update the bounding rectangle *after* all members are potentially added
            system_item.update_bounding_rect()

            systems_created += 1

        log.debug(f"Created {systems_created} systems")

        # --- Zones ---
        for subject in set(g.subjects(RDF.type, S223.Zone)):
            members = [domain_spaces[m] for m in g.objects(subject, S223.hasDomainSpace) if m in domain_spaces]
            domain = g.value(subject, S223.hasDomain)
            zone = ZoneItem(members=members, inst_uri=subject,
                            domain=domain if isinstance(domain, rdflib.URIRef) else None)
            label = g.value(subject, RDFS.label)
            comment = g.value(subject, RDFS.comment)
            if label: zone.label = str(label)
            if comment: zone.comment = str(comment)
            scene.addItem(zone)
            zone.update_bounding_rect()
            created_items[subject] = zone

        # Diagram pages and proxies (app/scene/pages.py). Imports / templates get fresh IRIs: their content
        # lands on the main page without proxies.
        pages = getattr(scene, 'pages', None)
        if pages is not None and not remap_uris:
            pages.load(g, created_items, connections)

        log.debug("Performing final updates...")
        # Final updates for items that might depend on others being fully loaded
        for item_uri, item in created_items.items():
            if isinstance(item, ConnectableItem):
                # Ensure CPs and their properties are positioned correctly relative to the final parent state
                item.update_connection_points()
                item.update_properties()  # Update properties attached directly to the connectable
                item.update()  # General Qt update
            elif isinstance(item, PhysicalSpace):
                item.update()  # Update visual state if needed (e.g., for contained/enclosed counts)
            elif isinstance(item, SystemItem):
                item.update_bounding_rect()  # Ensure bounding box is correct

        # Update connections as parent positions might have shifted
        for item in scene.items():
            if isinstance(item, Connection):
                item.update_path()

        relations.refresh_z_order(scene)
        scene.update()  # Force a full scene redraw

        # keep what the builder does not handle, report what was not drawn (core/model_io.py)
        created = set(created_items) | set(connection_points) | set(connections) | set(created_props)
        orphans = model_io.passthrough_of(scene).collect(g, created)
        previous = getattr(scene, 'unplaced_items', None) or []
        scene.unplaced_items = [i for i in previous if i.scene() is scene] + unplaced
        scene.load_report = {
            'unplaced': len(unplaced),
            'not_drawn': len(orphans),          # subjects kept only as triples (unknown/untyped)
            'not_drawn_examples': sorted(str(o) for o in orphans)[:20],
            'derived_dropped': model_io.count_derived(g),
        }
        if orphans:
            log.warning(f"Warning: {len(orphans)} subject(s) could not be drawn and are kept unchanged "
                  f"in the file, e.g. {scene.load_report['not_drawn_examples'][:5]}")

        log.debug(f"Loading completed successfully")
        return True

    except Exception as e:
        log.error(f"Error loading diagram from {filepath}: {e}")
        log.debug("traceback", exc_info=True)  # Print detailed traceback
        # Optionally clear the scene again on error to avoid partial loads
        # scene.clear()
        # if view and hasattr(view, '_draw_grid'):
        #      QTimer.singleShot(0, view._draw_grid)
        return False
