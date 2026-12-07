"""
Brick 1.4 point class for a BACtwin datapoint (used by import_bactwin.py).

Rules give candidate class names from the BAS codes (function, Betriebsmittel, aggregate, medium);
the first candidate that exists in the bundled Brick catalog, is not deprecated and is consistent
with the 223P property (Brick kind, quantity kind) wins. Without a rule hit, the most generic class
with the right quantity kind is taken (e.g. Temperature_Sensor).
"""

from typing import List, Optional

from open223Builder.core import brick
from open223Builder.core.namespaces import QUDTQK, S223

EQUIPMENT = {"PPE": "Pump", "VER": "Fan", "VEN": "Valve", "KLA": "Damper", "BSK": "Damper",
             "VDR": "Compressor"}
ROTATING = {"Pump", "Fan", "Compressor"}

AIR = {"ZU", "AB", "AU", "FO", "UM", "ML", "RU", "LU"}
WATER = {"HZ", "HW", "WW", "WZ", "KA", "KU", "TW", "KW", "HT", "NT"}
HOT_WATER = {"HZ", "HW", "HT", "NT"}
CHILLED_WATER = {"KA", "KW"}

AIR_PREFIX = {"ZU": "Supply_Air", "AB": "Return_Air", "FO": "Exhaust_Air", "AU": "Outside_Air",
              "ML": "Mixed_Air", "RU": "Zone_Air", "UM": "Return_Air"}

# Betriebsmittel code (measured quantity) -> generic Brick sensor stem
QUANTITY = {
    "T~~": "Temperature", "M~~": "Humidity", "P~~": "Pressure", "PD~": "Differential_Pressure",
    "F~~": "Flow", "J~~": "Power", "H~~": "Energy", "QCD": "CO2", "E~~": "Voltage",
    "R~~": "Illuminance", "C~~": "Current", "ALx": "Voltage", "S~~": "Frequency",
    "COS": "Power_Factor", "WIG": "Wind_Speed", "WIR": "Wind_Direction", "TD~": "Temperature",
}


def _medium(code: str):
    code = (code or "").replace("#", "")
    return code[:2], code[2:3]


def candidates(dp: dict, aggregate: str) -> List[str]:
    """Candidate Brick class names, best first."""
    f = dp["bas"]["function"]
    bm = dp["bas"]["equipment_code"]
    eq = EQUIPMENT.get(aggregate)
    med, pos = _medium(dp["bas"]["medium"])
    out: List[str] = []

    if f in ("SB~", "SBR"):
        if eq in ROTATING or bm in ("MOT", "FU~"):
            out += [f"{eq}_Start_Stop_Command" if eq else "", "Start_Stop_Command"]
        elif eq in ("Valve", "Damper"):
            out += ["Open_Close_Command", f"{eq}_Command", "On_Off_Command"]
        else:
            out += ["On_Off_Command"]
    elif f in ("SBA", "SBZ", "FR~"):
        out += ["Open_Close_Command", "On_Off_Command"]
    elif f in ("BM~",):
        out += [f"{eq}_On_Off_Status" if eq else "", "Motor_On_Off_Status" if bm == "MOT" else "",
                "Run_Status", "On_Off_Status"]
    elif f.startswith("SM") or f in ("SSM",):
        out += [f"{eq}_Fault_Status" if eq else "", "Fault_Status"]
    elif f in ("ST~", "STC"):
        if eq in ROTATING or bm == "FU~":
            out += [f"{eq}_Speed_Command" if eq else "", "Speed_Command", "Frequency_Command"]
        elif eq in ("Valve", "Damper"):
            out += [f"{eq}_Position_Command", "Position_Command"]
        else:
            out += ["Position_Command", "Command"]
    elif f == "RW~":
        if eq in ROTATING or bm == "FU~":
            out += ["Speed_Sensor", "Motor_Speed_Sensor"]
        elif eq in ("Valve", "Damper"):
            out += [f"{eq}_Position_Sensor", "Position_Sensor"]
        else:
            out += ["Position_Sensor"]
    elif f in ("HD~", "HDB", "HDG", "HDA", "HDZ"):
        out += ["Manual_Auto_Status", "Locally_On_Off_Status"]
    elif f == "RVM":
        out += ["Disable_Status"]
    elif f in ("RMA", "RMZ", "RME", "RMS", "RM~"):
        if bm == "PAE":
            out += ["Occupancy_Status"]
        out += ["Damper_Position_Status" if eq == "Damper" else "", "Open_Close_Status", "Status"]
    elif f in ("AM~", "GM~", "ANO"):
        if bm == "QRA":
            out += ["Smoke_Detection_Alarm", "Smoke_Alarm"]
        if bm == "TSL":
            out += ["Freeze_Status"]
        out += ["Alarm"]
    elif f == "WM~":
        if aggregate == "LFI" or bm == "PDS":
            out += ["Change_Filter_Alarm", "Filter_Status"]
        out += ["Maintenance_Required_Alarm"]
    elif f in ("BZ~",):
        out += ["Run_Time_Sensor"]
    elif f.startswith("SW"):
        stem = QUANTITY.get(bm)
        if stem:
            out += [f"{stem}_Setpoint"]
    elif f.startswith(("MW", "ZW")):
        stem = QUANTITY.get(bm)
        if bm == "T~~":
            if med in AIR_PREFIX:
                out += [f"{AIR_PREFIX[med]}_Temperature_Sensor", "Air_Temperature_Sensor"]
            elif med in HOT_WATER:
                out += ["Hot_Water_Temperature_Sensor", "Water_Temperature_Sensor"]
            elif med in CHILLED_WATER:
                out += ["Chilled_Water_Temperature_Sensor", "Water_Temperature_Sensor"]
            elif med in WATER:
                out += ["Water_Temperature_Sensor"]
            out += ["Temperature_Sensor"]
        elif bm == "TD~":
            out += ["Hot_Water_Differential_Temperature_Sensor" if med in HOT_WATER else "",
                    "Differential_Temperature_Sensor"]
        elif bm == "M~~":
            out += ["Outside_Air_Humidity_Sensor" if med == "AU" else "", "Relative_Humidity_Sensor"]
        elif bm == "PD~":
            out += ["Air_Differential_Pressure_Sensor" if med in AIR else "",
                    "Water_Differential_Pressure_Sensor" if med in WATER else "",
                    "Differential_Pressure_Sensor"]
        elif bm == "F~~" and f.startswith("ZW"):
            out += ["Water_Usage_Sensor" if aggregate in ("WAZ", "WMZ", "KMZ") else "",
                    "Natural_Gas_Usage_Sensor" if aggregate == "GMZ" else "",
                    "Steam_Usage_Sensor" if aggregate == "DMZ" else "", "Usage_Sensor"]
        elif bm == "F~~":
            out += ["Air_Flow_Sensor" if med in AIR else "", "Water_Flow_Sensor" if med in WATER or
                    aggregate in ("WMZ", "KMZ", "WAZ") else "", "Flow_Sensor"]
        elif bm in ("H~~", "HVR") or f.startswith("ZW"):
            out += ["Thermal_Energy_Usage_Sensor" if aggregate in ("WMZ", "KMZ", "KWZ") else "",
                    "Electrical_Energy_Usage_Sensor" if aggregate.startswith("ELZ") else "",
                    "Reactive_Energy_Sensor" if bm == "HVR" else "", "Energy_Usage_Sensor", "Energy_Sensor"]
        elif bm == "J~~":
            out += ["Thermal_Power_Sensor" if aggregate in ("WMZ", "KMZ", "KWZ") else "",
                    "Electric_Power_Sensor" if aggregate.startswith("ELZ") else "", "Power_Sensor"]
        elif bm == "R~~":
            out += ["Outside_Illuminance_Sensor" if med == "AU" else "", "Illuminance_Sensor"]
        elif bm == "QCD":
            out += ["Zone_CO2_Level_Sensor" if med == "RU" else "", "CO2_Sensor"]
        elif stem:
            out += [f"{stem}_Sensor"]
    return [c for c in out if c]


# quantity kinds of the BACtwin datapoints -> quantity kinds Brick uses for the same thing
QK_FAMILY = {
    "DimensionlessRatio": {"DimensionlessRatio", "Dimensionless"},
    "TemperatureDifference": {"TemperatureDifference", "Temperature"},
    "Energy": {"Energy", "ThermalEnergy"},
}


def qk_compatible(qk: Optional[str], point: brick.BrickPoint) -> bool:
    if not point.quantities:
        return True
    names = {q.rsplit("/", 1)[-1] for q in point.quantities}
    return bool(qk) and bool(QK_FAMILY.get(qk, {qk}) & names)


def consistent(point: brick.BrickPoint, dp: dict) -> bool:
    ptype = S223[dp["property_type"]]
    aspect = S223[dp["aspect"]] if dp.get("aspect") else None
    kinds = brick.allowed_kinds(ptype, aspect)
    if kinds and point.kind not in kinds:
        return False
    return qk_compatible(dp.get("quantity_kind"), point)


def brick_class(dp: dict, aggregate: str, catalog: Optional[brick.BrickCatalog] = None) -> Optional[str]:
    catalog = catalog or brick.load_brick_catalog()
    for name in candidates(dp, aggregate):
        point = catalog.points.get(name)
        if point is not None and not point.deprecated and consistent(point, dp):
            return name
    # fallback: most generic class with the datapoint's quantity kind (quantifiable only;
    # not for meter readings, where "a class with that quantity" is too vague)
    qk = dp.get("quantity_kind")
    if qk and qk not in ("Dimensionless", "DimensionlessRatio") and not dp["bas"]["function"].startswith("ZW"):
        ptype = S223[dp["property_type"]]
        aspect = S223[dp["aspect"]] if dp.get("aspect") else None
        qk_uri = str(QUDTQK[qk])
        hits = [p for p in catalog.candidates(ptype, aspect, qk_uri) if qk_uri in p.quantities]
        if hits:
            return min(hits, key=lambda p: (len(p.name), p.name)).name
    return None
