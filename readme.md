# open223 Builder

**Draw a building system, get a validated ASHRAE 223P knowledge graph.**

open223 Builder is a desktop editor (Python, PySide6 / Qt 6) for [ASHRAE Standard 223P](https://open223.info/) models. You draw equipment, rooms, connection points and ducts/pipes on a canvas; the editor writes a standard-conformant RDF/Turtle model and validates it live against the 223P SHACL shapes.

<img src="documentation/readme/tour_overview.png" alt="open223 Builder with the BOPTEST multizone office" width="900">

*The [BOPTEST](https://ibpsa.github.io/project1-boptest/) test case* multizone_office_simple_air *(`examples/boptest/multizone_office_simple_air.ttl`): AHU, five VAV boxes with reheat, heat pump and chiller plant. Left: 223P class browser. Right: building tree and Inspector for the selected supply fan. Bottom: live 223P validation – one violation, the supply fan has no start/stop command.*

---

## Contents

1. [Quick start](#quick-start)
2. [First steps: a valve and a pump](#first-steps-a-valve-and-a-pump)
3. [A tour with the BOPTEST multizone office](#a-tour-with-the-boptest-multizone-office)
4. [Validation](#validation)
5. [Querying and exporting](#querying-and-exporting)
6. [More features](#more-features)
7. [File format](#file-format)
8. [Development](#development)
9. [Licence and attribution](#licence-and-attribution)

---

## Quick start

Python 3.9 or newer.

```bash
python -m venv .venv
.venv\Scripts\activate             # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt     # rdflib, PySide6, pyshifty, open223-ifc (brings ifcopenshell)
python main.py                      # or, after `pip install -e .`: open223-builder
```

The start window offers *New Project*, recent files and the bundled examples with a preview. The first start builds the 223P class catalog from the bundled `223.ttl` (a few seconds) and caches it in `~/.open223builder/cache`.

---

## First steps: a valve and a pump

The smallest useful model: a two-way valve with a position command, piped to a pump.

### 1. Add a valve from the Entities browser

<img src="documentation/readme/start_add_valve.png" alt="A Two Way Valve dropped from the Entities browser" width="620">

The **Entities** browser (left) lists every Equipment, Junction, DomainSpace and PhysicalSpace class of 223P; type `valve` to filter. Drag *Two Way Valve* onto the canvas. It arrives with the connection points the 223P shapes require – a water inlet and outlet – and a fresh IRI (`bldg:…`). The **Inspector** (right) shows the instance: `rdf:type`, label, role, location and the relations it can have. Field names are the RDF terms they write (`rdfs.label`, `s223.hasRole`, …).

### 2. Add a datapoint

Right-click the valve → *Add Datapoint…* (or the Inspector button):

<img src="documentation/readme/start_add_datapoint.png" alt="Add Datapoint dialog with Valve position command" width="730">

On the left: suggestions for the owner (here a `s223:TwoWayValve`), further types by group and the whole Brick point hierarchy, all searchable. One click on *Valve position command* fills three views of the **same RDF node**:

- **223P property** – `s223:QuantifiableActuatableProperty`, quantity kind, unit (QUDT),
- **Brick point** – extra `rdf:type brick:Valve_Position_Command`, checked for consistency with the 223P fields,
- **BACnet reference** (optional) – object type, instance, device.

Because it is actuatable, the valve also gets `s223:actuatedByProperty` to it.

### 3. Inspect it

<img src="documentation/readme/start_inspector.png" alt="Inspector, tab s223.hasProperty of the valve" width="780">

The datapoint appears as a small tag (`Y`) at the valve. The Inspector tab **s223.hasProperty** lists all datapoints of the selected element; select one to edit its 223P class, unit, aspect, medium, Brick class and BACnet reference.

### 4. Connect a pump

Drop a *Pump* and give it an *On/off command*. Then **drag from the valve's outlet to the pump's inlet**: the editor creates an `s223:Pipe` with medium `Fluid-Water` (media must be compatible, inlet ↔ outlet). Routes are orthogonal; every segment can be dragged.

<img src="documentation/readme/start_connect.png" alt="Valve and pump connected by a pipe, validation panel" width="780">

The pipe is selected: the Inspector shows `s223.Connection` with type, medium, role and the two `s223.connectsAt` points. Validation runs in the background after every edit – this model conforms to 223P.

*File → Save* writes Turtle. Without the layout triples, the valve, its datapoint and the pipe look like this ([full file](documentation/readme/first_steps.ttl)):

```turtle
bldg:XpcaMFHb a s223:TwoWayValve ;
    rdfs:label "Valve" ;
    s223:actuatedByProperty bldg:FxqIXaMz ;
    s223:hasConnectionPoint bldg:AqIjtiuO, bldg:ynZTxAvy ;
    s223:hasProperty bldg:FxqIXaMz .

bldg:FxqIXaMz a s223:QuantifiableActuatableProperty, brick:Valve_Position_Command ;
    rdfs:label "Valve position command" ;
    qudt:hasQuantityKind qudtqk:Dimensionless ;
    qudt:hasUnit unit:PERCENT .

bldg:ynZTxAvy a s223:OutletConnectionPoint ;
    s223:hasMedium s223:Fluid-Water ;
    s223:isConnectionPointOf bldg:XpcaMFHb ;
    s223:connectsThrough bldg:jlFPDpdr .

bldg:jlFPDpdr a s223:Pipe ;
    s223:hasMedium s223:Fluid-Water ;
    s223:connectsAt bldg:ynZTxAvy, bldg:blZDoJDA .
```

More drawing basics: **Shift+drag** a connection point moves it; **R** rotates; **Ctrl+G** groups the selection into an `s223:System` (or a zone, for domain spaces); *Auto Layout* places elements that came without coordinates.

---

## A tour with the BOPTEST multizone office

*File → Open…* `examples/boptest/multizone_office_simple_air.ttl` (or pick it in the start window). The model describes the BOPTEST test case *multizone_office_simple_air*: one floor with five zones, an AHU with economizer, heating and cooling coil, a VAV box with reheat per zone, an air-to-water heat pump and a chiller. All BOPTEST signals are datapoints with Brick class and BACnet reference.

### Equipment inside equipment

Double-click the AHU (or *Model → Open Inside*, Ctrl+E) to open its interior in a new tab:

<img src="documentation/readme/tour_interior_ahu.png" alt="Inside the AHU" width="830">

*Inside the AHU: outdoor, return and exhaust dampers, heating and cooling coil with their pumps and valves, the supply fan (red badge: the 223P violation). The AHU's own connection points sit on the frame; lines from inner ports to the frame are `s223:mapsTo` relations.*

Equipment dropped here is `s223:contains`-ed by the AHU. *Move Into* / *Move Out* in the context menu shift existing equipment between levels.

### Rooms, domain spaces and zones

<img src="documentation/readme/tour_spaces.png" alt="Spaces & Composition tree" width="490">

The **Spaces & Composition** dock shows the building as 223P sees it:

- `PhysicalSpace`s in `PhysicalSpace`s (`s223:contains`): *Office building → Mechanical room, Middle floor → Core zone, East zone, …*, plus the outdoor space,
- the `DomainSpace`s each room encloses (`s223:encloses`), coloured by domain,
- equipment located in a room (`s223:hasPhysicalLocation`), shown greyed – here the plant and the sensors in the mechanical room,
- below *Equipment composition*: what each piece of equipment contains.

Drag rows to change these relations. Rooms do not have to be drawn: a building with 200 rooms can live in the tree and only the relevant ones appear on the canvas (*Show on Canvas*). Select domain spaces and press Ctrl+G to make an `s223:Zone`.

### Datapoints on any element

Datapoints can hang on equipment, domain spaces, connection points and pipes/ducts. Here the supply duct carries the AHU's supply air temperature, its setpoint, flow and pressure:

<img src="documentation/readme/tour_datapoints.png" alt="Datapoints of the supply duct" width="470">

The datapoint IRIs are the BOPTEST signal names (`urn:example#hvac_oveAhu_TSupSet_u`), so the model can be merged with the BOPTEST BACnet point lists. Further tools in the *Datapoints* menu:

- **Add Datapoints to Many Elements…** (Ctrl+Shift+B) – e.g. a zone temperature for every HVAC domain space at once.
- **BACnet References in Bulk…** – assign object types / instances in a table.
- **Load Point List (Brick/BACnet)…** – load an existing point list and drag points onto equipment; the datapoint keeps the point's IRI, Brick class, unit and BACnet reference.
- **BACtwin templates** – compare an element's datapoints with the AMEV BACtwin template for its type (linked / found / missing) and add the missing ones.

---

## Validation

Every edit is checked in the background (700 ms after you stop typing) against the shapes of the 223P standard. Findings show up as badges on the canvas (red = violation, orange = warning) and in the **Validation** panel:

<img src="documentation/readme/tour_validation.png" alt="Validation panel" width="830">

For the BOPTEST model 223P reports one violation: *A Fan shall have at least one Start/Stop command using the relation hasProperty.* Adding an *On/off command* datapoint to the supply fan (step 2 above) resolves it.

In the panel:

- **double-click** a finding to select and show the element (opening the container if needed),
- **right-click** for **quick fixes** – *Set role Supply*, *Add a missing connection point*, *Map to port … of the AHU*, *Link from … (actuatedByProperty)*, *Set domain …*,
- filter by source and severity, sort by column, copy rows (Ctrl+C) or *Save Report…* as SHACL Turtle, CSV or Markdown.

### What is checked: a pipeline of knowledge graphs

*Validate → Knowledge Graphs…* (Ctrl+Shift+F5) shows what validation uses – one row per file, one column per pass:

<img src="documentation/readme/tour_knowledge_graphs.png" alt="Knowledge Graphs window" width="730">

| Use | Meaning |
|---|---|
| **Checks** | the file's SHACL shapes and SHACL-AF rules run against the model; rules add inferred triples |
| **Knowledge: used terms / hierarchy / everything** | background knowledge (classes, units), never checked itself. *Used terms* loads only what the model refers to – e.g. a few hundred of QUDT's ~14 000 triples |
| **Data** | checked together with the model (e.g. a room book with requirements) |

Here the 223P shapes and rules run on the model, Brick and QUDT supply the terms it uses: 2.1 s, **+1 658 inferred triples** (`s223:connectedTo`, `s223:hasMedium`, …), one finding.

The pipeline is extensible:

- **Add your own files** (*Add Files… / Add Folder…*): shapes become checks, ontologies knowledge, everything else data. Each file gets a colour for its canvas badges.
- **Add passes** (*+ Pass*) for rule sets that depend on earlier inferences – passes run in order, the inferences of one pass are the input of the next.
- **Project-specific pipeline**: the table is saved inside the model file, so a project carries its own rules. A file `<model>.shapes.ttl` next to the model is picked up automatically.
- **Validation Settings…** (Ctrl+F5) switches off the slowest 223P checks (medium compatibility, closed world) – about half the 223P time on large models, typically without changing the findings.

Related rule sets that plug in here: open223-flow (directed flow relations such as `flow:suppliesAir`, derived by SHACL rules; a sibling checkout `../open223-flow` or `$OPEN223_FLOW_DIR` is picked up automatically) and REQ (room-book requirements).

### Validation without the GUI

```bash
python -m open223Builder.core.validation examples/boptest/multizone_office_simple_air.ttl
python -m open223Builder.core.validation model.ttl --report out.ttl            # SHACL report
python -m open223Builder.core.validation model.ttl --pipeline my_pipeline.json # a saved pipeline
python -m open223Builder.core.validation model.ttl --skip-check medium --reasoned reasoned.ttl
```

Prints one line per pass and exits with 1 on violations – usable in CI. `--help` lists all options.

---

## Querying and exporting

### SPARQL on the reasoned graph

Every validation run also produces the **reasoned graph**: model + all inferences + the class hierarchy. *Validate → Query Reasoned Graph…* (Ctrl+Shift+Q) runs SPARQL on it; *Examples…* contains ready-made queries (sensors and what they observe, equipment per room, units and BACnet references, flow paths). Double-click a result row to select the element on the canvas.

<img src="documentation/readme/tour_query.png" alt="SPARQL panel" width="830">

*All sensors of the BOPTEST model with the property they observe (the BOPTEST signal) and their observation location.*

### RDF export

*File → Export → RDF Model with Options…* (Ctrl+Shift+X) prepares the model for other tools:

<img src="documentation/readme/tour_rdf_export.png" alt="RDF export dialog" width="620">

- **Content**: with or without layout, IFC references, Brick typing, 223P inferences, class hierarchy.
- **Ontologies**: not included, `owl:imports`, or inlined (QUDT reduced to the units used).
- **Namespaces**: replace the placeholder `http://example.org/building#` by your project IRI.
- **Output**: Turtle, N-Triples, JSON-LD or RDF/XML; optional `owl:Ontology` header, skolemized blank nodes, validation report.
- Presets: *223 model only*, *Full project*, *For other tools*, *Self-contained*.

*File → Export → Diagram as SVG / PDF* (or *All Pages as PDF*) writes the drawing without grid and overlays, e.g. for papers.

---

## More features

| Feature | Where |
|---|---|
| **Pages** – split a large model into tabs (e.g. Air, Hydronic, Electrical); reference tags show where a connection continues; *Paste as Reference* shows an element on a further page | tabs above the canvas, *Edit → Paste as Reference* |
| **IFC import** – HVAC systems, spaces and floor plan from an `.ifc` file via [open223-ifc](https://pypi.org/project/open223-ifc/); data problems listed in the import dialog | *File → Import IFC…* (Ctrl+I) |
| **Templates** – drag reusable fragments (radiator circuits, mixing loops, NREL BuildingMOTIF templates) onto the canvas; save your own selection as template | *Templates* tab, *Model → Save Selection as Template…* |
| **Foreign models** – any 223P Turtle file opens; elements without layout go to *Auto Layout*, unknown triples are kept unchanged on save | *File → Open…* |
| **Copy / paste** with interior, relations and fresh IRIs | Ctrl+C / Ctrl+V / Ctrl+Shift+V |
| **Find element** by label, IRI or IFC GlobalId | Ctrl+F |
| **Display layers** – hide rooms, domain spaces, ducts, pipes, systems, zones, datapoint tags, …; location lines | *Display* toolbar menu, Ctrl+L |
| **Undo / redo** for every model and layout change; **autosave** with crash recovery | Ctrl+Z / Ctrl+Y, *Edit → Preferences…* |
| **Light / dark theme** | *Edit → Preferences…* |
| **223P cheat sheet** and a short guide on datapoints, Brick and BACnet | *Help* menu |

All shortcuts: *Help → Keyboard Shortcuts…* (Ctrl+/).

---

## File format

A saved model is one Turtle file with two layers:

1. **223P model** – `s223:` classes and relations, QUDT units, Brick point types, BACnet references. This is what other tools consume.
2. **Layout** – `visu:` triples (`http://example.org/visualization#`): positions, routes, pages, sheet sizes, project pipeline. Only for redrawing; stripped before validation and optional in the export.

*Open* keeps the instance IRIs of the file; new elements, templates and paste create fresh IRIs in the `bldg:` namespace (`http://example.org/building#`, renameable on export).

Examples in `examples/`:

| File | Content |
|---|---|
| `boptest/multizone_office_simple_air.ttl` | BOPTEST *multizone_office_simple_air*: AHU with 5 VAV boxes, heat pump and chiller (the tour above) |
| `boptest/multizone_office_simple_hydronic.ttl` | BOPTEST *multizone_office_simple_hydronic*: 2 zones, 2 AHUs, fan coil units, heat pump and chiller |
| `boptest/multizone_office_complex_air.ttl` | BOPTEST *multizone_office_complex_air*: 3 AHUs, 15 VAV terminals, boilers, chillers and cooling towers |
| `boptest/multizone_residential_hydronic.ttl` | BOPTEST *multizone_residential_hydronic*: boiler, pump and radiators in 10 rooms |
| `boptest/multizone_residential_hydronic_from_ifc.ttl` | the same test case imported from its IFC model (IRIs = IFC GlobalIds) and enriched with the BOPTEST points |
| `open223/nist-bdg1-1.ttl` | NIST Example Building 1 from [models.open223.info](https://models.open223.info/) – air, hydronic, electrical, lighting on four pages |
| `open223/guideline36-2021-A-9.ttl` | ASHRAE Guideline 36 A-9: multi-zone AHU with VAV terminals |
| `open223/guideline36-2021-A-2.ttl` | Guideline 36 A-2: single VAV box with reheat |
| `templates/` | hand-made templates (`my_templates/`) and templates generated from NREL BuildingMOTIF (`nrel/`) |

The BOPTEST models share their point IRIs (`urn:example#<BOPTEST signal name>`) with the BOPTEST BACnet point lists, so they can be merged with them.

---

## Development

```bash
python -m unittest discover -s tests -v       # Qt runs offscreen
python tools/readme_screenshots.py            # regenerate the screenshots in documentation/readme/
```

- Code structure, conventions and pitfalls: [documentation/DEVELOPER_GUIDE.md](documentation/DEVELOPER_GUIDE.md)
- Short 223P reference: [documentation/ASHRAE-223-Cheat-Sheet.md](documentation/ASHRAE-223-Cheat-Sheet.md)

`core/` and `ifc/` contain no Qt code, so validation, export and IFC conversion can be used as a library or from scripts.

The IFC import tests use a building model that is not part of this repository; they are skipped unless an IFC file is placed at `tests/data/HG.ifc` or `$OPEN223_TEST_IFC` points to one.

---

## Licence and attribution

open223 Builder is released under the [BSD 3-Clause License](LICENSE) – © 2026 RWTH Aachen University, E.ON Energy Research Center. Bug reports and questions: [GitHub issues](https://github.com/MaxBerktoldRWTH/open223Builder/issues).

The code of this project was written by AI.

### Third-party data

Bundled data keeps the licence of its source:

| Data | Source | Licence |
|---|---|---|
| `open223Builder/data/223.ttl` | ASHRAE Standard 223 ontology, [open223.info](https://open223.info/) | see source |
| `open223Builder/data/Brick.ttl` | [Brick Schema](https://brickschema.org/) 1.4.4 | BSD 3-Clause |
| `open223Builder/data/qudt/` | [QUDT](https://qudt.org/) units, quantity kinds, schema | CC BY 4.0 (`QUDT.LICENSE`) |
| `open223Builder/data/bactwin_aggregates.json` | derived from the AMEV BACtwin 2024 libraries ([AMEV](https://www.amev-online.de/)) | see source |
| `examples/open223/` | [models.open223.info](https://models.open223.info/) (NIST Example Building 1, ASHRAE Guideline 36 examples) | see source |
| `examples/templates/nrel/` | generated from NREL [BuildingMOTIF](https://github.com/NREL/BuildingMOTIF) templates | BSD 3-Clause (BuildingMOTIF) |
| `examples/boptest/` | modelled after the [BOPTEST](https://github.com/ibpsa/project1-boptest) test cases | 223P models: this project; BOPTEST: BSD-style licence |
