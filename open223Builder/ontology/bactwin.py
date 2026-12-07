"""
BACtwin datapoint profiles (no Qt).

The AMEV BACtwin library defines *aggregate templates*: the recommended BACnet datapoints of a
standard device (single-stage pump, speed-controlled fan, analogue valve, …). ``tools/import_bactwin.py``
converts the library (Bibliothek 1-3, XLSX) into ``bactwin_aggregates.json``; this module reads that
file and turns template datapoints into property data for ``items.Property.new``.

Mapping (see the importer for details):
    AI / AO / AV        -> s223:Quantifiable(Observable|Actuatable)Property + QUDT unit/quantity kind
    BI / BO / BV        -> s223:Enumerated(Observable|Actuatable)Property, Binary-OnOff/-Position/-Logical
    MI / MO / MV        -> same, with a BACtwin enumeration kind (bactwin:<object template>, written
                           into the model on save, see ``enumeration_kind_triples``)
    SV, TL, EE, NC, …   -> skipped (no 223P datapoints)

Each created property remembers its origin in ``Property.template_ref`` = "<template id>/<datapoint key>"
(saved as ``visu:template``), which is how the property panel knows which datapoints are present.
"""

import json
import os
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

import rdflib
from rdflib import RDF, RDFS, SH, Literal, Namespace, URIRef

from open223Builder.ontology.namespaces import S223, QUDTU, QUDTQK
from open223Builder.ontology.brick import BRICK

BACTWIN = Namespace("http://example.org/bactwin#")
DEFAULT_PATH = os.path.join(os.path.dirname(__file__), "bactwin_aggregates.json")

NO_VARIANT = "none"     # variant option: leave out all datapoints of that group


@dataclass
class Datapoint:
    key: str
    object_template: str
    object_type: str
    label: str
    property_type: str
    description_de: str = ""
    aspect: Optional[str] = None
    enumeration_kind: Optional[str] = None
    unit: Optional[str] = None
    quantity_kind: Optional[str] = None
    identifier: str = "P"
    states: List[str] = field(default_factory=list)
    optional: bool = False
    note_de: str = ""
    variant: Optional[dict] = None
    bas: dict = field(default_factory=dict)
    brick_class: Optional[str] = None       # Brick 1.4 point class name, e.g. "Start_Stop_Command"

    @property
    def variant_group(self) -> Optional[str]:
        return self.variant.get("group") if self.variant else None

    @property
    def variant_option(self) -> Optional[str]:
        return self.variant.get("option") if self.variant else None

    def summary(self) -> str:
        """Short technical description for tooltips/comments: 'BO, Binary-OnOff'."""
        parts = [self.object_type]
        if self.unit and self.unit != "UNITLESS":
            parts.append(self.unit)
        if self.enumeration_kind and not self.enumeration_kind.startswith("bactwin:"):
            parts.append(self.enumeration_kind)
        if self.states and self.object_type[0] == "M":
            parts.append("/".join(self.states))
        return ", ".join(parts)


@dataclass
class Template:
    id: str
    name: str
    uuid: str = ""
    trade: Optional[int] = None
    aggregate: str = ""
    s223_classes: List[str] = field(default_factory=list)
    datapoints: List[Datapoint] = field(default_factory=list)
    variant_groups: Dict[str, List[str]] = field(default_factory=dict)

    def ref(self, dp: Datapoint) -> str:
        return f"{self.id}/{dp.key}"

    def datapoint(self, key: str) -> Optional[Datapoint]:
        return next((d for d in self.datapoints if d.key == key), None)

    def default_variants(self) -> Dict[str, str]:
        """First option of every variant group (2.1 'binary' before 2.2 'multi-state')."""
        return {g: options[0] for g, options in self.variant_groups.items() if options}

    def selected(self, variants: Optional[Dict[str, str]] = None) -> List[Datapoint]:
        """Datapoints that belong to the chosen variants (all others of a group are left out)."""
        variants = {**self.default_variants(), **(variants or {})}
        return [d for d in self.datapoints
                if d.variant is None or variants.get(d.variant_group) == d.variant_option]


class BactwinLibrary:
    def __init__(self, data: dict):
        self.source = data.get("source", {})
        self.variant_group_names: Dict[str, str] = data.get("variant_groups", {})
        self.enumeration_kinds: Dict[str, dict] = data.get("enumeration_kinds", {})
        self.templates: List[Template] = []
        for t in data.get("templates", []):
            dps = [Datapoint(**{k: v for k, v in d.items() if k in Datapoint.__dataclass_fields__})
                   for d in t.get("datapoints", [])]
            self.templates.append(Template(
                id=t["id"], name=t.get("name", t["id"]), uuid=t.get("uuid", ""), trade=t.get("trade"),
                aggregate=t.get("aggregate", ""), s223_classes=list(t.get("s223_classes", [])),
                datapoints=dps, variant_groups=dict(t.get("variant_groups", {}))))
        self._by_id = {t.id: t for t in self.templates}

    def __len__(self):
        return len(self.templates)

    def get(self, template_id: str) -> Optional[Template]:
        return self._by_id.get(template_id)

    def resolve(self, template_ref: str) -> Tuple[Optional[Template], Optional[Datapoint]]:
        """'AGG_PPE_E1_AMEV1/HZV.MOT.SB~01' -> (template, datapoint)."""
        if not template_ref or "/" not in template_ref:
            return None, None
        tid, key = template_ref.split("/", 1)
        template = self.get(tid)
        return template, (template.datapoint(key) if template else None)

    def templates_for(self, type_uri, catalog=None) -> List[Template]:
        """
        Templates offered for an equipment class, most specific first: a template for s223:Pump is
        offered for Pump and its subclasses, one for s223:Sensor for every sensor.
        """
        name = str(type_uri).rsplit("#", 1)[-1].rsplit("/", 1)[-1]
        lineage = [name]
        if catalog is not None:
            lineage += catalog.ancestors(type_uri)
        ranked = []
        for t in self.templates:
            hits = [lineage.index(c) for c in t.s223_classes if c in lineage]
            if hits:
                ranked.append((min(hits), self.templates.index(t), t))
        return [t for _, _, t in sorted(ranked, key=lambda r: (r[0], r[1]))]


@lru_cache(maxsize=2)
def load_library(path: str = DEFAULT_PATH) -> BactwinLibrary:
    if not os.path.exists(path):
        return BactwinLibrary({})
    with open(path, encoding="utf-8") as f:
        return BactwinLibrary(json.load(f))


# --- property data -------------------------------------------------------------------------------

def enumeration_kind_uri(kind: Optional[str]) -> Optional[URIRef]:
    if not kind:
        return None
    if kind.startswith("bactwin:"):
        return BACTWIN["EnumerationKind-" + kind.split(":", 1)[1]]
    return S223[kind]


def property_data(template: Template, dp: Datapoint, index: int = 0,
                  x: float = 75, y0: float = -25, step: float = 25) -> dict:
    """prop_data for items.Property.new(); tag number `index` goes to (x, y0 + index * step)."""
    return {
        'property_type': S223[dp.property_type],
        'identifier': dp.identifier or "P",
        'position_x': x,
        'position_y': y0 + step * index,
        'label': dp.label,
        'comment': f"BACtwin {template.id} / {dp.object_template} ({dp.summary()})",
        'aspect': S223[dp.aspect] if dp.aspect else None,
        'enumeration_kind': enumeration_kind_uri(dp.enumeration_kind),
        'unit': QUDTU[dp.unit] if dp.unit else None,
        'quantity_kind': QUDTQK[dp.quantity_kind] if dp.quantity_kind else None,
        'brick_class': BRICK[dp.brick_class] if dp.brick_class else None,
        'template_ref': template.ref(dp),
        'value': "",
    }


# --- matching existing properties ------------------------------------------------------------------
#
# Which datapoints of a template does an equipment already have? A property counts as
#   linked    it was created from (or confirmed for) exactly this datapoint (template_ref),
#   found     its Brick class / 223P type / quantity kind / aspect / BACnet object type fit clearly,
#   possible  some evidence, but not enough (or another property fits about as well) -> user confirms,
# otherwise the datapoint is missing. Every property is assigned to at most one datapoint.

FOUND_SCORE = 55
UNIQUE_SCORE = 40       # enough for "found" when no other property/datapoint competes
POSSIBLE_SCORE = 25
AMBIGUITY_MARGIN = 10

BACNET_TYPES = {
    "analog-input": "AI", "analog-output": "AO", "analog-value": "AV",
    "binary-input": "BI", "binary-output": "BO", "binary-value": "BV",
    "multi-state-input": "MI", "multi-state-output": "MO", "multi-state-value": "MV",
}
# quantity kinds that mean the same for matching (percent signals, temperature differences, …)
QK_GROUPS = [
    {"DimensionlessRatio", "Dimensionless", "OpeningRatio", "PositionRatio", "Unitless"},
    {"Temperature", "TemperatureDifference"},
    {"Energy", "ThermalEnergy"},
    {"Pressure", "ForcePerArea"},
]
# Brick classes that describe the same signal in different words
BRICK_FAMILIES = [
    {"Run_Status", "On_Off_Status", "Start_Stop_Status", "Pump_Status", "Fan_Status", "Motor_On_Off_Status",
     "Pump_On_Off_Status", "Fan_On_Off_Status", "Compressor_On_Off_Status"},
    {"Start_Stop_Command", "On_Off_Command", "Run_Command", "Pump_Command", "Fan_Command", "Enable_Command"},
    {"Speed_Command", "Fan_Speed_Command", "Frequency_Command", "Pump_Speed_Command"},
    {"Position_Command", "Valve_Position_Command", "Damper_Position_Command", "Valve_Command", "Damper_Command"},
    {"Position_Sensor", "Valve_Position_Sensor", "Damper_Position_Sensor", "Valve_Status", "Damper_Position_Status"},
    {"Manual_Auto_Status", "Locally_On_Off_Status", "Override_Status"},
]


def _local(uri) -> str:
    s = str(uri) if uri is not None else ""
    return s.rsplit("#", 1)[-1].rsplit("/", 1)[-1]


def _qk_family(qk: str) -> set:
    for group in QK_GROUPS:
        if qk in group:
            return group
    return {qk}


def _words(text: str) -> set:
    import re
    return {w for w in re.split(r"[^a-z0-9]+", (text or "").lower()) if len(w) > 2}


def _bacnet_type(prop) -> Optional[str]:
    ref = getattr(prop, 'external_reference', None)
    oid = getattr(ref, 'object_identifier', "") if ref is not None else ""
    return BACNET_TYPES.get(oid.split(",", 1)[0].strip().lower()) if oid else None


def brick_relation(a: Optional[str], b: Optional[str]) -> Optional[str]:
    """'equal', 'specialization' (one name ends with the other), 'family', 'unrelated' or None."""
    if not a or not b:
        return None
    if a == b:
        return "equal"
    if a.endswith("_" + b) or b.endswith("_" + a):
        return "specialization"
    if any(a in f and b in f for f in BRICK_FAMILIES):
        return "family"
    return "unrelated"


@dataclass
class Match:
    datapoint: Datapoint
    prop: object = None
    status: str = "missing"            # linked / found / possible / missing
    score: float = 0
    reasons: List[str] = field(default_factory=list)


def score(template: Template, dp: Datapoint, prop, library=None, catalog=None) -> Tuple[Optional[float], List[str]]:
    """How well an existing property fits a template datapoint. None = cannot be it."""
    ref = getattr(prop, 'template_ref', "") or ""
    if ref == template.ref(dp):
        return 1000, ["created from this template"]
    reasons, total = [], 0.0

    # Brick classes (strongest evidence)
    p_brick, d_brick = _local(getattr(prop, 'brick_class', None)), dp.brick_class
    if catalog is not None and p_brick and d_brick:
        pk, dk = catalog.points.get(p_brick), catalog.points.get(d_brick)
        if pk is not None and dk is not None and pk.kind and dk.kind and pk.kind != dk.kind:
            return None, [f"Brick {pk.kind} ≠ {dk.kind}"]
    rel = brick_relation(p_brick, d_brick)
    if rel == "equal":
        total += 60; reasons.append(f"Brick {p_brick}")
    elif rel == "specialization":
        total += 45; reasons.append(f"Brick {p_brick} ~ {d_brick}")
    elif rel == "family":
        total += 35; reasons.append(f"Brick {p_brick} ≈ {d_brick}")
    elif rel == "unrelated":
        total -= 30; reasons.append(f"Brick {p_brick} ≠ {d_brick}")

    # created from another template for the same BACtwin object (e.g. template switched)
    if ref and library is not None:
        other_t, other_dp = library.resolve(ref)
        if other_dp is not None:
            if other_dp.object_template == dp.object_template and other_dp.bas.get("function") == dp.bas.get("function"):
                total += 40; reasons.append(f"same BACtwin object ({other_t.id})")
            else:
                total -= 20

    # 223P property type
    ptype, dtype = _local(getattr(prop, 'property_type', None)), dp.property_type
    p_quant, d_quant = "Quantifiable" in ptype, "Quantifiable" in dtype
    p_enum, d_enum = "Enumera" in ptype, "Enumera" in dtype
    if (p_quant and d_enum) or (p_enum and d_quant):
        return None, ["quantifiable ≠ enumerated"]
    p_obs, p_act = "Observable" in ptype, "Actuatable" in ptype
    d_obs, d_act = "Observable" in dtype, "Actuatable" in dtype
    if (p_obs and d_act) or (p_act and d_obs):
        if rel != "equal":
            return None, ["observable ≠ actuatable"]
    if ptype == dtype:
        total += 20; reasons.append("same 223P type")
    elif ptype in ("Property", "") or (p_obs == d_obs and p_act == d_act):
        total += 5

    # quantity kind / unit
    pqk, dqk = _local(getattr(prop, 'quantity_kind', None)), dp.quantity_kind
    if pqk and dqk:
        if pqk == dqk:
            total += 25; reasons.append(f"quantity {pqk}")
        elif pqk in _qk_family(dqk):
            total += 20; reasons.append(f"quantity {pqk} ≈ {dqk}")
        else:
            return None, [f"quantity {pqk} ≠ {dqk}"]
    if dp.unit and _local(getattr(prop, 'unit', None)) == dp.unit:
        total += 5

    # enumeration kind, aspect
    pek = _local(getattr(prop, 'enumeration_kind', None))
    dek = _local(enumeration_kind_uri(dp.enumeration_kind)) if dp.enumeration_kind else ""
    if pek and dek:
        total += 15 if pek == dek else -15
    pas = _local(getattr(prop, 'aspect', None))
    if pas and dp.aspect:
        if pas == dp.aspect:
            total += 15; reasons.append(dp.aspect)
        else:
            total -= 15

    # BACnet object type of the external reference
    obj = _bacnet_type(prop)
    if obj:
        if obj == dp.object_type:
            total += 25; reasons.append(f"BACnet {obj}")
        else:
            total -= 25

    # label
    words = _words(getattr(prop, 'label', "")) | _words(getattr(prop, 'comment', ""))
    target = _words(dp.label)
    if words and target:
        overlap = len(words & target) / len(target)
        if overlap:
            total += round(20 * overlap); reasons.append("label")
    return total, reasons


def match_template(template: Template, datapoints: List[Datapoint], props, library=None,
                   catalog=None) -> List[Match]:
    """
    Assign existing properties to the given datapoints of a template (1:1, best pairs first).
    Returns one Match per datapoint, in the order of `datapoints`.
    """
    library = library or load_library()
    if catalog is None:
        try:
            from open223Builder.ontology.brick import load_brick_catalog
            catalog = load_brick_catalog()
        except Exception:       # Brick.ttl missing: match without Brick kinds
            catalog = None
    props = list(props)
    table = {}
    for i, dp in enumerate(datapoints):
        for j, prop in enumerate(props):
            s, why = score(template, dp, prop, library, catalog)
            if s is not None and s >= POSSIBLE_SCORE:
                table[(i, j)] = (s, why)

    result = [Match(dp) for dp in datapoints]
    used_dp, used_prop = set(), set()
    for (i, j), (s, why) in sorted(table.items(), key=lambda kv: -kv[1][0]):
        if i in used_dp or j in used_prop:
            continue
        used_dp.add(i); used_prop.add(j)
        # other free properties for this datapoint / other free datapoints for this property
        rivals = [v[0] for (a, b), v in table.items() if (a == i and b != j and b not in used_prop)
                  or (b == j and a != i and a not in used_dp)]
        if s >= 1000:
            status = "linked"
        elif s >= FOUND_SCORE:
            status = "found"
            if rivals and max(rivals) >= s - AMBIGUITY_MARGIN:     # about as good: let the user decide
                status = "possible"
                why = why + ["ambiguous"]
        elif s >= UNIQUE_SCORE and not rivals:
            status = "found"                                       # e.g. type + quantity kind, nothing else fits
            why = why + ["only candidate"]
        else:
            status = "possible"
        result[i] = Match(datapoints[i], props[j], status, s, why)
    return result


def enumeration_kind_triples(kind_uri, library: Optional[BactwinLibrary] = None):
    """
    Definition of a BACtwin multi-state enumeration kind in 223P style (the kind is a class and an
    instance of itself, below s223:EnumerationKind; every state text is a subclass). Empty for other kinds.
    """
    kind_uri = URIRef(kind_uri)
    if not str(kind_uri).startswith(str(BACTWIN) + "EnumerationKind-"):
        return []
    obj_id = str(kind_uri)[len(str(BACTWIN) + "EnumerationKind-"):]
    info = (library or load_library()).enumeration_kinds.get(obj_id, {})
    states = info.get("states", [])
    triples = [
        (kind_uri, RDF.type, S223.Class),
        (kind_uri, RDF.type, SH.NodeShape),
        (kind_uri, RDF.type, kind_uri),
        (kind_uri, RDFS.subClassOf, S223.EnumerationKind),
        (kind_uri, RDFS.label, Literal(f"BACtwin {obj_id}")),
        (kind_uri, RDFS.comment, Literal("States of the BACtwin object template " + obj_id
                                         + (": " + ", ".join(states) if states else ""))),
    ]
    for i, state in enumerate(states, start=1):
        member = BACTWIN[f"{obj_id}-{i}"]
        triples += [(member, RDF.type, S223.Class), (member, RDF.type, SH.NodeShape),
                    (member, RDF.type, kind_uri), (member, RDFS.subClassOf, kind_uri),
                    (member, RDFS.label, Literal(state)),
                    (member, RDFS.comment, Literal(f"State {i} of BACtwin {obj_id}: {state}"))]
    return triples
