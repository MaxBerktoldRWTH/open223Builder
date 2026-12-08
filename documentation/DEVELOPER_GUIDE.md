# open223 Builder – Developer Guide

Orientation map of the code base. Read this first; update it when you change architecture, modules, commands or the file format. Details live in module docstrings, the specs in `documentation/` and the tests – this guide only points to them. Full history: git.

Last reviewed: 2026-12-07 (documentation cleanup: guide condensed, obsolete docs removed).

---

## 1. What the tool does

PySide6 (Qt 6) desktop editor for ASHRAE 223P models. Users draw equipment, spaces, connection points and connections on a canvas. The canvas is the source of truth at runtime; on save it becomes one RDF graph with two layers:

1. **223P model** (`s223:` classes/relations, QUDT units) – what other tools consume.
2. **Layout** (`visu:` triples: positions, rotation, sizes, routing, pages) – only for redrawing.

The model (without `visu:`) is validated with pyshifty against the 223P SHACL shapes plus further shapes files, ontologies and instance data (section 8). Each run also yields a **reasoned graph** for SPARQL and export.

**Setup / run / test** (Python ≥ 3.9)

- Install: `pip install -e .` (or `pip install -r requirements.txt`); extras `[ifc]`, `[templates]`.
- IFC import: `ifcopenshell` + sibling package **open223-ifc** (`pip install -e ../open223-ifc`; else `../open223-ifc/src` or `$OPEN223_IFC_SRC`; needs `pyyaml`).
- Run: `python main.py`
- Tests: `python -m unittest discover -s tests -v`
- **Agents in a throwaway Linux sandbox (Cowork):** `source tools/sandbox_env.sh` first – packages + Qt's OpenGL libs persist in `.sandbox/` (git-ignored, ~550 MB, installed on first use), headless Qt (`offscreen`). Don't `pip install` elsewhere.
- CLI validation: `python -m open223Builder.core.validation model.ttl` (console script `open223-validate`).

---

## 2. Big picture

```
main.py → DiagramApplication (QMainWindow)                  app/window.py
  ├─ left docks:  EntityBrowser, TemplateBrowser, Point List   app/panels/
  ├─ center:      canvas_tabs → Canvas per page / interior sheet (one shared DiagramScene)
  │                 DiagramScene  app/scene/diagram_scene.py   items in app/scene/items/
  │                 SheetManager (sheets.py), PageManager (pages.py, proxies.py)
  │                 CommandHistory (commands.py) – shared undo/redo
  ├─ right docks: Spaces & Composition, Datapoint List, BACtwin Datapoints, Inspector
  ├─ bottom:      ValidationPanel, QueryPanel (SPARQL)
  └─ LiveValidator ─ worker thread → S223Validator (core/validation.py)

Persistence: scene_to_graph(scene) ↔ load_from_turtle(scene, path)   app/persistence.py
Export:      core/rdf_export.build_export_graph(options)              (dialog: app/dialogs/rdf_export_dialog.py)
Static data: open223Builder/data/ (223p.ttl, Brick.ttl, qudt/, shapes/, JSON) read by core/
IFC import:  .ifc → open223-ifc (ifc/converter.py) → app/dialogs/hvac_import.py → load_from_turtle
```

**Layering:** `app/*` (Qt) → `ifc/*` → `core/*`. `core/` and `ifc/` never import Qt, so validation, export, IFC conversion and catalogs work headless. Inside `app/`: `window` → `panels` / `dialogs` → `scene` / `layout` → `persistence`.

Old import paths (`open223Builder.ontology.*`, `app.items`, `open223Builder.library`, …) resolve through `open223Builder/_compat.py`. New code uses the new paths. Delete `_compat.py` once external scripts (e.g. `../boptest-knowledge-graphs`) no longer use old paths.

---

## 3. Repository layout

| Path | Content |
|---|---|
| `main.py` | `QApplication` + icon + theme, `DiagramApplication`, maximized window. |
| `pyproject.toml`, `requirements.txt` | Package metadata / plain install. |
| `open223Builder/app/` | **Qt code.** `window.py` (main window, menus, toolbar, docks, file actions), `persistence.py` (save/load), `util.py`, `theme.py` (light/dark), `export.py` (SVG/PDF), `live_validation.py`. |
| `app/scene/` | `diagram_scene.py`, `canvas.py` (mouse/keys, drag & drop, copy/paste, context menu), `items/` (one module per item kind, section 4), `commands.py`, `relations.py`, `relation_picker.py`, `sheets.py`, `pages.py`, `proxies.py`, `layers.py`, `canvas_settings.py`, `ifc_link.py`. |
| `app/layout/` | `auto_layout.py` (sensors/actuators placed next to the observed port's / actuated equipment, sheet items → their container; `place_now(origin=…)`), `port_layout.py` (port positions, `visu:portSide` hints), `plan_layout.py` (floor plan for 223 Turtle + .ifc). |
| `app/panels/` | Entity/template browsers, `inspector.py` + `widgets.py` (Inspector forms), `datapoint_tab.py`, `ifc_tab.py`, `validation_panel.py`, `query_panel.py`, `spatial.py`, `points.py`, `datapoints.py`, `bactwin_ui.py`, `view_options.py`. |
| `app/dialogs/` | `add_dialogs.py`, `bulk_datapoints.py`, `bulk_points.py`, `rdf_export_dialog.py`, `preferences.py`, `shapes_ui.py`, `knowledge_ui.py`, `ifc_options_ui.py`, `hvac_import.py`. |
| `open223Builder/core/` | **No Qt.** `namespaces.py` (all namespaces, `bind_namespaces`, `to_label`, `short_uuid`), `catalog.py`, `media.py`, `qudt.py`, `paths.py`, `brick.py`, `bactwin.py`, `datapoint_presets.py`, `library.py` (symbols, ports, colors), `enumerations.py`, `validation.py`, `rdf_export.py`, `model_io.py`, `motif_templates.py`, `polygon.py`. |
| `open223Builder/ifc/` | **No Qt.** `converter.py` (adapter to open223-ifc), `reference.py` (`IfcReference`, ifcOWL terms), `options.py`, `content.py`. |
| `open223Builder/data/` | `223p.ttl`, `Brick.ttl` (1.4.4), `qudt/`, `shapes/conventions_223.ttl`, `bactwin_aggregates.json` (generated), `datapoint_presets.json` (hand-maintained), `icons/`. |
| `tools/` | `sandbox_env.sh` (agent test environment, see section 1), `import_bactwin.py`, `bactwin_brick.py`, `tidy_layout.py`, `import_motif_templates.py` + `motif_sources/`, `import_open223_model.py` (models.open223.info file → loadable TTL: CP links from `s223:cnx`/inverses, connections with > 2 ends split via a `<conn>-junction`, connection medium = outlet CP medium, owner-less properties attached via `actuatedByProperty` / observation location, grid `visu:` positions), `layout_pages.py` (Qt, headless: first layout split into pages Air / Hydronic / Electrical / Lighting via `place_now`). |
| `examples/` | `open223/` (from models.open223.info: G36 A-2 VAV reheat, A-9 multi-zone AHU, `nist-bdg1-1` NIST building 1 on 4 pages; layout partly rough) and `templates/` (`my_templates/` hand-made, `nrel/` generated). All loaded by `test_roundtrip.py`. |
| `tests/` | One `test_<topic>.py` per feature; data in `tests/data/` (`boptest.ttl`, `office_ahu.ttl`, `flg.ttl` = former examples used as fixtures, `HG.ifc`, samples, `knowledge/`). IFC tests skip without ifcopenshell / open223-ifc. No tests for legacy file/settings formats (section 9, *Known rough edges*). |
| `documentation/` | This guide, `ASHRAE-223-Cheat-Sheet.md` (opened from *Help*), `IFC_HVAC_IMPORT_SPEC.md` (F1–F4, F6–F8, F10 done; F5, F9 deferred), `PAGES_SPEC.md` (implemented; section 11 = deviations), `UI_LAYOUT_PROPOSAL.md` (phase 1 done, phases 2–3 open), screenshots. |

Related projects: **open223-ifc** `../open223-ifc` (IFC → 223P mapping in its `documentation/TRANSLATION.md`, floor plan layout); **REQ** `../REQ` (room-book requirements, checked via knowledge graphs).

---

## 4. Domain model: canvas items ↔ 223P

All items live in `app/scene/items/`; each has `inst_uri` (`bldg:<uuid>`) and `type_uri` (`s223:` class).

| Canvas class | 223P concept | Notes |
|---|---|---|
| `PhysicalSpace` | `s223:PhysicalSpace` | Rectangle or polygon (`outline`); may be hidden (tree only); `ifc_reference`, `quantities`. |
| `ConnectableItem` | `Equipment`, `Junction`, … | SVG symbol, owns ports and properties; interior sheet via `contained_items`; role (not junctions). |
| `DomainSpace` | `s223:DomainSpace` | Colored by domain; ports on its border. |
| `ConnectionPoint` | `Inlet/Outlet/Bidirectional…` | Relative position, `medium`, `role`, `maps_to`. Drag = connect, Shift+drag = move port. |
| `Connection` | `Connection`, `Pipe`, `Duct`, `Conductor` | Orthogonal/straight; every segment draggable (`route_bends`, scene coords). Color by medium / supply-return role. |
| `Property` | `s223:Property` subclasses | Value, unit, QK, aspect, medium, Brick class, BACnet reference, `template_ref`. Tag with leader. |
| `SystemItem` / `ZoneItem` | `s223:System` / `s223:Zone` | Dashed frame around members. |

Helpers in `items/base.py`: `resolve_svg` / `resolve_ports`, `Selection`, `call_later`. Moves are recorded in `Canvas._finish_move` as one `MoveItemsCommand`; whoever moves both ends of a connection must shift its bends (`shift_bends`).

---

## 5. Undo/redo

- Every model change is a `Command` (`_execute` / `_undo`); `CompoundCommand` = one undo step.
- `CommandHistory` (shared, `scene.command_history`) notifies listeners; `DiagramApplication._on_history_changed` refreshes routes, trees, pages, layers, dirty flag and schedules validation.
- **Rule:** UI actions that change the model go through `command_history.push(...)`. `ChangeAttributeCommand` covers simple edits.

---

## 6. Save, load, import (`app/persistence.py`)

- **`scene_to_graph(scene, only_items=None)`** emits 223P triples + `visu:` layout (positions, routing, sheets, pages, canvas settings, `visu:instanceFile`). IFC origin → `ref:hasExternalReference [ a ref:IFCReference … ]` + ifcOWL `rdf:type`. Relations only to exported items.
- **`load_from_turtle(scene, path, remap_uris=True)`** rebuilds in ordered passes (spaces/equipment → containers → sheets → ports → connections → properties → systems/zones). `remap_uris=False` for *Open*. `insert_file()` = one undoable insert.
- **Foreign models** (`core/model_io.py`): items without position go to `scene.unplaced_items` (→ *Auto Layout*); `DERIVED_RELATIONS` dropped; **pass-through** keeps every unhandled triple (`MANAGED_PREDICATES` lists the handled ones) and extra `rdf:type`s outside 223P/Brick or unknown to the bundled 223p.ttl (`is_extension_class`, e.g. `g36:VAVWithReheat`). Loading needs `isConnectionPointOf` / `connectsAt` (plain `s223:cnx` files: see `tools/import_open223_model.py`).

### 6a. Composition and relations

- 223P relations are model data; composition never uses Qt parenting (only ports/properties are Qt children).
- `relations.py` = all composition queries and commands (`contains`, `encloses`, `hasPhysicalLocation`, `mapsTo`, cycle checks).
- `relation_picker.py` = sensor/actuator/internal-reference relations via *Pick* mode + relation lines. Adding an actuatable datapoint also sets `actuatedByProperty`.
- **Soft references:** relations stay on deleted items (undo needs them); queries only count items in the scene.
- **Interior sheets:** bands at `y = 100000 + slot * 4000` of the one scene; membership by position (`sheet_of`).
- **Before `scene.clear()`** call `clear()` on `SpaceBrowser`, `SheetManager`, `DatapointBrowser` – dangling item refs segfault (see `_clear_canvas`).

### 6b. Datapoints, Brick, BACnet

- A 223P property and its Brick point are **one RDF node** (extra `rdf:type brick:…`, `brick:hasUnit`, one BACnet reference node linked via `s223:` and `ref:hasExternalReference`).
- UI wording: *datapoint* (never "property"), *223P class*, *Brick class*, *point* = entry of an imported point list.
- `core/brick.py` (catalog, consistency rules), `core/datapoint_presets.py` + `data/datapoint_presets.json` (types for *Add Datapoint*; new type → append JSON, `test_datapoint_presets` checks it).
- Docks: *Datapoint List* (`panels/datapoints.py`), Inspector tab *Datapoints (n)* (`panels/datapoint_tab.py`), *Point List* (`panels/points.py`).

### 6c. IFC import (`app/dialogs/hvac_import.py`, Ctrl+I)

- Conversion by **open223-ifc** via `ifc/converter.py`. Mapping and floor plan layout changes belong in open223-ifc, not here. Converter rule: IFC semantics only, never repair data – problems appear in the dialog's *IFC data issues* tab.
- `.ifc` starts a new project; a 223 Turtle file is merged into the current one.
- Options (`ifc/options.py`, `app/dialogs/ifc_options_ui.py`, setting `import/ifc_options`): *Conversion options* (profiles, rules YAML; change → *Re-convert*), *Floor plan layout settings*, *Content* filters (`ifc/content.py`).
- Flow: convert → dialog → content filters → `open223_ifc.plan_layout` → one TTL loaded like *Open* (no undo step) → auto layout for leftovers → `orient_ports`.
- *IFC Metadata* Inspector tab: `app/panels/ifc_tab.py`. Spec: `IFC_HVAC_IMPORT_SPEC.md`.

### 6d. BACtwin datapoint templates

- `tools/import_bactwin.py` converts AMEV BACtwin XLSX → `data/bactwin_aggregates.json` (don't edit, rerun).
- `bactwin.match_template` scores existing properties against template datapoints (linked / found / possible / missing).
- UI: dock tab *BACtwin Datapoints* (`panels/bactwin_ui.py`); bulk dialog Ctrl+Shift+B (`dialogs/bulk_datapoints.py`, one `CompoundCommand`).

### 6e. Pages and proxies (spec `PAGES_SPEC.md`)

- Page slot k at x = `k · 100 800`; slot 0 = *Main*. One `Canvas(page=…)` tab per page.
- An element has one home item and at most one `ProxyItem` per further page; `proxies.model_item()` maps back.
- Delete removes from the current page; Shift+Delete deletes from the model.

### 6f. RDF export (`core/rdf_export.py`, Ctrl+Shift+X)

`ExportOptions` (setting `export/rdf_options`) → `build_export_graph`: inferences → filters (layout, IFC, Brick) → Brick point links → class hierarchy → ontologies → namespace renames → header → skolemize → Turtle / N-Triples / JSON-LD / RDF/XML. Presets in `PRESETS`.

### 6g. BuildingMOTIF templates

`tools/import_motif_templates.py` converts NREL YAML (`tools/motif_sources/`) via `core/motif_templates.py` into `examples/templates/nrel/*.ttl` + `REPORT.md`. Fix gaps in the migration rules, never in generated files. No runtime BuildingMOTIF dependency.

---

## 7. Ontology support

- `catalog.py` parses `223p.ttl`, caches as JSON in `~/.open223builder/cache` (bump `CACHE_FORMAT_VERSION` on structure change). Brick cache: `BRICK_CACHE_VERSION`.
- `media.py`: `MEDIUM_PARENTS`, `media_compatible()`.
- **Updating 223P:** replace `223p.ttl`, regenerate `MEDIUM_PARENTS`, check `library.py` / `enumerations.py` and the quick-fix regexes (section 8). Brick/QUDT: replace files, caches rebuild.

---

## 8. Validation and knowledge graphs

- **`core/validation.py`** – `S223Validator` with three source lists: `sources` (shapes; `[0]` = 223P, then e.g. `conventions_223.ttl`), `ontologies`, `instances`. Two passes per run: 223P on the model alone; then **all enabled further shapes merged into one prepared validator** (`_further_bundle`) on model + class hierarchy + connectivity + ontologies + instances – rules (`sh:order` across files) and constraints in that one `validate(in_place=True)`. Merged validator + static data are cached until a file is toggled or its mtime changes; blank-node shapes get IRIs (`_named_shapes`) so `sh:sourceShape` gives each finding its file label; per-file reports via `_split_report`. 223P stays separate on purpose (merged: 1–2 s slower per run, ~200 extra Infos on 223P's own enumerations).
- **Source settings** (`shapes_ui.load_sources`, `decode_sources`): saved paths to moved bundled files are mapped to `data/` (`relocate_bundled`); if the first (223P) entry is missing or is a known further-shapes file (`is_further_shapes`: conventions, REQ rules), the bundled 223P (+ conventions) is put back in front – never let another file take that slot.
- **CLI:** `python -m open223Builder.core.validation MODEL… [--shapes] [--conventions] [--ontology] [--instances] [--req] [--no-223p] [--report OUT] [--reasoned OUT]`; exit 1 on violations. `--req` uses `$REQ_DIR` or `../REQ`.
- Shape design rule: follow `conv:feeds+`, never `s223:connected+` (cycles exhaust memory). Class tests as `FILTER (EXISTS { ?e a/rdfs:subClassOf* s223:X } || …)` on a bound `?e` – never `a/rdfs:subClassOf* ?c` + `FILTER IN` or class tests inside `UNION` (pyshifty evaluates them over the whole graph per focus node; REQ: 30 s → 1 s for 100 rooms).
- **Live validation** (`app/live_validation.py`): graph built on the GUI thread, SHACL in a worker thread, 700 ms debounce.
- **Knowledge Graphs window** (`dialogs/knowledge_ui.py`, Ctrl+Shift+F5): Shapes / Ontologies (app-wide) / Instances (per project, saved as `visu:instanceFile`). REQ shapes are offered once, disabled.
- **UI:** canvas badges (223P red/orange, other files in their color), `ValidationPanel` with quick fixes (`quick_fixes_for`, regexes `_ROLE_RE`, `_CP_RE`).
- **Reasoned graph:** `validate_and_reason` returns the inferred graph; `QueryPanel` (Ctrl+Shift+Q) runs SPARQL in its own thread.
- Timing: HG_223 (~17 000 triples) ≈ 14 s for 223P – switch live validation off for such models.

---

## 9. Settings, conventions, pitfalls

**Settings** – `QSettings("EONERC", "open223Builder")`; key groups `validation/*`, `points/*`, `templates/*`, `files/*`, `bactwin/*`, `export/*`, `import/*`, `appearance/theme`, `canvas/*`, `window/state` (bump `DOCK_STATE_VERSION` when docks change).

**Main window** – menus *File · Edit · View · Model · Arrange · Datapoints · Validate · Help*. Actions via `DiagramApplication._action`. Canvas context menu: `Canvas.populate_context_menu`. Rule: every context-menu or panel action is also in a menu (`test_ui_layout`). Display toggles: `_create_display_actions` + `_setup_toolbar`.

**Canvas** – main page height < 90 000 px (sheets start at y = 100 000); page width ≤ 50 000. Canvas grows to content (`grow_to_content`).

**PySide6 pitfalls**

1. `addItem` keeps no Python ref – use `DiagramScene` (`_python_items`) for model items.
2. Deferred calls on items: `items.call_later(...)`, not `QTimer.singleShot`.
3. Events: `event.position().toPoint()`; enums via the class (`QGraphicsItem.ItemIsSelectable`).
4. `QAction`, `QShortcut` live in `QtGui`; `QGraphicsSvgItem` in `QtSvgWidgets`.

**Themes** – UI follows `app/theme.py`; drawing paper stays white. Never hard-code dark text on default backgrounds; when setting a light background also set the text color.

**Display layers** (`layers.py`) – never use `setVisible` for filtering (`isVisible()` = hidden space, saved). Filtered items get opacity 0; use `layers.shown(item)`.

**Performance** – all canvases share one scene. Overlays query only the exposed area; no `find_by_uri` loops while painting; drags re-route only attached connections; `Connection.refresh_path` skips unchanged routes. Tests: `test_edit_performance.py`.

**Namespaces** – every namespace (`S223`, `VISU`, `BLDG`, `QUDT*`, `BRICK`, `REF`, `BACNET`, `IFCOWL`, `BACTWIN`, `DCTERMS`) lives in `core/namespaces.py`; import from there, never redefine. Saved-file prefixes: `PREFIXES` / `bind_namespaces(g)`; UI label abbreviations: `bindings` (`to_label`). `VISU` is a `DefinedNamespace` – new layout predicates go into it. `BLDG`, `VISU`, `BACTWIN` (`http://example.org/...`) are placeholders; changing them needs `replace_namespace`.

**Conventions**

- Model changes go through commands (section 5).
- New persistent attributes need code in `scene_to_graph`, `load_from_turtle`, copy/paste (`Canvas._copy_selected_items` / `_paste_items`) and, for 223P predicates, `model_io.MANAGED_PREDICATES`.
- Add/extend `tests/test_<topic>.py` per feature; `test_roundtrip.py` must stay green.

**Adding an equipment symbol** – SVG string in `library.svg_library` (key `S223.<Class>`; white fill, black 1 px stroke, 25 px grid, flow left → right); ports in `port_library` only if 223P-derived ports don't fit. Subclasses inherit; the entity tree picks it up.

**Known rough edges**

- `_on_history_changed` still refreshes the whole model each change.
- `canvas.py` (~1600 lines), `window.py` (~1900), `persistence.py` (~1300) are large; `push_command_to_scene` exists twice.
- Copy/paste copies no composition relations, interiors or IFC references.
- Point IRIs are not remapped on template insertion (duplicates possible).
- Brick-side shapes are not checked in the app; missing QUDT units still produce violations.
- `pairedConnectionPoint`, `hasEnumerationKind` have no editor; only one `hasRole` per item.
- Polygon rooms: layout uses the bounding box; no holes.
- `load_from_turtle` prints debug output in scripts.
- Legacy-format migrations have no tests: `shapes_ui.OLD_KEY`, `0|path` source encoding, literal `hasInternalReference`, property `hasMedium`, `contains` without `visu:onSheet`, `visu:routeMid` (still used by `examples/templates/my_templates/radiator.ttl`), missing `visu:routeSource`. Drop the code or re-add tests when touching it.

---

## 10. Recent changes

Newest first, last ~10 entries only. Older history: git.

| Date | Change |
|---|---|
| 2026-12-07 | **Further shapes in one pass:** `_extended_data` / `_rules_graph` replaced by `_further_bundle` (merged, cached validator + static data, one `validate` per run instead of `infer` + one `validate` per file); findings, reports and reasoned graph unchanged (old vs. new compared on 6 models). With REQ's sped-up `requirements_223p.ttl`: 100-room test model 34 s → 2.3 s per run. |
| 2026-12-07 | **Fix: 223P not validated in the GUI** after the restructuring – settings still held `ontology/223p.ttl`, the missing file was dropped and a REQ rules file took the 223P slot. `relocate_bundled` + slot-0 repair in `load_sources` (also for already re-saved settings, `is_further_shapes`); tests `test_moved_bundled_files_are_relocated`, `test_req_rules_in_223p_slot_are_repaired`. |
| 2026-12-07 | **Namespace consolidation:** all namespaces in `core/namespaces.py` (single `VISU`, new `REF`, `BACNET`, `IFCOWL`, `BACTWIN`, `DCTERMS`, `PREFIXES`/`bind_namespaces`); local redefinitions in brick, qudt, bactwin, rdf_export, validation, motif_templates, datapoint_presets, ifc/reference, query_panel, tools removed; `brick.bind_brick` removed. No file-format change. Fixed stale `ontology/` path in `test_datapoint_presets`. |
| 2026-12-07 | **Test cleanup:** removed HG_223/ifcPlus tests (always skipped), `test_no_element_preview`, and 9 legacy-format tests. |
| 2026-12-07 | **Page layout tool:** `tools/layout_pages.py`; auto layout attaches sensors to the equipment of observed ports, lays out room equipment only with its room; junctions from split connections inherit the container. |
| 2026-12-07 | **open223 example models:** `examples/open223/` (G36 A-2, A-9, NIST bdg1-1) via `tools/import_open223_model.py`; old examples moved to `tests/data/` (no longer in `test_roundtrip`); pass-through keeps extension `rdf:type`s; `test_roundtrip` ignores `s223:cnx` and treats plain literals as `xsd:string`. |
| 2026-12-07 | **Docs cleanup:** guide condensed; removed `IFC_DUCT_ROUTING_TASK.md` (done in open223-ifc), `IFC_TO_223_TRANSLATION.md` (legacy converter; see open223-ifc `TRANSLATION.md`), `requirements/README.md` (see `../REQ`), `symbol_preview.png`. |
| 2026-12-07 | **Package restructuring:** `core/`, `ifc/`, `data/`, `app/{scene,layout,panels,dialogs}`; old paths via `_compat.py`; `pyproject.toml`. No file-format change. |
| 2026-12-07 | **Auto actuatedByProperty** when adding actuatable datapoints; quick fix *Link from <equipment>*. |
| 2026-12-07 | **REQ requirement checks** and **knowledge graphs** (shapes / ontologies / instances; `visu:instanceFile`). |
| 2026-12-07 | **IFC code slimmed to open223-ifc:** legacy converter, GlobalId lookup and element preview removed. |
| 2026-12-06 | **223P/Brick datapoint fixes:** `hasInternalReference` IRI-valued, `qudt:isDeltaQuantity`, Brick point links in export. |
| 2026-12-06 | **IFC import dialog:** open223-ifc options + *Content* filters. |
| 2026-12-05 | **Floor plan layout from open223-ifc** (`visu:portSide` read, routes along IFC runs). |
| 2026-12-05 | **Light/dark theme**, **datapoint naming + types**, **PySide6 port**, **main window phase 1**. |