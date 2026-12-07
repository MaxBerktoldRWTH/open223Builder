# ASHRAE 223P Cheat Sheet

*Semantic Data Model for Analytics and Automation Applications in Buildings*
Source: [open223.info](https://open223.info) (community tools, not an official ASHRAE product). Ontology state: Oct 2026 (open223 last updated 2026-10-16). 223P is still a **proposed** standard, so names can still change.

---

## 1. Resources

| What | URL | Use it for |
|---|---|---|
| Latest ontology (TTL) | https://open223.info/223p.ttl | Load as shape/rules graph |
| User docs | https://docs.open223.info | Explanations, tutorials, design patterns |
| Class/property browser | https://explore.open223.info | Look up allowed relations per class |
| Definitions (CBDs, permalinks) | https://defs.open223.info | Turtle definition of each concept |
| SPARQL in browser (Oxigraph) | https://query.open223.info | Query example models, upload your own TTL |
| Example models | https://models.open223.info | NIST, PNNL, LBNL, NREL buildings; Guideline 36 systems (original + "compiled" = inferred) |
| Source code | https://github.com/open223 | |

---

## 2. Namespaces

```turtle
@prefix s223:   <http://data.ashrae.org/standard223#> .
@prefix bacnet: <http://data.ashrae.org/bacnet/2020#> .
@prefix g36:    <http://data.ashrae.org/standard223/1.0/extensions/g36#> .
@prefix qudt:   <http://qudt.org/schema/qudt/> .
@prefix quantitykind: <http://qudt.org/vocab/quantitykind/> .   # often aliased qudtqk:
@prefix unit:   <http://qudt.org/vocab/unit/> .
@prefix rdfs:   <http://www.w3.org/2000/01/rdf-schema#> .
@prefix owl:    <http://www.w3.org/2002/07/owl#> .
@prefix sh:     <http://www.w3.org/ns/shacl#> .
```

Model header (import the whole standard):

```turtle
bldg: a owl:Ontology ;
    owl:imports <http://data.ashrae.org/standard223/1.0/model/all> .
```

---

## 3. The five things a 223 model describes

| Aspect | Meaning | Main constructs |
|---|---|---|
| **Type** | What an entity is | `rdf:type s223:Fan`, `s223:Pump`, … |
| **Topology** | How things connect and which medium flows | `Connectable`, `ConnectionPoint`, `Connection`, `cnx`, `hasMedium` |
| **Composition** | What is made of what | `contains`, `hasDomainSpace`, `encloses`, `hasZone` |
| **Telemetry** | Meaning of a data point + where to find its data | `Property`, `observes`, `hasExternalReference` (BACnet) |
| **Characteristics** | Instance-specific attributes (e.g. rated flow) | `Property` + QUDT unit/quantity kind, `hasAspect` |

223 describes **topology, not geometry**.

---

## 4. Top-level class hierarchy

```
s223:Concept
├── Connectable                 ← things that can be connected
│   ├── Equipment               (Fan, Pump, Damper, Coil, AHU, Sensor, Actuator, Controller, Luminaire …)
│   ├── DomainSpace             (part of a PhysicalSpace served for one Domain, e.g. HVAC)
│   └── Junction                (branch point inside a Connection)
├── ConnectionPoint             (InletConnectionPoint / OutletConnectionPoint / BidirectionalConnectionPoint)
├── Connection                  (Duct, Pipe, Conductor/wire, OpticalPath …)
├── PhysicalSpace               (building, floor, room — architectural)
├── Zone                        (group of DomainSpaces with the same service/control)
├── ZoneGroup                   (group of similarly controlled Zones)
├── System                      (modeler-defined set of interrelated Equipment)
├── Property                    (see §7)
├── Function                    (information transform, e.g. control logic)
└── EnumerationKind             (vocabularies: Medium, Role, Domain, Aspect …)
```

**Sensor / Actuator / Controller** are Equipment subclasses with special relations to Properties.

---

## 5. Topology (connections)

### Pattern

```
Equipment A ──cnx──▶ OutletCP ──cnx──▶ Connection (Duct) ──cnx──▶ InletCP ──cnx──▶ Equipment B
```

**Only `s223:cnx` must be written by hand.** All other topology relations are inferred by SHACL rules.

### Relations (inferred from `cnx`)

| Relation | Domain → Range | Notes |
|---|---|---|
| `cnx` | any of Connectable / CP / Connection | Generic, symmetric; the one you author |
| `hasConnectionPoint` / `isConnectionPointOf` | Connectable ↔ ConnectionPoint | |
| `connectsAt` | Connection → ConnectionPoint | |
| `connectsThrough` | ConnectionPoint → Connection | |
| `connectsTo` / `connectsFrom` | Connection → Connectable | Directional (downstream / upstream) |
| `connectedTo` / `connectedFrom` | Connectable → Connectable | Directional; **≠ `connectsTo`** |
| `connected` | Connectable ↔ Connectable | Undirected |
| `connectedThrough` | Connectable → Connection | |
| `mapsTo` | inner CP → outer CP | Contained equipment exposes its CPs on the container |

### Rules of thumb

- Every ConnectionPoint and Connection gets `s223:hasMedium` (e.g. `s223:Fluid-Air`).
- Mediums are **compatible** if they share at least one constituent.
- Equipment class is defined by its allowed CP pattern (medium, direction, count). Heat-transfer equipment gets `s223:Role-HeatTransfer` by inference.
- **Branching:** either attach several CPs to one Connection, or split it with a `s223:Junction` (one Connection per branch). Query with `s223:cnx*` to handle both.

---

## 6. Composition

| Relation | From → To | Example |
|---|---|---|
| `contains` | Equipment → Equipment | VAV contains Damper + ReheatCoil |
| `contains` | PhysicalSpace → PhysicalSpace | Floor contains Room |
| `encloses` | PhysicalSpace → DomainSpace | Auditorium encloses lighting areas |
| `hasDomainSpace` | Zone → DomainSpace | |
| `hasZone` | ZoneGroup → Zone | |
| `hasMember` | System → Equipment | |
| `hasDomain` | DomainSpace/Zone → `s223:Domain-*` | `s223:Domain-HVAC`, lighting, plumbing … |
| `hasPhysicalLocation` | Equipment → PhysicalSpace | Where equipment is located |

**Containment + connections:** inner equipment CPs `mapsTo` the container's CPs.
**Multi-sensor device (e.g. T + RH):** `s223:Equipment` that `contains` a `TemperatureSensor` and a `HumiditySensor`. One Sensor observes exactly **one** property.

---

## 7. Properties (points and attributes)

### Class matrix

|  | **Quantifiable** (number + unit) | **Enumerable** (state) |
|---|---|---|
| **Observable** (sensor) | `QuantifiableObservableProperty` | `EnumeratedObservableProperty` |
| **Actuatable** (writable) | `QuantifiableActuatableProperty` | `EnumeratedActuatableProperty` |
| **Plain / derived** | `QuantifiableProperty` | `EnumerableProperty` |

A 223 Property belongs to **one** sensor or actuator, unlike SOSA/SSN where properties are phenomena. Think of it as the source of a BMS "point".

### Property relations

| Relation | Purpose |
|---|---|
| `hasProperty` | Entity (Equipment, CP, Zone, DomainSpace …) → Property |
| `qudt:hasQuantityKind` | e.g. `quantitykind:Temperature`, `VolumeFlowRate`, `MoleFraction`, `DimensionlessRatio` |
| `qudt:hasUnit` | e.g. `unit:DEG_C`, `unit:PERCENT`, `unit:PPM`, `unit:FT3-PER-MIN`, `unit:A` |
| `hasAspect` | Context; any EnumerationKind (e.g. `s223:Role-Discharge`, `s223:Binary-Position`, `s223:Aspect-Delta`) |
| `ofMedium` / `ofSubstance` | What the value is about (e.g. Air / `s223:Constituent-CO2`) |
| `hasEnumerationKind` | Allowed values of an Enumerable property |
| `hasExternalReference` | Link to the data source (e.g. a BACnet object) |

### Equipment ↔ Property

| Relation | From → To |
|---|---|
| `observes` | Sensor → ObservableProperty (exactly one) |
| `hasObservationLocation` | Sensor → where it measures (CP, Connection, DomainSpace, …) |
| `actuates` | Actuator → Equipment it moves |
| `actuatedByProperty` | Actuator → ActuatableProperty (command) |
| `commandedByProperty` | Equipment → command Property (e.g. luminaire on/off) |
| `executes` | Controller → Function |
| `hasInput` / `hasOutput` | Function → Property |
| `hasRole` | Equipment → `s223:Role-*` (Cooling, Heating, HeatTransfer …) |

**Derived values** (not measured directly): a `Function` with `hasInput` → `hasOutput` producing a plain `QuantifiableProperty`, not an Observable one. Every ObservableProperty needs a Sensor.

### BACnet external reference (keys)

`bacnet:device-identifier`, `bacnet:device-name`, `bacnet:object-identifier`, `bacnet:object-name`, `bacnet:property-identifier` (default `present-value`), `bacnet:property-array-index`, `bacnet:priority-for-writing`.

---

## 8. Enumerations

Naming convention: **`<ParentClass>-<LocalName>`**, e.g. `s223:Substance-Medium`, `s223:Fluid-Air`.

```
EnumerationKind
├── Substance
│   └── Medium
│       ├── Mix
│       │   ├── Fluid            → Fluid-Air, Fluid-Water, Water-GlycolSolution …
│       │   └── Power & Signal   → Electricity-AC, Electricity-DC, Electricity-Signal,
│       │                          Signal-WiredEthernet, Signal-FiberEthernet, EM-RF, light …
│       └── Constituent          → Constituent-CO2, Constituent-Electricity, Constituent-EM …
├── Role      → Role-Cooling, Role-Heating, Role-HeatTransfer, Role-Discharge …
├── Domain    → Domain-HVAC, lighting, plumbing …
├── Binary    → Binary-OnOff, Binary-Position
├── Aspect    → Aspect-Delta …
└── ElectricalPhase, AlarmStatus, Override …
```

**Mixtures:** e.g. 30 % glycol = `s223:Water-GlycolSolution` + `s223:composedOf` two Properties, each with `s223:ofConstituent` and a value.

---

## 9. Minimal example (Guideline 36 A-1 VAV, abridged)

```turtle
bldg:VAV a s223:SingleDuctTerminal ;
    s223:cnx bldg:VAV-in, bldg:VAV-out ;
    s223:contains bldg:VAV-damper .

bldg:VAV-in  a s223:InletConnectionPoint  ; s223:hasMedium s223:Fluid-Air .
bldg:VAV-out a s223:OutletConnectionPoint ; s223:hasMedium s223:Fluid-Air ;
    s223:cnx bldg:supply-duct ;
    s223:hasProperty bldg:discharge-flow .

bldg:VAV-damper a s223:Damper ;
    s223:cnx bldg:VAV-damper-in, bldg:VAV-damper-out ;
    s223:hasProperty bldg:damper-cmd .
bldg:VAV-damper-in  a s223:InletConnectionPoint  ; s223:hasMedium s223:Fluid-Air ; s223:mapsTo bldg:VAV-in .
bldg:VAV-damper-out a s223:OutletConnectionPoint ; s223:hasMedium s223:Fluid-Air ; s223:mapsTo bldg:VAV-out .

bldg:supply-duct a s223:Duct ; s223:hasMedium s223:Fluid-Air ; s223:cnx bldg:room-in .

bldg:room a s223:DomainSpace ; s223:hasDomain s223:Domain-HVAC ; s223:cnx bldg:room-in .
bldg:room-in a s223:InletConnectionPoint ; s223:hasMedium s223:Fluid-Air .

bldg:zone a s223:Zone ; s223:hasDomain s223:Domain-HVAC ;
    s223:hasDomainSpace bldg:room ;
    s223:hasProperty bldg:zone-temp .

bldg:flow-sensor a s223:Sensor ;
    s223:observes bldg:discharge-flow ;
    s223:hasObservationLocation bldg:VAV-out .

bldg:discharge-flow a s223:QuantifiableObservableProperty ;
    s223:hasAspect s223:Role-Discharge ;
    qudt:hasQuantityKind quantitykind:VolumeFlowRate ;
    qudt:hasUnit unit:M3-PER-SEC .

bldg:damper-actuator a s223:Actuator ;
    s223:actuates bldg:VAV-damper ;
    s223:actuatedByProperty bldg:damper-cmd .

bldg:damper-cmd a s223:QuantifiableActuatableProperty ;
    s223:hasAspect s223:Binary-Position ;
    qudt:hasQuantityKind quantitykind:DimensionlessRatio ;
    qudt:hasUnit unit:PERCENT .

bldg:zone-temp a s223:QuantifiableObservableProperty ;
    qudt:hasQuantityKind quantitykind:Temperature ;
    qudt:hasUnit unit:DEG_C .
```

---

## 10. SPARQL snippets

```sparql
PREFIX s223: <http://data.ashrae.org/standard223#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX qudt: <http://qudt.org/schema/qudt/>
```

**All points (sensor + command):**
```sparql
SELECT ?p ?type WHERE {
  ?p a ?type .
  VALUES ?type { s223:QuantifiableObservableProperty s223:QuantifiableActuatableProperty
                 s223:EnumeratedObservableProperty   s223:EnumeratedActuatableProperty }
}
```

**All equipment (subclass-aware):**
```sparql
SELECT ?e ?cls WHERE { ?e a ?cls . ?cls rdfs:subClassOf* s223:Equipment . }
```

**Everything downstream / on a circuit (works with or without Junctions):**
```sparql
SELECT ?x WHERE {
  bldg:Breaker s223:cnx* ?x .
  ?x a/rdfs:subClassOf* s223:Connectable .
}
```

**Temperature sensors and where they measure:**
```sparql
SELECT ?sensor ?prop ?loc WHERE {
  ?sensor s223:observes ?prop ; s223:hasObservationLocation ?loc .
  ?prop qudt:hasQuantityKind <http://qudt.org/vocab/quantitykind/Temperature> .
}
```

**Equipment feeding a space (needs inferred model):**
```sparql
SELECT ?eq WHERE { ?eq s223:connectedTo bldg:room . }
```

---

## 11. Inference and validation (Python)

```python
from rdflib import Graph
import pyshacl

model = Graph().parse("my_model.ttl")
s223  = Graph().parse("https://open223.info/223p.ttl")

combined = model + s223
for _ in range(3):                         # run several times so all rules fire
    conforms, report_g, report_txt = pyshacl.validate(
        combined, advanced=True, iterate_rules=True, inplace=True,
        allow_infos=True, allow_warnings=True, abort_on_first=False)
model = combined - s223                    # keep only model + inferred triples
print(report_txt)                          # validation report
```

- Run inference **before** querying: `connected`, `connectedTo`, `hasConnectionPoint`, roles … only exist afterwards.
- pySHACL is slow on large models; TopQuadrant's Java SHACL is an alternative.
- Keep ontology and model in separate graphs for versioning.

---

## 12. QUDT

- 223 imports QUDT ≥ 3.1.4: `owl:imports <http://qudt.org/3.1.4/shacl/qudt-all>` (or `<http://qudt.org/shacl/qudt-all>` for latest).
- Easiest offline: load `QUDT-all-in-one-SHACL.ttl` from the QUDT GitHub release, matching the version in the import.
- Look up units / quantity kinds: https://www.qudt.org/catalog/qudt-catalog.html (URIs dereference, e.g. `http://qudt.org/vocab/unit/A`).

---

## 13. Gotchas

- **Closed world:** for `s223:` class instances, any `s223:` or `qudt:` property not declared in that class's shapes is flagged. Properties from other namespaces (Brick, REC, your own) are allowed. Declare or import them.
- `connectsTo` (Connection → Connectable) ≠ `connectedTo` (Connectable → Connectable).
- One Sensor = one ObservableProperty. Use a container Equipment for multi-sensors.
- Don't type a computed value as ObservableProperty. Use a Function output.
- Don't forget `hasMedium` on every CP and Connection; medium mismatches fail validation.
- Algorithms inside Functions are out of scope (see ASHRAE 231P for control sequences).
- Abstract classes (e.g. `Connectable`, `Property`) can't be instantiated. Use a concrete subclass.
- Tools for building models from templates: **BuildingMOTIF**, **Bob**.
- 223 can be combined with **Brick** / **RealEstateCore** (see docs.open223.info/brick-rec).
