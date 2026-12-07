"""
Datapoint types for *Add Datapoint*: one choice fills the 223P class, aspect, quantity kind,
unit, medium, enumeration kind, Brick class, tag letter and BACnet object type of a new datapoint.

A datapoint is one RDF node (see ``brick.py``): a 223P property that may also be typed as a
Brick point and carry a BACnet reference. A ``DatapointPreset`` describes all three views at once.

Sources (in this order in the dialog):

1. **Curated types** – ``datapoint_presets.json`` (hand-maintained, ~30 common HVAC datapoints).
   ``owners`` lists the 223P classes a type suits; ``presets_for`` puts the fitting ones first.
2. **Brick point classes** – ``preset_from_brick`` derives the 223P fields from any Brick 1.4
   point class (kind → 223P class, quantity → QK + default unit, substance → medium).

Also used by the property panel: ``fields_from_brick`` (the *Fill from Brick* button) and
``brick_consistency`` (the badge next to the Brick class).

This module has no Qt dependency.
"""

import json
import os
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, Iterable, List, Optional, Tuple

from rdflib import URIRef

from open223Builder.ontology.namespaces import S223
from open223Builder.ontology.brick import (
    BRICK, MEDIUM_TO_SUBSTANCE, load_brick_catalog, property_type_for_point, allowed_kinds,
    substance_for_medium,
)

QUDTQK = "http://qudt.org/vocab/quantitykind/"
QUDTU = "http://qudt.org/vocab/unit/"

DEFAULT_PATH = os.path.join(os.path.dirname(__file__), "datapoint_presets.json")

# Default unit of a quantity kind (for types derived from a Brick class)
DEFAULT_UNITS = {
    "Temperature": "DEG_C",
    "TemperatureDifference": "K",
    "RelativeHumidity": "PERCENT_RH",
    "DimensionlessRatio": "PERCENT",
    "Dimensionless": "PERCENT",
    "VolumeFlowRate": "M3-PER-HR",
    "MassFlowRate": "KiloGM-PER-SEC",
    "Pressure": "PA",
    "Power": "KiloW",
    "ElectricPower": "KiloW",
    "ActivePower": "KiloW",
    "Energy": "KiloW-HR",
    "ThermalEnergy": "KiloW-HR",
    "Illuminance": "LUX",
    "Frequency": "HZ",
    "Voltage": "V",
    "ElectricCurrent": "A",
    "Speed": "M-PER-SEC",
    "Time": "HR",
    "Volume": "M3",
}

# Brick substance -> 223P medium (inverse of brick.MEDIUM_TO_SUBSTANCE, plus specific media)
SUBSTANCE_TO_MEDIUM = {v: k for k, v in MEDIUM_TO_SUBSTANCE.items()}
SUBSTANCE_TO_MEDIUM.update({"Hot_Water": "Water-HotWater", "Chilled_Water": "Water-ChilledWater",
                            "Steam": "Water-Steam"})

# Tag letter per quantity kind / Brick point kind
_QK_LETTER = {"Temperature": "T", "TemperatureDifference": "T", "RelativeHumidity": "H",
              "VolumeFlowRate": "F", "MassFlowRate": "F", "Pressure": "P", "Power": "E",
              "ElectricPower": "E", "Energy": "E", "Illuminance": "L", "Dimensionless": "Y"}
_KIND_LETTER = {"Command": "C", "Status": "S", "Alarm": "A", "Setpoint": "W", "Parameter": "P",
                "Sensor": "M"}
_KIND_BACNET = {"Sensor": "analog-input", "Setpoint": "analog-value", "Command": "analog-output",
                "Status": "binary-input", "Alarm": "binary-input", "Parameter": "analog-value"}

GROUP_BRICK = "Brick point class"


@dataclass
class DatapointPreset:
    id: str
    name: str
    group: str = "Generic"
    owners: List[str] = field(default_factory=list)   # s223 local names; [] = any element
    property_type: str = "Property"                   # s223 local name
    aspect: Optional[str] = None                      # s223 local name
    quantity_kind: Optional[str] = None               # QUDT quantitykind local name
    unit: Optional[str] = None                        # QUDT unit local name
    medium: Optional[str] = None                      # s223 local name, e.g. "Fluid-Air"
    enumeration_kind: Optional[str] = None            # s223 local name, e.g. "Binary-OnOff"
    brick_class: Optional[str] = None                 # Brick local name
    identifier: str = "P"                             # tag letter
    bacnet_object_type: Optional[str] = None          # e.g. "analog-input"
    description: str = ""

    # --- URIs ------------------------------------------------------------------------------
    def uris(self) -> Dict[str, Optional[URIRef]]:
        """The RDF terms of the type (None where not set)."""
        return {
            'property_type': S223[self.property_type],
            'aspect': S223[self.aspect] if self.aspect else None,
            'quantity_kind': URIRef(QUDTQK + self.quantity_kind) if self.quantity_kind else None,
            'unit': URIRef(QUDTU + self.unit) if self.unit else None,
            'medium': S223[self.medium] if self.medium else None,
            'enumeration_kind': S223[self.enumeration_kind] if self.enumeration_kind else None,
            'brick_class': BRICK[self.brick_class] if self.brick_class else None,
        }

    def property_data(self) -> dict:
        """Fields for ``Property.new`` (positions and reference are added by the caller)."""
        data = self.uris()
        data.update(identifier=self.identifier or "P", label=self.name)
        return data

    def summary(self) -> str:
        parts = [self.property_type]
        if self.aspect:
            parts.append(self.aspect)
        if self.quantity_kind:
            parts.append(self.quantity_kind + (f" [{self.unit}]" if self.unit else ""))
        if self.enumeration_kind:
            parts.append(self.enumeration_kind)
        if self.medium:
            parts.append(self.medium)
        if self.brick_class:
            parts.append("brick:" + self.brick_class)
        return " · ".join(parts)


# --- curated list -------------------------------------------------------------------------------

@lru_cache(maxsize=4)
def load_presets(path: str = DEFAULT_PATH) -> Tuple[DatapointPreset, ...]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    return tuple(DatapointPreset(**entry) for entry in data.get("presets", []))


def get_preset(preset_id: str) -> Optional[DatapointPreset]:
    return next((p for p in load_presets() if p.id == preset_id), None)


def _local(uri) -> Optional[str]:
    if uri is None:
        return None
    s = str(uri)
    for sep in ("#", "/"):
        if sep in s:
            s = s.rsplit(sep, 1)[-1]
    return s


def fits(preset: DatapointPreset, owner_classes: Iterable[str], owner_medium=None) -> bool:
    """True if the type suits an element of these classes (local names incl. superclasses)."""
    classes = set(owner_classes)
    if preset.owners and not classes & set(preset.owners):
        return False
    if owner_medium is not None and preset.medium:
        from open223Builder.ontology.media import media_compatible
        if not media_compatible(URIRef(owner_medium), S223[preset.medium]):
            # different families (air vs. water) never fit; Fluid-Water vs. HotWater does
            return False
    return True


def presets_for(owner_classes: Iterable[str] = (), owner_medium=None,
                presets: Optional[Iterable[DatapointPreset]] = None
                ) -> Tuple[List[DatapointPreset], List[DatapointPreset]]:
    """(types that fit the owner, all others) – both in file order."""
    owner_classes = list(owner_classes)
    fitting, others = [], []
    for p in (presets if presets is not None else load_presets()):
        (fitting if fits(p, owner_classes, owner_medium) else others).append(p)
    return fitting, others


def owner_classes(type_uri, catalog=None, extra: Iterable[str] = ()) -> List[str]:
    """
    Local name of a 223P class and its superclasses. The class catalog only covers the palette
    roots (equipment, junctions, …), so callers add the base class of connections, connection points
    and domain spaces via ``extra`` (e.g. "Connection" for a Pipe).
    """
    result = []
    if type_uri is not None:
        if catalog is None:
            from open223Builder.ontology.catalog import load_catalog
            catalog = load_catalog()
        result = [_local(type_uri)] + (catalog.ancestors(type_uri) if type_uri in catalog else [])
    return result + [e for e in extra if e not in result]


# --- Brick ↔ 223P ---------------------------------------------------------------------------------

def fields_from_brick(brick_class, medium=None) -> Dict[str, Optional[URIRef]]:
    """
    223P fields consistent with a Brick point class: property_type, quantity_kind, unit, medium,
    identifier (letter). A field the class says nothing about is None. ``medium`` (the current one)
    is kept if it fits the class's substance.
    """
    catalog = load_brick_catalog()
    point = catalog.get(brick_class)
    if point is None:
        return {}
    qk = point.quantities[0] if point.quantities else None
    qk_name = _local(qk)
    unit = URIRef(QUDTU + DEFAULT_UNITS[qk_name]) if qk_name in DEFAULT_UNITS else None
    new_medium = None
    for substance in point.substances:
        if substance in SUBSTANCE_TO_MEDIUM:
            new_medium = S223[SUBSTANCE_TO_MEDIUM[substance]]
            break
    if medium is not None and new_medium is not None:
        from open223Builder.ontology.media import media_compatible
        if media_compatible(URIRef(medium), new_medium):
            new_medium = None                # the current, maybe more specific, medium stays
    quantifiable = bool(point.quantities) or point.kind in ("Sensor", "Setpoint", "Parameter")
    property_type = property_type_for_point(brick_class, quantifiable=quantifiable)
    if point.kind in ("Status", "Alarm") and point.quantities:
        property_type = S223.QuantifiableObservableProperty
    aspect = S223["Aspect-Setpoint"] if point.kind == "Setpoint" else (
        S223["Aspect-Alarm"] if point.kind == "Alarm" else None)
    if point.kind == "Setpoint":
        property_type = S223.QuantifiableActuatableProperty
    letter = _QK_LETTER.get(qk_name) or _KIND_LETTER.get(point.kind, "P")
    return {'property_type': property_type, 'aspect': aspect, 'quantity_kind': URIRef(qk) if qk else None,
            'unit': unit, 'medium': new_medium, 'identifier': letter}


def preset_from_brick(brick_class) -> Optional[DatapointPreset]:
    """A type made from a Brick point class (used when no curated type fits)."""
    point = load_brick_catalog().get(brick_class)
    if point is None:
        return None
    f = fields_from_brick(brick_class)
    return DatapointPreset(
        id="brick:" + point.name, name=point.name.replace("_", " "), group=GROUP_BRICK,
        property_type=_local(f['property_type']), aspect=_local(f['aspect']),
        quantity_kind=_local(f['quantity_kind']), unit=_local(f['unit']), medium=_local(f['medium']),
        brick_class=point.name, identifier=f['identifier'] or "P",
        bacnet_object_type=_KIND_BACNET.get(point.kind), description=point.definition or point.label)


def brick_preset_names(include_deprecated=False) -> List[str]:
    catalog = load_brick_catalog()
    return sorted(n for n, p in catalog.points.items() if include_deprecated or not p.deprecated)


def brick_consistency(brick_class, property_type=None, aspect=None, quantity_kind=None,
                      medium=None) -> Tuple[str, str]:
    """
    ("none" | "ok" | "mismatch" | "unknown", explanation) for the badge in the property panel.
    "ok" = the class is one of ``BrickCatalog.candidates`` for the 223P fields.
    """
    if brick_class is None:
        return "none", "No Brick class: the datapoint is a plain 223P property."
    catalog = load_brick_catalog()
    point = catalog.get(brick_class)
    if point is None:
        return "unknown", f"{_local(brick_class)} is not a Brick {catalog.brick_version} point class."
    reasons = []
    kinds = allowed_kinds(property_type, aspect)
    if kinds and point.kind not in kinds:
        reasons.append(f"a {point.kind} does not fit {_local(property_type)}"
                       f" (expected {' / '.join(kinds)})")
    if quantity_kind is not None and point.quantities and str(quantity_kind) not in point.quantities:
        reasons.append(f"quantity kind {_local(quantity_kind)} ≠ {_local(point.quantities[0])}")
    substance = substance_for_medium(medium)
    if substance is not None and point.substances and substance not in point.substances:
        reasons.append(f"medium {_local(medium)} ≠ {point.substances[0]}")
    if point.deprecated:
        reasons.append("deprecated" + (f", use {point.replaced_by}" if point.replaced_by else ""))
    if reasons:
        return "mismatch", "; ".join(reasons)
    return "ok", f"brick:{point.name} ({point.kind}) is consistent with the 223P fields."
