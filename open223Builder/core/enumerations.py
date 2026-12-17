from typing import List
from rdflib import URIRef
from open223Builder.core.namespaces import S223, QUDT, QUDTQK, QUDTU


__all__ = [
    "domains",
    "roles",
    "aspects",
    "enumeration_kinds",
    "units",
    "quantity_kinds",
]


domains: List[URIRef] = [
    S223['Domain-Lighting'],
    S223['Domain-Electrical'],
    S223['Domain-HVAC'],
    S223['Domain-Occupancy'],
    S223['Domain-Plumbing'],
    S223['Domain-Refrigeration'],
    S223['Domain-FireProtection'],
    S223['Domain-Networking'],
    S223['Domain-PhysicalSecurity'],
    S223['Domain-ConveyanceSystems'],
]

roles: List[URIRef] = [
    S223['Role-Condenser'],
    S223['Role-Cooling'],
    S223['Role-Dehumidifying'],
    S223['Role-Discharge'],
    S223['Role-Economizer'],
    S223['Role-Evaporator'],
    S223['Role-Exhaust'],
    S223['Role-Expansion'],
    S223['Role-Generator'],
    S223['Role-Heating'],
    S223['Role-HeatRecovery'],
    S223['Role-HeatTransfer'],
    S223['Role-Load'],
    S223['Role-OutdoorAirIntake'],
    S223['Role-Primary'],
    S223['Role-Recirculating'],
    S223['Role-Relief'],
    S223['Role-Return'],
    S223['Role-Secondary'],
    S223['Role-Supply'],
]

aspects: List[URIRef] = [
    S223['Aspect-Alarm'],
    S223['Aspect-CatalogNumber'],
    S223['Aspect-Deadband'],
    S223['Aspect-Delta'],
    S223['Aspect-Fault'],
    S223['Aspect-HighLimit'],
    S223['Aspect-LowLimit'],
    S223['Aspect-Manufacturer'],
    S223['Aspect-Maximum'],
    S223['Aspect-Minimum'],
    S223['Aspect-Model'],
    S223['Aspect-Nominal'],
    S223['Aspect-OperatingMode'],
    S223['Aspect-OperatingStatus'],
    S223['Aspect-Rated'],
    S223['Aspect-SerialNumber'],
    S223['Aspect-Setpoint'],
    S223['Aspect-Threshold'],
]

# s223:hasEnumerationKind values for an EnumerableProperty (Inspector 'Enumeration kind'). 223P: exactly
# one EnumerationKind; s223:hasValue must be an instance of it. Kinds used by data/datapoint_presets.json
# first, then the further value sets of 223p.ttl that make sense for datapoints (Role/Domain/Aspect/
# Substance kinds are used by other relations). Other kinds (e.g. BACtwin multi-state) are shown as found.
enumeration_kinds: List[URIRef] = [
    S223['Binary-OnOff'],
    S223['Binary-Logical'],
    S223['Binary-Position'],
    S223['EnumerationKind-Binary'],
    S223['EnumerationKind-Occupancy'],
    S223['EnumerationKind-DayOfWeek'],
    S223['EnumerationKind-ThermodynamicPhase'],
    S223['EnumerationKind-ElectricalPhaseIdentifier'],
    S223['EnumerationKind-ElectricalVoltagePhases'],
    S223['EnumerationKind-Numerical'],
]

units: List[URIRef] = [
    QUDTU.DEG_C,         # Celsius
    QUDTU.DEG_F,         # Fahrenheit
    QUDTU.K,             # Kelvin
    QUDTU.HZ,            # Hertz
    QUDTU.J,             # Joule
    QUDTU.KiloW,         # Kilowatt
    QUDTU.PA,            # Pascal
    QUDTU.V,             # Volt
    QUDTU.PERCENT,       # Percent
    QUDTU['KiloW-HR'],   # Kilowatt-hour
    QUDTU.W,             # Watt
]

quantity_kinds: List[URIRef] = [

    QUDTQK.Time,
    QUDTQK.Temperature,
    QUDTQK.RelativeHumidity,
    QUDTQK.Illuminance,
    QUDTQK.Frequency,
    QUDTQK.Speed,
    QUDTQK.OpeningRatio,

    QUDTQK.VolumeFlowRate,
    QUDTQK.MassFlowRate,
    QUDTQK.Pressure,

    QUDTQK.Efficiency,
    QUDTQK.ThermalConductivity,

    QUDTQK.Power,
    QUDTQK.Energy,
    QUDTQK.EnergyPerUnitArea,

    QUDTQK.Length,
    QUDTQK.Area,
    QUDTQK.Volume,
]


if __name__ == '__main__':

    print(units)

