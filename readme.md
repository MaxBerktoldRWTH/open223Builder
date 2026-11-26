# open223 Builder – Diagram Editor

A desktop app (Python / PyQt5) to model building systems with the ASHRAE 223P ontology (https://open223.info/).
You draw a system diagram; the app writes a 223P-conformant RDF/Turtle model and checks it live against the 223P SHACL shapes.

![open223 Builder main window](documentation/gui.png "open223 Builder")

*The example model `examples/systems/boptest.ttl`: heating system with boiler, mixing valve, pump and six radiator circuits. Left: entity browser; right: properties of the selected radiator; bottom: live 223P validation with red/yellow badges on the canvas.*

New to the code? Read [DEVELOPER_GUIDE.md](documentation/DEVELOPER_GUIDE.md). For a quick 223P refresher see [ASHRAE-223-Cheat-Sheet.md](ASHRAE-223-Cheat-Sheet.md).

## Installation

Requires Python 3.9 or newer.

```bash
python -m venv .venv
.venv\Scripts\activate          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt  # rdflib, PyQt5, pyshifty[rdflib]
```

## Start

```bash
python main.py
```

On first start the 223P class catalog is built from `open223Builder/ontology/223p.ttl` (a few seconds) and cached in `~/.open223builder/cache`. Later starts are fast.

Validate a file without the GUI:

```bash
python -m open223Builder.validation model.ttl
```

## Use

The window shows entities, templates and scene hierarchy (left), canvas (center) and properties (right), with menu and toolbar on top. The validation panel can be docked at the bottom.

You drag components onto the canvas, connect them, group them into systems, annotate them with properties, and save/load the model as RDF/Turtle. There is a grid canvas, an entities browser, a scene hierarchy, a properties panel and full undo/redo.

### Entities (from the ontology)

The *Entities* tab lists all Equipment, Junction, DomainSpace and PhysicalSpace classes of `223p.ttl`. Classes with a drawn symbol are bold; others get a generic box or inherit the symbol of their superclass (e.g. *Gauge Pressure Sensor*). Default connection points come from `library.port_library` or, if there is no entry, from the connection points the 223P shapes require (e.g. a *Fan Coil Unit* gets an air inlet and outlet). Use the filter field to find a class.

### Rooms, DomainSpaces and Zones

- PhysicalSpaces and DomainSpaces are resized by dragging their border or a corner; edges snap to the grid.
- A DomainSpace shows its domain by color and badge. Dropping it onto a room makes the room enclose it (`s223:encloses`) and it moves with the room; dragging it out removes the link.
- Drag a new connection from a connection point onto a DomainSpace: a matching connection point is created on its border (outlet → inlet, bidirectional → bidirectional). The context menu *Add Port* adds ports directly.
- Right-click a room → *Add Domain Spaces…* creates one DomainSpace per selected domain inside the room.
- Select DomainSpaces of one domain and press Ctrl+G (or *Create Zone from Selection*) to group them into an `s223:Zone`.

### Connections

Connections are routed orthogonally. Select a connection and drag the small square handle to move its middle segment; double-click resets the route. The context menu switches between orthogonal and straight lines.
Connection points with compatible media can be connected (e.g. `Water-HotWater` to `Fluid-Water`).

### Templates

The *Templates* tab lists all `.ttl` files of a template folder (default `examples/templates`) with a preview.
Drag a template onto the canvas or double-click it. *Save Selection as Template…* (Edit menu, canvas context menu or the `+` button) stores the selected elements as a new template.

![Template browser](documentation/gui_templates.png "Templates tab")

*Templates tab with the bundled templates; the canvas shows the `hydraulic_addmix` template.*

### Validation (ASHRAE 223P)

Validation uses [pyshifty](https://github.com/gtfierro/shifty) against `open223Builder/ontology/223p.ttl` (another shapes file can be selected in the Validation menu).
With *Live Validation* enabled, the model is checked in the background after each edit: elements with violations get a red badge, warnings a yellow one (hover for the messages).
The validation panel lists all findings; double-click selects the element, right-click offers quick fixes (e.g. add a missing role or connection point). Quick fixes are also available in the canvas context menu.

## Save / Load Format

Models are serialized to Turtle using s223 (entities/relations), VISU (visual metadata, `http://example.org/visualization#`), RDF/RDFS and QUDT. New instances live in the BLDG namespace (`http://example.org/building#`). Loading re-creates spaces, connectables, domain spaces, connection points, connections, properties and systems, preserving labels, comments, roles, media, units, quantity kinds and layout.

- **Open** keeps the instance URIs of the file, so external references stay valid.
- **Import into Canvas** and templates generate fresh URIs under the BLDG namespace to avoid collisions (one undo step).
- **Export → 223 Model only** writes the model without the VISU layout triples.
- **Export → SVG / PDF** writes the diagram (without grid and overlays), e.g. for papers.

Example models are in `examples/` (`examples/systems/boptest.ttl`, `examples/flg.ttl`, templates in `examples/templates/`).

## Shortcuts

| Keys | Action |
|---|---|
| Ctrl+N / Ctrl+O / Ctrl+I | New / Open / Import into canvas |
| Ctrl+S / Ctrl+Shift+S | Save / Save as |
| Ctrl+Z / Ctrl+Y | Undo / Redo |
| Ctrl+C / Ctrl+V | Copy / Paste |
| Ctrl+A | Select all |
| R | Rotate 90° |
| Ctrl+G | Create system (or zone, for DomainSpaces) |
| Delete | Remove |
| Ctrl+L | Location lines |
| F5 | Validate now |
| Ctrl+0 / Ctrl+1 | Zoom to fit / Reset zoom |
| Ctrl + mouse wheel | Zoom |
| Middle mouse drag | Pan |

## Modelling rules enforced by the editor

Snapping to grid applies to item and property moves. A PhysicalSpace can contain PhysicalSpaces and enclose DomainSpaces. A ConnectableItem can contain ConnectableItems (not DomainSpaces/PhysicalSpaces). Equipment can set a PhysicalSpace as its physical location and any connectable/connection/connection point as its observation location.

## Project layout

```
main.py                     entry point (starts the Qt app)
open223Builder/
  app/                      GUI (PyQt5): window, canvas items, commands, panels, dialogs
  ontology/                 223p.ttl, namespaces, class catalog, medium hierarchy
  library.py                symbols, default ports, styles
  enumerations.py           roles, domains, aspects, units, quantity kinds for the UI
  validation.py             SHACL validation (no Qt dependency)
examples/                   example models and templates
documentation/              developer guide and screenshots
ASHRAE-223-Cheat-Sheet.md   short 223P reference
```

Details on architecture and code: [DEVELOPER_GUIDE.md](documentation/DEVELOPER_GUIDE.md).

## Attribution

The whole code is created by AI.
