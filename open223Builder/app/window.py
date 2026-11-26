import contextlib
import io
import os
import re
import traceback

from typing import Dict, Optional
from rdflib import Literal

from PyQt5.QtCore import QSettings, QSize
from PyQt5.QtGui import QIcon
from PyQt5.QtSvg import QSvgRenderer

from PyQt5.QtWidgets import (
    QGraphicsItem, QGraphicsEllipseItem, QGraphicsPathItem, QGraphicsScene, QGraphicsView,
    QGraphicsLineItem, QGraphicsRectItem, QTreeWidgetItem, QWidget, QTreeWidget, QFormLayout,
    QLabel, QLineEdit, QPushButton, QVBoxLayout, QHBoxLayout, QComboBox, QMainWindow, QDockWidget,
    QApplication, QDialog, QDoubleSpinBox, QMessageBox, QTabWidget, QStyle, QMenu, QFileDialog,
    QCheckBox, QInputDialog,
)

from PyQt5.QtGui import (
    QPixmap, QDrag, QDragMoveEvent, QDragEnterEvent
)

from open223Builder.ontology.namespaces import (
    S223, VISU, BLDG, RDF, RDFS, QUDT, QUDTQK
)

from open223Builder.library import connectable_library, domain_styles, NO_DOMAIN_STYLE, domain_default_media
from open223Builder.ontology.catalog import load_catalog, PALETTE_ROOTS
from open223Builder.validation import S223Validator
import open223Builder.enumerations as enums
from open223Builder.app.export import content_rect, export_svg, export_pdf
from open223Builder.app.live_validation import LiveValidator
from open223Builder.app.templates import TemplateBrowser

from open223Builder.app.dialogs import RelationshipDialog, AddPropertyDialog, AddConnectionPointDialog
import open223Builder.app.widgets as properties
from open223Builder.app.items import *


TEMPLATE_MIME = "application/x-open223-template"


def popup(window_title: str, text: str):
    msg = QMessageBox()
    msg.setWindowTitle(window_title)
    msg.setText(text)
    msg.setIcon(QMessageBox.Information)
    msg.setStandardButtons(QMessageBox.Ok)
    msg.exec_()


def push_command_to_scene(scene, command: 'Command'):
    if hasattr(scene, 'command_history'):
        return scene.command_history.push(command)

    return None


def find_status_bar(item):
    if isinstance(item, QMainWindow):
        return item.statusBar()
    elif isinstance(item, QWidget):
        return find_status_bar(item.parent())


def save_to_turtle(scene: QGraphicsScene, filepath: str) -> bool:
    """Serialize the scene to a Turtle file. Returns True on success."""
    g = scene_to_graph(scene)
    try:
        g.serialize(destination=filepath, format="turtle")
        print(f"Canvas saved successfully to {filepath} with {len(g)} triples.")
        return True
    except Exception as e:
        print(f"Error saving canvas to {filepath}: {e}")
        traceback.print_exc()
        return False


def _top_level(item):
    while item.parentItem() is not None:
        item = item.parentItem()
    return item


def scene_to_graph(scene: QGraphicsScene, only_items=None) -> rdflib.Graph:
    """
    Build the RDF graph (s223 model + VISU layout) for the canvas.

    only_items: optional collection of selected items. If given, only these items, their
    connection points/properties, connections between them and systems among them are exported.
    """
    if only_items is None:
        all_items = list(scene.items())
    else:
        selected = {_top_level(i) for i in only_items}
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
    g.bind("s223", S223)
    g.bind("visu", VISU)
    g.bind("bldg", BLDG)
    g.bind("rdf", RDF)
    g.bind("rdfs", RDFS)
    g.bind("qudt", QUDT)  # Bind QUDT namespace
    g.bind("qudtqk", QUDTQK)  # Bind QuantityKind if used explicitly

    processed_uris = set()  # Keep track of URIs whose details have been fully saved

    def add_common_properties(item_uri, item):

        if hasattr(item, "label") and item.label:
            g.add((item_uri, RDFS.label, Literal(item.label, datatype=rdflib.XSD.string)))
        if hasattr(item, "comment") and item.comment:
            g.add((item_uri, RDFS.comment, Literal(item.comment, datatype=rdflib.XSD.string)))
        if hasattr(item, "role") and item.role:
            g.add((item_uri, S223.hasRole, item.role))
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

        # Add Property-specific details
        g.add((prop_uri, VISU.positionX, Literal(prop.x(), datatype=rdflib.XSD.float)))
        g.add((prop_uri, VISU.positionY, Literal(prop.y(), datatype=rdflib.XSD.float)))
        g.add((prop_uri, VISU.identifier, Literal(prop.identifier, datatype=rdflib.XSD.string)))

        if prop.aspect:
            g.add((prop_uri, S223.hasAspect, prop.aspect))
        if prop.external_reference:
            g.add((prop_uri, S223.hasExternalReference, Literal(prop.external_reference, datatype=rdflib.XSD.string)))
        if prop.internal_reference:
            g.add((prop_uri, S223.hasInternalReference, Literal(prop.internal_reference, datatype=rdflib.XSD.string)))
        if prop.value:
            g.add((prop_uri, S223.hasValue, Literal(prop.value, datatype=rdflib.XSD.float)))
        if prop.medium:
            g.add((prop_uri, S223.hasMedium, rdflib.URIRef(prop.medium)))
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
    print("Saving: Processing ConnectableItems...")
    for item in all_items:
        if isinstance(item, ConnectableItem) and item.inst_uri not in processed_uris:
            item_uri = item.inst_uri
            print(f"  Saving ConnectableItem: {item_uri}")
            add_common_properties(item_uri, item)  # Adds RDF.type, label, comment, role

            # Add visual properties
            g.add((item_uri, VISU.positionX, Literal(item.scenePos().x(), datatype=rdflib.XSD.float)))
            g.add((item_uri, VISU.positionY, Literal(item.scenePos().y(), datatype=rdflib.XSD.float)))
            g.add((item_uri, VISU.rotation, Literal(item.rotation(), datatype=rdflib.XSD.integer)))
            if isinstance(item, DomainSpace):
                g.add((item_uri, VISU.width, Literal(item.width, datatype=rdflib.XSD.float)))
                g.add((item_uri, VISU.height, Literal(item.height, datatype=rdflib.XSD.float)))
                if getattr(item, 'domain', None):
                    g.add((item_uri, S223.hasDomain, item.domain))

            # Equipment -> PhysicalSpace location
            if getattr(item, 'physical_location_uri', None):
                g.add((item_uri, S223.hasPhysicalLocation, item.physical_location_uri))

            # s223 requires exactly one medium on a Junction: use the most common medium of its connection points
            if item.type_uri == S223.Junction:
                cp_media = [cp.medium for cp in getattr(item, 'connection_points', []) if cp.medium]
                if cp_media:
                    g.add((item_uri, S223.hasMedium, max(set(cp_media), key=cp_media.count)))

            # Add link to contained items (ConnectableItem -> ConnectableItem)
            if hasattr(item, "contained_items"):
                # Ensure contained items are ConnectableItems (not Domain/Physical)
                valid_contained = [ci for ci in item.contained_items if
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
                    print(f"    Added s223:hasObservationLocation: {item_uri} -> {item.observation_location_uri}")
                else:
                    print(f"    Warning: Observation location target {item.observation_location_uri} for {item_uri} not found in scene. Relationship not saved.")

    # Pass 2: Process PhysicalSpaces
    print("Saving: Processing PhysicalSpaces...")
    for item in all_items:
        if isinstance(item, PhysicalSpace) and item.inst_uri not in processed_uris:
            item_uri = item.inst_uri
            print(f"  Saving PhysicalSpace: {item_uri}")
            add_common_properties(item_uri, item)  # Adds RDF.type, label, comment, role

            # Add visual properties
            g.add((item_uri, VISU.positionX, Literal(item.scenePos().x(), datatype=rdflib.XSD.float)))
            g.add((item_uri, VISU.positionY, Literal(item.scenePos().y(), datatype=rdflib.XSD.float)))
            g.add((item_uri, VISU.width, Literal(item.width, datatype=rdflib.XSD.float)))
            g.add((item_uri, VISU.height, Literal(item.height, datatype=rdflib.XSD.float)))

            # Add link to contained items (PhysicalSpace -> PhysicalSpace)
            if hasattr(item, "contained_items"):
                # Ensure contained items are PhysicalSpaces
                valid_contained = [ci for ci in item.contained_items if isinstance(ci, PhysicalSpace)]
                for contained_item in valid_contained:
                    g.add((item_uri, S223.contains, contained_item.inst_uri))

            # Add link to enclosed DomainSpaces
            if hasattr(item, "enclosed_domain_spaces"):
                existing = {getattr(i, 'inst_uri', None) for i in all_items if isinstance(i, DomainSpace)}
                for domain_space_uri in item.enclosed_domain_spaces:
                    if domain_space_uri in existing:
                        g.add((item_uri, S223.encloses, domain_space_uri))

            processed_uris.add(item_uri)  # Mark PhysicalSpace as processed

    # Pass 3: Process Connections
    print("Saving: Processing Connections...")
    for item in all_items:
        if isinstance(item, Connection) and item.inst_uri not in processed_uris:
            conn_uri = item.inst_uri
            print(f"  Saving Connection: {conn_uri}")
            add_common_properties(conn_uri, item)  # Adds RDF.type, label, comment, role
            if item.source and item.source.medium:
                g.add((conn_uri, S223.hasMedium, item.source.medium))

            # Add connection-specific links
            if item.source and item.target:
                g.add((conn_uri, S223.connectsAt, item.source.inst_uri))
                g.add((conn_uri, S223.connectsAt, item.target.inst_uri))
                # Also add the inverse connectsThrough properties
                g.add((item.source.inst_uri, S223.connectsThrough, conn_uri))
                g.add((item.target.inst_uri, S223.connectsThrough, conn_uri))
            else:
                print(f"Warning: Connection {conn_uri} is missing source or target. Links not saved.")

            if getattr(item, 'routing', Connection.ROUTING_ORTHOGONAL) != Connection.ROUTING_ORTHOGONAL:
                g.add((conn_uri, VISU.routing, Literal(item.routing, datatype=rdflib.XSD.string)))
            if getattr(item, 'route_mid', None) is not None:
                g.add((conn_uri, VISU.routeMid, Literal(float(item.route_mid), datatype=rdflib.XSD.float)))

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
                g.add((zone_uri, S223.hasDomainSpace, member.inst_uri))
            processed_uris.add(zone_uri)

    # Pass 4: Process Systems
    print("Saving: Processing Systems...")
    for item in all_items:
        if isinstance(item, SystemItem) and not isinstance(item, ZoneItem) and item.inst_uri not in processed_uris:
            sys_uri = item.inst_uri
            print(f"  Saving System: {sys_uri}")
            add_common_properties(sys_uri, item)  # Adds RDF.type, label, comment, role

            # Add links to members
            if hasattr(item, "members"):
                for member in item.members:
                    # Ensure member is a valid type before linking
                    if isinstance(member, ConnectableItem) and not isinstance(member, (DomainSpace, PhysicalSpace)):
                        g.add((sys_uri, S223.hasMember, member.inst_uri))
                    else:
                        print(
                            f"Warning: System {sys_uri} contains invalid member type {type(member)} ({member.inst_uri}). Link not saved.")

            processed_uris.add(sys_uri)  # Mark System as processed

    # Final check: Ensure all CPs and Properties were processed (e.g., if orphaned)
    # This shouldn't be necessary with the current logic but can be a safety check.
    print("Saving: Final check for orphaned CPs/Properties...")
    for item in all_items:
        if isinstance(item, ConnectionPoint):
            save_connection_point_details(item)  # Will do nothing if already processed
        elif isinstance(item, Property):
            save_property_details(item)  # Will do nothing if already processed

    return g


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

        print(f"Replacing URIs in namespace: {namespace_uri}")

        # First pass: build mapping dictionary
        for s, p, o in graph:
            for node in (s, p, o):
                if isinstance(node, rdflib.URIRef) and str(node).startswith(namespace_uri):
                    if node not in uri_map:
                        uri_map[node] = rdflib.URIRef(f"{namespace_uri}{short_uuid()}")
                        print(f"Mapping: {node} -> {uri_map[node]}")

        print(f"Found {len(uri_map)} URIs to replace")

        # Second pass: construct new graph with replaced URIs
        for s, p, o in graph:
            new_graph.add((uri_map.get(s, s), uri_map.get(p, p), uri_map.get(o, o)))

        # Print all replacements
        for k, v in uri_map.items():
            print(f"Replaced {k} with {v}")

        return new_graph

    g = rdflib.Graph()

    try:
        print("Parsing Turtle file...")
        g.parse(filepath, format="turtle")
        print(f"Parsed graph with {len(g)} triples")

        # Replace URIs in the specified namespace
        if remap_uris:
            g = replace_uris_in_namespace(g, BLDG)

        created_items = {}  # Stores URI -> QGraphicsItem instance mapping
        connection_points = {}  # Stores URI -> ConnectionPoint instance mapping
        domain_spaces = {}  # Stores URI -> DomainSpace instance mapping (subset of created_items)

        print("First pass: Creating PhysicalSpace and ConnectableItems...")
        components_created = 0

        # --- Pass 1: Create Physical Spaces ---
        physical_space_types = {S223.PhysicalSpace} | {
            S223[name] for name in load_catalog().classes if load_catalog().is_a(S223[name], 'PhysicalSpace')}
        physical_space_triples = [t for t in g.triples((None, RDF.type, None)) if t[2] in physical_space_types]
        for subject, p, o in physical_space_triples:
            print(f"Creating PhysicalSpace: {subject}")
            physical_space = PhysicalSpace(inst_uri=subject, type_uri=o)
            x = g.value(subject, VISU.positionX)
            y = g.value(subject, VISU.positionY)
            width = g.value(subject, VISU.width)
            height = g.value(subject, VISU.height)
            if x and y: physical_space.setPos(float(x), float(y))
            if width: physical_space.width = float(width)
            if height: physical_space.height = float(height)
            label = g.value(subject, RDFS.label)
            comment = g.value(subject, RDFS.comment)
            role = g.value(subject, S223.hasRole)
            if label: physical_space.label = str(label)
            if comment: physical_space.comment = str(comment)
            if role: physical_space.role = role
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
                print(f"Creating DomainSpace: {subject}")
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
                print(f"Creating ConnectableItem (Equipment): {subject} of type {item_type}")
                connectable = ConnectableItem(type_uri=item_type, inst_uri=subject)
                # Load default CPs first, then remove them before adding saved ones
                default_cps = connectable.connection_points.copy()
                for cp in default_cps:
                    # Don't remove from scene here, just from the item's list
                    connectable.connection_points.remove(cp)
                    # We don't add default CPs to the scene initially when loading
            else:
                print(f"Skipping unknown item type: {item_type} for subject {subject}")
                continue  # Skip to next triple if type is not recognized

            # --- Common setup for created ConnectableItem ---
            if connectable:

                obs_loc_uri = g.value(subject, S223.hasObservationLocation)
                if obs_loc_uri and isinstance(obs_loc_uri, rdflib.URIRef):
                    connectable.observation_location_uri = obs_loc_uri
                    print(f"  Found observation location link: {subject} -> {obs_loc_uri}")

                location_uri = g.value(subject, S223.hasPhysicalLocation)
                if location_uri and isinstance(location_uri, rdflib.URIRef):
                    connectable.physical_location_uri = location_uri
                    print(f"  Found physical location link: {subject} -> {location_uri}")

                x = g.value(subject, VISU.positionX)
                y = g.value(subject, VISU.positionY)
                rotation = g.value(subject, VISU.rotation)
                if x and y:
                    connectable.setPos(float(x), float(y))
                if rotation is not None:
                    connectable.setRotation(float(rotation))

                label = g.value(subject, RDFS.label)
                comment = g.value(subject, RDFS.comment)
                role = g.value(subject, S223.hasRole)
                if label:
                    connectable.label = str(label)
                if comment:
                    connectable.comment = str(comment)
                if role:
                    connectable.role = role

                scene.addItem(connectable)
                created_items[subject] = connectable
                components_created += 1

        print(f"Created {components_created} component items (PhysicalSpace, ConnectableItem, DomainSpace)")

        print("Second pass: Processing container relationships (contains, encloses)...")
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

                if valid_containment:
                    # Use the item's add_item method which handles parenting
                    contained_scene_pos = contained.scenePos()
                    if hasattr(container, 'add_item') and container.add_item(
                            contained):  # Calls contained.setParentItem(container)
                        contained.setPos(container.mapFromScene(contained_scene_pos))
                        print(f"Creating 'contains' relationship: {container.inst_uri} contains {contained.inst_uri}")

                        # --- CHANGE ---
                        # REMOVE the explicit position mapping and setting below.
                        # The item 'contained' was placed at its scene coordinates in Pass 1.
                        # Calling add_item -> setParentItem adjusts its internal pos()
                        # relative to the container, preserving the visual scene position.
                        # No further explicit setPos is needed here.
                        #
                        # contained_scene_pos = contained.scenePos() # Not needed now
                        # new_relative_pos = container.mapFromScene(contained_scene_pos) # Not needed now
                        # contained.setPos(new_relative_pos) # REMOVED
                        # --- END CHANGE ---

                        relationships_processed += 1
                    else:
                        print(f"Warning: Failed to add {contained.inst_uri} to {container.inst_uri} via add_item.")
                else:
                    print(
                        f"Warning: Invalid 'contains' relationship between {type(container)} ({subject}) and {type(contained)} ({o})")
            else:
                missing = [str(i) for i in (subject, o) if i not in created_items]
                print(f"Warning: Items not found for 'contains': {missing}")

        # --- Pass 2b: Process 'encloses' (Physical -> Domain) ---
        for subject, p, o in g.triples((None, S223.encloses, None)):
            if subject in created_items and o in domain_spaces:  # Check specific domain_spaces dict
                container = created_items[subject]
                domain_space = domain_spaces[o]
                if isinstance(container, PhysicalSpace):
                    # Use the item's method if it exists, otherwise update the set directly
                    container.encloses_domain_space(domain_space)
                    # Drawn inside the room -> make it a child so it moves with the room
                    room_rect = container.sceneBoundingRect()
                    if room_rect.contains(domain_space.sceneBoundingRect().center()) and \
                            domain_space.parentItem() is None:
                        move_into_room(domain_space, container)
                    print(f"Creating 'encloses' relationship: {container.inst_uri} encloses {domain_space.inst_uri}")
                    container.update()  # Update visual if needed
                    relationships_processed += 1
                else:
                    print(f"Warning: 'encloses' subject {container.inst_uri} is not a PhysicalSpace")
            else:
                missing = []
                if subject not in created_items: missing.append(f"container {subject}")
                if o not in domain_spaces: missing.append(f"domain space {o}")
                print(f"Warning: Items not found for 'encloses': {missing}")
        print(f"Processed {relationships_processed} container relationships")

        print("Third pass: Processing connection points...")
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
                        'label': g.value(subject, RDFS.label),
                        'comment': g.value(subject, RDFS.comment),
                        'role': g.value(subject, S223.hasRole)  # Added role
                    }
                else:
                    print(f"Warning: Connection point {subject} is missing 's223:isConnectionPointOf' parent link.")

        # Now create the CP objects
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

                    print(f"Creating connection point {cp_uri} for {parent_uri} at ({rel_x}, {rel_y})")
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
                        if data['role']: cp.role = data['role']  # Assuming role is stored directly

                        print(f"Adding connection point {cp_uri} to parent {parent_uri}")

                        if not cp.scene():
                            scene.addItem(cp)

                        cp.update_position()  # Ensure visual position is correct

                        connection_points[cp_uri] = cp  # Store for connection pass
                        connection_points_processed += 1
                    except Exception as e:
                        print(f"Error creating ConnectionPoint {cp_uri}: {e}")
                        traceback.print_exc()
                else:
                    print(
                        f"Parent component {parent_uri} for CP {cp_uri} is not a ConnectableItem (it's a {type(parent)}). Skipping CP.")
            else:
                print(
                    f"Parent component {parent_uri} not found in created_items for connection point {cp_uri}. Skipping CP.")
        print(f"Processed {connection_points_processed} connection points")

        print("Fourth pass: Creating connections...")
        connections_created = 0
        # Iterate through connection types
        for subject, p, o in g.triples((None, RDF.type, None)):
            if o in Connection.allowed_types:
                connects_at_uris = list(g.objects(subject, S223.connectsAt))
                if len(connects_at_uris) >= 2:
                    cp_uri1 = connects_at_uris[0]
                    cp_uri2 = connects_at_uris[1]

                    # Check if both connection points were successfully created
                    if cp_uri1 in connection_points and cp_uri2 in connection_points:
                        source_cp = connection_points[cp_uri1]
                        target_cp = connection_points[cp_uri2]

                        # Check if points are already connected (important for loading)
                        if not source_cp.connected_to and not target_cp.connected_to:
                            # Check if connection is possible (optional, but good practice)
                            if source_cp._connection_is_possible(target_cp):
                                try:
                                    print(f"Creating connection {subject} between {cp_uri1} and {cp_uri2}")
                                    connection = Connection(source=source_cp, target=target_cp, type_uri=o,
                                                            inst_uri=subject)

                                    # Load common properties
                                    label = g.value(subject, RDFS.label)
                                    comment = g.value(subject, RDFS.comment)
                                    role = g.value(subject, S223.hasRole)  # Added role
                                    if label: connection.label = str(label)
                                    if comment: connection.comment = str(comment)
                                    if role: connection.role = role  # Assuming role is stored
                                    routing = g.value(subject, VISU.routing)
                                    if routing is not None and str(routing) in (Connection.ROUTING_ORTHOGONAL, Connection.ROUTING_STRAIGHT):
                                        connection.routing = str(routing)
                                    route_mid = g.value(subject, VISU.routeMid)
                                    if route_mid is not None:
                                        connection.route_mid = float(route_mid)
                                    connection.update_path()

                                    scene.addItem(connection)
                                    connections_created += 1
                                except ValueError as ve:
                                    print(
                                        f"Error creating connection {subject}: Invalid connection type or setup - {ve}")
                                except Exception as e:
                                    print(f"Error creating connection {subject}: {e}")
                                    traceback.print_exc()
                            else:
                                print(
                                    f"Warning: Skipping connection {subject}. Connection between {cp_uri1} ({source_cp.type_uri}, {source_cp.medium}) and {cp_uri2} ({target_cp.type_uri}, {target_cp.medium}) is not allowed.")
                        else:
                            connected_uris = []
                            if source_cp.connected_to: connected_uris.append(str(cp_uri1))
                            if target_cp.connected_to: connected_uris.append(str(cp_uri2))
                            print(
                                f"Warning: Cannot create connection {subject} - one or both points ({', '.join(connected_uris)}) already connected.")
                    else:
                        missing_cps = [str(cp) for cp in [cp_uri1, cp_uri2] if cp not in connection_points]
                        print(
                            f"Warning: Skipping connection {subject}. Required connection points not found: {missing_cps}")
                else:
                    print(f"Warning: Connection {subject} has fewer than two 's223:connectsAt' points.")
        print(f"Created {connections_created} connections")

        print("Fifth pass: Mapping all properties and their parent relationships...")
        property_map = {}  # Stores URI -> property data dict
        property_parent_map = {}  # Stores prop_uri -> parent_uri

        # Gather all property data first
        for prop_uri, _, prop_type in g.triples((None, RDF.type, None)):
            if prop_type in Property.allowed_types:
                property_map[prop_uri] = {
                    'uri': prop_uri,
                    'type': prop_type,
                    'label': g.value(prop_uri, RDFS.label),
                    'comment': g.value(prop_uri, RDFS.comment),
                    'role': g.value(prop_uri, S223.hasRole),  # Added role
                    'aspect': g.value(prop_uri, S223.hasAspect),
                    'external_reference': g.value(prop_uri, S223.hasExternalReference),
                    'internal_reference': g.value(prop_uri, S223.hasInternalReference),
                    'value': g.value(prop_uri, S223.hasValue),
                    'medium': g.value(prop_uri, S223.hasMedium),
                    'unit': g.value(prop_uri, QUDT.hasUnit),
                    'quantity_kind': g.value(prop_uri, QUDT.hasQuantityKind),
                    'position_x': g.value(prop_uri, VISU.positionX),
                    'position_y': g.value(prop_uri, VISU.positionY),
                    'identifier': g.value(prop_uri, VISU.identifier),
                    'parent_found': False,  # Flag to track if parent link exists
                    'parent_uri': None
                }
                print('positionX', g.value(prop_uri, VISU.positionX))
                print('positionY', g.value(prop_uri, VISU.positionY))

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

        print(
            f"Found {len(property_map)} potential properties, {len(property_parent_map)} with direct s223:hasProperty links.")

        print("Sixth pass: Creating Property instances...")
        properties_created = 0

        # Create Property objects and attach them
        for prop_uri, prop_data in property_map.items():
            if not prop_data['parent_found']:
                print(f"Warning: Property {prop_uri} has no parent with s223:hasProperty relationship. Skipping.")
                continue

            parent_uri = prop_data['parent_uri']
            parent_object = None

            # Find the parent instance (can be ConnectableItem or ConnectionPoint)
            if parent_uri in created_items:
                # Check if it's a ConnectableItem (excluding PhysicalSpace)
                potential_parent = created_items[parent_uri]
                if isinstance(potential_parent, ConnectableItem):
                    parent_object = potential_parent

            elif parent_uri in connection_points:
                parent_object = connection_points[parent_uri]

            if not parent_object:
                print(
                    f"Error: Parent object instance for URI {parent_uri} not found for property {prop_uri}. Skipping.")
                continue

            # Parent object must be ConnectableItem or ConnectionPoint
            if not isinstance(parent_object, (ConnectableItem, ConnectionPoint)):
                print(
                    f"Error: Parent {parent_uri} (type: {type(parent_object)}) is not a valid type (ConnectableItem or ConnectionPoint) for property {prop_uri}. Skipping.")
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

                prop.setPos(position)

                # Set other attributes from loaded data
                if prop_data['label']: prop.label = str(prop_data['label'])
                if prop_data['comment']: prop.comment = str(prop_data['comment'])
                if prop_data['role']: prop.role = prop_data['role']  # Assuming role stored directly
                if prop_data['aspect']:
                    aspect = prop_data['aspect']
                    # Files saved by older versions used the invalid URI s223:s223.Aspect-X
                    if str(aspect).startswith(str(S223) + 's223.'):
                        aspect = rdflib.URIRef(str(aspect).replace(str(S223) + 's223.', str(S223)))
                    prop.aspect = aspect
                if prop_data['external_reference']: prop.external_reference = str(prop_data['external_reference'])
                if prop_data['internal_reference']: prop.internal_reference = str(prop_data['internal_reference'])
                if prop_data['value'] is not None: prop.value = str(prop_data['value'])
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

                properties_created += 1

            except Exception as e:
                print(f"Error creating Property instance {prop_uri}: {e}")
                traceback.print_exc()

        print(f"Created {properties_created} properties")

        # --- Pass 7: Create System Items ---
        print("Seventh pass: Creating System items...")
        systems_created = 0
        for subject, p, o in g.triples((None, RDF.type, S223.System)):
            if subject in created_items:  # Should not happen if logic is correct, but check anyway
                print(
                    f"Warning: System {subject} seems to be already created as another type ({type(created_items[subject])}). Skipping.")
                continue

            print(f"Creating System: {subject}")
            # Create SystemItem instance, initially with no members
            system_item = SystemItem(members=[], inst_uri=subject)

            # Load common properties
            label = g.value(subject, RDFS.label)
            comment = g.value(subject, RDFS.comment)
            role = g.value(subject, S223.hasRole)
            if label: system_item.label = str(label)
            if comment: system_item.comment = str(comment)
            if role: system_item.role = role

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
                            print(f"Warning: Failed to add member {member_uri} to system {subject} (already member?).")
                    else:
                        print(
                            f"Warning: Member {member_uri} for system {subject} is not a valid ConnectableItem type (it's {type(member_item)}). Skipping member.")
                else:
                    print(
                        f"Warning: Member item {member_uri} not found in created_items for system {subject}. Skipping member.")

            print(f"  Added {members_added_count} members to system {subject}")

            # Add the system item to the scene
            scene.addItem(system_item)
            created_items[subject] = system_item  # Add to lookup map

            # Update the bounding rectangle *after* all members are potentially added
            system_item.update_bounding_rect()

            systems_created += 1

        print(f"Created {systems_created} systems")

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

        print("Performing final updates...")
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

        scene.update()  # Force a full scene redraw

        print(f"Loading completed successfully")
        return True

    except Exception as e:
        print(f"Error loading diagram from {filepath}: {e}")
        traceback.print_exc()  # Print detailed traceback
        # Optionally clear the scene again on error to avoid partial loads
        # scene.clear()
        # if view and hasattr(view, '_draw_grid'):
        #      QTimer.singleShot(0, view._draw_grid)
        return False


def _type_icon(type_uri, size: int = 18) -> QIcon:
    """Small icon of a class: its symbol (or the inherited one), else a generic box."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    svg = resolve_svg(type_uri) if type_uri not in (S223.PhysicalSpace, S223.DomainSpace) else None
    if svg:
        renderer = QSvgRenderer(QByteArray(svg.encode()))
        view = renderer.viewBoxF()
        scale = (size - 2) / max(view.width(), view.height(), 1)
        w, h = view.width() * scale, view.height() * scale
        renderer.render(painter, QRectF((size - w) / 2, (size - h) / 2, w, h))
    else:
        dashed = type_uri == S223.DomainSpace or load_catalog().is_a(type_uri, 'DomainSpace')
        painter.setPen(QPen(QColor(90, 90, 90), 1, Qt.DashLine if dashed else Qt.SolidLine))
        painter.setBrush(QBrush(QColor(235, 235, 235)))
        painter.drawRoundedRect(QRectF(2, 3, size - 4, size - 6), 3, 3)
    painter.end()
    return QIcon(pixmap)


class EntityBrowser(QWidget):
    """
    Palette of all 223P classes (Equipment, Junction, DomainSpace, PhysicalSpace) built from the
    ontology. Classes with a hand-drawn symbol are shown in bold; the others get a generic box.
    """

    def __init__(self, parent: QWidget = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter classes…")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        layout.addWidget(self.filter)

        self.tree = _EntityTree()
        layout.addWidget(self.tree)

        self.only_symbols = QCheckBox("Only classes with symbol")
        self.only_symbols.toggled.connect(lambda _: self._apply_filter(self.filter.text()))
        layout.addWidget(self.only_symbols)

        self._populate()

    def _populate(self):
        catalog = load_catalog()
        self.tree.clear()
        bold = QFont()
        bold.setBold(True)

        def add(parent_widget, name, depth=0):
            type_uri = S223[name]
            item = QTreeWidgetItem(parent_widget)
            item.setText(0, split_camel_case(name))
            item.setIcon(0, _type_icon(type_uri))
            item.setData(0, Qt.UserRole, type_uri)
            comment = catalog.comment(type_uri)
            item.setToolTip(0, f"s223:{name}\n\n{comment}" if comment else f"s223:{name}")
            has_symbol = type_uri in svg_library or name in ('PhysicalSpace', 'DomainSpace')
            item.setData(0, Qt.UserRole + 1, has_symbol)
            if has_symbol:
                item.setFont(0, bold)
            if depth < 12:
                for child in catalog.children.get(name, []):
                    add(item, child, depth + 1)
            return item

        if not catalog.classes:
            # Ontology not available: fall back to the hand-made library
            self._populate_from_library()
            return

        for root in PALETTE_ROOTS:
            if root in catalog.classes:
                top = add(self.tree, root)
                top.setExpanded(root != 'Equipment')
        equipment = self.tree.topLevelItem(0)
        if equipment is not None:
            equipment.setExpanded(True)

    def _populate_from_library(self):
        def add_items_recursively(parent_item, items_dict):
            for item_name, item_value in items_dict.items():
                tree_item = QTreeWidgetItem(parent_item)
                tree_item.setText(0, item_name)
                if not isinstance(item_value, dict):
                    tree_item.setData(0, Qt.UserRole, item_value)
                    tree_item.setData(0, Qt.UserRole + 1, True)
                else:
                    add_items_recursively(tree_item, item_value)

        add_items_recursively(self.tree, connectable_library)
        self.tree.expandAll()

    def _apply_filter(self, text: str):
        text = text.strip().lower().replace(" ", "")
        only_symbols = self.only_symbols.isChecked()

        def visit(item) -> bool:
            child_visible = False
            for i in range(item.childCount()):
                child_visible |= visit(item.child(i))
            name = item.text(0).lower().replace(" ", "")
            matches = (not text or text in name) and (not only_symbols or item.data(0, Qt.UserRole + 1))
            visible = matches or child_visible
            item.setHidden(not visible)
            if (text or only_symbols) and child_visible:
                item.setExpanded(True)
            return visible

        for i in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(i))


class _EntityTree(QTreeWidget):

    def __init__(self, parent: QWidget = None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setDragEnabled(True)
        self.setIconSize(QSize(18, 18))

    def mouseMoveEvent(self, event):
        if event.buttons() != Qt.LeftButton:
            return

        item = self.currentItem()
        if not item:
            return

        entity = item.data(0, Qt.UserRole)
        if not entity:
            return

        drag = QDrag(self)
        mime_data = QMimeData()
        mime_data.setText(str(entity))
        mime_data.setData("application/type_uri", QByteArray(str(entity).encode()))
        drag.setMimeData(mime_data)

        is_space = load_catalog().is_a(entity, 'PhysicalSpace') or load_catalog().is_a(entity, 'DomainSpace') \
            or entity in (S223.PhysicalSpace, S223.DomainSpace)
        svg = None if is_space else resolve_svg(entity)
        if svg:
            renderer = QSvgRenderer(QByteArray(svg.encode()))
            pixmap = QPixmap(renderer.defaultSize())
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            renderer.render(painter)
            painter.end()
        else:
            pixmap = QPixmap(100, 70)
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            painter.setPen(QPen(Qt.black, 1, Qt.DashLine if is_space else Qt.SolidLine))
            painter.setBrush(QBrush(QColor(240, 240, 240, 160)))
            painter.drawRoundedRect(QRectF(5, 5, 90, 60), 6, 6)
            painter.drawText(QRect(5, 5, 90, 60), Qt.AlignCenter | Qt.TextWordWrap,
                             split_camel_case(str(entity).split('#')[-1]))
            painter.end()
        drag.setPixmap(pixmap)
        drag.setHotSpot(QPoint(pixmap.width() // 2, pixmap.height() // 2))
        drag.exec_(Qt.CopyAction)


class DiagramScene(QGraphicsScene):
    """Custom scene to draw location indicator lines in the foreground."""

    MARKER_COLORS = {
        "Violation": QColor(210, 40, 40),
        "Warning": QColor(230, 150, 0),
    }
    MARKER_RADIUS = 7

    def __init__(self, parent=None):  # Add __init__
        super().__init__(parent)
        self.show_location_lines = True  # Add state variable, default to True
        self.show_validation_markers = True
        self.hide_overlays = False  # set while exporting
        # inst_uri -> worst severity ("Violation" / "Warning"), filled by the live validation
        self.validation_markers: Dict[rdflib.URIRef, str] = {}

    def set_validation_markers(self, markers: Dict[rdflib.URIRef, str]):
        self.validation_markers = markers
        self.update()

    def _marker_anchor(self, item) -> Optional[QPointF]:
        """Scene position for the validation badge of an item."""
        if isinstance(item, Connection):
            points = getattr(item, '_points', [])
            if len(points) >= 2:
                i = len(points) // 2
                return (points[i - 1] + points[i]) / 2
            return item.sceneBoundingRect().center()
        rect = item.sceneBoundingRect()
        if isinstance(item, (ConnectionPoint, Property)):
            return rect.topRight()
        return QPointF(rect.right() - 2, rect.top() + 2)

    def _draw_validation_markers(self, painter: QPainter):
        if not self.validation_markers:
            return
        r = self.MARKER_RADIUS
        font = painter.font()
        font.setBold(True)
        font.setPixelSize(11)
        painter.setFont(font)
        for item in self.items():
            severity = self.validation_markers.get(getattr(item, 'inst_uri', None))
            if severity not in self.MARKER_COLORS or not item.isVisible():
                continue
            anchor = self._marker_anchor(item)
            if anchor is None:
                continue
            badge = QRectF(anchor.x() - r, anchor.y() - r, 2 * r, 2 * r)
            painter.setPen(QPen(Qt.white, 1.5))
            painter.setBrush(QBrush(self.MARKER_COLORS[severity]))
            painter.drawEllipse(badge)
            painter.setPen(QPen(Qt.white))
            painter.drawText(badge, Qt.AlignCenter, "!")

    def drawForeground(self, painter: QPainter, rect):
        # Call the base class method first (optional, but good practice)
        super().drawForeground(painter, rect)

        if self.hide_overlays:
            return

        if self.show_validation_markers:
            painter.save()
            self._draw_validation_markers(painter)
            painter.restore()

        if not self.show_location_lines:
            return

        # --- Draw Physical Location Lines ---
        # Define the pen style for the lines
        line_pen = QPen(QColor(120, 120, 120), 1, Qt.DashLine)  # Slightly darker gray dash
        painter.setPen(line_pen)
        painter.setBrush(Qt.NoBrush)  # Ensure no fill

        items_to_check = self.items()  # Get all items in the scene once

        # Optional: Pre-build a lookup for faster physical space finding
        physical_spaces_by_uri: Dict[rdflib.URIRef, PhysicalSpace] = {
            item.inst_uri: item
            for item in items_to_check
            if isinstance(item, PhysicalSpace) and hasattr(item, 'inst_uri')
        }

        # Iterate through items to find equipment with locations
        for item in items_to_check:
            # Check if it's an Equipment item (Connectable, not Domain)
            # and has a physical location set
            if isinstance(item, ConnectableItem) and \
                    not isinstance(item, DomainSpace) and \
                    hasattr(item, 'physical_location_uri') and \
                    item.physical_location_uri:

                # Find the target PhysicalSpace using the pre-built lookup or by iterating again
                target_space = physical_spaces_by_uri.get(item.physical_location_uri)
                # Fallback search if lookup wasn't built or failed (less efficient)
                # if not target_space:
                #     for potential_target in items_to_check:
                #         if isinstance(potential_target, PhysicalSpace) and \
                #            hasattr(potential_target, 'inst_uri') and \
                #            potential_target.inst_uri == item.physical_location_uri:
                #             target_space = potential_target
                #             break

                # If the target space exists in the scene
                if target_space:
                    try:
                        # Calculate center of the equipment item in SCENE coordinates
                        # Use item's width/height for center calculation relative to its origin (0,0)
                        source_center_local = QPointF(item.width / 2, item.height / 2)
                        source_pos_scene = item.mapToScene(source_center_local)

                        # Calculate center of the physical space item in SCENE coordinates
                        target_rect = target_space.boundingRect()
                        target_center_local = target_rect.center()
                        target_pos_scene = target_space.mapToScene(target_center_local)

                        # Draw the line directly using scene coordinates
                        painter.drawLine(source_pos_scene, target_pos_scene)
                    except Exception as e:
                        # Catch potential errors during coordinate mapping if items are invalid
                        # print(f"Debug: Error drawing location line for {item.inst_uri}: {e}")
                        pass  # Avoid crashing if something goes wrong

    def toggle_location_lines(self):
        """Toggles the visibility of physical location lines and updates the scene."""
        self.show_location_lines = not self.show_location_lines
        self.update()  # Trigger a repaint of the scene foreground/background


class Canvas(QGraphicsView):

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        selected = Selection(self.scene.selectedItems())

        if selected:
            delete_action = menu.addAction("Delete")
            delete_action.setShortcut("Delete")
            delete_action.triggered.connect(self._delete_selected_items)

            copy_action = menu.addAction("Copy")
            copy_action.setShortcut("Ctrl+C")
            copy_action.triggered.connect(self._copy_selected_items)

        paste_action = menu.addAction("Paste")
        paste_action.setShortcut("Ctrl+V")
        paste_action.triggered.connect(lambda: self._paste_items())

        select_all_action = menu.addAction("Select All")
        select_all_action.setShortcut("Ctrl+A")
        select_all_action.triggered.connect(self._select_all_items)

        connections = selected.getConnection
        if connections:
            menu.addSeparator()
            ortho_action = menu.addAction("Orthogonal Routing")
            ortho_action.triggered.connect(
                lambda: self._set_connection_routing(connections, Connection.ROUTING_ORTHOGONAL))
            straight_action = menu.addAction("Straight Line")
            straight_action.triggered.connect(
                lambda: self._set_connection_routing(connections, Connection.ROUTING_STRAIGHT))
            reset_action = menu.addAction("Reset Route")
            reset_action.triggered.connect(lambda: push_command_to_scene(
                self.scene, ChangeAttributeCommand(list(connections), 'route_mid', None,
                                                   update_func=lambda c: c.update_path())))

        domain_spaces_selected = selected.getDomainSpace
        if len(selected) == 1 and isinstance(selected[0], DomainSpace):
            menu.addSeparator()
            self._add_port_menu(menu, selected[0])
        if len(domain_spaces_selected) >= 1 and len(domain_spaces_selected) == len(selected):
            zone_action = menu.addAction("Create Zone from Selection")
            zone_action.setShortcut("Ctrl+G")
            zone_action.triggered.connect(lambda: self._create_zone(list(domain_spaces_selected)))
        if len(selected) == 1 and isinstance(selected[0], PhysicalSpace):
            menu.addSeparator()
            room = selected[0]
            menu.addAction("Add Domain Spaces...").triggered.connect(lambda: self._add_domain_spaces_to_room(room))

        if len(selected) == 1 and hasattr(self.window(), 'quick_fixes_for_item'):
            fixes = self.window().quick_fixes_for_item(selected[0])
            if fixes:
                fix_menu = menu.addMenu("Quick Fixes (223P)")
                for label, fix in fixes:
                    fix_menu.addAction(label).triggered.connect(fix)

        if len(selected) >= 1:
            window = self.window()
            if hasattr(window, 'save_selection_as_template'):
                menu.addSeparator()
                template_action = menu.addAction("Save Selection as Template...")
                template_action.triggered.connect(window.save_selection_as_template)

        equipment = Selection([
            item for item in selected.getConnectable
            if not isinstance(item, (DomainSpace, PhysicalSpace))
        ])
        if equipment:
            menu.addSeparator()
            rotate_action = menu.addAction("Rotate 90°")
            rotate_action.setShortcut("R")
            rotate_action.triggered.connect(self._rotate_selected_items_90)
            menu.addSeparator()

        equipment_for_system = Selection([
            item for item in selected.getConnectable
            if not isinstance(item, (DomainSpace, PhysicalSpace))
        ])
        if len(equipment_for_system) >= 1:
            create_sys_action = menu.addAction("Create System from Selection")
            create_sys_action.setShortcut("Ctrl+G")
            create_sys_action.triggered.connect(self._create_system_from_selection)
            menu.addSeparator()

        physical_spaces = selected.getPhysicalSpace
        domain_spaces = selected.getDomainSpace

        equipment = Selection([
            item for item in selected.getConnectable
            if not isinstance(item, (DomainSpace, PhysicalSpace))
        ])

        if len(physical_spaces) == 1 and len(selected) == 1:
            manage_action = menu.addAction("Manage Relationships...")
            manage_action.triggered.connect(lambda: self._show_relationship_dialog(physical_spaces[0]))

        elif len(equipment) == 1 and len(selected) == 1:
            manage_action = menu.addAction("Manage Relationships...")
            manage_action.triggered.connect(lambda: self._show_relationship_dialog(equipment[0]))

        elif len(physical_spaces) >= 2 and len(selected) == len(physical_spaces):
            container = physical_spaces[0]
            contained = physical_spaces[1:]
            contain_action = menu.addAction(f"Set '{container.label}' to contain {len(contained)} other space(s)")
            contain_action.triggered.connect(lambda: self._set_item_contains(container, contained))

        elif len(equipment) >= 2 and len(selected) == len(equipment):
            container = equipment[0]
            contained = equipment[1:]
            contain_action = menu.addAction(f"Set '{container.label}' to contain {len(contained)} other equipment")
            contain_action.triggered.connect(lambda: self._set_item_contains(container, contained))

        elif len(physical_spaces) == 1 and len(domain_spaces) >= 1 and len(selected) == (1 + len(domain_spaces)):
            container = physical_spaces[0]
            enclose_action = menu.addAction(f"Set '{container.label}' to enclose {len(domain_spaces)} domain space(s)")
            enclose_action.triggered.connect(lambda: self._set_physical_space_encloses(container, domain_spaces))

        if menu.actions():

            while menu.actions() and menu.actions()[-1].isSeparator():
                menu.removeAction(menu.actions()[-1])
            if menu.actions():
                menu.exec_(event.globalPos())
            else:
                super().contextMenuEvent(event)
        else:
            super().contextMenuEvent(event)

    # --- DomainSpaces & zones -----------------------------------------------------------

    def _create_zone(self, domain_spaces):
        domains = {ds.domain for ds in domain_spaces}
        if len(domains) > 1:
            popup(window_title="Create Zone",
                  text="A zone groups DomainSpaces of one domain (s223:hasDomain).\n"
                       "Select DomainSpaces with the same domain.")
            return
        zone = ZoneItem(members=list(domain_spaces))
        rooms = {ds.parentItem().label for ds in domain_spaces if isinstance(ds.parentItem(), PhysicalSpace)}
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
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Add Domain Spaces to '{room.label}'")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Create one DomainSpace per domain inside this room:"))
        boxes = []
        for domain in enums.domains:
            box = QCheckBox(domain_styles.get(domain, NO_DOMAIN_STYLE)[1])
            box.setChecked(domain in (S223['Domain-HVAC'], S223['Domain-Lighting']))
            boxes.append((domain, box))
            layout.addWidget(box)
        zone_box = QCheckBox("Also put each new DomainSpace into its own zone")
        layout.addWidget(zone_box)
        buttons = QHBoxLayout()
        ok_button, cancel_button = QPushButton("Create"), QPushButton("Cancel")
        ok_button.clicked.connect(dialog.accept)
        cancel_button.clicked.connect(dialog.reject)
        buttons.addStretch(1)
        buttons.addWidget(ok_button)
        buttons.addWidget(cancel_button)
        layout.addLayout(buttons)
        if dialog.exec_() != QDialog.Accepted:
            return
        domains = [d for d, box in boxes if box.isChecked()]
        if not domains:
            return

        # Tile the new spaces inside the room, snapped to the grid
        grid = CanvasProperties.grid_size
        columns = 2 if len(domains) > 1 else 1
        rows = (len(domains) + columns - 1) // columns
        margin = grid
        top = grid  # leave space for the room name
        gap = grid
        cell_w = max(2 * grid, ((room.width - 2 * margin - (columns - 1) * gap) / columns // grid) * grid)
        cell_h = max(2 * grid, ((room.height - top - margin - (rows - 1) * gap) / rows // grid) * grid)
        compound = CompoundCommand("Add Domain Spaces")
        created = []
        for i, domain in enumerate(domains):
            ds = DomainSpace()
            ds.domain = domain
            ds.label = f"{room.label} {domain_styles.get(domain, NO_DOMAIN_STYLE)[1]}"
            ds.width, ds.height = cell_w, cell_h
            ds.setTransformOriginPoint(cell_w / 2, cell_h / 2)
            col, row = i % columns, i // columns
            local = QPointF(margin + col * (cell_w + gap), top + row * (cell_h + gap))
            ds.setPos(room.mapToScene(local))
            compound.add_command(AddItemCommand(self.scene, ds))
            compound.add_command(SetRoomCommand(ds, room))
            created.append(ds)
        if push_command_to_scene(self.scene, compound):
            if zone_box.isChecked():
                for ds in created:
                    self._create_zone([ds])
            self.scene.clearSelection()
            for ds in created:
                ds.setSelected(True)

    def _set_connection_routing(self, connections, routing):
        command = ChangeAttributeCommand(list(connections), 'routing', routing,
                                         update_func=lambda c: c.update_path())
        push_command_to_scene(self.scene, command)

    def _set_item_contains(self, container, contained_items):
        """Generic function to set 'contains' relationship using commands."""

        class SetContainsCommand(CompoundCommand):
            def __init__(self, container, contained_items):
                super().__init__(f"Set Contains for {container.label}")
                self.container = container
                self.contained_items = contained_items
                for item in contained_items:
                    self.add_command(AddContainedItemCommand(container, item))

        command = SetContainsCommand(container, contained_items)
        if push_command_to_scene(self.scene, command):
            find_status_bar(self).showMessage(
                f"Item '{container.label}' now contains {len(contained_items)} other item(s)")
        else:
            find_status_bar(self).showMessage(f"Failed to set containment for '{container.label}'")

    def _set_physical_space_encloses(self, container, domain_spaces):
        """Sets 'encloses' relationship using commands."""

        class SetEnclosesCommand(CompoundCommand):
            def __init__(self, container, domain_spaces):
                super().__init__(f"Set Encloses for {container.label}")
                self.container = container
                self.domain_spaces = domain_spaces
                for space in domain_spaces:
                    self.add_command(AddEnclosedSpaceCommand(container, space))

        command = SetEnclosesCommand(container, domain_spaces)
        if push_command_to_scene(self.scene, command):
            find_status_bar(self).showMessage(
                f"PhysicalSpace '{container.label}' now encloses {len(domain_spaces)} domain space(s)")
        else:
            find_status_bar(self).showMessage(f"Failed to set enclosure for '{container.label}'")

    def _show_relationship_dialog(self, item: Union[PhysicalSpace, ConnectableItem]):
        """Shows the relationship dialog for a PhysicalSpace or ConnectableItem (Equipment)."""
        dialog = RelationshipDialog(item, self.scene)
        if dialog.exec_() == QDialog.Accepted:
            commands_to_push = dialog.get_commands()
            if commands_to_push:
                compound_command = CompoundCommand("Manage Relationships")
                for cmd in commands_to_push:
                    compound_command.add_command(cmd)
                push_command_to_scene(self.scene, compound_command)

            self._update_property_panel()

    def dropEvent(self, event):

        if event.mimeData().hasFormat(TEMPLATE_MIME):
            path = event.mimeData().data(TEMPLATE_MIME).data().decode()
            window = self.window()
            if hasattr(window, 'insert_template'):
                window.insert_template(path, self.mapToScene(event.pos()))
            event.acceptProposedAction()
            return

        if event.mimeData().hasFormat("application/type_uri"):
            type_uri_str = event.mimeData().data("application/type_uri").data().decode()
            type_uri = rdflib.URIRef(type_uri_str)

            pos = self.mapToScene(event.pos())

            catalog = load_catalog()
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
            self.command_history.push(compound)

            self.scene.clearSelection()
            item.setSelected(True)

            event.acceptProposedAction()

    def room_at(self, scene_pos: QPointF, exclude=None):
        """Top-most PhysicalSpace at a scene position (rooms nested in rooms win)."""
        for item in self.scene.items(scene_pos):
            if isinstance(item, PhysicalSpace) and item is not exclude:
                return item
        return None

    def _set_physical_space_contains(self, container, contained_spaces):
        class SetContainsCommand(Command):
            def __init__(self, container, contained_spaces):
                self.container = container
                self.contained_spaces = contained_spaces
                self.previous_parents = {space: space.parentItem() for space in contained_spaces}

            def _execute(self):
                for space in self.contained_spaces:
                    self.container.add_physical_space(space)

            def _undo(self):
                for space, previous_parent in self.previous_parents.items():
                    if space in self.container.contained_physical_spaces:
                        self.container.remove_physical_space(space)
                    if previous_parent:
                        space.setParentItem(previous_parent)

        command = SetContainsCommand(container, contained_spaces)
        push_command_to_scene(self.scene, command)
        find_status_bar(self).showMessage(
            f"PhysicalSpace '{container.label}' now contains {len(contained_spaces)} other space(s)")

    def __init__(self, property_panel):
        super().__init__()

        self.scene = DiagramScene(self)
        self.setScene(self.scene)

        self.command_history = CommandHistory()
        self.scene.command_history = self.command_history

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

        self._draw_grid()

        self.clipboard = {
            'items': [],
            'connections': []
        }

    def toggle_grid(self, enable: bool):
        CanvasProperties.enable_grid = enable

        grid_items = []
        for item in self.scene.items():
            if (isinstance(item, QGraphicsLineItem) or
                    (isinstance(item, QGraphicsRectItem) and
                     item.pen().color() == CanvasProperties.frame_color)):
                grid_items.append(item)

        for item in grid_items:
            self.scene.removeItem(item)

        self._draw_grid()
        self.update()

    def _draw_grid(self):
        width, height, grid_size = CanvasProperties.width, CanvasProperties.height, CanvasProperties.grid_size

        if CanvasProperties.enable_grid:
            grid_pen = QPen(QColor(230, 230, 230))
            grid_pen.setStyle(Qt.DotLine)

            for y in range(0, height, grid_size):
                self.scene.addLine(0, y, width, y, grid_pen)

            for x in range(0, width, grid_size):
                self.scene.addLine(x, 0, x, height, grid_pen)

        frame_pen = QPen(CanvasProperties.frame_color, CanvasProperties.frame_width)
        self.scene.addRect(0, 0, width, height, frame_pen)
        self.scene.setSceneRect(0, 0, width, height)

    def keyPressEvent(self, event):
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
        elif event.key() == Qt.Key_V and event.modifiers() == Qt.ControlModifier:
            self._paste_items()
        elif event.key() == Qt.Key_Delete:
            self._delete_selected_items()
        elif event.key() == Qt.Key_P and event.modifiers() == Qt.ControlModifier:
            print([item for item in self.scene.items() if
                   isinstance(item, (ConnectableItem, Connection, ConnectionPoint))])
        else:
            super().keyPressEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat("application/type_uri") or event.mimeData().hasFormat(TEMPLATE_MIME):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat("application/type_uri") or event.mimeData().hasFormat(TEMPLATE_MIME):
            event.acceptProposedAction()

    # --- Middle mouse button pans the canvas ---------------------------------------

    def mousePressEvent(self, event):
        if event.button() == Qt.MiddleButton:
            self._pan_start = event.pos()
            self.viewport().setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)
        # Remember where the selected items were, so a drag becomes one undoable command
        self._move_start = {}
        if event.button() == Qt.LeftButton:
            selected = self.scene.selectedItems()
            if not any(getattr(item, 'resizing', False) for item in selected):
                self._move_start = {
                    item: QPointF(item.pos()) for item in selected
                    if item.flags() & QGraphicsItem.ItemIsMovable and not isinstance(item, Property)
                }

    def mouseMoveEvent(self, event):
        if getattr(self, '_pan_start', None) is not None:
            delta = event.pos() - self._pan_start
            self._pan_start = event.pos()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            event.accept()
            return
        super().mouseMoveEvent(event)
        if event.buttons() & Qt.LeftButton:
            for item in self.scene.items():
                if isinstance(item, Connection):
                    item.update_path()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MiddleButton and getattr(self, '_pan_start', None) is not None:
            self._pan_start = None
            self.viewport().unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if event.button() == Qt.LeftButton:
            self._finish_move()

    def _finish_move(self):
        start = getattr(self, '_move_start', None) or {}
        self._move_start = {}
        moved = [item for item, pos in start.items() if item.scene() is self.scene and item.pos() != pos]
        if not moved:
            return

        compound = CompoundCommand("Move")
        compound.add_command(MoveItemsCommand(moved, [start[i] for i in moved], [QPointF(i.pos()) for i in moved]))

        # DomainSpaces dropped onto a room become enclosed by it (and leave their old room)
        for item in moved:
            if isinstance(item, DomainSpace):
                room = self.room_at(item.sceneBoundingRect().center(), exclude=item)
                current = item.parentItem() if isinstance(item.parentItem(), PhysicalSpace) else None
                if room is not current:
                    compound.add_command(SetRoomCommand(item, room))

        self.command_history.push(compound)
        for item in self.scene.items():
            if isinstance(item, Connection):
                item.update_path()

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
        self.update_timer.start()

    def _update_property_panel(self):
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

    def _delete_selected_items(self):

        selected_items = self.scene.selectedItems()

        if not selected_items:
            return

        command = RemoveItemCommand(self.scene, Selection(selected_items))
        self.command_history.push(command)
        self.update()

    def _copy_selected_items(self):
        selected_items = self.scene.selectedItems()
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
                    'connection_points': [], 'properties': [],
                    'original': item
                }
                if isinstance(item, DomainSpace):
                    item_data['width'] = item.width
                    item_data['height'] = item.height

                for j, cp in enumerate(item.connection_points):
                    cp_data = {
                        'medium': cp.medium, 'type_uri': cp.type_uri,
                        'relative_x': cp.relative_x, 'relative_y': cp.relative_y,
                        'label': cp.label, 'comment': cp.comment, 'original': cp,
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
                    'type': 'PhysicalSpace',
                    'pos_x': item.x(), 'pos_y': item.y(),
                    'width': item.width, 'height': item.height,
                    'label': item.label, 'comment': item.comment, 'role': item.role,
                    'original': item
                }
                is_copyable_item = True

            if is_copyable_item and item_data:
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
                        'label': item.label, 'comment': item.comment,
                        'routing': item.routing, 'route_mid': item.route_mid,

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
        return {
            'property_type': prop.property_type, 'identifier': prop.identifier,
            'position_x': prop.x(),
            'position_y': prop.y(),
            'label': prop.label, 'comment': prop.comment, 'aspect': prop.aspect,
            'external_reference': prop.external_reference,
            'internal_reference': prop.internal_reference, 'value': prop.value,
            'medium': prop.medium,
            'unit': prop.unit,
            'quantity_kind': prop.quantity_kind,
            'original': prop
        }

    def _paste_items(self):
        if not self.clipboard['items']:
            find_status_bar(self).showMessage("Clipboard is empty")
            return

        self.scene.clearSelection()
        paste_offset = CanvasProperties.grid_size
        compound_command = CompoundCommand("Paste Items")
        new_items_map = {}
        new_cps_map = {}

        for i, item_data in enumerate(self.clipboard['items']):
            original_item = item_data['original']
            new_item = None
            item_type = item_data.get('type')

            if item_type == 'ConnectableItem':
                if isinstance(original_item, DomainSpace):
                    new_item = DomainSpace(type_uri=item_data['type_uri'])
                    new_item.width = item_data.get('width', 150)
                    new_item.height = item_data.get('height', 100)
                else:

                    try:
                        new_item = ConnectableItem(type_uri=item_data['type_uri'])
                    except KeyError:
                        print(f"Paste Warning: SVG not found for {item_data['type_uri']}. Skipping item.")
                        continue

                new_item.setPos(item_data['pos_x'] + paste_offset, item_data['pos_y'] + paste_offset)
                new_item.setRotation(item_data['rotation'])

            elif item_type == 'PhysicalSpace':
                new_item = PhysicalSpace()
                new_item.width = item_data.get('width', 200)
                new_item.height = item_data.get('height', 150)
                new_item.setPos(item_data['pos_x'] + paste_offset, item_data['pos_y'] + paste_offset)

            else:
                print(f"Paste Warning: Unknown item type '{item_type}' in clipboard.")
                continue

            new_item.label = item_data.get('label', '')
            new_item.comment = item_data.get('comment', '')
            new_item.role = item_data.get('role', None)

            add_item_command = AddItemCommand(self.scene, new_item)

            if add_item_command.execute():
                compound_command.add_command(add_item_command)
                new_items_map[original_item] = new_item
            else:
                print(f"Error adding pasted item {new_item.label} to scene.")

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
                        compound_command.add_command(add_cp_cmd)
                    else:
                        print(f"Error creating pasted CP for {new_item.label}")

                if new_cp:
                    new_cps_map[original_cp] = new_cp

                    for prop_data in cp_data.get('properties', []):

                        property = Property.new(prop_data=prop_data, parent=new_cp)
                        add_prop_cmd = AddPropertyCommand(parent_item=new_cp, property=property)

                        if add_prop_cmd.execute():
                            compound_command.add_command(add_prop_cmd)
                        else:
                            print(f"Error creating pasted property for CP {new_cp.inst_uri}")

            for prop_data in item_data.get('properties', []):

                property = Property.new(prop_data=prop_data, parent=new_item)
                add_prop_cmd = AddPropertyCommand(parent_item=new_item, property=property)

                if add_prop_cmd.execute():
                    compound_command.add_command(add_prop_cmd)
                else:
                    print(f"Error creating pasted property for {new_item.label}")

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

                    print(
                        f"Paste Error: Could not find original CP data object in clipboard structure for connection. Indices: src({source_item_idx},{source_cp_idx}), tgt({target_item_idx},{target_cp_idx}). Error: {e}")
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
                            new_conn.routing = conn_data.get('routing', Connection.ROUTING_ORTHOGONAL)
                            if conn_data.get('route_mid') is not None:
                                new_conn.route_mid = conn_data['route_mid'] + paste_offset
                            new_conn.update_path()
                            compound_command.add_command(add_conn_cmd)
                        else:
                            print(
                                f"Error creating pasted connection command between {new_source_cp.inst_uri} and {new_target_cp.inst_uri}")
                    else:
                        print(
                            f"Skipping pasted connection: Points {new_source_cp.inst_uri} or {new_target_cp.inst_uri} already connected.")
                else:

                    missing = []
                    if not new_source_cp: missing.append(f"source (original: {original_source_cp})")
                    if not new_target_cp: missing.append(f"target (original: {original_target_cp})")
                    print(
                        f"Paste Error: Could not find new {' and '.join(missing)} CP(s) in new_cps_map. Skipping connection.")

        if self.command_history.push(compound_command):

            for original_item, new_item in new_items_map.items():
                is_child_of_pasted = False
                if new_item.parentItem():
                    for _, pasted_parent in new_items_map.items():
                        if new_item.parentItem() == pasted_parent:
                            is_child_of_pasted = True;
                            break
                if not is_child_of_pasted:
                    new_item.setSelected(True)
            find_status_bar(self).showMessage(f"Pasted {len(new_items_map)} items.")
        else:
            find_status_bar(self).showMessage("Paste failed")

    def _select_all_items(self):
        """Selects all selectable items in the scene."""
        self.scene.clearSelection()
        for item in self.scene.items():
            if item.flags() & QGraphicsItem.ItemIsSelectable:
                item.setSelected(True)
        find_status_bar(self).showMessage("Selected all items")

    def _rotate_selected_items_90(self):
        """Rotates selected ConnectableItems by 90 degrees."""
        selected_items = Selection(self.scene.selectedItems()).getConnectable
        if not selected_items:
            return

        old_rotations = [item.rotation() for item in selected_items]
        new_rotations = [(item.rotation() + 90) % 360 for item in selected_items]

        command = RotateCommand(selected_items, old_rotations, new_rotations)
        if push_command_to_scene(self.scene, command):
            find_status_bar(self).showMessage("Rotated selected items 90°")

            if len(selected_items) == 1 and hasattr(self.property_panel, 'connectable_properties'):
                self.property_panel.connectable_properties.rotation.setText(f"{selected_items[0].rotation()}")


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

        self.tabs.addTab(self.connectable_widget, "s223.Connectable")
        self.tabs.addTab(self.connection_point_widget, "s223.ConnectionPoint")
        self.tabs.addTab(self.connection_widget, "s223.Connection")
        self.tabs.addTab(self.system_widget, "s223.System")
        self.tabs.addTab(self.physical_space_widget, "s223.PhysicalSpace")
        self.tabs.addTab(self.domain_space_widget, "s223.DomainSpace")
        self.tabs.addTab(self.property_widget, "s223.Property")

        layout.addWidget(self.tabs)

        self.setMinimumWidth(250)
        self.setLayout(layout)

    def update_properties(self, selected_items: Selection):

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

_ROLE_RE = re.compile(r"shall have the role ((?:`Role-[\w-]+`(?:,? or |, )?)+)")
_CP_RE = re.compile(
    r"shall have at least one (inlet|outlet|bidirectional connection point)s? using the medium `([\w-]+)`")
_CP_TYPES = {
    "inlet": S223.InletConnectionPoint,
    "outlet": S223.OutletConnectionPoint,
    "bidirectional connection point": S223.BidirectionalConnectionPoint,
}
_FREE_CP_POSITIONS = [
    (0.5, 0.0), (0.5, 1.0), (0.0, 0.25), (1.0, 0.25), (0.0, 0.75), (1.0, 0.75),
    (0.25, 0.0), (0.75, 0.0), (0.25, 1.0), (0.75, 1.0),
]


def _add_connection_point_fix(scene, item, type_uri, medium):
    used = {(round(cp.relative_x, 2), round(cp.relative_y, 2)) for cp in item.connection_points}
    position = next((p for p in _FREE_CP_POSITIONS if p not in used), (0.5, 0.5))
    connection_point = ConnectionPoint(connectable=item, medium=medium, type_uri=type_uri, position=position)
    push_command_to_scene(scene, AddConnectionPointCommand(connection_point=connection_point))


def quick_fixes_for(finding, item, scene) -> list:
    """Return [(label, callable)] repairs for a validation finding on a scene item."""
    if item is None:
        return []
    fixes = []
    message = finding.message

    match = _ROLE_RE.search(message)
    if match and hasattr(item, 'role'):
        for role_name in re.findall(r"`(Role-[\w-]+)`", match.group(1)):
            fixes.append((f"Set role {role_name}",
                          lambda r=S223[role_name]: push_command_to_scene(
                              scene, ChangeAttributeCommand([item], 'role', r))))

    match = _CP_RE.search(message)
    if match and isinstance(item, ConnectableItem):
        type_uri = _CP_TYPES[match.group(1)]
        medium = S223[match.group(2)]
        fixes.append((f"Add {match.group(1)} ({match.group(2)})",
                      lambda: _add_connection_point_fix(scene, item, type_uri, medium)))

    if "EnumerationKind-Domain" in message and isinstance(item, DomainSpace):
        for domain in enums.domains:
            fixes.append((f"Set domain {to_label(domain).split('.', 1)[-1]}",
                          lambda d=domain: push_command_to_scene(
                              scene, ChangeAttributeCommand([item], 'domain', d))))
    return fixes


def find_item_by_uri(scene, uri):
    if uri is None:
        return None
    for item in scene.items():
        if getattr(item, 'inst_uri', None) == uri:
            return item
    return None


class ValidationPanel(QWidget):
    """Shows SHACL findings; double-click a row to select the element, right-click for quick fixes."""

    SEVERITY_COLORS = {
        "Violation": QColor(200, 40, 40),
        "Warning": QColor(200, 130, 0),
        "Info": QColor(60, 110, 200),
    }

    def __init__(self, scene: QGraphicsScene, parent=None):
        super().__init__(parent)
        self.scene = scene
        self.findings = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        top = QHBoxLayout()
        self.summary = QLabel("Not validated yet.")
        top.addWidget(self.summary, 1)
        self.show_info = QCheckBox("Show info")
        self.show_info.setChecked(False)
        self.show_info.toggled.connect(lambda _: self._rebuild())
        top.addWidget(self.show_info)
        layout.addLayout(top)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Severity", "Element", "Path", "Message"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.itemDoubleClicked.connect(self._select_focus_item)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        layout.addWidget(self.tree)

    def _element_name(self, uri) -> str:
        item = find_item_by_uri(self.scene, uri)
        if item is not None:
            label = getattr(item, 'label', '') or ''
            type_uri = getattr(item, 'type_uri', None) or getattr(item, 'property_type', None)
            kind = to_label(type_uri) if type_uri else type(item).__name__
            return f"{label} ({kind})" if label else f"{kind} {to_label(uri)}"
        return to_label(uri) if uri is not None else ""

    def show_findings(self, findings, elapsed: float):
        self.findings = findings
        counts = self._rebuild()
        if counts["Violation"] == 0:
            state = "Model conforms to 223P" if counts["Warning"] == 0 else "No violations"
        else:
            state = f"{counts['Violation']} violation(s)"
        self.summary.setText(f"{state} | {counts['Warning']} warning(s), {counts['Info']} info | {elapsed:.2f} s")
        return counts

    def _rebuild(self):
        self.tree.clear()
        counts = {"Violation": 0, "Warning": 0, "Info": 0}
        for index, finding in enumerate(self.findings):
            counts[finding.severity] = counts.get(finding.severity, 0) + 1
            if finding.severity == "Info" and not self.show_info.isChecked():
                continue
            row = QTreeWidgetItem([
                finding.severity,
                self._element_name(finding.focus_node),
                finding.path_label,
                finding.message.replace("s223: ", "", 1),
            ])
            row.setData(0, Qt.UserRole, index)
            row.setForeground(0, self.SEVERITY_COLORS.get(finding.severity, QColor(0, 0, 0)))
            row.setToolTip(3, finding.message)
            self.tree.addTopLevelItem(row)
        for column in range(3):
            self.tree.resizeColumnToContents(column)
        return counts

    def show_error(self, text: str):
        self.summary.setText(f"Validation failed: {text}")

    def _finding_for_row(self, row):
        index = row.data(0, Qt.UserRole) if row else None
        return self.findings[index] if index is not None and index < len(self.findings) else None

    def _select_focus_item(self, row, _column=0):
        finding = self._finding_for_row(row)
        item = find_item_by_uri(self.scene, finding.focus_node) if finding else None
        if item is None:
            return
        self.scene.clearSelection()
        item.setSelected(True)
        for view in self.scene.views():
            view.centerOn(item)

    def _context_menu(self, pos):
        row = self.tree.itemAt(pos)
        finding = self._finding_for_row(row)
        if finding is None:
            return
        item = find_item_by_uri(self.scene, finding.focus_node)
        menu = QMenu(self)
        for label, fix in quick_fixes_for(finding, item, self.scene):
            menu.addAction(label).triggered.connect(fix)
        if menu.actions():
            menu.addSeparator()
        select_action = menu.addAction("Select Element")
        select_action.setEnabled(item is not None)
        select_action.triggered.connect(lambda: self._select_focus_item(row))
        copy_action = menu.addAction("Copy Message")
        copy_action.triggered.connect(lambda: QApplication.clipboard().setText(finding.message))
        menu.exec_(self.tree.viewport().mapToGlobal(pos))


def render_template_thumbnail(path: str, size) -> QPixmap:
    """Render a Turtle file into a small preview image."""
    scene = DiagramScene()
    scene.show_location_lines = False
    with contextlib.redirect_stdout(io.StringIO()):
        load_from_turtle(scene, path, remap_uris=False)
    rect = content_rect(scene)
    pixmap = QPixmap(size)
    pixmap.fill(Qt.white)
    if not rect.isNull():
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        scene.render(painter, QRectF(pixmap.rect()).adjusted(4, 4, -4, -4), rect, Qt.KeepAspectRatio)
        painter.end()
    scene.clear()
    return pixmap


PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_TEMPLATE_FOLDER = os.path.join(PROJECT_ROOT, "examples", "templates")
MAX_RECENT_FILES = 8


class DiagramApplication(QMainWindow):
    APP_NAME = "open223 Builder"

    def __init__(self):
        super().__init__()
        self.settings = QSettings("EONERC", "open223Builder")
        self.validator = S223Validator()
        shapes = self.settings.value("validation/shapes_path", "", type=str)
        if shapes and os.path.isfile(shapes):
            self.validator.set_shapes_path(shapes)

        self.current_file: Optional[str] = None
        self._saved_state = None
        self._findings = []

        self._setup_ui()
        self._setup_live_validation()
        self.canvas.command_history.listeners.append(self._on_history_changed)
        self._update_title()

        self.showMaximized()
        self.setAcceptDrops(True)

    def _output_to_status_bar(self, text: str):
        self.statusBar().showMessage(text, 5000)

    # --- UI setup -------------------------------------------------------------------

    def _setup_ui(self):
        self._setup_entity_browser()
        self._setup_template_browser()
        self._setup_property_panel()
        self._setup_canvas()
        self._setup_validation_panel()
        self._setup_menu_bar()
        self._setup_toolbar()

        self.validation_status = QLabel()
        self.statusBar().addPermanentWidget(self.validation_status)
        self._output_to_status_bar("Ready")

    def _setup_entity_browser(self):
        entity_tree = EntityBrowser()
        self.entity_dock = QDockWidget("Entities", self)
        self.entity_dock.setObjectName("entities_dock")
        self.entity_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.entity_dock.setWidget(entity_tree)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.entity_dock)

    def _setup_template_browser(self):
        folder = self.settings.value("templates/folder", DEFAULT_TEMPLATE_FOLDER, type=str)
        self.template_browser = TemplateBrowser(folder, thumbnail_renderer=render_template_thumbnail)
        self.template_browser.insert_requested.connect(lambda path: self.insert_template(path))
        self.template_browser.folder_change_requested.connect(self._choose_template_folder)
        self.template_browser.save_selection_requested.connect(self.save_selection_as_template)

        self.template_dock = QDockWidget("Templates", self)
        self.template_dock.setObjectName("templates_dock")
        self.template_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.template_dock.setWidget(self.template_browser)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.template_dock)
        self.tabifyDockWidget(self.entity_dock, self.template_dock)
        self.entity_dock.raise_()

    def _setup_property_panel(self):
        self.property_panel = PropertyPanel(self)
        self.properties_dock = QDockWidget("Properties", self)
        self.properties_dock.setObjectName("properties_dock")
        self.properties_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.properties_dock.setWidget(self.property_panel)
        self.addDockWidget(Qt.RightDockWidgetArea, self.properties_dock)

    def _setup_canvas(self):
        self.canvas = Canvas(self.property_panel)
        self.setCentralWidget(self.canvas)

    def _setup_validation_panel(self):
        self.validation_panel = ValidationPanel(self.canvas.scene, self)
        self.validation_dock = QDockWidget("223P Validation", self)
        self.validation_dock.setObjectName("validation_dock")
        self.validation_dock.setAllowedAreas(Qt.BottomDockWidgetArea | Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.validation_dock.setWidget(self.validation_panel)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.validation_dock)
        self.validation_dock.hide()

    def _setup_toolbar(self):
        toolbar = self.addToolBar("Tools")
        toolbar.setObjectName("tools_toolbar")
        self.grid_action = toolbar.addAction("Toggle Grid")
        self.grid_action.setCheckable(True)
        self.grid_action.setChecked(CanvasProperties.enable_grid)
        self.grid_action.triggered.connect(self._toggle_grid)

        self.location_line_action = toolbar.addAction("Location Lines")
        self.location_line_action.setShortcut("Ctrl+L")
        self.location_line_action.setCheckable(True)
        self.location_line_action.setChecked(self.canvas.scene.show_location_lines)
        self.location_line_action.triggered.connect(self._toggle_location_lines)

        toolbar.addSeparator()
        toolbar.addAction(self.zoom_fit_action)
        toolbar.addSeparator()
        toolbar.addAction(self.validate_action)
        toolbar.addAction(self.live_validation_action)

    def _setup_menu_bar(self):
        menu_bar = self.menuBar()

        # File
        file_menu = menu_bar.addMenu("&File")
        file_menu.addAction("New", self._new_canvas, "Ctrl+N")
        file_menu.addAction("Open...", self._open_dialog, "Ctrl+O")
        self.recent_menu = file_menu.addMenu("Open Recent")
        self.recent_menu.aboutToShow.connect(self._populate_recent_menu)
        file_menu.addAction("Import into Canvas...", self._import_dialog, "Ctrl+I")
        file_menu.addSeparator()
        file_menu.addAction("Save", self._save, "Ctrl+S")
        file_menu.addAction("Save As...", self._save_as, "Ctrl+Shift+S")
        file_menu.addSeparator()
        export_menu = file_menu.addMenu("Export")
        export_menu.addAction("Diagram as SVG...", lambda: self._export_diagram("svg"))
        export_menu.addAction("Diagram as PDF...", lambda: self._export_diagram("pdf"))
        export_menu.addSeparator()
        export_menu.addAction("223 Model only (Turtle, no layout)...", self._export_model_only)
        file_menu.addSeparator()
        file_menu.addAction("Exit", self.close, "Ctrl+Q")

        # Edit
        edit_menu = menu_bar.addMenu("&Edit")
        edit_menu.addAction("Undo", self._undo, "Ctrl+Z")
        edit_menu.addAction("Redo", self._redo, "Ctrl+Y")
        edit_menu.addSeparator()
        edit_menu.addAction("Copy", self.canvas._copy_selected_items, "Ctrl+C")
        edit_menu.addAction("Paste", self.canvas._paste_items, "Ctrl+V")
        edit_menu.addAction("Group", self.canvas._create_system_from_selection, "Ctrl+G")
        edit_menu.addAction("Delete", self.canvas._delete_selected_items, "Delete")
        edit_menu.addSeparator()
        edit_menu.addAction("Save Selection as Template...", self.save_selection_as_template)

        # View
        view_menu = menu_bar.addMenu("&View")
        self.zoom_fit_action = view_menu.addAction("Zoom to Fit", self._zoom_to_fit, "Ctrl+0")
        view_menu.addAction("Zoom In", self._zoom_in, "Ctrl++")
        view_menu.addAction("Zoom Out", self._zoom_out, "Ctrl+-")
        view_menu.addAction("Reset Zoom", self._reset_zoom, "Ctrl+1")
        view_menu.addSeparator()
        for dock in (self.entity_dock, self.template_dock, self.properties_dock, self.validation_dock):
            view_menu.addAction(dock.toggleViewAction())

        # Validation
        validation_menu = menu_bar.addMenu("&Validation")
        self.validate_action = validation_menu.addAction("Validate Now (223P)", self._validate_model, "F5")
        self.live_validation_action = validation_menu.addAction("Live Validation")
        self.live_validation_action.setCheckable(True)
        self.live_validation_action.setChecked(self.settings.value("validation/live", True, type=bool))
        self.live_validation_action.toggled.connect(self._toggle_live_validation)
        self.markers_action = validation_menu.addAction("Show Markers on Canvas")
        self.markers_action.setCheckable(True)
        self.markers_action.setChecked(True)
        self.markers_action.toggled.connect(self._toggle_markers)
        validation_menu.addSeparator()
        validation_menu.addAction("Select 223P Shapes File...", self._choose_shapes_file)

    # --- Live validation ---------------------------------------------------------------

    def _setup_live_validation(self):
        self.live_validator = LiveValidator(self.validator, self._quiet_scene_graph, parent=self)
        self.live_validator.started.connect(lambda: self.validation_status.setText("223P: validating…"))
        self.live_validator.results.connect(self._on_validation_results)
        self.live_validator.error.connect(self._on_validation_error)
        self.live_validator.enabled = self.live_validation_action.isChecked()
        self.live_validator.warm_up()
        if not self.live_validator.enabled:
            self.validation_status.setText("223P: live validation off")

    def _quiet_scene_graph(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return scene_to_graph(self.canvas.scene)

    def _validate_model(self):
        self.validation_dock.show()
        self.live_validator.run_now()

    def _toggle_live_validation(self, enabled: bool):
        self.settings.setValue("validation/live", enabled)
        self.live_validator.set_enabled(enabled)
        if not enabled:
            self.canvas.scene.set_validation_markers({})
            self.validation_status.setText("223P: live validation off")

    def _toggle_markers(self, enabled: bool):
        self.canvas.scene.show_validation_markers = enabled
        self.canvas.scene.update()

    def _on_validation_results(self, findings, elapsed):
        self._findings = findings
        severity_rank = {"Violation": 0, "Warning": 1}
        markers, messages = {}, {}
        for finding in findings:
            if finding.severity not in severity_rank:
                continue
            uri = finding.focus_node
            if uri not in markers or severity_rank[finding.severity] < severity_rank[markers[uri]]:
                markers[uri] = finding.severity
            messages.setdefault(uri, []).append(f"{finding.severity}: {finding.message.replace('s223: ', '', 1)}")

        scene = self.canvas.scene
        scene.set_validation_markers(markers)
        for item in scene.items():
            uri = getattr(item, 'inst_uri', None)
            if uri is None:
                continue
            if uri in messages:
                item.setToolTip("\n".join(messages[uri][:8]))
            elif item.toolTip():
                item.setToolTip("")

        counts = self.validation_panel.show_findings(findings, elapsed)
        color = "#c82828" if counts["Violation"] else ("#c88200" if counts["Warning"] else "#2a8a2a")
        self.validation_status.setText(
            f"<span style='color:{color}'>223P: {counts['Violation']} violation(s), "
            f"{counts['Warning']} warning(s)</span>")

    def _on_validation_error(self, message):
        self.validation_panel.show_error(message)
        self.validation_status.setText("<span style='color:#c82828'>223P: validation error</span>")
        self._output_to_status_bar(f"Validation failed: {message}")

    def quick_fixes_for_item(self, item) -> list:
        uri = getattr(item, 'inst_uri', None)
        fixes = []
        for finding in self._findings:
            if finding.focus_node == uri:
                fixes.extend(quick_fixes_for(finding, item, self.canvas.scene))
        # de-duplicate by label
        unique = {}
        for label, fix in fixes:
            unique.setdefault(label, fix)
        return list(unique.items())

    def _choose_shapes_file(self):
        filepath, _ = QFileDialog.getOpenFileName(
            self, "Select 223P shapes file", os.path.dirname(self.validator.shapes_path),
            "Turtle Files (*.ttl *.turtle);;All Files (*)"
        )
        if filepath:
            self.validator.set_shapes_path(filepath)
            self.settings.setValue("validation/shapes_path", filepath)
            self.live_validator.warm_up()
            self.live_validator.schedule()
            self._output_to_status_bar(f"Using 223P shapes from {os.path.basename(filepath)}")

    # --- Document state -------------------------------------------------------------

    def is_modified(self) -> bool:
        return self.canvas.command_history.state() != self._saved_state

    def _mark_saved(self):
        self._saved_state = self.canvas.command_history.state()
        self._update_title()

    def _update_title(self):
        name = os.path.basename(self.current_file) if self.current_file else "Untitled"
        self.setWindowTitle(f"{name}[*] — {self.APP_NAME}")
        self.setWindowModified(self.is_modified())

    def _on_history_changed(self):
        # keep connections attached after undo/redo of moves, resizes and re-parenting
        for item in self.canvas.scene.items():
            if isinstance(item, Connection):
                item.update_path()
        self._update_title()
        self.live_validator.schedule()

    def _maybe_save(self) -> bool:
        """Ask to save unsaved changes. Returns False if the user cancelled."""
        if not self.is_modified():
            return True
        answer = QMessageBox.warning(
            self, self.APP_NAME, "The diagram has unsaved changes.\nDo you want to save them?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if answer == QMessageBox.Save:
            return self._save()
        return answer == QMessageBox.Discard

    def closeEvent(self, event):
        if self._maybe_save():
            self.live_validator.shutdown()
            event.accept()
        else:
            event.ignore()

    def _clear_canvas(self):
        self.canvas.command_history.clear()
        self.canvas.scene.clearSelection()
        self.canvas.scene.clear()
        self.canvas.scene.set_validation_markers({})
        self.canvas._draw_grid()
        self._findings = []

    # --- File actions -----------------------------------------------------------------

    def _last_dir(self) -> str:
        return self.settings.value("files/last_dir", os.getcwd(), type=str)

    def _new_canvas(self):
        if not self._maybe_save():
            return
        self._clear_canvas()
        self.current_file = None
        self._mark_saved()
        self.validation_panel.show_findings([], 0.0)
        self._output_to_status_bar("New diagram")

    def _open_dialog(self):
        if not self._maybe_save():
            return
        filepath, _ = QFileDialog.getOpenFileName(
            self, "Open Diagram", self._last_dir(), "Turtle Files (*.ttl *.turtle);;All Files (*)")
        if filepath:
            self.open_file(filepath, ask_to_save=False)

    def open_file(self, filepath: str, ask_to_save: bool = True) -> bool:
        if ask_to_save and not self._maybe_save():
            return False
        if not os.path.isfile(filepath):
            QMessageBox.warning(self, "Open", f"File not found:\n{filepath}")
            self._remove_recent_file(filepath)
            return False

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self._clear_canvas()
            success = load_from_turtle(self.canvas.scene, filepath, remap_uris=False)
        finally:
            QApplication.restoreOverrideCursor()

        if not success:
            QMessageBox.warning(self, "Open", f"Could not load the diagram from:\n{filepath}")
            return False

        self.current_file = filepath
        self.canvas.command_history.clear()
        self._mark_saved()
        self._add_recent_file(filepath)
        self.settings.setValue("files/last_dir", os.path.dirname(filepath))
        self._zoom_to_fit()
        self.live_validator.schedule()
        self._output_to_status_bar(f"Opened {os.path.basename(filepath)}")
        return True

    def _import_dialog(self):
        filepath, _ = QFileDialog.getOpenFileName(
            self, "Import into Canvas", self._last_dir(), "Turtle Files (*.ttl *.turtle);;All Files (*)")
        if filepath:
            self.insert_file(filepath, scene_pos=None, name="Import")

    def _save(self) -> bool:
        if not self.current_file:
            return self._save_as()
        return self._write_file(self.current_file)

    def _save_as(self) -> bool:
        suggested = self.current_file or os.path.join(self._last_dir(), "diagram.ttl")
        filepath, _ = QFileDialog.getSaveFileName(
            self, "Save Diagram As", suggested, "Turtle Files (*.ttl *.turtle);;All Files (*)")
        if not filepath:
            return False
        if not os.path.splitext(filepath)[1]:
            filepath += ".ttl"
        if self._write_file(filepath):
            self.current_file = filepath
            self._add_recent_file(filepath)
            self.settings.setValue("files/last_dir", os.path.dirname(filepath))
            self._update_title()
            return True
        return False

    def _write_file(self, filepath: str) -> bool:
        with contextlib.redirect_stdout(io.StringIO()):
            ok = save_to_turtle(self.canvas.scene, filepath)
        if ok:
            self._mark_saved()
            self._output_to_status_bar(f"Saved {os.path.basename(filepath)}")
        else:
            QMessageBox.warning(self, "Save Error", f"Could not save the diagram to:\n{filepath}")
        return ok

    # Recent files
    def _recent_files(self) -> list:
        files = self.settings.value("files/recent", [], type=list)
        return [f for f in files if isinstance(f, str)]

    def _add_recent_file(self, filepath: str):
        filepath = os.path.abspath(filepath)
        files = [f for f in self._recent_files() if os.path.abspath(f) != filepath]
        self.settings.setValue("files/recent", ([filepath] + files)[:MAX_RECENT_FILES])

    def _remove_recent_file(self, filepath: str):
        self.settings.setValue("files/recent", [f for f in self._recent_files() if f != filepath])

    def _populate_recent_menu(self):
        self.recent_menu.clear()
        files = self._recent_files()
        if not files:
            self.recent_menu.addAction("(none)").setEnabled(False)
            return
        for i, path in enumerate(files, start=1):
            action = self.recent_menu.addAction(f"&{i}  {os.path.basename(path)}")
            action.setToolTip(path)
            action.setStatusTip(path)
            action.triggered.connect(lambda _=False, p=path: self.open_file(p))
        self.recent_menu.addSeparator()
        self.recent_menu.addAction("Clear List", lambda: self.settings.setValue("files/recent", []))

    # --- Export ---------------------------------------------------------------------------

    def _export_diagram(self, kind: str):
        base = os.path.splitext(self.current_file)[0] if self.current_file else os.path.join(self._last_dir(), "diagram")
        filters = {"svg": "SVG Image (*.svg)", "pdf": "PDF Document (*.pdf)"}
        filepath, _ = QFileDialog.getSaveFileName(self, f"Export Diagram as {kind.upper()}", f"{base}.{kind}",
                                                  filters[kind])
        if not filepath:
            return
        if not filepath.lower().endswith(f".{kind}"):
            filepath += f".{kind}"
        title = os.path.splitext(os.path.basename(self.current_file or "diagram"))[0]
        ok = export_svg(self.canvas.scene, filepath, title) if kind == "svg" \
            else export_pdf(self.canvas.scene, filepath, title)
        if ok:
            self._output_to_status_bar(f"Exported {os.path.basename(filepath)}")
        else:
            QMessageBox.information(self, "Export", "Nothing to export, the canvas is empty.")

    def _export_model_only(self):
        base = os.path.splitext(self.current_file)[0] if self.current_file else os.path.join(self._last_dir(), "diagram")
        filepath, _ = QFileDialog.getSaveFileName(self, "Export 223 Model (no layout)", f"{base}_model.ttl",
                                                  "Turtle Files (*.ttl)")
        if not filepath:
            return
        with contextlib.redirect_stdout(io.StringIO()):
            graph = S223Validator.strip_layout(scene_to_graph(self.canvas.scene))
        graph.bind("s223", S223)
        graph.bind("bldg", BLDG)
        graph.bind("qudt", QUDT)
        graph.bind("rdfs", RDFS)
        try:
            graph.serialize(destination=filepath, format="turtle")
            self._output_to_status_bar(f"Exported model ({len(graph)} triples) to {os.path.basename(filepath)}")
        except Exception as e:
            QMessageBox.warning(self, "Export", f"Could not export the model:\n{e}")

    # --- Templates / import -----------------------------------------------------------

    def insert_file(self, filepath: str, scene_pos: Optional[QPointF] = None, name: str = "Insert") -> list:
        """
        Load a Turtle file into the current canvas with fresh URIs as one undoable step.
        If scene_pos is given, the inserted content's top-left corner is placed there.
        """
        scene = self.canvas.scene
        before = set(scene.items())
        with contextlib.redirect_stdout(io.StringIO()):
            ok = load_from_turtle(scene, filepath, remap_uris=True)
        new_items = [i for i in scene.items() if i not in before]
        top_level = [i for i in new_items if i.parentItem() is None]
        if not ok or not top_level:
            QMessageBox.warning(self, name, f"Nothing could be loaded from:\n{filepath}")
            return []

        movable = [i for i in top_level if isinstance(i, (ConnectableItem, PhysicalSpace))]
        if scene_pos is not None and movable:
            bbox = QRectF()
            for item in movable:
                bbox = bbox.united(item.sceneBoundingRect())
            delta = CanvasProperties.snap_to_grid(scene_pos) - CanvasProperties.snap_to_grid(bbox.topLeft())
            for item in movable:
                item.moveBy(delta.x(), delta.y())
            for item in top_level:
                if isinstance(item, Connection) and item.route_mid is not None:
                    item.route_mid += delta.x() if item._mid_vertical else delta.y()

        for item in top_level:
            if isinstance(item, Connection):
                item.update_path()
            elif isinstance(item, SystemItem):
                item.update_bounding_rect()

        self.canvas.command_history.push(InsertItemsCommand(scene, top_level, name=name))
        scene.clearSelection()
        for item in top_level:
            if item.flags() & QGraphicsItem.ItemIsSelectable:
                item.setSelected(True)
        self._output_to_status_bar(f"{name}: {os.path.basename(filepath)} ({len(movable)} element(s))")
        return top_level

    def insert_template(self, filepath: str, scene_pos: Optional[QPointF] = None):
        if scene_pos is None:
            scene_pos = self.canvas.mapToScene(self.canvas.viewport().rect().center())
        return self.insert_file(filepath, scene_pos, name="Insert Template")

    def save_selection_as_template(self):
        selected = self.canvas.scene.selectedItems()
        if not selected:
            QMessageBox.information(self, "Save Template", "Select the elements you want to save as a template first.")
            return
        folder = self.template_browser.folder
        if not folder or not os.path.isdir(folder):
            self._choose_template_folder()
            folder = self.template_browser.folder
            if not folder or not os.path.isdir(folder):
                return
        name, ok = QInputDialog.getText(self, "Save Template", "Template name:")
        if not ok or not name.strip():
            return
        filename = re.sub(r"[^\w\-]+", "_", name.strip()).strip("_").lower() + ".ttl"
        filepath = os.path.join(folder, filename)
        if os.path.exists(filepath):
            answer = QMessageBox.question(self, "Save Template",
                                          f"A template '{filename}' already exists. Overwrite it?")
            if answer != QMessageBox.Yes:
                return
        with contextlib.redirect_stdout(io.StringIO()):
            graph = scene_to_graph(self.canvas.scene, only_items=selected)
        try:
            graph.serialize(destination=filepath, format="turtle")
        except Exception as e:
            QMessageBox.warning(self, "Save Template", f"Could not save the template:\n{e}")
            return
        self.template_browser.refresh()
        self.template_dock.show()
        self.template_dock.raise_()
        self._output_to_status_bar(f"Saved template {filename}")

    def _choose_template_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Choose Template Folder",
                                                  self.template_browser.folder or PROJECT_ROOT)
        if folder:
            self.settings.setValue("templates/folder", folder)
            self.template_browser.set_folder(folder)

    # --- View ------------------------------------------------------------------------------

    def _toggle_grid(self):
        enable = self.grid_action.isChecked()
        self.canvas.toggle_grid(enable)
        self._output_to_status_bar(f"Grid {'enabled' if enable else 'disabled'}")

    def _toggle_location_lines(self):
        self.canvas.scene.toggle_location_lines()
        is_showing = self.canvas.scene.show_location_lines
        self.location_line_action.setChecked(is_showing)
        self._output_to_status_bar(f"Location indicator lines {'shown' if is_showing else 'hidden'}")

    def _undo(self):
        if self.canvas.command_history.undo():
            self._output_to_status_bar("Undo")
            self.canvas.update()

    def _redo(self):
        if self.canvas.command_history.redo():
            self._output_to_status_bar("Redo")
            self.canvas.update()

    def _zoom_in(self):
        self.canvas.scale(1.2, 1.2)

    def _zoom_out(self):
        self.canvas.scale(1 / 1.2, 1 / 1.2)

    def _reset_zoom(self):
        self.canvas.resetTransform()

    def _zoom_to_fit(self):
        rect = content_rect(self.canvas.scene)
        if rect.isNull():
            self.canvas.resetTransform()
            return
        self.canvas.fitInView(rect, Qt.KeepAspectRatio)
        if self.canvas.transform().m11() > 2.0:  # don't zoom in too far on tiny diagrams
            self.canvas.resetTransform()
            self.canvas.scale(2.0, 2.0)
            self.canvas.centerOn(rect.center())

    # --- Drag & drop of .ttl files onto the window opens them ------------------------------

    @staticmethod
    def _turtle_file_from(event) -> Optional[str]:
        mime_data = event.mimeData()
        if mime_data.hasUrls():
            for url in mime_data.urls():
                if url.isLocalFile() and url.toLocalFile().lower().endswith(('.ttl', '.turtle')):
                    return url.toLocalFile()
        return None

    def dragEnterEvent(self, event: QDragEnterEvent):
        if self._turtle_file_from(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent):
        if self._turtle_file_from(event):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        path = self._turtle_file_from(event)
        if path:
            event.acceptProposedAction()
            self.open_file(path)
        else:
            event.ignore()
