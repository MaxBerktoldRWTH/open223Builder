# open223 Builder

**Draw a building system, get a validated ASHRAE 223P knowledge graph.**

open223 Builder is a desktop editor (Python, PySide6 / Qt 6) for [ASHRAE Standard 223P](https://open223.info/) models. You draw equipment, rooms, connection points and ducts/pipes on a canvas; the editor writes a standard-conformant RDF/Turtle model and validates it live against the 223P SHACL shapes and any further rule sets you add.

![open223 Builder with the NIST Example Building 1](documentation/readme/overview.png)

*NIST Example Building 1 (`examples/open223/nist-bdg1-1.ttl`), page **Air**: the AHU (fan symbol) in the open office, ducts to the HVAC domain spaces of the rooms, lighting and occupancy domain spaces next to them. Left: 223P class browser. Right: building tree and Inspector for the selected VAV box. Bottom: live validation – the model conforms to 223P; two further rule sets (open223-flow, modelling conventions) report warnings.*

---

## Contents

1. [Quick start](#quick-start)
2. [A tour with NIST Example Building 1](#a-tour-with-nist-example-building-1)
3. [Validation](#validation)
4. [Querying and exporting](#querying-and-exporting)
5. [More features](#more-features)
6. [File format](#file-format)
7. [Development](#development)
8. [Licence and attribution](#licence-and-attribution)

---

## Quick start

Python 3.9 or newer.

```bash
python -m venv .venv
.venv\Scripts\activate             # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt     # rdflib, PySide6, pyshifty, open223-ifc (brings ifcopenshell)
python main.py                      # or, after `pip install -e .`: open223-builder
```

Then *File → Open…* `examples/open223/nist-bdg1-1.ttl` and follow the tour below.

The first start builds the 223P class catalog from the bundled `223p.ttl` (a few seconds) and caches it in `~/.open223builder/cache`.

Optional: clone [open223-flow](#validation) next to this repository (`../open223-flow`, or set `$OPEN223_FLOW_DIR`) to get directed flow relations (`flow:suppliesAir`, …) in validation and queries.

---

## A tour with NIST Example Building 1

The example comes from [models.open223.info](https://models.open223.info/) and was converted with `tools/import_open223_model.py`. It contains a single-floor office with five rooms, an AHU with economizer and hot/chilled water coils, two VAV boxes with reheat, a boiler loop, a breaker panel, luminaires and occupancy sensing – 219 elements on four pages.

### 1. Drawing on pages

A model can be split into **pages** (tabs above the canvas) – here *Air*, *Hydronic*, *Electrical* and *Lighting*. Each element has one home page; where a connection leaves the page, a small reference tag (`→ Air: AHU`) shows where it continues. *Edit → Paste as Reference* shows an existing element on a further page without copying it.

![Electrical page](documentation/readme/page_electrical.png)

*The Electrical page: a breaker panel (`s223:System`, dashed frame) feeding the AHU and the lighting circuits, plus a generator.*

Drawing works by drag and drop:

- **Entities** browser (left) lists every Equipment, Junction, DomainSpace and PhysicalSpace class of 223P. Classes with their own symbol are bold; the rest inherit their superclass's symbol. Default connection points come from the 223P shapes (a *Fan Coil Unit* gets an air inlet and outlet).
- **Drag from a connection point** to another to create a connection. Media must be compatible (`Water-HotWater` → `Fluid-Water` is fine); colour shows medium and supply/return role. Routes are orthogonal, every segment is draggable.
- **Shift+drag** a connection point moves the port; **R** rotates; **Ctrl+G** groups the selection into a system (or a zone, for domain spaces).
- **Auto Layout** (toolbar) places elements that came without coordinates, e.g. from foreign files.

### 2. Rooms, domain spaces and zones

![Spaces & Composition tree](documentation/readme/spaces.png)

The **Spaces & Composition** dock shows the building as 223P sees it:

- `PhysicalSpace`s in `PhysicalSpace`s (`s223:contains`): *Building → Floor1 → Bathroom, Corridor, …*
- the `DomainSpace`s each room encloses (`s223:encloses`) – coloured by domain: HVAC (blue), Lighting (yellow), Occupancy (violet),
- equipment located in a room (`s223:hasPhysicalLocation`), shown greyed,
- below *Equipment composition*: what each piece of equipment contains.

Drag rows to change these relations. Rooms do not have to be drawn – a building with 200 rooms can live in the tree and only the relevant ones appear on the canvas (*Show on Canvas*). Select domain spaces and press Ctrl+G to make an `s223:Zone`; NIST Building 1 has eight zones.

### 3. Equipment inside equipment

Double-click the AHU (or *Model → Open Inside*, Ctrl+E) to open its interior in a new tab:

![Inside the AHU](documentation/readme/interior_ahu.png)

*Inside the AHU: dampers, filter, coils with their valves, supply and return fans. The AHU's own connection points sit on the frame; lines from inner ports to the frame are `s223:mapsTo` relations.*

Equipment dropped here is `s223:contains`-ed by the AHU. *Move Into* / *Move Out* in the context menu shift existing equipment between levels; a badge on the container shows how many parts it holds.

### 4. Datapoints – 223P, Brick and BACnet on one node

In 223P a measured or commanded value is an `s223:Property`. The editor calls it a **datapoint** and lets the same RDF node also be a **Brick point** (extra `rdf:type brick:…`) with a **BACnet reference** – one node, three views.

| Inspector → *Datapoints* tab | *Datapoints → Add Datapoint to Selection…* |
|---|---|
| ![Datapoints of a luminaire](documentation/readme/datapoints.png) | ![Add Datapoint dialog](documentation/readme/add_datapoint.png) |
| All datapoints of the selected element; select one to edit 223P class, quantity kind, unit (QUDT), aspect, medium and Brick class. | Pick a type on the left: suggestions for the owner (a VAV here), common types by group, or the whole Brick class hierarchy – searchable (`discharge air temp`). One click fills all three sections. |

Further tools in the *Datapoints* menu:

- **Add Datapoints to Many Elements…** (Ctrl+Shift+B) – e.g. a zone temperature for every HVAC domain space at once.
- **BACnet References in Bulk…** – assign object types / instances in a table.
- **Load Point List (Brick/BACnet)…** – load an existing point list (e.g. a BOPTEST `bacnet.ttl`) and drag points onto equipment; the datapoint keeps the point's IRI, Brick class, unit and BACnet reference.
- **BACtwin templates** – compare an element's datapoints with the AMEV BACtwin template for its type (linked / found / missing) and add the missing ones.

---

## Validation

Validation is the core of the tool: every edit is checked in the background (700 ms after you stop typing). Findings show up as badges on the canvas (red = violation, orange = warning, other rule sets in their own colour) and in the **Validation** panel.

![Validation panel](documentation/readme/validation.png)

In the panel:

- **double-click** a finding to select and show the element (switching page or opening the container if needed),
- **right-click** for **quick fixes** – *Set role Supply*, *Add a missing connection point*, *Map to port … of the AHU*, *Link from … (actuatedByProperty)*, *Set domain …*,
- filter by source and severity, sort by column, copy rows (Ctrl+C) or *Save Report…* as SHACL Turtle, CSV or Markdown.

### What is checked: a pipeline of knowledge graphs

Validation is not a single shapes file. *Validate → Knowledge Graphs…* (Ctrl+Shift+F5) shows the **pipeline** as a matrix – one row per file, one column per pass:

![Knowledge Graphs window](documentation/readme/knowledge_graphs.png)

Each cell says what the file does in that pass:

| Use | Meaning |
|---|---|
| **Checks** | the file's SHACL shapes and SHACL-AF rules run against the model; rules add inferred triples |
| **Knowledge: used terms / hierarchy / everything** | background knowledge (classes, units), never checked itself. *Used terms* loads only what the model refers to – e.g. a few hundred of QUDT's ~14 000 triples |
| **Data** | checked together with the model (e.g. a room book with requirements) |

Passes run in order; **the inferences of one pass are the input of the next**. The default pipeline for the NIST example:

| Pass | What runs | Result for NIST Building 1 |
|---|---|---|
| 1 | **223P** shapes and rules + **open223-flow** rules; Brick and QUDT as used terms | 2.5 s · **+1 583 inferred triples** (`s223:connectedTo`, `s223:hasMedium`, `flow:suppliesAir`, …) · 223P: 0 violations, 0 warnings · open223-flow: 13 warnings |
| 2 | **Conventions** (`data/shapes/conventions_223.ttl`), which need the flow relations of pass 1; 223P class hierarchy as knowledge | 0.1 s · 3 warnings |

So the model is valid 223P, and the extra rule sets point at gaps a downstream tool would hit: the boiler-loop pipes have no supply/return role, so open223-flow cannot tell which way the hot water flows; and the VAV dampers lack a position command (an ACD modelling convention).

What you can do with the pipeline:

- **Add your own files** (*Add Files… / Add Folder…*): shapes go to the last pass as checks, ontologies become knowledge, everything else data. Each file gets a colour for its canvas badges.
- **Add passes** (*+ Pass*) for rule sets that depend on earlier inferences, rename them, or switch a pass off.
- **Project-specific pipeline**: the table is saved inside the model file instead of the app settings, so a project carries its own rules. A file `<model>.shapes.ttl` next to the model is picked up automatically for the session.
- **Validation Settings…** (Ctrl+F5) switches off the slowest 223P checks (medium compatibility, closed world) – about half the 223P time on large models, typically without changing the findings.

Related rule sets that plug in here:

- **open223-flow** (sibling repository `../open223-flow`) – directed, medium- and role-aware flow relations (`flow:feeds`, `flow:suppliesAir`, `flow:returnsWater`, …) derived by SHACL rules, with checks L1–H3 for missing roles and media.
- **REQ** (`../REQ`) – room-book requirements (supply air, temperature ranges per room) checked against the model.

### Validation without the GUI

```bash
python -m open223Builder.core.validation examples/open223/nist-bdg1-1.ttl            # 223P (+ open223-flow, Brick/QUDT terms)
python -m open223Builder.core.validation model.ttl --conventions --report out.ttl   # with conventions, SHACL report
python -m open223Builder.core.validation model.ttl --pipeline my_pipeline.json      # a saved pipeline
python -m open223Builder.core.validation model.ttl --skip-check medium --reasoned reasoned.ttl
```

Prints one line per pass and exits with 1 on violations – usable in CI. `--help` lists all options.

---

## Querying and exporting

### SPARQL on the reasoned graph

Every validation run also produces the **reasoned graph**: model + all inferences + the class hierarchy. *Validate → Query Reasoned Graph…* (Ctrl+Shift+Q) runs SPARQL on it; *Examples…* contains ready-made queries (sensors and what they observe, equipment per room, units and BACnet references, and open223-flow paths such as *terminal units supplied by each AHU*). Double-click a result row to select the element on the canvas.

![SPARQL panel](documentation/readme/query.png)

```sparql
# Which terminal units does each AHU supply? (example query, needs open223-flow)
SELECT DISTINCT ?ahu ?terminal WHERE {
  ?ahu a/rdfs:subClassOf* s223:AirHandlingUnit ; s223:contains* ?part .
  ?part flow:suppliesAir+ ?terminal .
  ?terminal a/rdfs:subClassOf* s223:TerminalUnit .
}
```

On NIST Building 1 this query returns no rows: `flow:suppliesAir` is only derived along connections that carry `s223:Role-Supply`, and the imported model has hardly any roles – the kind of gap the open223-flow warnings in the validation panel point out. The sensor query in the screenshot works on plain 223P.

### RDF export

*File → Export → RDF Model with Options…* (Ctrl+Shift+X) prepares the model for other tools:

![RDF export dialog](documentation/readme/rdf_export.png)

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
| **IFC import** – HVAC systems, spaces and floor plan from an `.ifc` file via [open223-ifc](https://pypi.org/project/open223-ifc/); data problems listed in the import dialog | *File → Import IFC…* (Ctrl+I) |
| **Templates** – drag reusable fragments (radiator circuits, mixing loops, NREL BuildingMOTIF templates) onto the canvas; save your own selection as template | *Templates* tab, *Model → Save Selection as Template…* |
| **Foreign models** – any 223P Turtle file opens; elements without layout go to *Auto Layout*, unknown triples are kept unchanged on save | *File → Open…* |
| **Copy / paste** with interior, relations and fresh IRIs; *Paste as Reference* shows an element on a second page | Ctrl+C / Ctrl+V / Ctrl+Shift+V |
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

*Open* keeps the instance IRIs of the file; templates and paste create fresh IRIs in the `bldg:` namespace (`http://example.org/building#`, renameable on export).

Examples in `examples/`:

| File | Content |
|---|---|
| `open223/nist-bdg1-1.ttl` | NIST Example Building 1 – air, hydronic, electrical, lighting on four pages |
| `open223/guideline36-2021-A-9.ttl` | ASHRAE Guideline 36 A-9: multi-zone AHU with VAV terminals |
| `open223/guideline36-2021-A-2.ttl` | Guideline 36 A-2: single VAV box with reheat |
| `boptest/multizone_residential_hydronic.ttl` | [BOPTEST](https://ibpsa.github.io/project1-boptest/) *multizone_residential_hydronic*: boiler, pump and radiators in 10 rooms; all BOPTEST points as Brick/BACnet datapoints |
| `boptest/multizone_residential_hydronic_from_ifc.ttl` | the same test case imported from its IFC model (IRIs = IFC GlobalIds) and enriched with the BOPTEST points |
| `boptest/multizone_office_simple_air.ttl` | BOPTEST *multizone_office_simple_air*: AHU with 5 VAV boxes, heat pump and chiller |
| `boptest/multizone_office_simple_hydronic.ttl` | BOPTEST *multizone_office_simple_hydronic*: 2 zones, 2 AHUs, fan coil units, heat pump and chiller |
| `boptest/multizone_office_complex_air.ttl` | BOPTEST *multizone_office_complex_air*: 3 AHUs, 15 VAV terminals, boilers, chillers and cooling towers |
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
| `open223Builder/data/223p.ttl` | ASHRAE Standard 223P ontology, [open223.info](https://open223.info/) | see source |
| `open223Builder/data/Brick.ttl` | [Brick Schema](https://brickschema.org/) 1.4.4 | BSD 3-Clause |
| `open223Builder/data/qudt/` | [QUDT](https://qudt.org/) units, quantity kinds, schema | CC BY 4.0 (`QUDT.LICENSE`) |
| `open223Builder/data/bactwin_aggregates.json` | derived from the AMEV BACtwin 2024 libraries ([AMEV](https://www.amev-online.de/)) | see source |
| `examples/open223/` | [models.open223.info](https://models.open223.info/) (NIST Example Building 1, ASHRAE Guideline 36 examples) | see source |
| `examples/templates/nrel/` | generated from NREL [BuildingMOTIF](https://github.com/NREL/BuildingMOTIF) templates | BSD 3-Clause (BuildingMOTIF) |
| `examples/boptest/` | modelled after the [BOPTEST](https://github.com/ibpsa/project1-boptest) test cases | 223P models: this project; BOPTEST: BSD-style licence |
