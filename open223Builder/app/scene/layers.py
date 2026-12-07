"""
Display layers: show or hide whole categories of canvas items (rooms, domain spaces, equipment,
pipes, ducts, systems, zones, datapoint tags, mapsTo lines).

Pure view setting – nothing is written to the model and nothing goes through the undo history.
`item.isVisible()` stays reserved for the model state "hidden space" (visu:hidden), so a filtered
item is made fully transparent instead (`setOpacity(0)`). Qt skips fully transparent items in
hit tests and rubber-band selection, and opacity propagates to child items (connection points,
property tags). Use `shown(item)` wherever "is it drawn right now?" matters (overlays, export,
Select All).

The hidden set lives on the scene (`scene.hidden_layers`), the main window keeps it in QSettings
(`canvas/hidden_layers`) and calls `apply()` after every history change and after Open.
"""

from typing import Iterable, Optional, Set

from open223Builder.core.namespaces import S223
from open223Builder.app.scene.items import (
    PhysicalSpace, DomainSpace, ConnectableItem, Connection, Property, PropertyLeader,
    SystemItem, ZoneItem,
)
from open223Builder.app.scene.sheets import MapsToLink

# (key, menu text) in menu order
LAYERS = [
    ("physical_spaces", "Physical Spaces (Rooms)"),
    ("domain_spaces", "Domain Spaces"),
    ("equipment", "Equipment"),
    ("junctions", "Junctions"),
    ("pipes", "Pipes"),
    ("ducts", "Ducts"),
    ("other_connections", "Other Connections (Conductors, …)"),
    ("systems", "Systems"),
    ("zones", "Zones"),
    ("properties", "Datapoint Tags"),
    ("maps_to", "mapsTo Lines"),
]
LAYER_KEYS = [key for key, _ in LAYERS]


def _is_a(type_uri, cls: str) -> bool:
    if type_uri == S223[cls]:
        return True
    try:
        from open223Builder.core.catalog import load_catalog
        return load_catalog().is_a(type_uri, cls)
    except Exception:
        return False


def layer_of(item) -> Optional[str]:
    """Layer key of a canvas item, or None for items that are never filtered on their own
    (connection points, grid helpers, ...)."""
    home = getattr(item, 'proxy_home', None)       # proxies on further pages (app/scene/proxies.py)
    if home is not None:
        return layer_of(home)
    if isinstance(item, ZoneItem):
        return "zones"
    if isinstance(item, SystemItem):
        return "systems"
    if isinstance(item, PhysicalSpace):
        return "physical_spaces"
    if isinstance(item, DomainSpace):
        return "domain_spaces"
    if isinstance(item, ConnectableItem):
        return "junctions" if item.is_junction else "equipment"
    if isinstance(item, Connection):
        if _is_a(item.type_uri, "Duct"):
            return "ducts"
        if _is_a(item.type_uri, "Pipe"):
            return "pipes"
        return "other_connections"
    if isinstance(item, (Property, PropertyLeader)):
        return "properties"
    if isinstance(item, MapsToLink):
        return "maps_to"
    return None


def hidden_layers(scene) -> Set[str]:
    return getattr(scene, 'hidden_layers', set())


def is_filtered(item, hidden: Optional[Set[str]] = None) -> bool:
    """True if the item itself or one of its parents is hidden by a layer."""
    scene = item.scene()
    if hidden is None:
        hidden = hidden_layers(scene) if scene is not None else set()
    if not hidden:
        return False
    current = item
    while current is not None:
        if layer_of(current) in hidden:
            return True
        current = current.parentItem()
    return False


def shown(item) -> bool:
    """Drawn right now: visible in the model sense and not filtered by a layer."""
    return item.isVisible() and not is_filtered(item)


def apply(scene, hidden: Optional[Iterable[str]] = None):
    """Set the hidden layers (if given) and update every item's opacity. Cheap enough to call
    after every history change (new, pasted and undone items get the current state)."""
    if hidden is not None:
        scene.hidden_layers = {key for key in hidden if key in LAYER_KEYS}
    hidden = hidden_layers(scene)
    for item in scene.items():
        key = layer_of(item)
        if key is None:
            continue
        filtered = key in hidden
        opacity = 0.0 if filtered else 1.0
        if item.opacity() != opacity:
            item.setOpacity(opacity)
        if filtered and item.isSelected():
            item.setSelected(False)
    # children of a filtered parent (tags of hidden equipment) must not stay selected either
    if hidden:
        for item in scene.selectedItems():
            if is_filtered(item, hidden):
                item.setSelected(False)
    scene.update()
