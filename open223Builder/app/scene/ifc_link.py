"""
Elements by IFC GlobalId (from their `ontology.ifc.IfcReference`), used by *Edit → Find Element…*
to jump to the element with a given GlobalId.

The references themselves come from the IFC import (open223-ifc) or a loaded 223 Turtle file.
"""
from typing import Dict, List

from open223Builder.app.scene.items import Connection, ConnectableItem, DomainSpace, PhysicalSpace


def referable_items(scene) -> List[object]:
    """Equipment (incl. sensors, junctions), rooms and connections – the things that can come from IFC."""
    out = []
    for item in scene.items():
        if isinstance(item, PhysicalSpace) or isinstance(item, Connection):
            out.append(item)
        elif isinstance(item, ConnectableItem) and not isinstance(item, DomainSpace):
            out.append(item)
    return out


def items_by_global_id(scene) -> Dict[str, object]:
    return {item.ifc_reference.global_id: item for item in referable_items(scene)
            if getattr(item, 'ifc_reference', None) is not None}
