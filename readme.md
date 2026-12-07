# open223 Builder – Diagram Editor

A desktop app (Python / PySide6, Qt 6) to model building systems with the ASHRAE 223P ontology (https://open223.info/).
You draw a system diagram; the app writes a 223P-conformant RDF/Turtle model and checks it live against the 223P SHACL shapes.

![open223 Builder main window](documentation/gui.png "open223 Builder")

*The example model `tests/data/boptest.ttl`: heating system with boiler, mixing valve, pump and six radiator circuits. Left: entity browser; right: properties of the selected radiator; bottom: live 223P validation with red/yellow badges on the canvas.*

New to the code? Read [DEVELOPER_GUIDE.md](documentation/DEVELOPER_GUIDE.md). For a quick 223P refresher see [ASHRAE-223-Cheat-Sheet.md](documentation/ASHRAE-223-Cheat-Sheet.md).

## Installation

Requires Python 3.9 or newer.

```bash
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt  # rdflib, PySide6, pyshifty[rdflib]
# or as a package: pip install -e .   (extras: .[ifc])
```

## Start

```bash
python main.py
```

On first start the 223P class catalog is built from `open223Builder/data/223p.ttl` (a few seconds) and cached in `~/.open223builder/cache`. Later starts are fast.

Validate a file without the GUI:

```bash
python -m open223Builder.core.validation model.ttl   # old form python -m open223Builder.validation still works
```

## Use

The window shows entities, templates and scene hierarchy (left), canvas (center) and properties (right), with menu and toolbar on top. The validation panel can be docked at the bottom.

You drag components onto the canvas, connect them, group them into systems, annotate them with properties, and save/load the model as RDF/Turtle. There is a grid canvas, an entities browser, a scene hierarchy, a properties panel and full undo/redo.

### Entities (from the ontology)

The *Entities* tab lists all Equipment, Junction, DomainSpace and PhysicalSpace classes of `223p.ttl`. Classes with a drawn symbol are bold; others get a generic box or inherit the symbol of their superclass (e.g. *Gauge Pressure Sensor*). Default connection points come from `library.port_library` or, if there is no entry, from the connection points the 223P shapes require (e.g. a *Fan Coil Unit* gets an air inlet and outlet). Use the filter field to find a class.

### Rooms, DomainSpaces and Zones

- PhysicalSpaces and DomainSpaces are resized by dragging their border or a corner; edges snap to the grid.
- A DomainSpace shows its domain by color and badge. Dropping it onto a room box makes the room enclose it (`s223:encloses`). Dragging it somewhere else keeps the room: where a space is drawn is layout, the room is a model relation. Items drawn inside a room box move along when you drag the room.
- Equipment and DomainSpaces show their room as a small tag when they are not drawn inside it.
- Drag a new connection from a connection point onto a DomainSpace: a matching connection point is created on its border (outlet → inlet, bidirectional → bidirectional). The context menu *Add Port* adds ports directly.
- Right-click a room → *Add Domain Spaces…* creates one DomainSpace per selected domain inside the room.
- Select DomainSpaces of one domain and press Ctrl+G (or *Create Zone from Selection*) to group them into an `s223:Zone`.

### Spaces & Composition (tree)

The *Spaces & Composition* dock shows the building as a tree: rooms in rooms (`s223:contains`), their DomainSpaces (`s223:encloses`) and the equipment located in them (`s223:hasPhysicalLocation`). Drag rows onto a room to change these relations (hold Ctrl to give a DomainSpace an additional room: 223P allows several rooms to enclose one DomainSpace, e.g. an open-plan area); right-click for *New Space Inside*, *Add Domain Spaces…* (for many rooms at once), *Create Zone*, *Show/Hide on Canvas* and *Delete*.
Rooms and DomainSpaces do not have to be drawn: spaces created in the tree live only in the model until you choose *Show on Canvas*, so a building with many rooms does not clutter the schematic.
The property panel edits the same relations inline (*hasPhysicalLocation*, *hasObservationLocation*, *contained in*, *enclosed by*).

### Equipment inside equipment (drill-down)

Double-click equipment (or *Open Inside*, Ctrl+E) to open its inside in a new tab. Equipment dropped there is contained (`s223:contains`). The container's connection points are drawn as ports on the frame; drag from an inner connection point to a port (or back) to set `s223:mapsTo`. *Move Into* / *Move Out* in the context menu move existing equipment between levels. Containers show a small badge with the number of contained items.

### Connections

Connections are routed orthogonally. Select a connection and drag the small square handle to move its middle segment; double-click resets the route. The context menu switches between orthogonal and straight lines.
Connection points with compatible media can be connected (e.g. `Water-HotWater` to `Fluid-Water`).

### Templates

The *Templates* tab lists all `.ttl` files of a template folder (default `examples/templates`) with a preview; each subfolder is a collapsible group (`my_templates/` = hand-made templates, `nrel/` = generated from NREL's BuildingMOTIF templates).
Drag a template onto the canvas or double-click it. *Save Selection as Template…* (Model menu, canvas context menu or the `+` button) stores the selected elements as a new template in `my_templates/`.

![Template browser](documentation/gui_templates.png "Templates tab")

*Templates tab with the bundled templates; the canvas shows the `hydraulic_addmix` template.*

### Canvas

*File → Diagram Settings…* (or *Diagram Settings…* in the *Display* popup) sets the canvas size (presets or *Fit to content*), the grid size, and whether the grid is shown and used for snapping. Location tags / lines and page references are toggled in the *Display* popup. Size and grid size are saved with the diagram and can be stored as default for new diagrams. The canvas grows automatically when elements are placed beyond its edge. *Toggle Grid* switches display and snapping together.

### Properties

Properties (data points) can hang on equipment, domain spaces, connection points and pipes/ducts. On a pipe or duct: right-click it → *Add Property Here…* (or *Add Property* in its panel); the tag is attached at that point of the route and follows when the route changes. Shift+drag the tag to slide the attachment point along the pipe.

### Brick points and BACnet references

- A property can carry a **Brick class** (property panel). The list is filtered by the 223P property class, aspect, quantity kind and medium (*all* shows every Brick 1.4 point class); the class is saved as an additional `rdf:type` of the same node.
- **External Ref. (BACnet)** is a small form (object type + instance, object name, device instance). It is saved as an `s223:BACnetExternalReference` / `ref:BACnetReference` node, valid for 223P and Brick 1.4. Plain-string references in older files are converted on load (string → object name).
- **Point List** dock (*File → Load Point List (Brick/BACnet)…*): load a Brick/BACnet Turtle file (e.g. a BOPTEST `bacnet.ttl`) and drag a point onto equipment, a domain space or a connection point. The new property uses the point's IRI, Brick class, unit and BACnet reference, so the 223P model and the point list can be merged and queried together.

### Validation (ASHRAE 223P)

Validation uses [pyshifty](https://github.com/gtfierro/shifty) against `open223Builder/data/223p.ttl` (further shapes files are set in *Validate → Validation Settings…*).
223P imports QUDT: the units and quantity kinds a model uses are looked up in the QUDT files in `open223Builder/data/qudt/` (schema, quantity kinds, units; CC BY 4.0, see `QUDT.LICENSE`). They are reduced to the needed triples once and cached in `~/.open223builder/cache`.
With *Live Validation* enabled, the model is checked in the background after each edit: elements with violations get a red badge, warnings a yellow one (hover for the messages).
The validation panel lists all findings; double-click selects the element, right-click offers quick fixes (e.g. add a missing role or connection point). Quick fixes are also available in the canvas context menu.

## Save / Load Format

Models are serialized to Turtle using s223 (entities/relations), VISU (visual metadata, `http://example.org/visualization#`), RDF/RDFS and QUDT. New instances live in the BLDG namespace (`http://example.org/building#`). Loading re-creates spaces, connectables, domain spaces, connection points, connections, properties and systems, preserving labels, comments, roles, media, units, quantity kinds and layout.

- **Open** keeps the instance URIs of the file, so external references stay valid.
- Templates generate fresh URIs under the BLDG namespace to avoid collisions (one undo step).
- **Export → RDF Model with Options…** (Ctrl+Shift+X) writes the model with a choice of content (layout, IFC references, Brick typing, 223P inferences, class hierarchy), ontologies (owl:imports or inlined), renamed namespaces (e.g. a project IRI instead of `http://example.org/building#`), an `owl:Ontology` header, skolemized blank nodes, Turtle / N-Triples / JSON-LD / RDF/XML and an optional validation report. Presets: *223 model only*, *Full project*, *For other tools*, *Self-contained*.
- **Validate → Query Reasoned Graph…** (Ctrl+Shift+Q) runs SPARQL on the model plus everything the 223P rules infer (refreshed with every validation run).
- **Export → SVG / PDF** writes the diagram (without grid and overlays), e.g. for papers.

Example models are in `examples/` (`examples/open223/`: ASHRAE G36 A-2 and A-9 and NIST Example Building 1 from models.open223.info; templates in `examples/templates/`). The older demo models `boptest.ttl`, `office_ahu.ttl` and `flg.ttl` are test fixtures in `tests/data/`.

`tests/data/office_ahu.ttl` shows the composition features (it validates without violations or warnings):

- *Building → Ground Floor → rooms* in the space tree; building, floor, corridor and plant room exist only in the tree (not drawn).
- One *Open-Plan HVAC* DomainSpace enclosed by two rooms (*Open-Plan Office West* and *East*); lighting DomainSpaces only in the tree.
- *AHU-1* contains filter, heating coil and supply fan (double-click it): their connection points map to the AHU's ports (`s223:mapsTo`), including the coil's hot-water ports.
- Two VAV terminals, each containing a damper; AHU, boiler and pump are located in the plant room, the VAVs in the corridor (see the room tags).
- Zones for both HVAC DomainSpaces, a supply air and a heating water system.

## Shortcuts

| Keys | Action |
|---|---|
| Ctrl+N / Ctrl+O / Ctrl+I | New / Open / Import IFC |
| Ctrl+S / Ctrl+Shift+S | Save / Save as |
| Ctrl+Z / Ctrl+Y | Undo / Redo |
| Ctrl+C / Ctrl+V | Copy / Paste |
| Ctrl+A | Select all |
| R | Rotate 90° |
| Ctrl+G | Create system (or zone, for DomainSpaces) |
| Delete | Remove |
| Ctrl+L | Location lines |
| Shift + drag a connection point | Move the port (snaps to the grid and to the element's border; on an interior sheet also the ports on the frame) |
| Ctrl+E / Ctrl+Shift+E | Open inside selected equipment / back to main diagram |
| F5 | Validate now |
| Ctrl+0 / Ctrl+1 | Zoom to fit / Reset zoom |
| Ctrl + mouse wheel | Zoom |
| Middle mouse drag | Pan |

## Modelling rules enforced by the editor

Snapping to grid applies to item and property moves. A PhysicalSpace can contain PhysicalSpaces and enclose DomainSpaces (a DomainSpace may be enclosed by several rooms); cycles are refused. Equipment can contain equipment (not DomainSpaces/PhysicalSpaces); contained equipment is drawn inside its container. `mapsTo` needs the same kind of connection point and a compatible medium. Equipment can set a PhysicalSpace as its physical location and any connectable/connection/connection point as its observation location.

## Tests

```
python -m unittest discover -s tests -v
```

Round-trip tests on all example files and tests for the composition features (Qt runs offscreen).

## Project layout

```
main.py                     entry point (starts the Qt app)
pyproject.toml              package metadata (pip install -e .)
open223Builder/
  core/                     no Qt: namespaces, 223P/Brick/QUDT catalogs, symbols (library.py), enumerations,
                            validation (SHACL + reasoning), RDF export, BACtwin, datapoint presets
  ifc/                      no Qt: IFC import via open223-ifc (converter, options, content filters, references)
  data/                     bundled 223p.ttl, Brick.ttl, QUDT, shapes, JSON data, icons
  app/                      GUI (PySide6)
    window.py               main window (menus, docks, wiring)
    persistence.py          save / load (scene <-> RDF)
    scene/                  scene, canvas, items/, commands (undo), relations, pages, sheets, proxies
    layout/                 auto layout, port layout, floor-plan layout
    panels/                 docks and Inspector forms
    dialogs/                dialogs (add datapoint, bulk edits, IFC import, export, preferences, ...)
examples/                   example models and templates
tests/                      unittest suite (Qt runs offscreen)
tools/                      data importers and headless helpers
documentation/              developer guide, specs and screenshots
ASHRAE-223-Cheat-Sheet.md   short 223P reference
```

Details on architecture and code: [DEVELOPER_GUIDE.md](documentation/DEVELOPER_GUIDE.md).

## Attribution

The whole code is created by AI.
