import contextlib
import io
import math
import os
import re
import traceback

from typing import Dict, Optional
from rdflib import Literal

from PySide6.QtCore import QSettings, QSize, QUrl, Signal, qVersion
from PySide6.QtGui import QIcon, QKeySequence, QDesktopServices
from PySide6.QtSvg import QSvgRenderer

from PySide6.QtWidgets import (
    QGraphicsItem, QGraphicsEllipseItem, QGraphicsPathItem, QGraphicsScene, QGraphicsView, QGraphicsLineItem,
    QGraphicsRectItem, QTreeWidgetItem, QWidget, QTreeWidget, QFormLayout, QLabel, QLineEdit, QPushButton,
    QVBoxLayout, QHBoxLayout, QComboBox, QMainWindow, QDockWidget, QApplication, QDialog, QDoubleSpinBox,
    QMessageBox, QTabWidget, QStyle, QMenu, QFileDialog, QCheckBox, QInputDialog, QTabBar, QScrollArea,
    QToolButton
)
from PySide6.QtGui import QAction, QActionGroup

from PySide6.QtGui import QPixmap, QDrag, QDragMoveEvent, QDragEnterEvent

from open223Builder.ontology.namespaces import (
    S223, VISU, BLDG, RDF, RDFS, QUDT, QUDTQK
)

from open223Builder.library import connectable_library, domain_styles, NO_DOMAIN_STYLE, domain_default_media
from open223Builder.ontology.catalog import load_catalog, PALETTE_ROOTS
from open223Builder.ontology import brick as brickmod
from open223Builder.ontology import ifc as ifcmod
from open223Builder.ontology import polygon as polygon_util
from open223Builder.ontology import bactwin
from open223Builder.validation import S223Validator, MAIN_LABEL, INSTANCE, ShapesSource
import open223Builder.enumerations as enums
from open223Builder.app.export import content_rect, export_svg, export_pdf
from open223Builder.app.live_validation import LiveValidator
from open223Builder.app.query_panel import QueryPanel
from open223Builder.app.templates import TemplateBrowser

from open223Builder.app.dialogs import AddDatapointDialog, AddConnectionPointDialog
import open223Builder.app.widgets as properties
from open223Builder.app.items import *
from open223Builder.app import relations
from open223Builder.app.sheets import SheetManager, paint_sheet, port_text, MapsToLink
from open223Builder.app.spatial import SpaceBrowser, SPACE_MIME, ELEMENT_MIME
from open223Builder.app import pages as pagesmod
from open223Builder.app.pages import PageManager, Page
from open223Builder.app.proxies import ProxyItem, ProxyPort, ProxyConnection, is_proxy, model_item
from open223Builder.app.points import PointListBrowser, POINT_MIME, attach_point
from open223Builder.app.datapoints import DatapointBrowser
from open223Builder.app import canvas_settings
from open223Builder.app import bactwin_ui
from open223Builder.app import model_io
from open223Builder.app import ifc_link
from open223Builder.app import auto_layout
from open223Builder.app import hvac_import
from open223Builder.app import shapes_ui
from open223Builder.app import knowledge_ui
from open223Builder.app import bulk_points
from open223Builder.app import bulk_datapoints
from open223Builder.app import datapoint_tab
from open223Builder.app import ifc_tab
from open223Builder.app import layers
from open223Builder.app import view_options
from open223Builder.app import relation_picker


TEMPLATE_MIME = "application/x-open223-template"


def popup(window_title: str, text: str):
    msg = QMessageBox()
    msg.setWindowTitle(window_title)
    msg.setText(text)
    msg.setIcon(QMessageBox.Information)
    msg.setStandardButtons(QMessageBox.Ok)
    msg.exec()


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
    for path in getattr(scene, 'instance_files', None) or []:     # knowledge_ui: instance data of the project
        g.add((VISU.canvas, VISU.instanceFile, Literal(knowledge_ui.relative_instance_path(path, filepath))))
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


def _internal_reference(g: rdflib.Graph, value):
    """s223:hasInternalReference value from a file -> Property IRI, None, or the free text (str) of a
    literal written by older versions that names no property of the file."""
    if value is None or isinstance(value, rdflib.URIRef):
        return value
    text = str(value).strip()
    if not text:
        return None
    candidates = [text]
    if ":" in text and "://" not in text:
        try:
            candidates.append(str(g.namespace_manager.expand_curie(text)))
        except (ValueError, TypeError):
            pass
    for candidate in candidates:
        uri = rdflib.URIRef(candidate)
        if any(t in Property.allowed_types for t in g.objects(uri, RDF.type)):
            return uri
    return text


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
    g.bind("s223", S223)
    g.bind("visu", VISU)
    g.bind("bldg", BLDG)
    g.bind("rdf", RDF)
    g.bind("rdfs", RDFS)
    g.bind("qudt", QUDT)  # Bind QUDT namespace
    g.bind("qudtqk", QUDTQK)  # Bind QuantityKind if used explicitly
    brickmod.bind_brick(g)
    g.bind("bactwin", bactwin.BACTWIN)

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
        if getattr(item, "role", None) and getattr(item, "supports_role", True):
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
        if getattr(prop, 'enumeration_kind', None):
            g.add((prop_uri, S223.hasEnumerationKind, prop.enumeration_kind))
            for triple in bactwin.enumeration_kind_triples(prop.enumeration_kind):
                g.add(triple)       # BACtwin multi-state kinds are defined in the model itself
        if getattr(prop, 'template_ref', ""):
            g.add((prop_uri, VISU.template, Literal(prop.template_ref, datatype=rdflib.XSD.string)))
        if prop.brick_class:
            # Brick view of the same node (see ontology/brick.py)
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
    print("Saving: Processing ConnectableItems...")
    for item in all_items:
        if isinstance(item, ConnectableItem) and item.inst_uri not in processed_uris:
            item_uri = item.inst_uri
            print(f"  Saving ConnectableItem: {item_uri}")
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
                    print(f"    Added s223:hasObservationLocation: {item_uri} -> {item.observation_location_uri}")
                else:
                    print(f"    Warning: Observation location target {item.observation_location_uri} for {item_uri} not found in scene. Relationship not saved.")

            # sensor / actuator relations (only to targets that are exported as well)
            for predicate, uri in relation_picker.saved_relations(item):
                if uri in exported_uris:
                    g.add((item_uri, predicate, uri))
                else:
                    print(f"    Warning: {predicate} target {uri} of {item_uri} not exported. Relationship not saved.")

    # Pass 2: Process PhysicalSpaces
    print("Saving: Processing PhysicalSpaces...")
    for item in all_items:
        if isinstance(item, PhysicalSpace) and item.inst_uri not in processed_uris:
            item_uri = item.inst_uri
            print(f"  Saving PhysicalSpace: {item_uri}")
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
    print("Saving: Processing Connections...")
    for item in all_items:
        if isinstance(item, Connection) and item.inst_uri not in processed_uris:
            conn_uri = item.inst_uri
            print(f"  Saving Connection: {conn_uri}")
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
                # types or URI order, which flips routeMid and the property anchors
                g.add((conn_uri, VISU.routeSource, item.source.inst_uri))
            else:
                print(f"Warning: Connection {conn_uri} is missing source or target. Links not saved.")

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

    # Diagram pages, proxies of elements on further pages (layout only, app/pages.py)
    if pages is not None:
        pages.write(g, exported)

    # Triples from loaded files that the builder does not handle itself (see app/model_io.py)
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
        # instance data files of the project (applied by open_file, like the canvas settings)
        scene.loaded_instance_files = [knowledge_ui.resolve_instance_path(str(o), filepath)
                                       for o in sorted(g.objects(VISU.canvas, VISU.instanceFile), key=str)]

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
                print(f"Warning: dropped s223:hasRole of PhysicalSpace {subject} (not defined in 223P)")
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
                relation_picker.load_relations(g, subject, connectable)   # observes, reference, actuators

                connectable.ifc_reference = ifcmod.read_ifc_reference(g, subject) \
                    or ifcmod.reference_from_identifier(g, subject)

                location_uri = g.value(subject, S223.hasPhysicalLocation)
                if location_uri and isinstance(location_uri, rdflib.URIRef):
                    connectable.physical_location_uri = location_uri
                    print(f"  Found physical location link: {subject} -> {location_uri}")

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
                role = g.value(subject, S223.hasRole)
                if label:
                    connectable.label = str(label)
                if comment:
                    connectable.comment = str(comment)
                if role and not connectable.supports_role:
                    print(f"Warning: dropped s223:hasRole of Junction {subject} (not defined in 223P)")
                elif role:
                    connectable.role = role
                if g.value(subject, VISU.hidden) is not None and bool(g.value(subject, VISU.hidden).toPython()):
                    connectable.setVisible(False)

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

                if valid_containment and container in relations.descendants(contained, scene):
                    # a cycle (A contains B contains A) would hide both from the trees
                    print(f"Warning: dropped 'contains' {subject} -> {o}: it would create a cycle")
                elif valid_containment:
                    if container.add_item(contained):
                        relationships_processed += 1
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
                        'side': g.value(subject, VISU.portSide),     # hint, only used without rel_x/y
                        'label': g.value(subject, RDFS.label),
                        'comment': g.value(subject, RDFS.comment),
                        'role': g.value(subject, S223.hasRole)  # Added role
                    }
                else:
                    print(f"Warning: Connection point {subject} is missing 's223:isConnectionPointOf' parent link.")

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
                        if data['rel_x'] is None or data['rel_y'] is None:
                            if data['side'] is not None:
                                cp.side_hint = str(data['side'])     # port_layout; not saved
                            ports_without_layout.setdefault(parent, []).append(cp)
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
        from open223Builder.app import port_layout
        for parent, ports in ports_without_layout.items():
            port_layout.place_loaded_ports(parent, ports)   # on the border instead of the middle

        # s223:mapsTo (inner connection point -> connection point of the containing equipment)
        for inner_uri, _, outer_uri in g.triples((None, S223.mapsTo, None)):
            if inner_uri in connection_points and outer_uri in connection_points:
                connection_points[inner_uri].maps_to = connection_points[outer_uri]

        # s223:pairedConnectionPoint (symmetric: one direction in the file is enough)
        for a_uri, _, b_uri in g.triples((None, S223.pairedConnectionPoint, None)):
            if a_uri in connection_points and b_uri in connection_points:
                connection_points[a_uri].paired_with = connection_points[b_uri]
                connection_points[b_uri].paired_with = connection_points[a_uri]

        print("Fourth pass: Creating connections...")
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
                                    connection.ifc_reference = ifcmod.read_ifc_reference(g, subject) \
                                        or ifcmod.reference_from_identifier(g, subject)
                                    routing = g.value(subject, VISU.routing)
                                    if routing is not None and str(routing) in (Connection.ROUTING_ORTHOGONAL, Connection.ROUTING_STRAIGHT):
                                        connection.routing = str(routing)
                                    origin = sheet_origin.get(subject)
                                    bends = bends_from_text(g.value(subject, VISU.routeBends) or "")
                                    route_mid = g.value(subject, VISU.routeMid)   # older files: one bend
                                    if bends is None and route_mid is not None:
                                        if origin is not None:
                                            connection.update_path()  # automatic orientation in place
                                        bends = (connection._mid_vertical, (float(route_mid),))
                                    if bends is not None and origin is not None:
                                        bends = shift_bends(bends, origin.x(), origin.y())
                                    connection.route_bends = bends
                                    connection.update_path()

                                    scene.addItem(connection)
                                    connections[subject] = connection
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
                    print(f"Error: unit mismatch on {prop_uri}: qudt:hasUnit {qudt_unit} != brick:hasUnit {brick_unit}")
                property_map[prop_uri] = {
                    'uri': prop_uri,
                    'type': prop_type,
                    'label': g.value(prop_uri, RDFS.label),
                    'comment': g.value(prop_uri, RDFS.comment),
                    'role': g.value(prop_uri, S223.hasRole),  # Added role
                    'aspect': g.value(prop_uri, S223.hasAspect),
                    'enumeration_kind': g.value(prop_uri, S223.hasEnumerationKind),
                    'external_reference': brickmod.read_reference(g, prop_uri),
                    'brick_class': brick_classes[0] if brick_classes else None,
                    'internal_reference': g.value(prop_uri, S223.hasInternalReference),
                    'delta_quantity': str(g.value(prop_uri, QUDT.isDeltaQuantity)).lower() in ("true", "1"),
                    'value': g.value(prop_uri, S223.hasValue),
                    # 223P: s223:ofMedium; older builder files used s223:hasMedium
                    'medium': g.value(prop_uri, S223.ofMedium) or g.value(prop_uri, S223.hasMedium),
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
                elif isinstance(potential_parent, PhysicalSpace) and prop_data['value'] is not None:
                    # properties of a room are model-only quantities (not drawn)
                    try:
                        value = float(prop_data['value'])
                    except (TypeError, ValueError):
                        print(f"Warning: non-numeric value on {prop_uri}, skipped.")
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
                print(
                    f"Error: Parent object instance for URI {parent_uri} not found for property {prop_uri}. Skipping.")
                continue

            # Parent object must be ConnectableItem, ConnectionPoint or Connection
            if not isinstance(parent_object, (ConnectableItem, ConnectionPoint, Connection)):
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
                if prop_data['role']: prop.role = prop_data['role']  # Assuming role stored directly
                if prop_data['aspect']:
                    aspect = prop_data['aspect']
                    # Files saved by older versions used the invalid URI s223:s223.Aspect-X
                    if str(aspect).startswith(str(S223) + 's223.'):
                        aspect = rdflib.URIRef(str(aspect).replace(str(S223) + 's223.', str(S223)))
                    prop.aspect = aspect
                if prop_data['enumeration_kind']: prop.enumeration_kind = prop_data['enumeration_kind']
                if prop_data.get('template_ref'): prop.template_ref = str(prop_data['template_ref'])
                ref = prop_data['external_reference']
                if ref is not None and ref.protocol == "legacy":
                    print(f"Converted plain-string external reference of {prop_uri} to a BACnet reference")
                    ref = brickmod.legacy_to_bacnet(ref)
                prop.external_reference = ref
                prop.brick_class = prop_data['brick_class']
                internal = _internal_reference(g, prop_data['internal_reference'])
                if isinstance(internal, str) and not isinstance(internal, rdflib.URIRef):
                    # free text written by older versions: 223P needs a Property IRI -> keep it in the comment
                    print(f"Moved free-text s223:hasInternalReference of {prop_uri} into rdfs:comment")
                    note = f"Internal reference (free text): {internal}"
                    prop.comment = f"{prop.comment}\n{note}" if prop.comment else note
                    internal = None
                prop.internal_reference = internal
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

        # Diagram pages and proxies (app/pages.py). Imports / templates get fresh IRIs: their content
        # lands on the main page without proxies.
        pages = getattr(scene, 'pages', None)
        if pages is not None and not remap_uris:
            pages.load(g, created_items, connections)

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

        relations.refresh_z_order(scene)
        scene.update()  # Force a full scene redraw

        # keep what the builder does not handle, report what was not drawn (app/model_io.py)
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
            print(f"Warning: {len(orphans)} subject(s) could not be drawn and are kept unchanged "
                  f"in the file, e.g. {scene.load_report['not_drawn_examples'][:5]}")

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
        drag.exec(Qt.CopyAction)


class DiagramScene(QGraphicsScene):
    """Custom scene to draw location indicator lines in the foreground."""

    MARKER_COLORS = {
        "Violation": QColor(210, 40, 40),
        "Warning": QColor(230, 150, 0),
        "Convention": QColor(122, 61, 184),     # only findings of project conventions (F7)
    }
    MARKER_RADIUS = 7
    OVERLAY_MARGIN = 40     # badges/markers reach this far beyond their item (drawForeground)

    def __init__(self, parent=None):
        super().__init__(parent)
        # PySide6 keeps no Python reference for items added with addItem: once the last Python
        # reference goes, a later parentItem()/items() call can hand out a new Python-owned wrapper
        # that deletes the item (hidden spaces vanished). The scene keeps its top-level items alive.
        self._python_items = set()
        self.show_location_lines = False  # dashed lines equipment -> room (tags are always shown)
        self.show_location_tags = True
        self.show_sensor_lines = False     # sensor relation lines for all items (selected items: always)
        self.show_actuator_lines = False   # actuator relation lines for all items (selected items: always)
        self.relation_pick = None   # running relation_picker.PickMode (pick a target on the canvas)
        self.show_page_references = True   # dashed stubs to connected elements on other pages
        self.show_validation_markers = True
        self.hidden_layers = set()  # display layers switched off (app/layers.py), view only
        self.sheets = SheetManager()  # interior sheets of equipment (drill-down views)
        self.pages = PageManager(self)  # diagram pages and proxies of elements on further pages
        self.hide_overlays = False  # set while exporting
        # size of the main diagram (saved as visu:canvas); grid/frame painted in drawBackground
        self.canvas_width = CanvasProperties.width
        self.canvas_height = CanvasProperties.height
        self.paint_canvas = True    # False for off-screen scenes (thumbnails)
        self.loaded_canvas = None   # canvas settings found by the last load_from_turtle
        self.loaded_instance_files = []     # visu:instanceFile paths found by the last load_from_turtle
        self.instance_files = []    # instance data of the project (knowledge_ui), saved as visu:instanceFile
        # inst_uri -> marker key: "Violation" / "Warning" (223P) or "source:<label>" (further shapes)
        self.validation_markers: Dict[rdflib.URIRef, str] = {}
        self.MARKER_COLORS = dict(DiagramScene.MARKER_COLORS)   # + one colour per further shapes file
        self._reset_model_io()

    def _reset_model_io(self):
        """State of load_from_turtle for models from other tools (app/model_io.py)."""
        self.passthrough = model_io.PassThrough()  # triples the builder does not handle, saved unchanged
        self.flow_hints = {}       # connection IRI -> (connectsFrom, connectsTo) of the last loads
        self.unplaced_items = []   # items loaded without visu:position (input for the auto layout)
        self.load_report = {}

    def set_validation_markers(self, markers: Dict[rdflib.URIRef, str], colors: Optional[Dict[str, str]] = None):
        """`colors`: marker key -> "#rrggbb" for the further shapes files ("source:<label>")."""
        self.validation_markers = markers
        if colors:
            for key, color in colors.items():
                self.MARKER_COLORS[key] = QColor(color)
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

    def _draw_validation_markers(self, painter: QPainter, items=None):
        if not self.validation_markers:
            return
        r = self.MARKER_RADIUS
        font = painter.font()
        font.setBold(True)
        font.setPixelSize(11)
        painter.setFont(font)
        for item in (self.items() if items is None else items):
            severity = self.validation_markers.get(getattr(item, 'inst_uri', None))
            if severity not in self.MARKER_COLORS or not layers.shown(item):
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

    def drawBackground(self, painter: QPainter, rect):
        super().drawBackground(painter, rect)
        canvas_settings.paint_canvas(painter, self, rect)
        for page in self.pages.pages:
            if not page.is_main:
                canvas_settings.paint_canvas(painter, self, rect, page.rect())
        for owner in self.sheets.owners():
            paint_sheet(painter, self.sheets, owner, rect, CanvasProperties.grid_size)

    # --- mapsTo lines: selectable view items, rebuilt from cp.maps_to ------------------------

    def sync_maps_to_links(self):
        """Create/remove/re-route the MapsToLink items so that they match the cp.maps_to relations."""
        links = self.__dict__.setdefault('_maps_to_links', {})
        wanted = {}
        if self.sheets.owners():
            for item in self.items():
                if isinstance(item, ConnectionPoint) and item.maps_to is not None:
                    wanted[item] = links.get(item)
        for cp, link in list(links.items()):
            if cp not in wanted:
                if link.scene() is self:
                    self.removeItem(link)
                del links[cp]
                if cp.scene() is self:
                    cp.update_appearance()      # mapping removed: own color again
        for cp, link in wanted.items():
            if link is None:
                link = MapsToLink(cp)
                links[cp] = link
            cp.update_appearance()          # port color is shared with the mapsTo partner (port_color)
            visible = link.update_path(self.sheets)
            if visible and link.scene() is None:
                self.addItem(link)
                link.setOpacity(0.0 if 'maps_to' in self.hidden_layers else 1.0)
            elif not visible and link.scene() is self:
                self.removeItem(link)

    def update_maps_to_links(self):
        for link in self.__dict__.get('_maps_to_links', {}).values():
            if link.scene() is self:
                link.update_path(self.sheets)

    def clear(self):
        # drop Python references to the links before Qt deletes them (QGraphicsItems are no QObjects)
        self.__dict__.get('_maps_to_links', {}).clear()
        self.__dict__.get('_system_items', {}).clear()      # items.systems_of registry
        relation_picker.cancel_pick(self)
        self.pages.reset()          # proxies are deleted by Qt below
        self._reset_model_io()
        super().clear()
        self._python_items.clear()

    def addItem(self, item):
        self._python_items.add(item)
        super().addItem(item)

    def removeItem(self, item):
        super().removeItem(item)
        self._python_items.discard(item)

    def drawForeground(self, painter: QPainter, rect):
        super().drawForeground(painter, rect)

        if self.hide_overlays:
            return

        # Performance: this runs on every repaint of every view. Badges and markers sit on or next to
        # their item, so only the items near the exposed area are needed (BSP index query, no
        # sorting of the whole scene). Overlays that span the scene (lines, location tags looking up
        # rooms, system frames on pages) share one full item list per repaint.
        near = self.items(rect.adjusted(-self.OVERLAY_MARGIN, -self.OVERLAY_MARGIN,
                                        self.OVERLAY_MARGIN, self.OVERLAY_MARGIN),
                          Qt.IntersectsItemBoundingRect)
        all_items = None

        def everything():
            nonlocal all_items
            if all_items is None:
                all_items = self.items()
            return all_items

        painter.save()
        cps = [item for item in near if isinstance(item, ConnectionPoint)]
        self._draw_mapped_markers(painter, cps)
        self._draw_container_badges(painter, near)
        if self.show_location_tags:
            self._draw_location_tags(painter, rect, everything)
        painter.restore()

        if self.show_validation_markers:
            painter.save()
            self._draw_validation_markers(painter, near)
            painter.restore()

        # pages: references to other pages, "shown on n pages" badges, frames/badges of proxies
        self.pages.paint_overlay(painter, rect, self.validation_markers if self.show_validation_markers else None,
                                 self.MARKER_COLORS, items=everything)

        if self.show_location_lines:
            painter.save()
            self._draw_location_lines(painter, everything())
            painter.restore()

        # sensor / actuator relation lines and the pick-mode highlight (app/relation_picker.py)
        relation_picker.paint(self, painter, rect, items=everything)

    # --- overlays ------------------------------------------------------------------------

    @staticmethod
    def _tag(painter: QPainter, anchor: QPointF, text: str, color: QColor, align_right=False) -> QRectF:
        font = QFont()
        font.setPixelSize(10)
        painter.setFont(font)
        width = painter.fontMetrics().horizontalAdvance(text) + 18
        left = anchor.x() - width if align_right else anchor.x()
        box = QRectF(left, anchor.y(), width, 15)
        painter.setPen(QPen(color, 1))
        painter.setBrush(QBrush(QColor(255, 255, 255, 230)))
        painter.drawRoundedRect(box, 7, 7)
        # tiny house symbol
        hx, hy = box.left() + 5, box.top() + 4
        house = QPainterPath()
        house.moveTo(hx, hy + 3)
        house.lineTo(hx + 3.5, hy)
        house.lineTo(hx + 7, hy + 3)
        house.lineTo(hx + 6, hy + 3)
        house.lineTo(hx + 6, hy + 7)
        house.lineTo(hx + 1, hy + 7)
        house.lineTo(hx + 1, hy + 3)
        house.closeSubpath()
        painter.setBrush(QBrush(color))
        painter.setPen(Qt.NoPen)
        painter.drawPath(house)
        painter.setPen(color)
        painter.drawText(box.adjusted(14, 0, -3, 0), Qt.AlignVCenter | Qt.AlignLeft, text)
        return box

    def _draw_location_tags(self, painter: QPainter, exposed: QRectF, all_items=None):
        """Room of equipment (hasPhysicalLocation) and DomainSpaces (encloses) as a small tag, unless
        the item is drawn inside that room anyway. `all_items`: callable returning self.items()
        (shared by the overlays of one repaint)."""
        candidates = [i for i in self.items(exposed.adjusted(-200, -50, 200, 50), Qt.IntersectsItemBoundingRect)
                      if isinstance(i, ConnectableItem) and layers.shown(i)]
        if not candidates:
            return
        spaces = {i.inst_uri: i for i in (all_items() if all_items else self.items())
                  if isinstance(i, PhysicalSpace)}
        enclosing = {}
        for space in spaces.values():
            for uri in space.enclosed_domain_spaces:
                enclosing.setdefault(uri, []).append(space)
        for item in candidates:
            if isinstance(item, DomainSpace):
                rooms = enclosing.get(item.inst_uri, [])
            else:
                rooms = [spaces[item.physical_location_uri]] if item.physical_location_uri in spaces else []
            if not rooms:
                continue
            box = item.sceneBoundingRect()
            if not box.intersects(exposed.adjusted(-200, -50, 200, 50)):
                continue
            # rooms the item is drawn inside need no tag
            rooms = [r for r in rooms if not (layers.shown(r) and r.sceneBoundingRect().contains(box.center()))]
            if not rooms:
                continue
            color = QColor(70, 90, 140) if isinstance(item, DomainSpace) else QColor(95, 95, 95)
            text = ", ".join(sorted(relations.display_name(r) for r in rooms))
            self._tag(painter, QPointF(box.left(), box.bottom() + 3), text, color)

    def _draw_container_badges(self, painter: QPainter, items=None):
        """Equipment that contains other equipment gets a small badge (double-click opens it)."""
        font = QFont()
        font.setPixelSize(10)
        font.setBold(True)
        for item in (self.items() if items is None else items):
            if not relations.is_equipment(item) or not layers.shown(item):
                continue
            count =len([c for c in item.contained_items if c.scene() is self])
            if not count:
                continue
            box = item.sceneBoundingRect()
            badge = QRectF(box.right() - 8, box.bottom() - 8, 22, 15)
            painter.setFont(font)
            painter.setPen(QPen(QColor(40, 40, 40), 1))
            painter.setBrush(QBrush(QColor(255, 236, 170)))
            painter.drawRoundedRect(badge, 4, 4)
            painter.drawText(badge, Qt.AlignCenter, f"▸{count}")

    def _draw_mapped_markers(self, painter: QPainter, cps):
        """Ring around connection points that map to a port of their container (s223:mapsTo)."""
        painter.setBrush(Qt.NoBrush)
        for cp in cps:
            if cp.maps_to is None or cp.maps_to.scene() is None or not layers.shown(cp):
                continue
            center = cp.mapToScene(QPointF(cp.pos_x, cp.pos_y))
            painter.setPen(QPen(QColor(40, 40, 40), 1.2, Qt.DotLine))
            painter.drawEllipse(center, 9, 9)

    def _draw_location_lines(self, painter: QPainter, items=None):
        """Dashed line equipment -> room, per page/sheet: only between representations drawn on
        the same view (home item or proxy). Rooms on another page, hidden rooms (tree only, often
        at the origin) and rooms on another interior sheet get no line – otherwise the line would
        cross page regions (e.g. after an IFC import with one page per storey/network)."""
        line_pen = QPen(QColor(120, 120, 120), 1, Qt.DashLine)
        painter.setPen(line_pen)
        painter.setBrush(Qt.NoBrush)
        items = self.items() if items is None else items
        spaces = {i.inst_uri: i for i in items if isinstance(i, PhysicalSpace) and layers.shown(i)}
        for item in items:
            if not (relations.is_equipment(item) and layers.shown(item)):
                continue
            room = spaces.get(item.physical_location_uri)
            if room is None:
                continue
            for view, rep in self.pages.representations(item):
                room_rep = self.pages.representation_on(room, view)
                if room_rep is None or not layers.shown(rep):
                    continue
                painter.drawLine(relation_picker._rect_of(rep).center(),
                                 relation_picker._rect_of(room_rep).center())

    def toggle_location_lines(self):
        """Toggles the visibility of physical location lines and updates the scene."""
        self.show_location_lines = not self.show_location_lines
        self.update()  # Trigger a repaint of the scene foreground/background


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
        (documentation/UI_LAYOUT_PROPOSAL.md, section 7)."""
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
        connections = list(connections if connections is not None else Selection(self.scene.selectedItems()).getConnection)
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
        from open223Builder.app.spatial import ask_domains, domain_spaces_command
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
            # elements dragged from the space tree: show them on this page (proxies, app/pages.py)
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
        scene + page: a further diagram page (app/pages.py) of the same scene.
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
            print([item for item in self.scene.items() if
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
        Delete. On pages (app/pages.py): an element shown on further pages is only removed from this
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
        # deleting a container deletes what is drawn inside it, too
        extra = []
        for item in selected_items:
            if relations.is_equipment(item):
                extra += [i for i in relations.interior_items(item, self.scene) if i not in selected_items]
        selected_items = list(selected_items) + list(dict.fromkeys(extra))

        command = RemoveItemCommand(self.scene, Selection(selected_items))
        self.command_history.push(command)
        self.update()

    def _copy_selected_items(self):
        # proxies stand for their elements (paste creates new elements; Ctrl+Shift+V shows the same ones)
        selected_items = list(dict.fromkeys(model_item(i) if isinstance(i, ProxyItem) else i
                                            for i in self.scene.selectedItems()))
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
                        'label': cp.label, 'comment': cp.comment, 'role': cp.role, 'original': cp,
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
                    'outline': list(item.outline) if item.outline else None,
                    'label': item.label, 'comment': item.comment,
                    # quantities are copied, the IFC reference is not (a copy is no IFC entity)
                    'quantities': [q.copy() for q in item.quantities],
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
                        'label': item.label, 'comment': item.comment, 'role': item.role,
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
            'enumeration_kind': getattr(prop, 'enumeration_kind', None),
            'external_reference': prop.external_reference,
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
        positions = [QPointF(d['pos_x'], d['pos_y']) for d in self.clipboard['items']]
        sheet_rect = self.sceneRect()
        if positions and not all(sheet_rect.contains(p) for p in positions):
            left = min(p.x() for p in positions)
            top = min(p.y() for p in positions)
            target = self.mapToScene(self.viewport().rect().center())
            shift = CanvasProperties.snap_to_grid(target - QPointF(left, top))
            for d in self.clipboard['items']:
                d['pos_x'] += shift.x() - paste_offset
                d['pos_y'] += shift.y() - paste_offset
            for d in self.clipboard['connections']:     # manual routes move with their items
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
                new_item.outline = item_data.get('outline')
                new_item.quantities = [q.copy() for q in item_data.get('quantities', [])]
                new_item.setPos(item_data['pos_x'] + paste_offset, item_data['pos_y'] + paste_offset)

            else:
                print(f"Paste Warning: Unknown item type '{item_type}' in clipboard.")
                continue

            new_item.label = item_data.get('label', '')
            new_item.comment = item_data.get('comment', '')
            if not isinstance(new_item, PhysicalSpace):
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
                    new_cp.role = cp_data.get('role')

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
                        compound_command.add_command(add_cp_cmd)
                    else:
                        print(f"Error creating pasted CP for {new_item.label}")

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
                            print(f"Error creating pasted property for CP {new_cp.inst_uri}")

            for prop_data in item_data.get('properties', []):

                property = Property.new(prop_data=prop_data, parent=new_item)
                new_props_map[prop_data.get('original')] = property
                add_prop_cmd = AddPropertyCommand(parent_item=new_item, property=property,
                                                  link_actuator=False)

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
                            new_conn.role = conn_data.get('role')
                            new_conn.routing = conn_data.get('routing', Connection.ROUTING_ORTHOGONAL)
                            new_conn.route_bends = shift_bends(conn_data.get('route_bends'),
                                                               paste_offset, paste_offset)
                            new_conn.update_path()
                            compound_command.add_command(add_conn_cmd)
                            new_props_map[conn_data.get('original')] = new_conn
                            for prop_data in conn_data.get('properties', []):
                                prop_cmd = AddPropertyCommand(parent_item=new_conn, property=prop_data)
                                new_props_map[prop_data.get('original')] = prop_cmd.property
                                if prop_cmd.execute():
                                    compound_command.add_command(prop_cmd)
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

        if self.sheet_owner is not None:
            for new_item in new_items_map.values():
                if relations.is_equipment(new_item):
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
                if not is_child_of_pasted:
                    new_item.setSelected(True)
            find_status_bar(self).showMessage(f"Pasted {len(new_items_map)} items.")
        else:
            find_status_bar(self).showMessage("Paste failed")

    # --- pages (app/pages.py) --------------------------------------------------------------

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
        self.tabs.addTab(scrollable(self.property_widget), "Datapoint")

        # all datapoints of the selected element as a list + editor (app/datapoint_tab.py)
        self.datapoint_tab = datapoint_tab.DatapointTab()
        self.DATAPOINT_TAB = self.tabs.addTab(self.datapoint_tab, "Datapoints")
        self.tabs.setTabVisible(self.DATAPOINT_TAB, False)

        # IFC origin of the one selected element, read-only (app/ifc_tab.py)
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
            return "Datapoints"
        return f"Datapoints ({datapoint_tab.count(owner)})"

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

    if "missing a `mapsTo`" in message and isinstance(item, ConnectionPoint):
        container = relations.container_of(item.connectable, scene)
        for cp in getattr(container, 'connection_points', []):
            if item.can_map_to(cp) and cp.scene() is scene:
                fixes.append((f"Map to port '{port_text(cp)}' of {relations.display_name(container)}",
                              lambda c=cp: item.map_to(c)))

    if "actuatedByProperty" in message and isinstance(item, Property):
        from open223Builder.app import relation_picker
        equipment = relation_picker.actuated_equipment(item)
        if equipment is not None and item.inst_uri not in equipment.actuated_by_uris:
            fixes.append((f"Link from {relations.display_name(equipment)} (actuatedByProperty)",
                          lambda: push_command_to_scene(scene, relation_picker.add_target_command(
                              [equipment], "actuated_by", item))))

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
        self.source_filter = QComboBox()     # all / one shapes file (F7)
        self.source_filter.setToolTip("Show the findings of all shapes files or of one")
        self.source_filter.addItem("All sources", None)
        self.source_filter.currentIndexChanged.connect(lambda _: self._rebuild())
        top.addWidget(self.source_filter)
        # severity filters (rows only; summary and canvas markers are not affected)
        self.show_violation = QCheckBox("Show violations")
        self.show_warning = QCheckBox("Show warnings")
        self.show_info = QCheckBox("Show info")
        for box, checked in ((self.show_violation, True), (self.show_warning, True), (self.show_info, False)):
            box.setChecked(checked)
            box.toggled.connect(lambda _: self._rebuild())
            top.addWidget(box)
        self.severity_boxes = {"Violation": self.show_violation, "Warning": self.show_warning,
                               "Info": self.show_info}
        self.validate_button = QPushButton("Validate Now")   # connected by the main window
        self.validate_button.setToolTip("Validate against all enabled shapes files (F5)")
        top.addWidget(self.validate_button)
        self.knowledge_button = QPushButton("Knowledge Graphs…")   # connected by the main window
        self.knowledge_button.setToolTip("Shapes files, ontologies and instance data used by the validation")
        top.addWidget(self.knowledge_button)
        self.settings_button = QPushButton("Settings…")   # connected by the main window
        self.settings_button.setToolTip("Live validation, canvas markers, shown severities")
        top.addWidget(self.settings_button)
        self.source_colors = {}     # label -> "#rrggbb" of the further shapes files (set by the window)
        layout.addLayout(top)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(5)
        self.tree.setHeaderLabels(["Severity", "Source", "Element", "Path", "Message"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.itemDoubleClicked.connect(self._select_focus_item)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        layout.addWidget(self.tree)

    def _element_name(self, uri, finding=None) -> str:
        item = find_item_by_uri(self.scene, uri)
        if item is not None:
            label = getattr(item, 'label', '') or ''
            type_uri = getattr(item, 'type_uri', None) or getattr(item, 'property_type', None)
            kind = to_label(type_uri) if type_uri else type(item).__name__
            return f"{label} ({kind})" if label else f"{kind} {to_label(uri)}"
        name = to_label(uri) if uri is not None else ""
        if "://" in name:       # namespace without prefix (e.g. a room book): local name only
            name = str(uri).rstrip("/#").replace("#", "/").rsplit("/", 1)[-1]
        if finding is not None and finding.focus_label:
            name = f"{finding.focus_label} ({name})"
        return f"{name} – not in diagram" if name else ""

    def _target_item(self, finding):
        """Canvas item of a finding: its focus node, else a model element linked to it (e.g. the room of a
        room-book row, Finding.linked)."""
        if finding is None:
            return None
        item = find_item_by_uri(self.scene, finding.focus_node)
        if item is None:
            for uri in finding.linked:
                item = find_item_by_uri(self.scene, uri)
                if item is not None:
                    break
        return item

    def show_findings(self, findings, elapsed: float):
        self.findings = findings
        self._update_sources()
        counts = self._rebuild()
        main = [f for f in findings if f.source == MAIN_LABEL]
        violations = sum(f.severity == "Violation" for f in main)
        warnings = sum(f.severity == "Warning" for f in main)
        if violations == 0:
            state = "Model conforms to 223P" if warnings == 0 else "No 223P violations"
        else:
            state = f"{violations} 223P violation(s)"
        text = f"{state} | {warnings} warning(s)"
        others = {}
        for f in findings:
            if f.source != MAIN_LABEL and f.severity in ("Violation", "Warning"):
                others[f.source] = others.get(f.source, 0) + 1
        for label, n in sorted(others.items()):
            text += f" | {label}: {n}"
        self.summary.setText(f"{text} | {elapsed:.2f} s")
        return counts

    def _update_sources(self):
        labels = sorted({f.source for f in self.findings}, key=lambda l: (l != MAIN_LABEL, l))
        current = self.source_filter.currentData()
        known = [self.source_filter.itemData(i) for i in range(1, self.source_filter.count())]
        if labels != known:
            self.source_filter.blockSignals(True)
            self.source_filter.clear()
            self.source_filter.addItem("All sources", None)
            for label in labels:
                self.source_filter.addItem(label, label)
            index = self.source_filter.findData(current)
            self.source_filter.setCurrentIndex(max(0, index))
            self.source_filter.blockSignals(False)

    def _rebuild(self):
        self.tree.clear()
        counts = {"Violation": 0, "Warning": 0, "Info": 0}
        only = self.source_filter.currentData()
        for index, finding in enumerate(self.findings):
            counts[finding.severity] = counts.get(finding.severity, 0) + 1
            box = self.severity_boxes.get(finding.severity)
            if box is not None and not box.isChecked():
                continue
            if only is not None and finding.source != only:
                continue
            row = QTreeWidgetItem([
                finding.severity,
                finding.source,
                self._element_name(finding.focus_node, finding),
                finding.path_label,
                finding.message.replace("s223: ", "", 1),
            ])
            row.setData(0, Qt.UserRole, index)
            if finding.severity in self.SEVERITY_COLORS:
                row.setForeground(0, self.SEVERITY_COLORS[finding.severity])
            row.setToolTip(4, finding.message)
            if finding.source != MAIN_LABEL:
                row.setForeground(1, QColor(self.source_colors.get(finding.source, knowledge_ui.DEFAULT_COLOR)))
            if find_item_by_uri(self.scene, finding.focus_node) is None:
                font = row.font(2)
                font.setItalic(True)
                row.setFont(2, font)
                row.setForeground(2, QColor("gray"))
                row.setToolTip(2, str(finding.focus_node) + (
                    "\nDouble-click: show the linked element" if finding.linked else ""))
            self.tree.addTopLevelItem(row)
        for column in range(4):
            self.tree.resizeColumnToContents(column)
        return counts

    def show_error(self, text: str):
        self.summary.setText(f"Validation failed: {text}")

    def _finding_for_row(self, row):
        index = row.data(0, Qt.UserRole) if row else None
        return self.findings[index] if index is not None and index < len(self.findings) else None

    def _select_focus_item(self, row, _column=0):
        finding = self._finding_for_row(row)
        item = self._target_item(finding)
        if item is None:
            return
        window = self.window()
        if hasattr(window, 'reveal_item'):
            window.reveal_item(item)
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
        select_action = menu.addAction("Select Element" if item is not None else "Select Linked Element")
        select_action.setEnabled(self._target_item(finding) is not None)
        select_action.triggered.connect(lambda: self._select_focus_item(row))
        copy_action = menu.addAction("Copy Message")
        copy_action.triggered.connect(lambda: QApplication.clipboard().setText(finding.message))
        iri_action = menu.addAction("Copy Focus Node IRI")
        iri_action.triggered.connect(lambda: QApplication.clipboard().setText(str(finding.focus_node)))
        menu.exec(self.tree.viewport().mapToGlobal(pos))


def render_template_thumbnail(path: str, size) -> QPixmap:
    """Render a Turtle file into a small preview image."""
    scene = DiagramScene()
    scene.show_location_lines = False
    scene.paint_canvas = False
    with contextlib.redirect_stdout(io.StringIO()):
        load_from_turtle(scene, path, remap_uris=False)
    unplaced = auto_layout.targets_for(scene, "unplaced")   # templates without visu: positions
    if unplaced:
        auto_layout.place_now(scene, unplaced)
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


class ClickableLabel(QLabel):
    """Status bar label that reacts to a click (validation badge)."""
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class DiagramApplication(QMainWindow):
    APP_NAME = "open223 Builder"

    def __init__(self):
        super().__init__()
        self.settings = QSettings("EONERC", "open223Builder")
        self._load_canvas_defaults()
        CanvasProperties.show_grid = self.settings.value("canvas/show_grid", True, type=bool)
        CanvasProperties.enable_grid = self.settings.value("canvas/snap", True, type=bool)
        self.validator = S223Validator()
        # 223P + conventions (F7) + REQ rules offered once; ontologies app-wide, instances per project
        sources = knowledge_ui.offer_req_shapes(self.settings, shapes_ui.load_sources(self.settings))
        shapes_ui.save_sources(self.settings, sources)
        self.validator.set_sources(sources)
        self.validator.set_ontologies(knowledge_ui.load_ontologies(self.settings))

        self.current_file: Optional[str] = None
        self._saved_state = None
        self._findings = []

        self._setup_ui()
        self._set_location_tags(self.settings.value("canvas/show_location_tags", True, type=bool))
        self._set_hidden_layers(self.settings.value("canvas/hidden_layers", [], type=list) or [])
        self._setup_live_validation()
        self.canvas.command_history.listeners.append(self._on_history_changed)
        self._update_title()

        # size when restored from maximized: 80 % of the screen, centered (main.py shows it maximized)
        screen = QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            self.resize(int(area.width() * 0.8), int(area.height() * 0.8))
            self.move(area.center() - self.rect().center())
        self.setAcceptDrops(True)
        # after the dock sizes of _setup_space_browser (also queued): default + last panel layout
        QTimer.singleShot(0, self._restore_panel_layout)

    def _output_to_status_bar(self, text: str):
        self.statusBar().showMessage(text, 5000)

    # --- UI setup -------------------------------------------------------------------

    def _setup_ui(self):
        self._setup_entity_browser()
        self._setup_template_browser()
        self._setup_point_browser()
        self._setup_property_panel()
        self._setup_canvas()
        self._setup_space_browser()
        self._setup_validation_panel()
        self._setup_menu_bar()
        self._setup_toolbar()
        self._setup_status_bar()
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

    def _setup_point_browser(self):
        self.point_browser = PointListBrowser()
        self.point_browser.load_requested.connect(self._load_point_list_dialog)
        self.point_browser.attach_requested.connect(self._attach_point_to_selection)
        self.points_dock = QDockWidget("Point List (Brick/BACnet)", self)
        self.points_dock.setObjectName("points_dock")
        self.points_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.points_dock.setWidget(self.point_browser)
        self.addDockWidget(Qt.LeftDockWidgetArea, self.points_dock)
        self.tabifyDockWidget(self.entity_dock, self.points_dock)
        self.entity_dock.raise_()
        last = self.settings.value("points/last_file", "", type=str)
        if last and os.path.isfile(last):
            try:
                self.point_browser.load(last)
            except Exception as e:
                print(f"Could not reload point list {last}: {e}")

    def _load_point_list_dialog(self):
        path, _ = QFileDialog.getOpenFileName(self, "Load Brick/BACnet point list", self._last_dir(),
                                              "RDF files (*.ttl *.rdf *.n3 *.nt *.jsonld);;All files (*)")
        if not path:
            return
        try:
            self.point_browser.load(path)
        except Exception as e:
            QMessageBox.warning(self, self.APP_NAME, f"Could not read point list:\n{e}")
            return
        self.settings.setValue("points/last_file", path)
        self.point_browser.refresh_usage(self.canvas.scene)
        self.points_dock.show()
        self.points_dock.raise_()
        self._output_to_status_bar(f"Loaded {len(self.point_browser.records)} points from {os.path.basename(path)}")

    def attach_point_to(self, uri: str, target, scene_pos=None):
        record = self.point_browser.record(uri)
        if record is None:
            return
        if target is None:
            self._output_to_status_bar("Drop the point onto equipment, a domain space, a connection point "
                                       "or a pipe/duct.")
            return
        prop, reason = attach_point(self.canvas.scene, record, target, scene_pos)
        if prop is None:
            self._output_to_status_bar(reason)
            return
        self.canvas.scene.clearSelection()
        prop.setSelected(True)
        self._output_to_status_bar(f"Attached point '{record.name}' ({to_label(record.brick_class) if record.brick_class else 'no Brick class'})")

    def _attach_point_to_selection(self, record):
        targets = [i for i in self.canvas.scene.selectedItems()
                   if isinstance(i, (ConnectionPoint, ConnectableItem, Connection)) and not isinstance(i, PhysicalSpace)]
        if len(targets) != 1:
            self._output_to_status_bar("Select one equipment, domain space, connection point or pipe/duct, "
                                       "then double-click the point (or drag it onto the item).")
            return
        self.attach_point_to(record.uri, targets[0])

    def _setup_property_panel(self):
        self.property_panel = PropertyPanel(self)
        self.properties_dock = QDockWidget("Inspector", self)
        self.properties_dock.setObjectName("properties_dock")
        self.properties_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.properties_dock.setWidget(self.property_panel)
        self.addDockWidget(Qt.RightDockWidgetArea, self.properties_dock)

    def _setup_canvas(self):
        self.canvas = Canvas(self.property_panel)  # main page; owns scene and undo history
        self.page_canvases = {self.canvas.scene.pages.main: self.canvas}   # page -> Canvas (app/pages.py)
        self.canvas_tabs = QTabWidget()
        self.canvas_tabs.setDocumentMode(True)
        self.canvas_tabs.setTabsClosable(True)
        self.canvas_tabs.addTab(self.canvas, self.canvas.scene.pages.main.label)
        self._remove_close_button(0)
        self.canvas_tabs.tabCloseRequested.connect(self._close_canvas_tab)
        self.canvas_tabs.currentChanged.connect(lambda _: self.panel_selection_changed())
        bar = self.canvas_tabs.tabBar()
        bar.setContextMenuPolicy(Qt.CustomContextMenu)
        bar.customContextMenuRequested.connect(self._page_tab_menu)
        bar.tabBarDoubleClicked.connect(self._rename_page_at)
        add_button = QToolButton(self)
        add_button.setText("+")
        add_button.setAutoRaise(True)
        add_button.setToolTip("New page (e.g. Heating, Ventilation). Drag elements from the space tree onto it.")
        add_button.clicked.connect(lambda: self.add_page())
        self.canvas_tabs.setCornerWidget(add_button, Qt.TopRightCorner)
        self.setCentralWidget(self.canvas_tabs)

    def _remove_close_button(self, index):
        for side in (QTabBar.LeftSide, QTabBar.RightSide):
            self.canvas_tabs.tabBar().setTabButton(index, side, None)

    # --- diagram pages (app/pages.py) -------------------------------------------------------

    def _sync_page_tabs(self):
        """One tab per page (in page order) in front of the interior tabs."""
        scene = self.canvas.scene
        pages = scene.pages
        wanted = pages.ordered()
        for page, view in list(self.page_canvases.items()):
            if page not in wanted:
                index = self.canvas_tabs.indexOf(view)
                if index >= 0:
                    self.canvas_tabs.removeTab(index)
                del self.page_canvases[page]
                if view is not self.canvas:
                    view.deleteLater()
        if pages.main not in self.page_canvases or self.page_canvases[pages.main] is not self.canvas:
            self.page_canvases[pages.main] = self.canvas
            self.canvas.page = pages.main
        current = self.canvas_tabs.currentWidget()
        for index, page in enumerate(wanted):
            view = self.page_canvases.get(page)
            if view is None:
                view = Canvas(self.property_panel, scene=scene, page=page)
                self.page_canvases[page] = view
            at = self.canvas_tabs.indexOf(view)
            if at < 0:
                self.canvas_tabs.insertTab(index, view, page.label)
                self._remove_close_button(index)
            elif at != index:
                self.canvas_tabs.tabBar().moveTab(at, index)
            self.canvas_tabs.setTabText(index, page.label)
            self.canvas_tabs.setTabToolTip(index, f"Page '{page.label}' – right-click for page options")
            view.page = page
            if not page.is_main:
                view.setSceneRect(page.rect())
        if current is not None and self.canvas_tabs.indexOf(current) >= 0:
            self.canvas_tabs.setCurrentWidget(current)

    def current_page(self):
        view = self.current_canvas()
        return view.page if view.sheet_owner is None else None

    def show_page(self, page, select=None):
        view = self.page_canvases.get(page)
        if view is None:
            self._sync_page_tabs()
            view = self.page_canvases.get(page)
        if view is None:
            return None
        self.canvas_tabs.setCurrentWidget(view)
        if select:
            self.canvas.scene.clearSelection()
            reps = []
            for item in select:
                rep = self.canvas.scene.pages.representation_on(model_item(item), page) or item
                if rep.scene() is not None and rep.isVisible():
                    rep.setSelected(True)
                    reps.append(rep)
            if reps:
                view.centerOn(reps[0])
        return view

    def add_page(self, label: Optional[str] = None):
        """New page (asks for its name). One undo step. Returns the page or None."""
        pages = self.canvas.scene.pages
        if label is None:
            label, ok = QInputDialog.getText(self, "New Page", "Name of the page (e.g. Heating, Ventilation):",
                                             text=f"Page {len(pages.pages) + 1}")
            if not ok or not label.strip():
                return None
        page = pages.new_page(label.strip())
        if not self.canvas.command_history.push(pagesmod.AddPageCommand(pages, page)):
            return None
        self.show_page(page)
        QTimer.singleShot(0, lambda: self._zoom_to_fit())
        self._output_to_status_bar(f"New page '{page.label}': drag elements from the space tree onto it")
        return page

    def _page_at_tab(self, index):
        widget = self.canvas_tabs.widget(index)
        if widget is None or getattr(widget, 'sheet_owner', True) is not None:
            return None
        return widget.page

    def _rename_page_at(self, index):
        page = self._page_at_tab(index)
        if page is not None:
            self.rename_page(page)

    def rename_page(self, page):
        label, ok = QInputDialog.getText(self, "Rename Page", "Name of the page:", text=page.label)
        if ok and label.strip() and label.strip() != page.label:
            self.canvas.command_history.push(ChangeAttributeCommand([page], 'label', label.strip()))

    def move_page(self, page, step: int):
        ordered = self.canvas.scene.pages.ordered()
        index = ordered.index(page)
        target = min(max(index + step, 0), len(ordered) - 1)
        if target == index:
            return
        ordered.insert(target, ordered.pop(index))
        self.canvas.command_history.push(pagesmod.PageOrderCommand(ordered))

    def delete_page(self, page):
        if page.is_main:
            QMessageBox.information(self, "Delete Page", "The first page (former main diagram) cannot be deleted.")
            return
        scene = self.canvas.scene
        command, hidden = pagesmod.delete_page_command(scene, page)
        text = f"Delete page '{page.label}'?\n\nElements also shown on other pages move there."
        if hidden:
            text += f"\n{hidden} element(s) shown only on this page stay in the model but are no longer drawn " \
                    f"(drag them from the space tree onto a page to draw them again)."
        if QMessageBox.question(self, "Delete Page", text) != QMessageBox.Yes:
            return
        self.canvas.command_history.push(command)
        self._output_to_status_bar(f"Deleted page '{page.label}' (Undo restores it)")

    def _page_tab_menu(self, pos):
        bar = self.canvas_tabs.tabBar()
        index = bar.tabAt(pos)
        page = self._page_at_tab(index)
        menu = QMenu(self)
        if page is not None:
            menu.addAction("Rename…").triggered.connect(lambda: self.rename_page(page))
            left = menu.addAction("Move Left")
            left.triggered.connect(lambda: self.move_page(page, -1))
            right = menu.addAction("Move Right")
            right.triggered.connect(lambda: self.move_page(page, 1))
            ordered = self.canvas.scene.pages.ordered()
            left.setEnabled(ordered.index(page) > 0)
            right.setEnabled(ordered.index(page) < len(ordered) - 1)
            menu.addSeparator()
            pages = self.canvas.scene.pages
            hidden = [c for c, on in pages.hidden_connections.items()
                      if page in on and c.scene() is self.canvas.scene]
            if hidden:
                def show_hidden():
                    compound = CompoundCommand("Show Hidden Connections")
                    for connection in hidden:
                        compound.add_command(pagesmod.ConnectionHiddenOnPageCommand(pages, connection, page, False))
                    self.canvas.command_history.push(compound)
                menu.addAction(f"Show Hidden Connections ({len(hidden)})").triggered.connect(show_hidden)
            delete = menu.addAction("Delete Page…")
            delete.setEnabled(not page.is_main)
            delete.triggered.connect(lambda: self.delete_page(page))
            menu.addSeparator()
        menu.addAction("New Page…").triggered.connect(lambda: self.add_page())
        menu.exec(bar.mapToGlobal(pos))

    def _setup_space_browser(self):
        self.space_browser = SpaceBrowser(self)
        self.spaces_dock = QDockWidget("Spaces && Composition", self)
        self.spaces_dock.setObjectName("spaces_dock")
        self.spaces_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.spaces_dock.setWidget(self.space_browser)
        self.addDockWidget(Qt.RightDockWidgetArea, self.spaces_dock)
        self.splitDockWidget(self.spaces_dock, self.properties_dock, Qt.Vertical)
        # all datapoints (s223:Property), tabbed with the space tree
        self.datapoint_browser = DatapointBrowser(self)
        self.datapoints_dock = QDockWidget("Datapoint List", self)
        self.datapoints_dock.setObjectName("datapoints_dock")
        self.datapoints_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.datapoints_dock.setWidget(self.datapoint_browser)
        self.tabifyDockWidget(self.spaces_dock, self.datapoints_dock)
        # BACtwin datapoint templates of the selected equipment (app/bactwin_ui.py), third tab
        self.bactwin_panel = bactwin_ui.BactwinPanel(self)
        self.bactwin_dock = QDockWidget("BACtwin Datapoints", self)
        self.bactwin_dock.setObjectName("bactwin_dock")
        self.bactwin_dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.bactwin_dock.setWidget(self.bactwin_panel)
        self.tabifyDockWidget(self.datapoints_dock, self.bactwin_dock)
        self.spaces_dock.raise_()
        # hidden docks skip the rebuild after each edit and catch up when they are shown again
        self.spaces_dock.visibilityChanged.connect(
            lambda shown: shown and self.space_browser.refresh_if_stale())
        self.datapoints_dock.visibilityChanged.connect(
            lambda shown: shown and self.datapoint_browser.refresh_if_stale())
        # dock sizes only stick once the window has its final size
        QTimer.singleShot(0, lambda: self.resizeDocks([self.spaces_dock], [440], Qt.Horizontal))
        QTimer.singleShot(0, lambda: self.resizeDocks([self.spaces_dock, self.properties_dock], [380, 520],
                                                      Qt.Vertical))

    # --- canvases: main diagram + interior views (drill-down into equipment) -------------

    def current_canvas(self) -> 'Canvas':
        widget = self.canvas_tabs.currentWidget() if hasattr(self, 'canvas_tabs') else None
        return widget if isinstance(widget, Canvas) else self.canvas

    def _interior_title(self, owner) -> str:
        chain, current, sheets = [], owner, self.canvas.scene.sheets
        while current is not None and len(chain) < 6:
            chain.append(relations.display_name(current))
            current = sheets.sheet_of(current)
        return " › ".join(reversed(chain))

    def open_interior(self, container, select=None) -> 'Canvas':
        """Show (and create if needed) the drill-down view of an equipment's inside."""
        view = None
        for index in range(self.canvas_tabs.count()):
            widget = self.canvas_tabs.widget(index)
            if getattr(widget, 'sheet_owner', None) is container:
                view = widget
                break
        if view is None:
            view = Canvas(self.property_panel, scene=self.canvas.scene, sheet_owner=container)
            index = self.canvas_tabs.addTab(view, self._interior_title(container))
            self.canvas_tabs.setTabToolTip(index, f"Inside {relations.display_name(container)} (s223:contains)")
            QTimer.singleShot(0, lambda v=view: self._fit_interior(v))
        self.canvas_tabs.setCurrentWidget(view)
        if select:
            self.canvas.scene.clearSelection()
            for item in select:
                item.setSelected(True)
        self.canvas.scene.sync_maps_to_links()
        self.canvas.scene.update()
        return view

    def _fit_interior(self, view):
        """Fit the container frame into the view (after the tab got its real size)."""
        if view.sheet_owner is None or view.sheet_owner.scene() is None:
            return
        rect = view.scene.sheets.paper(view.sheet_owner).adjusted(10, 30, -10, -5)
        view.fitInView(rect, Qt.KeepAspectRatio)
        if view.transform().m11() > 1.0:
            view.resetTransform()
            view.centerOn(rect.center())

    def _close_canvas_tab(self, index: int):
        """Only interior tabs close; pages are deleted via their tab menu."""
        widget = self.canvas_tabs.widget(index)
        if widget is None or getattr(widget, 'sheet_owner', None) is None:
            return
        self.canvas_tabs.removeTab(index)
        widget.deleteLater()

    def _refresh_canvas_tabs(self):
        sheets = self.canvas.scene.sheets
        sheets.refresh(self.canvas.scene)          # papers grow to their content
        for index in reversed(range(self.canvas_tabs.count())):
            widget = self.canvas_tabs.widget(index)
            owner = getattr(widget, 'sheet_owner', None)
            if owner is None:
                continue
            if owner.scene() is None:
                self._close_canvas_tab(index)
            else:
                self.canvas_tabs.setTabText(index, self._interior_title(owner))
                if widget.sceneRect() != sheets.paper(owner):
                    widget.setSceneRect(sheets.paper(owner))

    def _close_interior_tabs(self):
        for index in reversed(range(self.canvas_tabs.count())):
            self._close_canvas_tab(index)

    def reveal_item(self, item, avoid_page=None):
        """Select an element and bring it into view, wherever it is drawn (or only in the space tree).
        Elements shown on several pages: the current page if it shows it, else the first other one
        (avoid_page: not this one, e.g. when following a page reference)."""
        top = item
        while top.parentItem() is not None:
            top = top.parentItem()
        top = model_item(top)
        pages = self.canvas.scene.pages
        reps = pages.representations(top) if top.scene() is self.canvas.scene else []
        if not reps:
            self.space_browser.select_items([top], focus=True)
            return
        current = self.current_page()
        choice = next((r for v, r in reps if v is current and v is not avoid_page), None) \
            or next((r for v, r in reps if v is not avoid_page), None) or reps[0][1]
        if choice is top:
            target = item if not is_proxy(item) else top
            self.reveal_representation(top, select=target)
        else:
            self.reveal_representation(choice)

    def reveal_representation(self, rep, select=None):
        """Show the tab that draws `rep` (home item or proxy), select it and center it."""
        pages = self.canvas.scene.pages
        if is_proxy(rep):
            view = self.show_page(rep.page)
        else:
            owner = self.canvas.scene.sheets.sheet_of(rep)
            if owner is not None:
                view = self.open_interior(owner)
            else:
                view = self.show_page(pages.page_of(rep) or pages.main)
        if view is None:
            return
        self.canvas_tabs.setCurrentWidget(view)
        self.canvas.scene.clearSelection()
        target = select if select is not None else rep
        target.setSelected(True)
        view.centerOn(target)

    def panel_selection(self) -> Selection:
        """What the property panel shows: the canvas selection, else the space tree selection."""
        selected = self.canvas.scene.selectedItems()
        if selected:
            # proxies on further pages stand for their elements (app/proxies.py)
            return Selection(list(dict.fromkeys(model_item(i) for i in selected)))
        return Selection(self.space_browser.selected_model_items())

    def panel_selection_changed(self):
        if not hasattr(self, 'space_browser'):
            return
        if self.canvas.scene.selectedItems():
            self.space_browser.sync_from_scene()
            if hasattr(self, 'datapoint_browser'):
                self.datapoint_browser.sync_from_scene()
        selection = self.panel_selection()
        self.property_panel.update_properties(selection)
        if hasattr(self, 'bactwin_panel'):
            self.bactwin_panel.set_selection(list(selection))

    def _setup_validation_panel(self):
        self.validation_panel = ValidationPanel(self.canvas.scene, self)
        self.validation_dock = QDockWidget("223P Validation", self)
        self.validation_dock.setObjectName("validation_dock")
        self.validation_dock.setAllowedAreas(Qt.BottomDockWidgetArea | Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.validation_dock.setWidget(self.validation_panel)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.validation_dock)
        self.validation_dock.hide()
        self.validation_panel.validate_button.clicked.connect(self._validate_model)
        self.validation_panel.settings_button.clicked.connect(self._validation_settings_dialog)
        self.validation_panel.knowledge_button.clicked.connect(self._knowledge_graphs_dialog)
        self.validation_panel.source_colors = self._source_colors()

        # reasoned graph + SPARQL (app/query_panel.py); the graph comes with every validation run
        self.query_panel = QueryPanel(reveal=self._reveal_uri, refresh=self.live_validator_run_now, parent=self)
        self.query_dock = QDockWidget("Reasoned Graph (SPARQL)", self)
        self.query_dock.setObjectName("query_dock")
        self.query_dock.setAllowedAreas(Qt.BottomDockWidgetArea | Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        self.query_dock.setWidget(self.query_panel)
        self.addDockWidget(Qt.BottomDockWidgetArea, self.query_dock)
        self.tabifyDockWidget(self.validation_dock, self.query_dock)
        self.query_dock.hide()
        self._model_revision = 0      # +1 per history change; marks the reasoned graph as outdated
        self.query_panel.set_model_token(0)

    def _reveal_uri(self, uri) -> bool:
        item = find_item_by_uri(self.canvas.scene, uri)
        if item is None:
            return False
        self.reveal_item(item)
        return True

    def live_validator_run_now(self):
        """Validation run (also refreshes the reasoned graph); works with live validation switched off."""
        self.live_validator.run_now()

    def _setup_toolbar(self):
        """Main toolbar, grouped left to right: file · history · import · view · model · validation
        (documentation/UI_LAYOUT_PROPOSAL.md, section 4)."""
        toolbar = self.addToolBar("Main Toolbar")
        toolbar.setObjectName("tools_toolbar")
        toolbar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        style = self.style()

        def icon_only(action, icon):
            action.setIcon(style.standardIcon(icon))
            toolbar.addAction(action)
            toolbar.widgetForAction(action).setToolButtonStyle(Qt.ToolButtonIconOnly)

        icon_only(self.new_action, QStyle.SP_FileIcon)
        icon_only(self.open_action, QStyle.SP_DialogOpenButton)
        icon_only(self.save_action, QStyle.SP_DialogSaveButton)
        toolbar.addSeparator()
        icon_only(self.undo_action, QStyle.SP_ArrowBack)
        icon_only(self.redo_action, QStyle.SP_ArrowForward)
        toolbar.addSeparator()
        toolbar.addAction(self.import_ifc_action)
        toolbar.addSeparator()
        toolbar.addAction(self.zoom_fit_action)
        self.zoom_combo = QComboBox()
        self.zoom_combo.setEditable(True)
        self.zoom_combo.setToolTip("Zoom of the current canvas (Ctrl + mouse wheel)")
        self.zoom_combo.addItems(["25 %", "50 %", "75 %", "100 %", "150 %", "200 %"])
        self.zoom_combo.setMinimumContentsLength(6)
        self.zoom_combo.activated.connect(lambda _=0: self._set_zoom_text(self.zoom_combo.currentText()))
        self.zoom_combo.lineEdit().returnPressed.connect(lambda: self._set_zoom_text(self.zoom_combo.currentText()))
        toolbar.addWidget(self.zoom_combo)

        # one popup with checkboxes for all display options (app/view_options.py)
        panel = view_options.OptionsPanel(
            [("Grid", [self.show_grid_action, self.snap_action], 2),
             ("Locations", [self.location_tags_action, self.location_line_action,
                            self.sensor_line_action, self.actuator_line_action], 2),
             ("Pages", [self.page_refs_action], 1),
             ("Validation", [self.markers_action], 1),
             ("Layers (view only, not saved in the model)", list(self.layer_actions.values()), 2)],
            [("Show All Layers", lambda: self._set_hidden_layers([])),
             ("Diagram Settings…", lambda: (self.display_button.menu().hide(), self._canvas_settings_dialog()))])
        self.display_button = view_options.OptionsButton("Display", panel, self)
        self.display_button.setToolTip("Grid, location tags/lines, page references, validation markers "
                                       "and display layers (Ctrl+Shift+O)")
        toolbar.addWidget(self.display_button)
        toolbar.addSeparator()
        toolbar.addAction(self.group_action)
        layout_button = QToolButton()
        layout_button.setText("Auto Layout")
        layout_button.setToolTip("Arrange elements automatically")
        layout_button.setPopupMode(QToolButton.InstantPopup)
        layout_button.setMenu(self.auto_layout_menu)
        toolbar.addWidget(layout_button)
        toolbar.addSeparator()
        self.validate_action.setIcon(style.standardIcon(QStyle.SP_MediaPlay))
        toolbar.addAction(self.validate_action)
        toolbar.addAction(self.live_validation_action)

    def _set_zoom_text(self, text: str):
        try:
            percent = float(text.replace('%', '').strip())
        except ValueError:
            self._update_view_info()
            return
        percent = min(max(percent, 5.0), 800.0)
        view = self.current_canvas()
        view.resetTransform()
        view.scale(percent / 100.0, percent / 100.0)
        self._update_view_info()

    def _create_display_actions(self):
        """Checkable actions behind the *Display* popup; not in a menu, but their shortcuts work."""
        def make(text, tip, checked, handler, shortcut=None):
            action = QAction(text, self)
            action.setToolTip(tip)
            action.setCheckable(True)
            action.setChecked(checked)
            action.toggled.connect(handler)
            if shortcut:
                action.setShortcut(shortcut)
            self.addAction(action)
            return action

        scene = self.canvas.scene
        self.show_grid_action = make("Show grid", "Draw the grid on the canvas",
                                     CanvasProperties.show_grid, self._set_show_grid)
        self.snap_action = make("Snap to grid", "Snap items to the grid while moving",
                                CanvasProperties.enable_grid, self._set_snap)
        self.location_tags_action = make("Location tags", "Room tag at equipment and domain spaces not drawn "
                                         "inside their room", scene.show_location_tags, self._set_location_tags)
        self.location_line_action = make("Location lines", "Dashed lines from equipment to its room",
                                         scene.show_location_lines, self._set_location_lines, "Ctrl+L")
        sensor_lines = self.settings.value("canvas/show_sensor_lines", False, type=bool)
        scene.show_sensor_lines = sensor_lines
        self.sensor_line_action = make("Sensor lines", "Lines from every sensor to its observation location, "
                                       "reference location and observed datapoint (selected sensors: always)",
                                       sensor_lines, lambda on: self._set_relation_lines('sensor', on))
        actuator_lines = self.settings.value("canvas/show_actuator_lines", False, type=bool)
        scene.show_actuator_lines = actuator_lines
        self.actuator_line_action = make("Actuator lines", "Lines from every actuator to the equipment it "
                                         "actuates and its commanding datapoints (selected actuators: always)",
                                         actuator_lines, lambda on: self._set_relation_lines('actuator', on))
        page_refs = self.settings.value("canvas/show_page_references", True, type=bool)
        scene.show_page_references = page_refs
        self.page_refs_action = make("Page references", "Dashed stubs to connected elements on other pages",
                                     page_refs, self._set_page_references)
        markers = self.settings.value("validation/markers", True, type=bool)
        scene.show_validation_markers = markers
        self.markers_action = make("Validation markers", "Red/orange (223P) and violet (conventions) badges "
                                   "on elements with findings", markers, self._toggle_markers)
        self.layer_actions = {}
        for key, text in layers.LAYERS:
            self.layer_actions[key] = make(text, "Show this element type on the canvas", True,
                                           lambda _=False: self._set_hidden_layers(
                                               [k for k, a in self.layer_actions.items() if not a.isChecked()]))
        show_all = QAction("Show All Layers", self)
        show_all.setShortcut("Ctrl+Shift+A")
        show_all.triggered.connect(lambda: self._set_hidden_layers([]))
        self.addAction(show_all)

    def _action(self, text, handler, shortcut=None, tip=None, checkable=False) -> QAction:
        """A window-wide action (shortcut works everywhere); shared by menus, toolbar and context menus."""
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        if tip:
            action.setToolTip(tip)
            action.setStatusTip(tip)
        action.setCheckable(checkable)
        action.triggered.connect(lambda checked=False: handler(checked) if checkable else handler())
        return action

    def _setup_menu_bar(self):
        """Menu bar: File · Edit · View · Model · Arrange · Datapoints · Validate · Help
        (documentation/UI_LAYOUT_PROPOSAL.md, section 3). Every action of the context menus and panel
        buttons is reachable here as well, with its shortcut."""
        menu_bar = self.menuBar()
        act = self._action
        canvas = self.current_canvas

        # actions also used by the toolbar
        self.new_action = act("New", self._new_canvas, "Ctrl+N", "New diagram")
        self.open_action = act("Open…", self._open_dialog, "Ctrl+O", "Open a diagram (Turtle)")
        self.save_action = act("Save", self._save, "Ctrl+S", "Save the diagram")
        self.undo_action = act("Undo", self._undo, "Ctrl+Z", "Undo the last change")
        self.redo_action = act("Redo", self._redo, "Ctrl+Y", "Redo")
        self.import_ifc_action = act("Import IFC…", lambda: hvac_import.import_hvac_dialog(self), "Ctrl+I",
                                     "New project from an IFC model, or merge a 223 Turtle file")
        self.group_action = act("Group", lambda: canvas().group_selection(), "Ctrl+G",
                                "Group the selection: equipment → system, domain spaces → zone")

        # File
        file_menu = menu_bar.addMenu("&File")
        file_menu.addAction(self.new_action)
        file_menu.addAction(self.open_action)
        self.recent_menu = file_menu.addMenu("Open Recent")
        self.recent_menu.aboutToShow.connect(self._populate_recent_menu)
        file_menu.addSeparator()
        file_menu.addAction(self.save_action)
        file_menu.addAction(act("Save As…", self._save_as, "Ctrl+Shift+S"))
        file_menu.addSeparator()
        import_menu = file_menu.addMenu("Import")
        import_menu.addAction(self.import_ifc_action)
        import_menu.addAction(act("Point List (Brick/BACnet)…", self._load_point_list_dialog))
        export_menu = file_menu.addMenu("Export")
        export_menu.addAction(act("Diagram as SVG…", lambda: self._export_diagram("svg")))
        export_menu.addAction(act("Diagram as PDF…", lambda: self._export_diagram("pdf")))
        export_menu.addAction(act("All Pages as PDF…", lambda: self._export_diagram("pdf", all_pages=True)))
        export_menu.addSeparator()
        export_menu.addAction(act("RDF Model with Options…", self._export_rdf, "Ctrl+Shift+X"))
        export_menu.addAction(act("Reasoned Graph…", self.query_panel._save_graph,
                                  tip="Model + 223P inferences of the last validation run"))
        file_menu.addSeparator()
        file_menu.addAction(act("Diagram Settings…", self._canvas_settings_dialog,
                                tip="Canvas size and grid of the current page"))
        file_menu.addSeparator()
        file_menu.addAction(act("Exit", self.close, "Ctrl+Q"))

        # Edit
        edit_menu = menu_bar.addMenu("&Edit")
        edit_menu.addAction(self.undo_action)
        edit_menu.addAction(self.redo_action)
        edit_menu.addSeparator()
        edit_menu.addAction(act("Copy", lambda: canvas()._copy_selected_items(), "Ctrl+C"))
        edit_menu.addAction(act("Paste", lambda: canvas()._paste_items(), "Ctrl+V"))
        edit_menu.addAction(act("Paste as Reference", lambda: canvas()._paste_as_reference(), "Ctrl+Shift+V",
                                "Show the copied elements (not copies) on this page"))
        edit_menu.addSeparator()
        edit_menu.addAction(act("Delete", lambda: canvas()._delete_selected_items(), "Delete",
                                "Delete; elements shown on several pages are only removed from this page"))
        edit_menu.addAction(act("Delete from Model", lambda: canvas()._delete_selected_items(from_model=True),
                                "Shift+Delete", "Delete the elements with all their drawings"))
        edit_menu.addSeparator()
        edit_menu.addAction(self._canvas_key(act("Select All", lambda: canvas()._select_all_items(), "Ctrl+A")))
        edit_menu.addAction(act("Find Element…", self._find_element_dialog, "Ctrl+F",
                                "Find by label, IRI or IFC GlobalId"))
        edit_menu.addSeparator()
        edit_menu.addAction(act("Preferences…", self._preferences_dialog, "Ctrl+,",
                                "Application settings: light / dark theme"))

        # View
        view_menu = menu_bar.addMenu("&View")
        self.zoom_fit_action = act("Zoom to Fit", self._zoom_to_fit, "Ctrl+0")
        view_menu.addAction(self.zoom_fit_action)
        view_menu.addAction(act("Zoom In", self._zoom_in, "Ctrl++"))
        view_menu.addAction(act("Zoom Out", self._zoom_out, "Ctrl+-"))
        view_menu.addAction(act("Reset Zoom (100 %)", self._reset_zoom, "Ctrl+1"))
        view_menu.addSeparator()
        self._create_display_actions()
        view_menu.addAction(act("Display Options…", lambda: self.display_button.showMenu(), "Ctrl+Shift+O"))
        view_menu.addAction(self.show_grid_action)
        view_menu.addAction(self.snap_action)
        view_menu.addSeparator()
        goto_menu = view_menu.addMenu("Go to")
        goto_menu.addAction(act("Main Page", lambda: self.canvas_tabs.setCurrentIndex(0), "Ctrl+Shift+E"))
        goto_menu.addAction(act("Inside Selected Equipment", self._open_inside_selected, "Ctrl+E"))
        goto_menu.addSeparator()
        goto_menu.addAction(act("Next Tab", lambda: self._step_tab(1), "Ctrl+Tab"))
        goto_menu.addAction(act("Previous Tab", lambda: self._step_tab(-1), "Ctrl+Shift+Tab"))
        view_menu.addSeparator()
        panels = view_menu.addMenu("Panels")
        for title, docks in (("Library", (self.entity_dock, self.template_dock, self.points_dock)),
                             ("Model", (self.spaces_dock, self.datapoints_dock)),
                             ("Inspector", (self.properties_dock, self.bactwin_dock)),
                             ("Analysis", (self.validation_dock, self.query_dock))):
            panels.addSection(title)
            for dock in docks:
                panels.addAction(dock.toggleViewAction())
        self.datapoints_dock.toggleViewAction().setShortcut("Ctrl+Shift+D")
        self.query_dock.toggleViewAction().setShortcut("Ctrl+Shift+Q")
        view_menu.addAction(act("Reset Panel Layout", self.reset_panel_layout,
                                tip="Restore the default arrangement of all panels"))

        # Model
        self.model_menu = menu_bar.addMenu("&Model")
        self.model_menu.aboutToShow.connect(self._populate_model_menu)
        self._model_static = [
            self.group_action,
            None,
            act("Open Inside", self._open_inside_selected),
            "composition",
            None,
            act("New Page…", lambda: self.add_page()),
            "pages",
            None,
            act("Save Selection as Template…", self.save_selection_as_template),
        ]
        self._populate_model_menu()

        # Arrange
        arrange_menu = menu_bar.addMenu("&Arrange")
        arrange_menu.addAction(self._canvas_key(act("Rotate 90°", lambda: canvas()._rotate_selected_items_90(), "R")))
        routing = arrange_menu.addMenu("Routing")
        routing.addAction(act("Orthogonal", lambda: canvas().set_selected_routing(Connection.ROUTING_ORTHOGONAL)))
        routing.addAction(act("Straight Line", lambda: canvas().set_selected_routing(Connection.ROUTING_STRAIGHT)))
        routing.addSeparator()
        routing.addAction(act("Reset Route", lambda: canvas().reset_routes()))
        arrange_menu.addSeparator()
        self.auto_layout_menu = arrange_menu.addMenu("Auto Layout")
        self.auto_layout_menu.addAction(act("Unplaced Items", lambda: auto_layout.run_auto_layout(self, "unplaced"),
                                            "Ctrl+Shift+L"))
        self.auto_layout_menu.addAction(act("Selection", lambda: auto_layout.run_auto_layout(self, "selection")))
        self.auto_layout_menu.addAction(act("Everything", lambda: auto_layout.run_auto_layout(self, "all")))

        # Datapoints
        data_menu = menu_bar.addMenu("&Datapoints")
        data_menu.addAction(act("Add Datapoint to Selection…", lambda: canvas().add_datapoint_to_selection()))
        data_menu.addAction(act("Add Datapoints to Many Elements…",
                                lambda: bulk_datapoints.bulk_datapoints_dialog(self), "Ctrl+Shift+B"))
        data_menu.addAction(act("BACnet References in Bulk…", lambda: bulk_points.bulk_points_dialog(self)))
        data_menu.addSeparator()
        data_menu.addAction(act("Load Point List (Brick/BACnet)…", self._load_point_list_dialog))
        bactwin_menu = data_menu.addMenu("BACtwin Datapoints on Drop")
        bactwin_menu.setToolTip("What happens when equipment with a BACtwin template is dropped on the canvas")
        group = QActionGroup(self)
        for mode, text in (("ask", "Ask (hint bar)"), ("auto", "Add defaults automatically"), ("never", "Do nothing")):
            action = bactwin_menu.addAction(text)
            action.setCheckable(True)
            action.setChecked(bactwin_ui.on_drop_mode() == mode)
            action.triggered.connect(lambda _=False, m=mode: bactwin_ui.set_on_drop_mode(m))
            group.addAction(action)
        data_menu.addSeparator()
        data_menu.addAction(act("Show Datapoint List", lambda: self._raise_dock(self.datapoints_dock)))
        data_menu.addAction(act("Show BACtwin Template", lambda: self._raise_dock(self.bactwin_dock)))

        # Validate
        validation_menu = menu_bar.addMenu("&Validate")
        self.validate_action = act("Validate", self._validate_model, "F5",
                                   "Validate against all enabled shapes files (F5)")
        validation_menu.addAction(self.validate_action)
        self.live_validation_action = QAction("Live", self)
        self.live_validation_action.setCheckable(True)
        self.live_validation_action.setChecked(self.settings.value("validation/live", True, type=bool))
        self.live_validation_action.setToolTip("Live validation: validate automatically after every change")
        self.live_validation_action.toggled.connect(self._toggle_live_validation)
        live_menu_action = act("Live Validation", self.live_validation_action.setChecked, checkable=True)
        live_menu_action.setChecked(self.live_validation_action.isChecked())
        self.live_validation_action.toggled.connect(live_menu_action.setChecked)
        validation_menu.addAction(live_menu_action)
        validation_menu.addSeparator()
        validation_menu.addAction(act("Show Findings", lambda: self._raise_dock(self.validation_dock)))
        validation_menu.addAction(act("Query Reasoned Graph…", self._show_query_panel))
        validation_menu.addSeparator()
        self.knowledge_graphs_action = act("Knowledge Graphs…", self._knowledge_graphs_dialog, "Ctrl+Shift+F5",
                                           "Shapes files, ontologies and instance data (e.g. a room book)")
        validation_menu.addAction(self.knowledge_graphs_action)
        self.validation_settings_action = act("Validation Settings…", self._validation_settings_dialog, "Ctrl+F5",
                                              "Live validation, canvas markers, shown severities")
        validation_menu.addAction(self.validation_settings_action)

        # Help
        help_menu = menu_bar.addMenu("&Help")
        help_menu.addAction(act("Keyboard Shortcuts…", self._shortcuts_dialog, "Ctrl+/"))
        help_menu.addAction(act("223P Cheat Sheet", self._open_cheat_sheet))
        help_menu.addAction(act("Datapoints, Brick and BACnet", self._datapoint_help))
        help_menu.addSeparator()
        help_menu.addAction(act(f"About {self.APP_NAME}", self._about_dialog))

        for action in self.findChildren(QAction):
            if not action.shortcut().isEmpty() and action.parent() is self \
                    and action.shortcutContext() != Qt.WidgetShortcut:
                self.addAction(action)       # shortcuts also work while a dock has the focus

    @staticmethod
    def _canvas_key(action: QAction) -> QAction:
        """Shortcut shown in the menu but handled by Canvas.keyPressEvent only, so the key keeps its
        normal meaning in trees and text fields (R, Ctrl+A)."""
        action.setShortcutContext(Qt.WidgetShortcut)
        return action

    def _populate_model_menu(self):
        """The Model menu is rebuilt each time it opens: its composition and page entries depend on the
        selection (same entries as the canvas context menu)."""
        menu = self.model_menu
        menu.clear()
        view = self.current_canvas()
        selected = Selection(view.scene.selectedItems())
        equipment = Selection([i for i in selected.getConnectable if not isinstance(i, (DomainSpace, PhysicalSpace))])
        self.group_action.setText(view.group_action_text() or "Group")
        for entry in self._model_static:
            if entry is None:
                menu.addSeparator()
            elif entry == "composition":
                view._add_composition_menu(menu, selected, equipment, selected.getPhysicalSpace,
                                           selected.getDomainSpace)
            elif entry == "pages":
                view._add_pages_menu(menu)
            else:
                menu.addAction(entry)

    def _raise_dock(self, dock):
        dock.show()
        dock.raise_()

    def _step_tab(self, step: int):
        count = self.canvas_tabs.count()
        if count:
            self.canvas_tabs.setCurrentIndex((self.canvas_tabs.currentIndex() + step) % count)

    # --- panel layout (dock state) ---------------------------------------------------------

    DOCK_STATE_VERSION = 1      # bump when docks are added, renamed or regrouped

    def _restore_panel_layout(self):
        """Called once the window has its size: remember the default arrangement (Reset Panel Layout),
        then restore the user's last one."""
        self._default_dock_state = self.saveState(self.DOCK_STATE_VERSION)
        state = self.settings.value("window/state")
        if state is not None:
            self.restoreState(state, self.DOCK_STATE_VERSION)

    def reset_panel_layout(self):
        state = getattr(self, '_default_dock_state', None)
        if state is not None:
            self.restoreState(state, self.DOCK_STATE_VERSION)
            self.validation_dock.hide()
            self.query_dock.hide()
        self._output_to_status_bar("Panel layout reset")

    def _save_panel_layout(self):
        self.settings.setValue("window/state", self.saveState(self.DOCK_STATE_VERSION))

    # --- find, help ------------------------------------------------------------------------

    def _find_element_dialog(self):
        text, ok = QInputDialog.getText(self, "Find Element", "Label, IRI or IFC GlobalId:")
        text = text.strip()
        if not ok or not text:
            return
        scene = self.canvas.scene
        item = ifc_link.items_by_global_id(scene).get(text)
        if item is None:
            needle = text.lower()
            hits = {}
            for candidate in scene.items():
                uri = getattr(candidate, 'inst_uri', None)
                if uri is None or is_proxy(candidate):
                    continue
                label = getattr(candidate, 'label', '') or ''
                if needle in label.lower() or str(uri).lower().endswith(needle) or needle == str(uri).lower():
                    hits[f"{label or to_label(uri)}  ({to_label(getattr(candidate, 'type_uri', '') or '')})"] = candidate
            if not hits:
                QMessageBox.information(self, "Find Element", f"Nothing found for '{text}'.")
                return
            if len(hits) == 1:
                item = next(iter(hits.values()))
            else:
                names = sorted(hits)
                choice, ok = QInputDialog.getItem(self, "Find Element", f"{len(names)} matches:", names, 0, False)
                if not ok:
                    return
                item = hits[choice]
        self.reveal_item(item)

    def _shortcuts_dialog(self):
        rows = []
        for top in self.menuBar().actions():
            menu = top.menu()
            if menu is None:
                continue
            stack = [(menu, top.text().replace('&', ''))]
            while stack:
                current, path = stack.pop(0)
                for action in current.actions():
                    if action.menu() is not None:
                        stack.append((action.menu(), f"{path} › {action.text()}"))
                    elif not action.isSeparator() and not action.shortcut().isEmpty():
                        rows.append((path, action.text().replace('&&', '&'),
                                     action.shortcut().toString(QKeySequence.NativeText)))
        rows += [("Canvas", "Move port", "Shift+drag"), ("Canvas", "Zoom", "Ctrl+Wheel"),
                 ("Canvas", "Move selection", "Arrow keys (Shift = 5 steps)"),
                 ("Canvas", "Show all layers", "Ctrl+Shift+A"), ("Canvas", "Location lines", "Ctrl+L")]
        dialog = QDialog(self)
        dialog.setWindowTitle("Keyboard Shortcuts")
        layout = QVBoxLayout(dialog)
        table = QTreeWidget()
        table.setHeaderLabels(["Menu", "Action", "Shortcut"])
        table.setRootIsDecorated(False)
        for row in rows:
            table.addTopLevelItem(QTreeWidgetItem(list(row)))
        for column in range(3):
            table.resizeColumnToContents(column)
        layout.addWidget(table)
        dialog.resize(640, 560)
        dialog.exec()

    def _open_cheat_sheet(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                            "ASHRAE-223-Cheat-Sheet.md")
        if not os.path.isfile(path) or not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            QMessageBox.information(self, "223P Cheat Sheet", f"Cheat sheet not found:\n{path}")

    DATAPOINT_HELP = (
        "<h3>One datapoint = one RDF node</h3>"
        "<p>A <b>datapoint</b> is a 223P property (<code>s223:Property</code> and subclasses) on equipment, "
        "a DomainSpace, a connection point or a pipe/duct. The same node can carry two more views:</p>"
        "<ul>"
        "<li><b>Brick point</b> – an extra <code>rdf:type brick:&lt;Point class&gt;</code> plus "
        "<code>brick:hasUnit</code>. Brick tools see a point, 223P tools a property – it is the same IRI.</li>"
        "<li><b>BACnet reference</b> – one node typed <code>s223:BACnetExternalReference</code> and "
        "<code>ref:BACnetReference</code>, linked with both <code>s223:</code> and "
        "<code>ref:hasExternalReference</code>.</li></ul>"
        "<pre>bldg:p1 a s223:QuantifiableObservableProperty, brick:Water_Temperature_Sensor ;\n"
        "    qudt:hasUnit unit:DEG_C ; brick:hasUnit unit:DEG_C ;\n"
        "    s223:hasExternalReference _:r ; ref:hasExternalReference _:r .</pre>"
        "<p><b>Consistency:</b> the Brick class must fit the 223P fields – Observable → Sensor/Status/Alarm, "
        "Actuatable → Command (Setpoint with <i>Aspect-Setpoint</i>), same quantity kind and medium. "
        "The Inspector shows a badge; <i>Fill 223P fields from Brick class</i> aligns them.</p>"
        "<p><b>Add Datapoint…</b> offers predefined types (fitting ones first) and every Brick point class; "
        "a type fills all three parts at once. Words used in the app: <i>datapoint</i> = this node, "
        "<i>223P class</i> = its s223 type, <i>Brick class</i> = its Brick type, <i>point</i> = an entry of an "
        "imported point list that is not in the model yet.</p>")

    def _datapoint_help(self):
        box = QMessageBox(self)
        box.setWindowTitle("Datapoints, Brick and BACnet")
        box.setTextFormat(Qt.RichText)
        box.setText(self.DATAPOINT_HELP)
        box.exec()

    def _about_dialog(self):
        from PySide6 import __version__ as pyside_version
        QMessageBox.about(self, f"About {self.APP_NAME}",
                          f"<b>{self.APP_NAME}</b><br>Editor for ASHRAE 223P models.<br><br>"
                          f"E.ON ERC, RWTH Aachen University<br>Qt {qVersion()} · PySide6 {pyside_version}")

    # --- status bar --------------------------------------------------------------------------

    def _setup_status_bar(self):
        """Right side of the status bar: page · zoom · element count, validation badge (click → findings),
        live validation toggle (documentation/UI_LAYOUT_PROPOSAL.md, section 9)."""
        bar = self.statusBar()
        self.view_info = QLabel()
        self.view_info.setToolTip("Current page, zoom and number of elements in the model")
        bar.addPermanentWidget(self.view_info)
        self.validation_status = ClickableLabel()
        self.validation_status.setToolTip("223P validation result – click to show the findings")
        self.validation_status.clicked.connect(lambda: self._raise_dock(self.validation_dock))
        self.validation_status.setText("223P: not validated yet")
        bar.addPermanentWidget(self.validation_status)
        live = QToolButton()
        live.setDefaultAction(self.live_validation_action)
        live.setAutoRaise(True)
        bar.addPermanentWidget(live)
        self._element_count = 0
        self._view_timer = QTimer(self)
        self._view_timer.timeout.connect(self._update_view_info)
        self._view_timer.start(400)      # zoom also changes by mouse wheel; reading it is cheap
        self.canvas_tabs.currentChanged.connect(lambda _: self._update_view_info())

    def _update_view_info(self):
        if not hasattr(self, 'view_info'):
            return
        view = self.current_canvas()
        zoom = round(view.transform().m11() * 100)
        if view.sheet_owner is not None:
            where = f"Inside {relations.display_name(view.sheet_owner)}"
        else:
            page = view.page or self.canvas.scene.pages.main
            where = f"Page: {page.label}"
        text = f"{where} · {self._element_count} elements · {zoom} %"
        if text != self.view_info.text():
            self.view_info.setText(text)
        if hasattr(self, 'zoom_combo') and not self.zoom_combo.lineEdit().hasFocus():
            if self.zoom_combo.currentText() != f"{zoom} %":
                self.zoom_combo.setEditText(f"{zoom} %")

    def _count_elements(self):
        self._element_count = sum(1 for i in self.canvas.scene.items()
                                  if getattr(i, 'inst_uri', None) is not None and i.parentItem() is None
                                  and not is_proxy(i))
        self._update_view_info()

    # --- Live validation ---------------------------------------------------------------

    def _setup_live_validation(self):
        self.live_validator = LiveValidator(self.validator, self._quiet_scene_graph, parent=self,
                                            token_provider=lambda: self._model_revision)
        self.live_validator.started.connect(lambda: self.validation_status.setText("223P: validating…"))
        self.live_validator.results.connect(self._on_validation_results)
        self.live_validator.reasoned.connect(self.query_panel.set_graph)
        self.live_validator.error.connect(self._on_validation_error)
        self.live_validator.enabled = self.live_validation_action.isChecked()
        self.live_validator.warm_up()
        if not self.live_validator.enabled:
            self.validation_status.setText("223P: live validation off")

    def _quiet_scene_graph(self):
        self._sync_instances()
        with contextlib.redirect_stdout(io.StringIO()):
            return scene_to_graph(self.canvas.scene)

    def _sync_instances(self):
        """Instance files of the project (scene.instance_files) -> validator (read by the worker per run)."""
        paths = list(getattr(self.canvas.scene, 'instance_files', []) or [])
        if [s.path for s in self.validator.instances] != paths:
            self.validator.set_instances([ShapesSource(p, kind=INSTANCE) for p in paths])

    def _validate_model(self):
        self.validation_dock.show()
        self.live_validator.run_now()

    def _show_query_panel(self):
        self.query_dock.show()
        self.query_dock.raise_()
        if self.query_panel.graph is None or self.query_panel.is_outdated():
            self.live_validator.run_now()

    def _toggle_live_validation(self, enabled: bool):
        self.settings.setValue("validation/live", enabled)
        self.live_validator.set_enabled(enabled)
        if not enabled:
            self.canvas.scene.set_validation_markers({})
            self.validation_status.setText("223P: live validation off")

    def _toggle_markers(self, enabled: bool):
        self.canvas.scene.show_validation_markers = bool(enabled)
        self.settings.setValue("validation/markers", bool(enabled))
        self.canvas.scene.update()

    def _source_colors(self) -> dict:
        """label -> colour of every further shapes file (default violet)."""
        return {s.label: (s.color or knowledge_ui.DEFAULT_COLOR) for s in self.validator.sources[1:]}

    def _on_validation_results(self, findings, elapsed):
        self._findings = findings
        # badge: worst 223P finding (red/orange); only findings of further shapes -> badge in that file's colour
        colors = self._source_colors()
        markers, messages = {}, {}
        rank = lambda key: {"Violation": 0, "Warning": 1}.get(key, 2)
        for finding in findings:
            if finding.severity not in ("Violation", "Warning") or finding.focus_node is None:
                continue
            uri = finding.focus_node
            if finding.source == MAIN_LABEL:
                marker = finding.severity
            else:
                marker = f"source:{finding.source}" if finding.source in colors else "Convention"
            if uri not in markers or rank(marker) < rank(markers[uri]):
                markers[uri] = marker
            prefix = finding.severity if finding.source == MAIN_LABEL else f"{finding.source} {finding.severity}"
            messages.setdefault(uri, []).append(f"{prefix}: {finding.message.replace('s223: ', '', 1)}")
            for linked in finding.linked:       # a room-book row's finding also marks the linked room
                if linked not in markers:
                    markers[linked] = marker
                messages.setdefault(linked, []).append(
                    f"{prefix} ({finding.focus_label or to_label(uri)}): {finding.message}")

        scene = self.canvas.scene
        self.validation_panel.source_colors = colors
        scene.set_validation_markers(markers, {f"source:{label}": c for label, c in colors.items()})
        for item in scene.items():
            uri = getattr(item, 'inst_uri', None)
            if uri is None:
                continue
            if uri in messages:
                item.setToolTip("\n".join(messages[uri][:8]))
            elif item.toolTip():
                item.setToolTip("")

        counts = self.validation_panel.show_findings(findings, elapsed)
        main = [f for f in findings if f.source == MAIN_LABEL]
        violations = sum(f.severity == "Violation" for f in main)
        warnings = sum(f.severity == "Warning" for f in main)
        color = "#c82828" if violations else ("#c88200" if warnings else "#2a8a2a")
        text = f"<span style='color:{color}'>223P: {violations} violation(s), {warnings} warning(s)</span>"
        for source in self.validator.sources[1:]:
            if not source.enabled:
                continue
            n = sum(f.source == source.label and f.severity in ("Violation", "Warning") for f in findings)
            text += f" | <span style='color:{colors.get(source.label, knowledge_ui.DEFAULT_COLOR)}'>{source.label}: {n}</span>"
        self.validation_status.setText(text)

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

    def _validation_settings_dialog(self):
        """One window for live validation, markers, shown severities and the shapes files."""
        panel = self.validation_panel
        dialog = shapes_ui.ValidationSettingsDialog(
            self.validator.sources, live=self.live_validation_action.isChecked(),
            markers=self.markers_action.isChecked(), show_info=panel.show_info.isChecked(),
            show_violation=panel.show_violation.isChecked(), show_warning=panel.show_warning.isChecked(),
            parent=self, knowledge_callback=self._knowledge_graphs_dialog)
        if dialog.exec() != QDialog.Accepted:
            return
        v = dialog.values()
        self.markers_action.setChecked(v['markers'])
        panel.show_violation.setChecked(v['show_violation'])
        panel.show_warning.setChecked(v['show_warning'])
        panel.show_info.setChecked(v['show_info'])
        self.live_validation_action.setChecked(v['live'])    # schedules a run when switched on
        if v['validate_now']:
            self._validate_model()

    def _knowledge_graphs_dialog(self):
        """*Validate → Knowledge Graphs…*: shapes (app), ontologies (app), instance files (project, undoable)."""
        scene = self.canvas.scene
        dialog = knowledge_ui.KnowledgeGraphsDialog(
            self.validator.sources, self.validator.ontologies,
            [ShapesSource(p, kind=INSTANCE) for p in scene.instance_files],
            model_path=self.current_file or "", parent=self)
        if dialog.exec() != QDialog.Accepted:
            return
        v = dialog.values()
        key = lambda sources: [(s.path, s.enabled, s.label, s.color) for s in sources]
        changed = False
        if key(v['shapes']) != key(self.validator.sources):
            self.validator.set_sources(v['shapes'])
            shapes_ui.save_sources(self.settings, self.validator.sources)
            changed = True
        if key(v['ontologies']) != key(self.validator.ontologies):
            self.validator.set_ontologies(v['ontologies'])
            knowledge_ui.save_ontologies(self.settings, self.validator.ontologies)
            changed = True
        instance_paths = [s.path for s in v['instances']]
        if instance_paths != list(scene.instance_files):
            # project data: one undo step, marks the model modified, triggers live validation
            self.canvas.command_history.push(ChangeAttributeCommand([scene], 'instance_files', instance_paths))
            changed = True
        self.validation_panel.source_colors = self._source_colors()
        if changed:
            self.live_validator.warm_up()
            enabled = [s.label for s in self.validator.sources if s.enabled]
            self._output_to_status_bar(f"Validating against: {', '.join(enabled)}")
        if v['validate_now']:
            self._validate_model()
        elif changed and self.live_validation_action.isChecked():
            self.live_validator.schedule()

    def _use_model_shapes(self, model_path):
        """<model>.shapes.ttl next to the opened model is validated as well (session only)."""
        sources = [s for s in self.validator.sources if not getattr(s, 'session_only', False)]
        extra = shapes_ui.model_shapes_for(model_path)
        if extra is not None:
            sources.append(extra)
        if [s.path for s in sources] != [s.path for s in self.validator.sources]:
            self.validator.set_sources(sources)
            self.live_validator.warm_up()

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
        scene = self.canvas.scene
        relations.refresh_z_order(scene)
        scene.pages.refresh()       # proxies, where connections are drawn, page references (also re-routes)
        self._sync_page_tabs()
        self._refresh_canvas_tabs()
        scene.sync_maps_to_links()
        layers.apply(scene)                       # new / restored items follow the display layers
        self.space_browser.refresh()
        self.datapoint_browser.refresh()
        self.property_panel.refresh_datapoints()
        self.point_browser.refresh_usage(scene)
        self.bactwin_panel.refresh()
        canvas_settings.grow_to_content(scene)   # elements moved/inserted beyond the edge
        scene.update()
        self._update_title()
        self._count_elements()
        self._model_revision += 1
        self.query_panel.set_model_token(self._model_revision)
        self.live_validator.schedule()

    def _open_inside_selected(self):
        equipment = [model_item(i) for i in self.canvas.scene.selectedItems()
                     if relations.is_equipment(model_item(i))]
        if len(equipment) == 1:
            self.open_interior(equipment[0])
        else:
            self._output_to_status_bar("Select one piece of equipment to open its inside.")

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
            self._save_panel_layout()
            self.live_validator.shutdown()
            self.query_panel.shutdown()
            event.accept()
        else:
            event.ignore()

    def _clear_canvas(self):
        self._close_interior_tabs()
        self.canvas.command_history.clear()
        self.canvas.scene.clearSelection()
        # drop every Python-side reference to items before Qt deletes them (QGraphicsItems are no
        # QObjects; a dangling reference crashes instead of raising)
        self.space_browser.clear()
        self.datapoint_browser.clear()
        self.bactwin_panel.clear()
        self.canvas.scene.sheets.clear()
        self.property_panel.update_properties(Selection([]))
        self.canvas.scene.clear()             # also resets the pages (one main page)
        self._sync_page_tabs()
        self.canvas.scene.set_validation_markers({})
        self._load_canvas_defaults()
        self.canvas.scene.canvas_width = CanvasProperties.width
        self.canvas.scene.canvas_height = CanvasProperties.height
        self.canvas._draw_grid()
        self.canvas.scene.instance_files = []     # project data (knowledge_ui) belongs to the cleared model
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
            # the loader is chatty (one line per element); large models load much faster without it
            with contextlib.redirect_stdout(io.StringIO()):
                success = load_from_turtle(self.canvas.scene, filepath, remap_uris=False)
        finally:
            QApplication.restoreOverrideCursor()

        if not success:
            QMessageBox.warning(self, "Open", f"Could not load the diagram from:\n{filepath}")
            return False

        loaded = self.canvas.scene.loaded_canvas or {}
        canvas_settings.apply_canvas(self.canvas.scene,
                                     loaded.get('width', self.canvas.scene.canvas_width),
                                     loaded.get('height', self.canvas.scene.canvas_height),
                                     loaded.get('grid_size'))
        canvas_settings.grow_to_content(self.canvas.scene)
        self.canvas.scene.instance_files = list(self.canvas.scene.loaded_instance_files or [])
        missing = [p for p in self.canvas.scene.instance_files if not os.path.isfile(p)]
        self.current_file = filepath
        self._use_model_shapes(filepath)
        self.canvas.command_history.clear()       # also creates the page tabs (_on_history_changed)
        self.canvas_tabs.setCurrentWidget(self.canvas)
        layers.apply(self.canvas.scene)
        self.space_browser.refresh()
        self.datapoint_browser.refresh()
        self._mark_saved()
        self._add_recent_file(filepath)
        self.settings.setValue("files/last_dir", os.path.dirname(filepath))
        self._zoom_to_fit()
        self.live_validator.schedule()
        report = self.canvas.scene.load_report or {}
        notes = []
        if report.get('unplaced'):
            notes.append(f"{report['unplaced']} item(s) without layout")
        if report.get('not_drawn'):
            notes.append(f"{report['not_drawn']} element(s) not drawn, kept unchanged in the file")
        if self.canvas.scene.instance_files:
            notes.append(f"{len(self.canvas.scene.instance_files)} instance file(s)"
                         + (f", {len(missing)} missing" if missing else ""))
        self._output_to_status_bar(f"Opened {os.path.basename(filepath)}" + (f" – {'; '.join(notes)}" if notes else ""))
        return True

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

    def _export_diagram(self, kind: str, all_pages: bool = False):
        base = os.path.splitext(self.current_file)[0] if self.current_file else os.path.join(self._last_dir(), "diagram")
        filters = {"svg": "SVG Image (*.svg)", "pdf": "PDF Document (*.pdf)"}
        filepath, _ = QFileDialog.getSaveFileName(self, f"Export Diagram as {kind.upper()}", f"{base}.{kind}",
                                                  filters[kind])
        if not filepath:
            return
        if not filepath.lower().endswith(f".{kind}"):
            filepath += f".{kind}"
        title = os.path.splitext(os.path.basename(self.current_file or "diagram"))[0]
        page = self.current_page()            # interior tabs: the main page
        if all_pages:
            ok = export_pdf(self.canvas.scene, filepath, title, pages=self.canvas.scene.pages.ordered())
        elif kind == "svg":
            ok = export_svg(self.canvas.scene, filepath, title, page=page)
        else:
            ok = export_pdf(self.canvas.scene, filepath, title, page=page)
        if ok:
            self._output_to_status_bar(f"Exported {os.path.basename(filepath)}")
        else:
            QMessageBox.information(self, "Export", "Nothing to export, the canvas is empty.")

    def _export_validator(self) -> S223Validator:
        """Own validator for exports (the live one runs in another thread); prepared shapes are kept."""
        if getattr(self, '_export_validator_instance', None) is None:
            self._export_validator_instance = S223Validator()
        self._export_validator_instance.set_sources(self.validator.sources)
        self._export_validator_instance.set_ontologies(self.validator.ontologies)
        self._export_validator_instance.set_instances(self.validator.instances)
        return self._export_validator_instance

    def _export_rdf(self):
        """Options dialog (app/rdf_export_dialog.py) -> file dialog -> rdf_export.write_export."""
        from open223Builder import rdf_export
        from open223Builder.app import rdf_export_dialog
        scene = self.canvas.scene
        selected = list(dict.fromkeys(model_item(i) for i in scene.selectedItems()))
        selected = [i for i in selected if getattr(i, 'inst_uri', None) is not None]
        with contextlib.redirect_stdout(io.StringIO()):
            graph = scene_to_graph(scene)
        labels = ", ".join(s.label for s in self.validator.sources if s.enabled)
        dialog = rdf_export_dialog.RdfExportDialog(
            rdf_export_dialog.load_options(self.settings), rdf_export.used_namespaces(graph),
            report_sources=labels, has_selection=bool(selected), parent=self)
        if dialog.exec() != QDialog.Accepted:
            return
        options = dialog.options()
        rdf_export_dialog.save_options(self.settings, options)
        if options.selection_only and selected:
            with contextlib.redirect_stdout(io.StringIO()):
                graph = scene_to_graph(scene, only_items=selected)

        label, _fmt, ext = rdf_export.FORMATS[options.fmt]
        base = os.path.splitext(self.current_file)[0] if self.current_file else os.path.join(self._last_dir(), "diagram")
        suffix = "" if options.layout else "_model"
        filepath, _ = QFileDialog.getSaveFileName(self, "Export RDF Model", f"{base}{suffix}{ext}",
                                                  f"{label.split(' (')[0]} (*{ext});;All Files (*)")
        if not filepath:
            return
        filepath = rdf_export.export_path(filepath, options)
        needs_validator = (options.reason or options.hierarchy or options.report
                           or (options.ontology_mode == "inline" and options.ontologies.get("qudt")))
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            info = rdf_export.write_export(graph, options, filepath,
                                           self._export_validator() if needs_validator else None)
        except Exception as e:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Export", f"Could not export the model:\n{e}")
            return
        QApplication.restoreOverrideCursor()
        text = f"Exported {info['total']} triples to {os.path.basename(filepath)}"
        if options.reason:
            text += f" ({info['inferred']} inferred)"
        if 'report_path' in info:
            text += f"; report with {info['findings']} finding(s): {os.path.basename(info['report_path'])}"
        self._output_to_status_bar(text)

    # --- Templates / import -----------------------------------------------------------

    def insert_file(self, filepath: str, scene_pos: Optional[QPointF] = None, name: str = "Insert",
                    into=None) -> list:
        """
        Load a Turtle file into the current canvas with fresh URIs as one undoable step.
        If scene_pos is given, the inserted content's top-left corner is placed there.
        into: equipment whose interior sheet receives the content (its equipment becomes contained).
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

        # content without visu: positions (e.g. generated BuildingMOTIF templates) gets a first layout
        new_set = set(new_items)
        unplaced = [i for i in auto_layout.targets_for(scene, "unplaced") if i in new_set]
        if unplaced:
            auto_layout.place_now(scene, unplaced)

        sheets = scene.sheets
        movable = [i for i in top_level if isinstance(i, (ConnectableItem, PhysicalSpace))
                   and sheets.sheet_of(i) is None]
        on_main = set(movable)
        if scene_pos is not None and movable:
            bbox = QRectF()
            for item in movable:
                bbox = bbox.united(item.sceneBoundingRect())
            delta = CanvasProperties.snap_to_grid(scene_pos) - CanvasProperties.snap_to_grid(bbox.topLeft())
            for item in movable:
                item.moveBy(delta.x(), delta.y())
            for item in top_level:
                if isinstance(item, Connection) and item.source.connectable in on_main:
                    item.route_bends = shift_bends(item.route_bends, delta.x(), delta.y())

        for item in top_level:
            if isinstance(item, Connection):
                item.update_path()
            elif isinstance(item, SystemItem):
                item.update_bounding_rect()

        command = InsertItemsCommand(scene, top_level, name=name)
        if into is not None:
            command = CompoundCommand(name)
            command.add_command(InsertItemsCommand(scene, top_level, name=name))
            for item in movable:
                if relations.is_equipment(item):
                    command.add_command(relations.SetContainerCommand(item, into, scene))
        self.canvas.command_history.push(command)
        scene.clearSelection()
        for item in top_level:
            if item.flags() & QGraphicsItem.ItemIsSelectable:
                item.setSelected(True)
        self._output_to_status_bar(f"{name}: {os.path.basename(filepath)} ({len(movable)} element(s))")
        return top_level

    def insert_template(self, filepath: str, scene_pos: Optional[QPointF] = None, into=None):
        view = self.current_canvas()
        if scene_pos is None:
            scene_pos = view.mapToScene(view.viewport().rect().center())
            into = view.sheet_owner
        return self.insert_file(filepath, scene_pos, name="Insert Template", into=into)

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
        folder = self.template_browser.save_folder          # <folder>/my_templates if it exists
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

    def _set_location_tags(self, show: bool):
        self.canvas.scene.show_location_tags = bool(show)
        self.settings.setValue("canvas/show_location_tags", bool(show))
        if hasattr(self, 'location_tags_action') and self.location_tags_action.isChecked() != bool(show):
            self.location_tags_action.setChecked(bool(show))
        self.canvas.scene.update()

    def _set_hidden_layers(self, hidden):
        """Display layers switched off (app/layers.py). View preference, kept in QSettings."""
        scene = self.canvas.scene
        layers.apply(scene, hidden)
        hidden = sorted(scene.hidden_layers)
        self.settings.setValue("canvas/hidden_layers", hidden)
        for key, action in getattr(self, 'layer_actions', {}).items():
            if action.isChecked() == (key in hidden):
                action.blockSignals(True)
                action.setChecked(key not in hidden)
                action.blockSignals(False)
        if hasattr(self, 'display_button'):
            self.display_button.setText(f"Display ({len(hidden)} hidden)" if hidden else "Display")
            self.display_button.panel.sync()

    def _load_canvas_defaults(self):
        """Size and grid size for new diagrams (Canvas Settings → 'Use … for new diagrams')."""
        CanvasProperties.width = self.settings.value("canvas/width", 3000, type=int)
        CanvasProperties.height = self.settings.value("canvas/height", 2000, type=int)
        CanvasProperties.grid_size = self.settings.value("canvas/grid_size", 25, type=int)

    def _preferences_dialog(self):
        """Edit → Preferences… (app/preferences.py)."""
        from open223Builder.app.preferences import PreferencesDialog
        PreferencesDialog(self).exec()

    def _canvas_settings_dialog(self):
        scene = self.canvas.scene
        page = self.current_page()
        dialog = canvas_settings.CanvasSettingsDialog(scene, self, page=page)
        if dialog.exec() != QDialog.Accepted:
            return
        v = dialog.values()
        CanvasProperties.show_grid = v['show_grid']
        CanvasProperties.enable_grid = v['snap']
        self.settings.setValue("canvas/show_grid", v['show_grid'])
        self.settings.setValue("canvas/snap", v['snap'])
        self.show_grid_action.setChecked(v['show_grid'])
        self.snap_action.setChecked(v['snap'])
        size = (page.width, page.height) if page is not None else (scene.canvas_width, scene.canvas_height)
        if (v['width'], v['height'], v['grid_size']) != size + (CanvasProperties.grid_size,):
            self.canvas.command_history.push(
                canvas_settings.CanvasSettingsCommand(scene, v['width'], v['height'], v['grid_size'], page=page))
        if v['as_default']:
            self.settings.setValue("canvas/width", v['width'])
            self.settings.setValue("canvas/height", v['height'])
            self.settings.setValue("canvas/grid_size", v['grid_size'])
        scene.update()
        self._output_to_status_bar(f"Canvas {scene.canvas_width} × {scene.canvas_height} px, "
                                   f"grid {CanvasProperties.grid_size} px")

    def _set_show_grid(self, show: bool):
        CanvasProperties.show_grid = bool(show)
        self.settings.setValue("canvas/show_grid", bool(show))
        self.canvas.scene.update()

    def _set_snap(self, snap: bool):
        CanvasProperties.enable_grid = bool(snap)
        self.settings.setValue("canvas/snap", bool(snap))

    def _set_page_references(self, show: bool):
        self.canvas.scene.show_page_references = bool(show)
        self.settings.setValue("canvas/show_page_references", bool(show))
        self.canvas.scene.update()

    def _set_relation_lines(self, group: str, show: bool):
        setattr(self.canvas.scene, f"show_{group}_lines", bool(show))
        self.settings.setValue(f"canvas/show_{group}_lines", bool(show))
        self.canvas.scene.update()

    def _set_location_lines(self, show: bool):
        self.canvas.scene.show_location_lines = bool(show)
        self.canvas.scene.update()
        self._output_to_status_bar(f"Location lines {'shown' if show else 'hidden'}")

    def _undo(self):
        if self.canvas.command_history.undo():
            self._output_to_status_bar("Undo")
            self.canvas.update()

    def _redo(self):
        if self.canvas.command_history.redo():
            self._output_to_status_bar("Redo")
            self.canvas.update()

    def _zoom_in(self):
        self.current_canvas().scale(1.2, 1.2)

    def _zoom_out(self):
        self.current_canvas().scale(1 / 1.2, 1 / 1.2)

    def _reset_zoom(self):
        self.current_canvas().resetTransform()

    def _zoom_to_fit(self):
        view = self.current_canvas()
        if view.sheet_owner is not None:
            self._fit_interior(view)
            return
        else:
            rect = content_rect(view.scene, page=view.page)
        if rect.isNull():
            view.resetTransform()
            if view.page is not None:
                view.centerOn(view.page.rect().center())
            return
        view.fitInView(rect, Qt.KeepAspectRatio)
        if view.transform().m11() > 2.0:  # don't zoom in too far on tiny diagrams
            view.resetTransform()
            view.scale(2.0, 2.0)
            view.centerOn(rect.center())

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
