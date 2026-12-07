"""
Convert the AMEV BACtwin library (XLSX) into the datapoint profiles used by open223 Builder.

    python tools/import_bactwin.py <folder with the three Bibliothek*.xlsx files>
           [-o open223Builder/data/bactwin_aggregates.json]

Reads
  Bibliothek 1, sheet "4.2 BAS de-en"      English names of the BAS codes (Betriebsmittel, Funktion)
  Bibliothek 2, sheets 8.1-8.10            object templates (AI, AO/AV, BI, BO/BV, MI, MO/MV): units,
                                           active/inactive texts, state texts (English block)
  Bibliothek 3, sheet "10.1 AggTempl de-en" aggregate templates and the object templates they use

Only templates of type "Aggregate" are converted. Objects that are no datapoints in the 223P sense
(SV structured view, TL trend log, EE event enrollment, NC, CAL, DEV, LP, SCH) are skipped.
Needs openpyxl and rdflib (QUDT files of the repository are used to check unit/quantity kind pairs).
"""

import argparse
import glob
import json
import os
import re
import sys
from collections import OrderedDict, defaultdict

import openpyxl
import rdflib

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(REPO, "open223Builder", "data", "bactwin_aggregates.json")
QUDT_DIR = os.path.join(REPO, "open223Builder", "data", "qudt")

DATAPOINT_TYPES = {"AI", "AO", "AV", "BI", "BO", "BV", "MI", "MO", "MV"}

# variant groups of the library: object template IDs ending in AMEV1<group>
VARIANT_GROUPS = {
    "1": "Command failure check",
    "2": "Local override (LVB) indication",
}
# alternatives of group 2 (variant 2.1 binary object, 2.2 multi-state object; 2.3 EE is skipped)
VARIANT_OPTIONS = {"BI": "binary", "BV": "binary", "MI": "multi-state", "MV": "multi-state"}

# --- units -------------------------------------------------------------------------------------
# BACtwin unit text -> (QUDT unit, preferred quantity kind)
UNITS = {
    "°C": ("DEG_C", "Temperature"),
    "K": ("K", "TemperatureDifference"),
    "%": ("PERCENT", "DimensionlessRatio"),
    "[%]": ("PERCENT", "DimensionlessRatio"),
    "%r.F.": ("PERCENT_RH", "RelativeHumidity"),
    "%rF": ("PERCENT_RH", "RelativeHumidity"),
    "Pa": ("PA", "Pressure"),
    "bar": ("BAR", "Pressure"),
    "mbar": ("MilliBAR", "Pressure"),
    "m3/h": ("M3-PER-HR", "VolumeFlowRate"),
    "m³/h": ("M3-PER-HR", "VolumeFlowRate"),
    "m³": ("M3", "Volume"),
    "m3": ("M3", "Volume"),
    "kW": ("KiloW", "Power"),
    "[kW]*": ("KiloW", "Power"),
    "kWh": ("KiloW-HR", "Energy"),
    "[kWh]*": ("KiloW-HR", "Energy"),
    "MWh": ("MegaW-HR", "Energy"),
    "ppm": ("PPM", "DimensionlessRatio"),
    "lx": ("LUX", "Illuminance"),
    "lux": ("LUX", "Illuminance"),
    "klx": ("LUX", "Illuminance"),          # QUDT has no kilolux
    "W/m²": ("W-PER-M2", "Irradiance"),
    "m/s": ("M-PER-SEC", "LinearVelocity"),
    "°": ("DEG", "PlaneAngle"),
    "V": ("V", "Voltage"),
    "A": ("A", "ElectricCurrent"),
    "Hz": ("HZ", "Frequency"),
    "kg": ("KiloGM", "Mass"),
    "g/kg": ("GM-PER-KiloGM", "MassRatio"),
    "g/m³": ("GM-PER-M3", "AbsoluteHumidity"),
    "µg/m³": ("MicroGM-PER-M3", "MassConcentration"),
    "S/m": ("S-PER-M", "Conductivity"),
    "pH": ("PH", "Acidity"),
    "m": ("M", "Length"),
    "Kd": ("K-DAY", "TemperatureTime"),
    "[to/h]*": ("TONNE-PER-HR", "MassFlowRate"),
    "[to]*": ("TONNE", "Mass"),
    "[kvarh]*": ("KiloV-A_Reactive-HR", "ReactiveEnergy"),
    "h": ("HR", "Time"),
    "[h]*": ("HR", "Time"),
}
NO_UNIT = ("UNITLESS", "Dimensionless")

# --- equipment classes ---------------------------------------------------------------------------
# aggregate code (2nd part of the template ID) -> s223 classes the template is offered for
AGGREGATE_CLASSES = {
    "PPE": ["Pump"], "VEN": ["Valve"], "KLA": ["Damper"], "BSK": ["Damper"], "VER": ["Fan"],
    "VDR": ["Compressor"], "BRE": ["Boiler", "Furnace"], "ROT": ["AirHeatExchanger"],
    "VVR": ["SingleDuctTerminal"], "MFE": ["Sensor"], "PD": ["PressureSensor"], "PDS": ["PressureSensor"],
    "QRA": ["Sensor"], "LFI": ["Filter"], "FEN": ["Window"], "FEK": ["Window"], "TUR": ["Door"],
    "TOR": ["Door"], "JAL": ["WindowShade"], "ROL": ["WindowShade"], "MAR": ["WindowShade"],
    "VEG": ["WindowShade"], "LEU": ["Luminaire"], "RBG": ["Thermostat", "Controller"], "AS": ["Controller"],
    "WPU": ["HeatPump"], "EWH": ["ElectricResistanceElement"],
    "WAZ": ["FlowSensor"], "GMZ": ["FlowSensor"], "DMZ": ["FlowSensor"],
}
# single sensors (AGG_EF_<...>_<measured quantity>_AMEV1): last code part -> class
SENSOR_CLASSES = {
    "T": ["TemperatureSensor"], "TSL": ["TemperatureSensor"], "QCD": ["ConcentrationSensor"],
    "PAE": ["OccupantPresenceSensor"], "R": ["IlluminanceSensor"], "MSH": ["HumiditySensor"],
}


def s223_classes(template_id: str):
    parts = template_id.split("_")[1:-1]          # AGG_EF_RU_T_AMEV1 -> EF, RU, T
    if not parts:
        return []
    if parts[0] == "EF":
        return SENSOR_CLASSES.get(parts[-1], ["Sensor"])
    return AGGREGATE_CLASSES.get(parts[0], [])


# --- helpers -------------------------------------------------------------------------------------

def find_file(folder, number):
    hits = sorted(glob.glob(os.path.join(folder, f"*Bibliothek{number}*.xlsx")))
    if not hits:
        sys.exit(f"Bibliothek {number} not found in {folder}")
    return hits[-1]


def clean(text):
    return re.sub(r"\s+", " ", str(text)).strip() if text is not None else ""


def base_template(ref: str):
    """'BO_SB_AMEV11' -> ('BO_SB_AMEV1', '1'); 'EE_CMDF_AMEV11 (invertiert)' -> ('EE_CMDF_AMEV1', '1')."""
    ref = ref.split(" (")[0].strip()
    m = re.match(r"^(.*_AMEV1)(\d)$", ref)
    return (m.group(1), m.group(2)) if m else (ref, None)


def sentence(*parts):
    """'Frequency converter', 'Control signal' -> 'Frequency converter control signal' (keeps 'CO2')."""
    words = []
    for i, part in enumerate(p for p in map(clean, parts) if p):
        if words and part[1:2].islower():
            part = part[:1].lower() + part[1:]
        words.append(part)
    text = " ".join(words)
    return text[:1].upper() + text[1:]


# English function names that read better than the draft translations of Bibliothek 1
FUNCTION_TEXT = {
    "HD~": "manual override", "HDB": "manual switching", "HDG": "manual setting",
}


def read_bas_codes(path):
    """block -> code -> English content description (falls back to the English name)."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = [s for s in wb.worksheets if "4.2" in s.title][0]
    codes = defaultdict(dict)
    for row in ws.iter_rows(min_row=2, values_only=True):
        block, code = row[1], row[2]
        if not isinstance(block, int) or not code:
            continue
        name_en = clean(re.sub(r"\(.*?\)", "", clean(row[7])))
        content_en = clean(row[8]) or name_en
        codes[block][code] = content_en
    return codes


def read_object_templates(path):
    """ID -> {type, units, inactive, active, states, usage, comment} (English block wins for texts)."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    out = {}
    for ws in wb.worksheets:
        if not re.match(r"^8\.\d+ ", ws.title):
            continue
        rows = list(ws.iter_rows(values_only=True))
        header = [clean(c) for c in rows[0]]

        def col(prefix):
            for j, h in enumerate(header):
                if h.startswith(prefix):
                    return j
            return None

        c_id, c_comment, c_usage = col("Objekt-Template"), col("Kommentar"), col("Verwendung")
        c_units, c_inactive, c_active, c_states = col("Units"), col("Inactive_Text"), col("Active_Text"), col("State_Text")
        for row in rows[1:]:
            tid = clean(row[c_id]) if c_id is not None and c_id < len(row) else ""
            if not re.match(r"^[A-Z]{2,3}_.*AMEV1$", tid):
                continue
            entry = out.setdefault(tid, {"type": tid.split("_")[0]})
            first = "units" not in entry

            def get(c):
                return row[c] if c is not None and c < len(row) else None

            if first:
                entry["units"] = clean(get(c_units))
            # the second occurrence of an ID is the English block of the sheet
            for key, c in (("usage", c_usage), ("comment", c_comment), ("inactive", c_inactive),
                           ("active", c_active), ("states", c_states)):
                value = clean(get(c))
                if value and value != "0":
                    entry[key] = value
    return out


class QudtCheck:
    """Checks that unit and quantity kind exist in the bundled QUDT and have the same dimension vector
    (that is what the 223P shapes compare)."""

    def __init__(self):
        self.graph = rdflib.Graph()
        for name in ("qudt-unit.ttl", "qudt-quantitykind.ttl"):
            path = os.path.join(QUDT_DIR, name)
            if os.path.exists(path):
                self.graph.parse(path)
        self.dim = rdflib.URIRef("http://qudt.org/schema/qudt/hasDimensionVector")
        self.qk = rdflib.URIRef("http://qudt.org/schema/qudt/hasQuantityKind")

    def resolve(self, unit, qk):
        """(quantity kind, problem or None): the preferred one if commensurate, else one of the unit's."""
        if not len(self.graph):
            return qk, None
        unit_uri = rdflib.URIRef(f"http://qudt.org/vocab/unit/{unit}")
        qk_uri = rdflib.URIRef(f"http://qudt.org/vocab/quantitykind/{qk}")
        unit_dim = self.graph.value(unit_uri, self.dim)
        if unit_dim is None:
            return qk, f"unit {unit} not in QUDT"
        if self.graph.value(qk_uri, self.dim) == unit_dim:
            return qk, None
        kinds = sorted(str(k).rsplit("/", 1)[-1] for k in self.graph.objects(unit_uri, self.qk))
        fallback = kinds[0] if kinds else qk
        return fallback, f"{unit}: {qk} not commensurate, using {fallback}"


# --- mapping of one object ------------------------------------------------------------------------

def property_semantics(obj_type: str, function: str, obj: dict):
    """223P property type, aspect, enumeration kind for a BACnet object and its BAS function code."""
    f = function.replace("~", "")
    aspect = {
        "SM": "Aspect-Fault", "AM": "Aspect-Alarm", "GM": "Aspect-Alarm", "BM": "Aspect-OperatingStatus",
        "HD": "Aspect-OperatingMode", "HDB": "Aspect-OperatingMode", "HDG": "Aspect-OperatingMode",
        "SW": "Aspect-Setpoint", "SWC": "Aspect-Setpoint", "SN": "Aspect-SerialNumber",
    }.get(f)
    if f.startswith("SW"):                      # SW, SWC, SWH, SWL, SWV: setpoints
        aspect = "Aspect-Setpoint"
    if obj_type in ("AI", "AO", "AV"):
        if obj_type == "AI":
            ptype = "QuantifiableObservableProperty"
        elif obj_type == "AO" or f in ("ST", "SB") or f.startswith("SW"):
            ptype = "QuantifiableActuatableProperty"
        elif f in ("PAR", "SN"):
            ptype = "QuantifiableProperty"
        else:
            ptype = "QuantifiableObservableProperty"
        return ptype, aspect, None
    commanded = obj_type in ("BO", "MO") or (obj_type in ("BV", "MV") and f in ("SB", "SBA", "SBZ", "FG", "ST"))
    ptype = "EnumeratedActuatableProperty" if commanded else "EnumeratedObservableProperty"
    if obj_type in ("BI", "BO", "BV"):
        texts = {obj.get("inactive", "").lower(), obj.get("active", "").lower()}
        if texts == {"off", "on"}:
            kind = "Binary-OnOff"
        elif texts == {"closed", "open"}:
            kind = "Binary-Position"
        else:
            kind = "Binary-Logical"
    else:
        kind = None   # multi-state: a BACtwin enumeration kind, set by the caller
    return ptype, aspect, kind


def identifier_for(ptype, qk):
    if ptype.startswith("Quantifiable") and qk:
        return qk[:1].upper()
    return "C" if "Actuatable" in ptype else "S"


# --- main ------------------------------------------------------------------------------------------

def convert(folder):
    codes = read_bas_codes(find_file(folder, 1))
    objects = read_object_templates(find_file(folder, 2))
    qudt = QudtCheck()
    warnings, enum_kinds = [], OrderedDict()

    wb = openpyxl.load_workbook(find_file(folder, 3), read_only=True, data_only=False)
    ws = [s for s in wb.worksheets if s.title.startswith("10.1")][0]
    templates, current = [], None
    for row in ws.iter_rows(min_row=5, max_col=27, values_only=True):
        kind, uuid, trade, tid, name, ref = row[1], row[2], row[3], row[4], row[5], row[6]
        if uuid and tid:
            current = None
            if clean(kind) == "Aggregate" and str(tid).startswith("AGG_"):
                current = OrderedDict(id=clean(tid), uuid=clean(uuid), name=clean(name), trade=trade,
                                      aggregate=clean(tid).split("_")[1], s223_classes=s223_classes(clean(tid)),
                                      datapoints=[])
                templates.append(current)
            continue
        if current is None or not ref:
            continue
        obj_id, group = base_template(clean(ref))
        obj_type = obj_id.split("_")[0]
        if obj_type not in DATAPOINT_TYPES:
            continue
        if obj_id.startswith("AGG_") or obj_id.startswith("BGP_"):
            continue
        medium, bm, bm_no, func, func_no = (clean(row[18]), clean(row[21]), clean(row[22]),
                                            clean(row[23]), clean(row[24]))
        obj = objects.get(obj_id)
        if obj is None:
            warnings.append(f"{current['id']}: object template {obj_id} not in Bibliothek 2")
            obj = {"type": obj_type}

        bm_text = codes[6].get(bm, "") if bm not in ("", "###", "#####") else ""
        if bm_text.lower() == "motor":       # "Pumpe Schaltbefehl": the motor is implied
            bm_text = ""
        func_text = FUNCTION_TEXT.get(func) or codes[7].get(func, func)
        if bm_text and func_text.lower().startswith(bm_text.lower()):
            bm_text = ""
        label = sentence(bm_text, func_text)

        ptype, aspect, enum_kind = property_semantics(obj_type, func, obj)
        unit = qk = None
        if ptype.startswith("Quantifiable"):
            unit_text = obj.get("units", "")
            unit, qk_pref = UNITS.get(unit_text, NO_UNIT) if unit_text else NO_UNIT
            if unit_text and unit_text not in UNITS:
                warnings.append(f"{obj_id}: unknown unit '{unit_text}', using {unit}")
            qk, problem = qudt.resolve(unit, qk_pref)
            if problem:
                warnings.append(f"{obj_id}: {problem}")
        states = []
        if obj_type in ("MI", "MO", "MV"):
            states = [clean(s) for s in re.split(r"[,;]", obj.get("states", "").strip("[]")) if clean(s)]
            enum_kind = "bactwin:" + obj_id
            enum_kinds.setdefault(obj_id, {"label": f"BACtwin {obj_id} states", "states": states})
        elif obj_type in ("BI", "BO", "BV"):
            states = [s for s in (obj.get("inactive", ""), obj.get("active", "")) if s]

        key = ".".join(p for p in (medium.replace("#", ""), bm.replace("#", ""), f"{func}{func_no}") if p)
        existing = {d["key"] for d in current["datapoints"]}
        base_key, n = key, 2
        while key in existing:
            key, n = f"{base_key}#{n}", n + 1

        note = clean(row[26])
        current["datapoints"].append(OrderedDict(
            key=key,
            object_template=obj_id,
            object_type=obj_type,
            label=label,
            description_de=clean(row[9]),
            property_type=ptype,
            aspect=aspect,
            enumeration_kind=enum_kind,
            unit=unit,
            quantity_kind=qk,
            identifier=identifier_for(ptype, qk),
            states=states,
            bas=OrderedDict(medium=medium, equipment_code=bm, function=func),
            optional=bool(re.search(r"optional|sofern|falls|empfehlung", note, re.I)),
            note_de=note,
            # group 1 (command failure check) only chooses between intrinsic reporting and an EE
            # object; without EE objects there is nothing to choose
            variant=OrderedDict(group=group, option=VARIANT_OPTIONS.get(obj_type, obj_type))
            if group and group != "1" else None,
        ))

    # Brick point class per datapoint (tools/bactwin_brick.py)
    sys.path.insert(0, REPO)
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from bactwin_brick import brick_class
    from open223Builder.core.brick import load_brick_catalog
    catalog = load_brick_catalog()
    for t in templates:
        for d in t["datapoints"]:
            d["brick_class"] = brick_class(d, t["aggregate"], catalog)
            if d["brick_class"] is None:
                warnings.append(f"no Brick class: {t['id']} {d['object_template']} ({d['label']})")

    # a variant group needs at least two alternatives among the kept datapoints
    for t in templates:
        options = defaultdict(set)
        for d in t["datapoints"]:
            if d["variant"]:
                options[d["variant"]["group"]].add(d["variant"]["option"])
        for d in t["datapoints"]:
            if d["variant"] and len(options[d["variant"]["group"]]) < 2:
                d["variant"] = None
        t["variant_groups"] = {g: sorted(o) for g, o in options.items() if len(o) >= 2}

    return OrderedDict(
        source=OrderedDict(
            library="AMEV BACtwin",
            files=[os.path.basename(find_file(folder, n)) for n in (1, 2, 3)],
            note="Generated by tools/import_bactwin.py - do not edit by hand.",
        ),
        variant_groups=VARIANT_GROUPS,
        enumeration_kinds=enum_kinds,
        templates=templates,
    ), warnings


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder")
    parser.add_argument("-o", "--out", default=DEFAULT_OUT)
    args = parser.parse_args()
    data, warnings = convert(args.folder)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    n_dp = sum(len(t["datapoints"]) for t in data["templates"])
    print(f"{len(data['templates'])} aggregate templates, {n_dp} datapoints -> {args.out}")
    for w in sorted(set(warnings)):
        print("warning:", w)


if __name__ == "__main__":
    main()
