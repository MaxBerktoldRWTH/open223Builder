# open223 Builder – Developer Guide

Orientation map of the code base. Read this first; update it when you change architecture, modules, commands or the file format. Details live in module docstrings, the specs in `documentation/` and the tests – this guide only points to them. Full history: git.

Last reviewed: 2026-12-17 (README tour on BOPTEST simple air + first-steps walkthrough; publication prep: BSD-3 licence, HG.ifc out of the repo, BOPTEST examples, full test run green; editable mapsTo routes; Automation panel, template editor and the open223-acd adapter removed – now in open223-acd's own workbench; earlier: point-class conventions for open223-acd; README rewritten as feature tour + screenshot tool; slow 223P checks switchable, file-date cache; generic validation pipeline: any number of passes, every file a row; open223-flow in pass 1; earlier: built-in knowledge switchable, open223-flow referenced in place; datapoint type / Brick class tree with search; earlier: connectivity via SHACL rules, compat layer removed, autosave, copy/paste composition).

---

## 1. What the tool does

PySide6 (Qt 6) desktop editor for ASHRAE 223P models. Users draw equipment, spaces, connection points and connections on a canvas. The canvas is the source of truth at runtime; on save it becomes one RDF graph with two layers:

1. **223P model** (`s223:` classes/relations, QUDT units) – what other tools consume.
2. **Layout** (`visu:` triples: positions, rotation, sizes, routing, pages) – only for redrawing.

The model (without `visu:`) is validated with pyshifty against the 223P SHACL shapes plus further shapes files, ontologies and instance data (section 8). Each run also yields a **reasoned graph** for SPARQL and export.

**Setup / run / test** (Python ≥ 3.9)

- Install: `pip install -e .` (or `pip install -r requirements.txt`); extras `[ifc]`, `[templates]`, `[test]`.
- IFC import: **open223-ifc** from PyPI (`pip install -e .[ifc]`, also in `requirements.txt`). Only the installed package is used; to develop both, `pip install -e ../open223-ifc`. The builder never imports ifcopenshell itself (open223-ifc brings it); only `tests/test_ifc_hvac.py` uses it directly (extra `[test]`).
- Run: `python main.py` (checkout) or `open223-builder` / `python -m open223Builder` (installed; gui-script in `pyproject.toml`)
- Tests: `python -m unittest discover -s tests -v` (462 tests, ~2 min headless; IFC tests skip without open223-ifc + ifcopenshell **and** the unpublished `tests/data/HG.ifc` or `$OPEN223_TEST_IFC`; flow tests skip without `../open223-flow`)
- **Agents in a throwaway Linux sandbox (Cowork):** `source tools/sandbox_env.sh` first – packages + Qt's OpenGL libs persist in `.sandbox/` (git-ignored, ~550 MB, installed on first use), headless Qt (`offscreen`). Don't `pip install` elsewhere.
- CLI validation: `python -m open223Builder.core.validation model.ttl` (console script `open223-validate`).
- Logs: module loggers (`log = logging.getLogger(__name__)`, never `print` outside CLI `main()`s). GUI: `__main__.setup_logging` → console WARNING (`$OPEN223_LOG=DEBUG` for more), file `~/.open223builder/open223builder.log` (INFO, rotated).

---

## 2. Big picture

```
__main__.main() → DiagramApplication (QMainWindow)          app/window.py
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
Static data: open223Builder/data/ (223.ttl, Brick.ttl, qudt/, shapes/, JSON) read by core/
IFC import:  .ifc → open223-ifc (ifc/converter.py) → app/dialogs/hvac_import.py → load_from_turtle
```

**Layering:** `app/*` (Qt) → `ifc/*` → `core/*`. `core/` and `ifc/` never import Qt, so validation, export, IFC conversion and catalogs work headless. Inside `app/`: `window` → `panels` / `dialogs` → `scene` / `layout` → `persistence`.

Only the package paths above exist (the `_compat.py` alias layer and the `open223Builder.validation` shim were removed 2026-12-08; `../boptest-knowledge-graphs` generators and the REQ guide were updated).

---

## 3. Repository layout

| Path | Content |
|---|---|
| `open223Builder/__main__.py` | `main()`: logging, `QApplication` + icon + theme, `DiagramApplication`, maximized window, then `autosave.offer_recovery`, else the start window (`dialogs/start_dialog.py`). `main.py` = thin wrapper for checkouts. |
| `pyproject.toml`, `requirements.txt`, `LICENSE` | Package metadata (authors, URLs, classifiers) / plain install / BSD-3-Clause (bundled data keeps its own licence: readme *Third-party data*). |
| `open223Builder/app/` | **Qt code.** `window.py` (main window, menus, toolbar, docks, file actions), `persistence.py` (save/load), `autosave.py` (autosave + crash recovery), `util.py`, `theme.py` (light/dark), `export.py` (SVG/PDF), `live_validation.py`. |
| `app/scene/` | `diagram_scene.py`, `canvas.py` (mouse/keys, drag & drop, copy/paste, context menu), `items/` (one module per item kind, section 4), `commands.py`, `relations.py`, `relation_picker.py`, `sheets.py`, `pages.py`, `proxies.py`, `layers.py`, `canvas_settings.py`, `ifc_link.py`. |
| `app/layout/` | `auto_layout.py` (sensors/actuators placed next to the observed port's / actuated equipment, sheet items → their container; `place_now(origin=…)`), `port_layout.py` (port positions, `visu:portSide` hints), `plan_layout.py` (floor plan for 223 Turtle + .ifc). |
| `app/panels/` | Entity/template browsers, `inspector.py` + `widgets.py` (Inspector forms), `datapoint_tab.py`, `ifc_tab.py`, `validation_panel.py`, `query_panel.py`, `spatial.py`, `points.py`, `datapoints.py`, `bactwin_ui.py`, `view_options.py`. |
| `app/dialogs/` | `add_dialogs.py`, `bulk_datapoints.py`, `bulk_points.py`, `rdf_export_dialog.py`, `preferences.py`, `shapes_ui.py`, `knowledge_ui.py`, `ifc_options_ui.py`, `hvac_import.py`, `start_dialog.py`. |
| `open223Builder/core/` | **No Qt.** `namespaces.py` (all namespaces, `bind_namespaces`, `to_label`, `short_uuid`), `catalog.py`, `media.py`, `qudt.py`, `paths.py`, `brick.py`, `bactwin.py`, `datapoint_presets.py`, `library.py` (symbols, ports, colors), `enumerations.py`, `validation.py`, `rdf_export.py`, `model_io.py`, `motif_templates.py`, `polygon.py`. |
| `open223Builder/ifc/` | **No Qt.** `converter.py` (adapter to open223-ifc), `reference.py` (`IfcReference`, ifcOWL terms), `options.py`, `content.py`. |
| `open223Builder/data/` | `223.ttl` (ASHRAE 223, formerly `223p.ttl`), `Brick.ttl` (1.4.4), `qudt/`, `shapes/conventions_223.ttl`, `bactwin_aggregates.json` (generated), `datapoint_presets.json` (hand-maintained), `icons/`. |
| `tools/` | `sandbox_env.sh` (agent test environment, see section 1), `import_bactwin.py`, `bactwin_brick.py`, `tidy_layout.py`, `import_motif_templates.py` + `motif_sources/`, `import_open223_model.py` (models.open223.info file → loadable TTL: CP links from `s223:cnx`/inverses, connections with > 2 ends split via a `<conn>-junction`, connection medium = outlet CP medium, owner-less properties attached via `actuatedByProperty` / observation location, grid `visu:` positions), `layout_pages.py` (Qt, headless: first layout split into pages Air / Hydronic / Electrical / Lighting via `place_now`), `readme_screenshots.py` (Qt, headless: part 1 `start_*` builds valve → pipe → pump step by step by script (drop, `AddDatapointDialog.select_preset`, `finalize_connection`) and writes `first_steps.ttl`; part 2 `tour_*` opens `examples/boptest/multizone_office_simple_air.ttl`; settings in a temp folder (`QSettings.setPath`), validation = 223P only (`plain_223p_pipeline`); `FIRST_STEPS` / `TOUR` dicts, one function per image). |
| `examples/` | `open223/` (from models.open223.info: G36 A-2 VAV reheat, A-9 multi-zone AHU, `nist-bdg1-1` NIST building 1 on 4 pages; layout partly rough), `boptest/` (223P models of the 4 BOPTEST test cases + MZRH from IFC, named after the test case; copied from `../boptest-knowledge-graphs/<case>/graphs/223_instance*.ttl` – regenerate there, then copy) and `templates/` (`my_templates/` hand-made, `nrel/` generated). All loaded by `test_roundtrip.py`. |
| `tests/` | One `test_<topic>.py` per feature; data in `tests/data/` (`boptest.ttl`, `office_ahu.ttl`, `flg.ttl` = former examples used as fixtures, samples, `knowledge/`). `HG.ifc` (E.ON ERC main building) is git-ignored and not published; IFC tests skip without it. |
| `readme.md` | User-facing tour: *First steps* (valve + datapoint + pump from scratch), then BOPTEST `multizone_office_simple_air` (interior, spaces tree, datapoints, 223P validation, pipeline, SPARQL, export). Showcases 223P's own shapes only. Update it with UI changes; regenerate images with `tools/readme_screenshots.py`. |
| `documentation/` | This guide, `ASHRAE-223-Cheat-Sheet.md` (opened from *Help*), `readme/*.png` + `first_steps.ttl` (README screenshots / Turtle excerpt, generated). The former IFC import, pages and UI layout specs are gone; "IFC import spec F1…F10" in test docstrings are just labels of that spec. |

Related projects: **open223-ifc** `../open223-ifc` (IFC → 223P mapping in its `documentation/TRANSLATION.md`, floor plan layout); **REQ** `../REQ` (room-book requirements, checked via knowledge graphs); **open223-flow** `../open223-flow` (directed flow relations `flow:feeds`, `feedsAir/Water`, `suppliesAir/Water`, `returnsAir/Water`, `exhaustsAir`; one graph `flow.ttl` = vocabulary + rules + checks L1–H3, **referenced in place**, no copy: `validation.FLOW_PATH` in `flow_dir()` = `$OPEN223_FLOW_DIR` or `../open223-flow`; without it there are no `flow:*` inferences and the Knowledge Graphs rows show *Not found*).

---

## 4. Domain model: canvas items ↔ 223P

All items live in `app/scene/items/`; each has `inst_uri` (`bldg:<uuid>`) and `type_uri` (`s223:` class).

| Canvas class | 223P concept | Notes |
|---|---|---|
| `PhysicalSpace` | `s223:PhysicalSpace` | Rectangle or polygon (`outline`); may be hidden (tree only); `ifc_reference`, `quantities`. |
| `ConnectableItem` | `Equipment`, `Junction`, … | SVG symbol, owns ports and properties; interior sheet via `contained_items`; `role` + `extra_roles` (not junctions). |
| `DomainSpace` | `s223:DomainSpace` | Colored by domain; ports on its border. |
| `ConnectionPoint` | `Inlet/Outlet/Bidirectional…` | Relative position, `medium`, `role`/`extra_roles`, `maps_to`, `paired_with`. Drag = connect, Shift+drag = move port. |
| `Connection` | `Connection`, `Pipe`, `Duct`, `Conductor` | Orthogonal/straight; auto route uses one corner (L) when ports are perpendicular, else a Z or detour; every segment draggable (`route_bends`, scene coords). Color by medium / supply-return role. |
| `Property` | `s223:Property` subclasses | Value, unit, QK, aspect (+ `extra_aspects` from files, kept unedited), medium, `enumeration_kind`, Brick class, BACnet reference, `template_ref`. Tag with leader. |
| `SystemItem` / `ZoneItem` | `s223:System` / `s223:Zone` | Dashed frame around members. |

`role` = primary `s223:hasRole` (colours, quick fixes); further roles in `extra_roles` (Inspector *Additional roles*, `widgets.ExtraRolesRow`).

Helpers in `items/base.py`: `resolve_svg` / `resolve_ports`, `Selection`, `call_later`, `push_command_to_scene` (re-exported by `app/util.py`). Moves are recorded in `Canvas._finish_move` as one `MoveItemsCommand`; whoever moves both ends of a connection must shift its bends (`shift_bends`).

---

## 5. Undo/redo

- Every model change is a `Command` (`_execute` / `_undo`); `CompoundCommand` = one undo step.
- `CommandHistory` (shared, `scene.command_history`) notifies listeners and exposes `last_command`; `DiagramApplication._on_history_changed` refreshes routes, trees, pages, layers, dirty flag and schedules validation – except for **layout-only** commands (`commands.layout_only`: moves, rotate, resize, geometry/outline, port and tag moves, `route_bends`/`routing`/`anchor_t` changes) → `_on_layout_changed` (routes, sheets, title; no trees, no validation). New command that only touches `visu:` layout → set `layout_only = True`.
- **Rule:** UI actions that change the model go through `command_history.push(...)`. `ChangeAttributeCommand` covers simple edits.

---

## 6. Save, load, import (`app/persistence.py`)

- **`scene_to_graph(scene, only_items=None)`** emits 223P triples + `visu:` layout (positions, routing, sheets, pages, canvas settings, `visu:knowledgeFile` project rows of the validation pipeline). IFC origin → `ref:hasExternalReference [ a ref:IFCReference … ]` + ifcOWL `rdf:type`. Relations only to exported items.
- **`load_from_turtle(scene, path, remap_uris=True)`** rebuilds in ordered passes (spaces/equipment → containers → sheets → ports → connections → properties → systems/zones). `remap_uris=False` for *Open*. `insert_file()` = one undoable insert.
- **Roles:** all `s223:hasRole` values are saved/loaded (`item_roles` / `split_roles`); on load Role-Supply/Return becomes primary, else the alphabetically first (RDF has no order).
- **Template insertion** (`remap_uris=True`) also gives every `hasExternalReference` node a fresh IRI (no shared point nodes).
- **Autosave** (`app/autosave.py`, setting `files/autosave_minutes`, default 3, 0 = off, *Edit → Preferences…*): unsaved changes → `~/.open223builder/autosave/<session>.ttl` (+ `.json` original path, `.lock` while running). Save / New / Open / normal close discard it; at start-up autosaves with a free lock are offered for recovery (`DiagramApplication.recover_autosave`: opened as modified, keeps the original path).
- **Start window** (`app/dialogs/start_dialog.py`, *File → Start Window…*, at start-up unless QSettings `files/show_start_dialog` is off; skipped when an autosave was recovered): *New Project* · *Open File…*; left a tree *Recently opened* (`files/recent`) + *Examples* = folder structure of `examples/` (`examples_tree`, `templates` collapsed) with small icons; right the selected file: large main-page preview, `owl:Ontology` comment, size/date, pages, element counts, *Open* / *Open Copy* (`DiagramApplication.open_example`: examples open as *Untitled*, not added to recent). `load_preview` renders into a throwaway scene, cached as PNG + JSON in `~/.open223builder/cache/thumbnails/` (key path + mtime + size); icons one per event-loop turn, folders when expanded; files > `MAX_RENDER_BYTES` (3 MB) get a placeholder.
- **Foreign models** (`core/model_io.py`): items without position go to `scene.unplaced_items` (→ *Auto Layout*); `DERIVED_RELATIONS` dropped; **pass-through** keeps every unhandled triple (`MANAGED_PREDICATES` lists the handled ones) and extra `rdf:type`s outside 223P/Brick or unknown to the bundled 223.ttl (`is_extension_class`, e.g. `g36:VAVWithReheat`). Loading needs `isConnectionPointOf` / `connectsAt` (plain `s223:cnx` files: see `tools/import_open223_model.py`).

### 6a. Composition and relations

- 223P relations are model data; composition never uses Qt parenting (only ports/properties are Qt children).
- `relations.py` = all composition queries and commands (`contains`, `encloses`, `hasPhysicalLocation`, `mapsTo`, `pairedConnectionPoint` via `set_pairing_command` – symmetric, candidates = same equipment, inlet↔outlet / bidirectional↔any, compatible medium; cycle checks).
- **Copy/paste** (`Canvas._copy_selected_items` / `_paste_items` / `_paste_relations`): copied equipment brings its interior (equipment drawn on its sheet + their connections, placed on the copy's sheet); contains / encloses / mapsTo / pairing among the copies are recreated; `hasPhysicalLocation` → copied room or else the original room; relations to non-copied containers are not duplicated; datapoints get their own reference node; IFC references are deliberately not copied (a copy is no IFC entity).
- `relation_picker.py` = sensor/actuator/internal-reference relations via *Pick* mode + relation lines. Adding an actuatable datapoint also sets `actuatedByProperty`.
- **Soft references:** relations stay on deleted items (undo needs them); queries only count items in the scene.
- **Interior sheets:** bands at `y = 100000 + slot * 4000` of the one scene; membership by position (`sheet_of`).
- **mapsTo lines** (`sheets.MapsToLink`, view items rebuilt by `scene.sync_maps_to_links`): routed and edited like connections (`RouteEditMixin`, `maps_to_geometry`); the bends live on the inner point (`cp.maps_to_bends`, layout-only, saved sheet-relative as `visu:mapsToRouteBends`); mapping to another port resets them; *Reset Route* / double click = automatic.
- **Before `scene.clear()`** call `clear()` on `SpaceBrowser`, `SheetManager`, `DatapointBrowser` – dangling item refs segfault (see `_clear_canvas`).

### 6b. Datapoints, Brick, BACnet

- A 223P property and its Brick point are **one RDF node** (extra `rdf:type brick:…`, `brick:hasUnit`, one BACnet reference node linked via `s223:` and `ref:hasExternalReference`).
- UI wording: *datapoint* in menus, dialogs and docs, *point* = entry of an imported point list. **Field labels** in the Inspector forms, *Add Datapoint* / *Add Connection Point* and the datapoint list columns name the RDF term they write, as `prefix.term` (`rdf.type`, `rdf.type (Brick)`, `s223.ofMedium`, `qudt.hasUnit`, `s223.hasExternalReference`, …; inverses as `^s223.contains`); Inspector tabs `s223.Property` / `s223.hasProperty (n)`. Layout-only fields (position, rotation, width, tag letter) keep plain names.
- `core/brick.py` (catalog incl. hierarchy `parents` / `children()` / `ancestors()` / `search()`, consistency rules), `core/datapoint_presets.py` + `data/datapoint_presets.json` (types for *Add Datapoint*; new type → append JSON, `test_datapoint_presets` checks it).
- Inspector *Enumeration kind* edits `Property.enumeration_kind` (values `core/enumerations.enumeration_kinds`; enabled for Enumerable/Enumerated 223P classes).
- **Choosing a type / Brick class:** `panels/brick_widgets.py` – shared searchable tree (`add_brick_hierarchy`, `filter_tree`: all search words in name/label, ancestors of hits stay visible greyed, `SearchField` debounced, ↓ jumps into the tree). *Add Datapoint* (`dialogs/add_dialogs.py`) = left type tree (Custom · Suggested for owner · Other types by group · Brick hierarchy) + right 223P/Brick/BACnet fields; click applies the type. Inspector / *Add Datapoint* `BrickClassPicker` = one button with the current class (no dropdown) → `BrickClassDialog` (hierarchy, search, "only consistent with 223P fields", deprecated toggle).
- Docks: *Datapoint List* (`panels/datapoints.py`), Inspector tab *s223.hasProperty (n)* (`panels/datapoint_tab.py`), *Point List* (`panels/points.py`).

### 6c. IFC import (`app/dialogs/hvac_import.py`, Ctrl+I)

- Conversion by **open223-ifc** via `ifc/converter.py`. Mapping and floor plan layout changes belong in open223-ifc, not here. Converter rule: IFC semantics only, never repair data – problems appear in the dialog's *IFC data issues* tab.
- `.ifc` starts a new project; a 223 Turtle file is merged into the current one.
- Options (`ifc/options.py`, `app/dialogs/ifc_options_ui.py`, setting `import/ifc_options`): *Conversion options* (profiles, rules YAML; change → *Re-convert*), *Floor plan layout settings*, *Content* filters (`ifc/content.py`).
- Flow: convert → dialog → content filters → `open223_ifc.plan_layout` → one TTL loaded like *Open* (no undo step) → auto layout for leftovers → `orient_ports`.
- *IFC Metadata* Inspector tab: `app/panels/ifc_tab.py`.

### 6d. BACtwin datapoint templates

- `tools/import_bactwin.py` converts AMEV BACtwin XLSX → `data/bactwin_aggregates.json` (don't edit, rerun).
- `bactwin.match_template` scores existing properties against template datapoints (linked / found / possible / missing).
- UI: dock tab *BACtwin Datapoints* (`panels/bactwin_ui.py`); bulk dialog Ctrl+Shift+B (`dialogs/bulk_datapoints.py`, one `CompoundCommand`).

### 6e. Pages and proxies (`app/scene/pages.py` docstring = file format)

- Page slot k at x = `k · 100 800`; slot 0 = *Main*. One `Canvas(page=…)` tab per page.
- An element has one home item and at most one `ProxyItem` per further page; `proxies.model_item()` maps back.
- Delete removes from the current page; Shift+Delete deletes from the model.

### 6f. RDF export (`core/rdf_export.py`, Ctrl+Shift+X)

`ExportOptions` (setting `export/rdf_options`) → `build_export_graph`: inferences → filters (layout, IFC, Brick) → Brick point links → class hierarchy → ontologies → namespace renames → header → skolemize → Turtle / N-Triples / JSON-LD / RDF/XML. Presets in `PRESETS`.

### 6g. BuildingMOTIF templates

`tools/import_motif_templates.py` converts NREL YAML (`tools/motif_sources/`) via `core/motif_templates.py` into `examples/templates/nrel/*.ttl` + `REPORT.md`. Fix gaps in the migration rules, never in generated files. No runtime BuildingMOTIF dependency.

---

## 7. Ontology support

- `catalog.py` parses `223.ttl`, caches as JSON in `~/.open223builder/cache` (bump `CACHE_FORMAT_VERSION` on structure change). Brick cache: `BRICK_CACHE_VERSION`.
- `media.py`: `MEDIUM_PARENTS`, `media_compatible()`.
- **Updating 223:** replace `223.ttl` (old file names → `pipeline.RENAMED_BUNDLED`, so saved paths keep working), regenerate `MEDIUM_PARENTS`, check `library.py` / `enumerations.py` and the quick-fix regexes (section 8). Brick/QUDT: replace files, caches rebuild.

---

## 8. Validation and knowledge graphs

- **`core/pipeline.py`** (no Qt) – the validation pipeline as a **matrix of files × passes**: every knowledge file (.ttl or folder) is one `KnowledgeFile` row, nothing special-cased; `uses` = {pass: use} with use `checks` (its shapes / rules run; only files with shapes, `has_shapes`), `known:used` / `known:hierarchy` / `known:all` (**knowledge** = background in the pass's *shapes* graph, shape triples always stripped, never checked; *used terms* = triples about the IRIs that the model, data, inferences so far and the pass's checks refer to, one hop further + superclass chain: `used_seed` / `used_terms`), `data` (checked with the model, e.g. a room book); plus label, colour, enabled, `project`, `session_only`. Number of passes = highest pass a row uses (`pass_count`). `default_pipeline()` = `core_pipeline()` (223P checks 1 / hierarchy 2, open223-flow checks 1 / everything 2, Brick + QUDT used terms 1–2) + conventions (checks 2) + REQ vocabulary (everything 1–2) + REQ rules (checks 2, off). Measured 2026-12-11 (6 models): used terms = same findings as complete knowledge, ~800 instead of ~33,500 knowledge triples in pass 1, no slower; knowledge in the shapes graph instead of the data: pass 2 2–8x faster. `load_graph` / `knowledge_of` cache per file (mtime); a QUDT folder = reduced index. `encode_files` / `decode_files` (JSON rows `{"path", "uses": {"1": "checks"}, …}`, converts the intermediate run/known/data/mode rows), `upgrade_pipeline` (`PIPELINE_VERSION` 3: defaults get the measured uses), `from_legacy`, `missing_defaults`, `ProjectPipeline` + `effective_pipeline`. **Pass settings** `PassSetting(name, enabled)` per pass (`pass_title` = "Pass 2 · REQ", `encode_passes` / `decode_passes`, `effective_passes`): a pass that is off is skipped completely.
- **`core/validation.py`** – `S223Validator(files=…, passes=…)` (or the old keywords: `extra_shapes` = checks 2, `ontologies` = knowledge everything 1–2, `instances` = data 1–2 on top of `core_pipeline()`), `set_files(files, passes)`, `pass_on(n)` (off passes: `PassStats.skipped = "turned off"`, not in `running_labels` / `source_colors`). Per pass a cached `_PassBundle` (`_bundle`: merged checks, blank-node shapes renamed by `_named_shapes` so `sh:sourceShape` → row label; static knowledge; data rows; sources of the used-terms rows); `_prepared_for` prepares checks + knowledge + used-terms extracts and **re-prepares only when the used-terms seeds change** (new unit / class), a broken checks file is left out (Warning). `_run` validates each pass in place with `graph_mode="union"` (focus nodes from the data, evaluation on data ∪ shapes – how knowledge is seen) on **model + inferences of earlier passes + its data rows**; only the new triples go on (collected in `inferred` per pass; the model is copied once, `strip_layout`). **No triples are inferred in Python.** `validate_and_reason` / `reason` = model + inferences + data + knowledge of all passes; `inferred_triples` = inferences of all passes; `_class_hierarchy` = hierarchy of knowledge rows (export). Unknown QUDT units: one Warning (`_unknown_qudt_findings`). **Pass statistics:** `describe_passes(files)` = plan, `last_passes` = numbers of the last run (`PassStats`: data / known counts, seconds, `prepare_seconds`, inferred, findings), `format_pass` (CLI).
- **Slow 223P checks switchable** (`validation.OPTIONAL_CHECKS`: `medium` = the 4 hasMedium SPARQL property shapes of `s223:Concept`, `closed_world_223`, `closed_world_qudt`): `S223Validator(skipped_checks=…)` / `set_skipped_checks`; `_set_checks` adds `sh:deactivated true` to the merged copy (`deactivate_checks`, file cache untouched), part of the bundle key → re-prepared (~0.3 s). Measured 2026-12-11: ~55 % of the 223P engine time (nist-bdg1-1 2.2 → 0.96 s, same findings). UI: *Validation Settings* checkboxes, QSettings `validation/skipped_checks`; CLI `--skip-check`. Rules / inference cost almost nothing (~0.01 s); Python around pyshifty ~10 %.
- **File dates:** `pipeline.mtime` reuses results for `MTIME_TTL` s (0 = off, default for CLI / tests; the app sets 5 s – the QUDT folder alone costs ~0.1 s per look-up, 3–4 per run); `forget_mtimes()` on F5, `clear_caches()` (Knowledge Graphs *Reload*) clears it too.
- **Settings:** app rows in QSettings `validation/pipeline` (`knowledge_ui.load_pipeline` / `save_pipeline`), pass names / on-off in `validation/pipeline_passes` (`load_passes` / `save_passes`); settings before 2026-12-11 (`validation/shapes_paths`, `ontology_paths`, `builtin_off`) migrated once by `pipeline.from_legacy`; saved rows of an older `validation/pipeline_version` converted by `pipeline.upgrade_pipeline` (3 = matrix); `validation/pipeline_offered` = default rows already offered. Moved bundled files are mapped to `data/` (`relocate_bundled`). Project rows: `visu:knowledgeFile` (JSON row) + `visu:pipelineOverride` on `visu:canvas` (`scene.project_pipeline`, undoable via `ChangeAttributeCommand`); older `visu:instanceFile` = data in passes 1–2. `<model>.shapes.ttl` next to an opened model = session row, checks in pass 2 (`model_shapes_for`).
- **QUDT:** one default row, knowledge *used terms* in passes 1–2 (a few hundred of ~14k triples). Brick's own shapes refer to the quantity kinds they check, so with Brick as checks the used terms cover them (no separate QUDT row needed).
- **Units missing from QUDT** (`qudt.unknown_terms`): one 223P *Warning* per use (constraint `UnknownQUDTTerm`) instead of the sh:class / dimension violations, which are dropped for that value.
- **CLI:** `python -m open223Builder.core.validation MODEL… [--pipeline P.json] [--shapes] [--conventions] [--brick] [--ontology] [--instances] [--req] [--main-shapes] [--without flow_rules|flow_vocab|brick|qudt …] [--skip-check medium|closed_world_223|closed_world_qudt …] [--no-223p] [--report OUT] [--reasoned OUT] [--quiet]`; `--pipeline` = one JSON row per line (`encode_files` format); prints one line per pass unless `--quiet`; exit 1 on violations. `--req` uses `$REQ_DIR` or `../REQ`.
- Shape design rule: follow `flow:feeds+` (or `flow:suppliesAir+` etc.), never `s223:connected+` (cycles exhaust memory). From a single fixed start node, plain 223P `s223:connectedTo*` is fine and keeps containers (VAV box, not its inner damper) on the path – used by `AhuSuppliesTerminalShape` (first step through an air outlet of the AHU; an AHU that feeds an indoor DomainSpace along `flow:feeds+` without a terminal also passes, since 223P requires no terminal units). Class tests as `FILTER (EXISTS { ?e a/rdfs:subClassOf* s223:X } || …)` on a bound `?e` – never `a/rdfs:subClassOf* ?c` + `FILTER IN` or class tests inside `UNION` (pyshifty evaluates them over the whole graph per focus node; REQ: 30 s → 1 s for 100 rooms).
- **Live validation** (`app/live_validation.py`): graph built on the GUI thread, SHACL in a worker thread, 700 ms debounce.
- **Knowledge Graphs window** (`dialogs/knowledge_ui.py`, Ctrl+Shift+F5): **matrix** `_Matrix` – rows = files (enabled checkbox + editable label, *Saved in* App / Project / Session, colour, status: shapes / rules / classes / triples, path), one column per pass; each cell a combo: – · *Checks* (greyed out without shapes) · *Knowledge: used terms / hierarchy / everything* · *Data*, coloured by use (checks in the file's colour). Above the table one checkbox per pass (on / off); header = "Pass n · name" (double-click or header menu *Rename…*, *Turn Off / On*) + last run (time · inferred · findings; tooltip `format_pass` + knowledge counts; "files changed" / "no checks"); cell tooltip = what the last run loaded ("312 of 13,649 triples"). *+ Pass* (knowledge / data copied from the last pass), header menu *Remove / Move Left / Right*, cell menu *Use Like Pass n in All Passes*, *Add Files… / Add Folder… / Remove / Up / Down* (row order, display only) */ Colour… / Change Path…* (also row menu + double-click on the path; keeps uses, default label follows) */ Reset to Default / Show in Explorer* (`SHOW_IN_FOLDER`; missing file → nearest existing folder); only the name column is edited inline (`_NameOnlyDelegate`), checkbox *Project-specific pipeline*. New file (`new_row`): shapes → checks in the last pass, classes (`looks_like_ontology`) → knowledge used terms in every pass, else data in every pass. `values()` = `{'files', 'passes', 'project_override', 'validate_now'}`; the window splits app rows / pass settings (QSettings `validation/pipeline`, `validation/pipeline_passes`) and project rows (model; pass settings only with *Project-specific pipeline*, `visu:pipelinePass`). `shapes_ui.py` = only the *Validation Settings* dialog.
- **UI:** canvas badges (223P red/orange, other files in their color; built by `MainWindow._refresh_validation_markers`, which follows the panel's *Show violations / Show warnings* boxes), `ValidationPanel` with quick fixes (`quick_fixes_for`, regexes `_ROLE_RE`, `_CP_RE`); columns sortable by header click (`_FindingRow`: severity by rank, others by text; kept across runs); multi-select + clipboard copy (`copy_to_clipboard`: selected or all shown rows as TSV; Ctrl+C in the list is taken via `eventFilter` so the canvas *Copy* doesn't fire).
- **Saving reports:** panel button *Save Report…* / *Validate → Save Validation Report…* → `ValidationPanel.save_report` → `core.validation.write_findings` (all findings of the last run, filters ignored; format by extension: `.ttl` = `sh:ValidationReport` via `findings_report`, `.csv`, `.md`). CLI equivalent: `--report`.
- **Reasoned graph:** `validate_and_reason` returns the inferred graph; `QueryPanel` (Ctrl+Shift+Q) runs SPARQL in its own thread; prefix `flow:` predeclared, *Examples…* include open223-flow path queries (AHU → terminals, terminal → rooms, water supply → coils).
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
5. Lambdas with bound defaults connected to `triggered` / `clicked` need `_=False` first (`lambda _=False, x=x: …`), else `checked` lands in `x`. Set combo values in form refreshes with `blockSignals`.

**Themes** – UI follows `app/theme.py`; drawing paper stays white. Never hard-code dark text on default backgrounds; when setting a light background also set the text color.

**Display layers** (`layers.py`) – never use `setVisible` for filtering (`isVisible()` = hidden space, saved). Filtered items get opacity 0; use `layers.shown(item)`.

**Performance** – all canvases share one scene. Overlays query only the exposed area; no `find_by_uri` loops while painting; drags re-route only attached connections; `Connection.refresh_path` skips unchanged routes. Tests: `test_edit_performance.py`.

**Namespaces** – every namespace (`S223`, `VISU`, `BLDG`, `QUDT*`, `BRICK`, `REF`, `BACNET`, `IFCOWL`, `BACTWIN`, `FLOW`, `DCTERMS`) lives in `core/namespaces.py`; import from there, never redefine. Saved-file prefixes: `PREFIXES` / `bind_namespaces(g)`; UI label abbreviations: `bindings` (`to_label`). `VISU` is a `DefinedNamespace` – new layout predicates go into it. `BLDG`, `VISU`, `BACTWIN` (`http://example.org/...`) are placeholders; changing them needs `replace_namespace`.

**Conventions**

- Model changes go through commands (section 5).
- New persistent attributes need code in `scene_to_graph`, `load_from_turtle`, copy/paste (`Canvas._copy_selected_items` / `_paste_items`) and, for 223P predicates, `model_io.MANAGED_PREDICATES`.
- Add/extend `tests/test_<topic>.py` per feature; `test_roundtrip.py` must stay green.

**Adding an equipment symbol** – SVG string in `library.svg_library` (key `S223.<Class>`; white fill, black 1 px stroke, 25 px grid, flow left → right); ports in `port_library` only if 223P-derived ports don't fit. Subclasses inherit; the entity tree picks it up.

**Known rough edges**

- `_on_history_changed` still refreshes the whole model for every model change (only layout-only commands are cheap).
- `canvas.py` (~1600 lines), `window.py` (~1900), `persistence.py` (~1300) are large (kept on purpose).
- The primary role chosen by hand is not stored separately (may swap with an extra role after reload); quick fix *Set role* replaces the primary role. Pairing is not drawn on the canvas.
- Brick shapes (`Brick.ttl` as further shapes) are untested for speed on large models.
- Polygon rooms: layout uses the bounding box; no holes.
- Legacy formats are no longer read (removed 2026-12-08): `validation/shapes_path`, `"1|path"` source entries, literal `hasInternalReference` (dropped), property `s223:hasMedium` (only `ofMedium`), `visu:routeMid`. Still kept because foreign models need them: sheet placement without `visu:onSheet`, orientation guess without `visu:routeSource`. Remaining old-file shims: plain-string external references (`brick.legacy_to_bacnet`), `s223:s223.Aspect-X` repair.

---

## 10. Recent changes

Newest first, last ~10 entries only. Older history: git.

| Date | Change |
|---|---|
| 2026-12-17 | **Bug fixes from a code review:** selecting a connection no longer pushes medium/type commands (`ConnectionProperties.update_single_connection` blocks combo signals); validation quick fixes take `_=False` first (QAction passed `checked` as role/domain/port); `CommandHistory.state()` = serial number given on push instead of `id()` (a reused address could make unsaved changes look saved); recovered autosave is written again at once (`recover_autosave`; the orphan is deleted right after); copy/paste keeps `DomainSpace.domain` and the `PhysicalSpace` subclass; *Auto Layout* / floor plan layout reset `route_bends` of moved items' connections; Delete with a mapsTo line selected also removes the equipment's interior. |
| 2026-12-17 | **`223p.ttl` → `223.ttl`** (standard no longer proposed): saved pipeline rows / `visu:knowledgeFile` with the old name are mapped by `pipeline.RENAMED_BUNDLED` in `relocate_bundled`; `decode_files` drops duplicate rows of one file. open223-acd `ontologies.py` search path updated. |
| 2026-12-17 | **Start window** at start-up / *File → Start Window…*: new project, open, tree of recent files + `examples/` folders with small icons, large preview + model info of the selection (`dialogs/start_dialog.py`, `window.open_example`, setting `files/show_start_dialog`). |
| 2026-12-17 | **Knowledge Graphs: Change Path…** (button, row menu, double-click on the path; `_Matrix.change_path`); *Show in Explorer* also for missing files (nearest existing folder, `existing_folder`); inline editing limited to the name column. |
| 2026-12-17 | **Quiet template thumbnails:** `panels/template_thumbnail.py` silenced only stdout, so after the switch to loggers every template data issue (Junction roles, properties on systems) was logged at start-up; now `logging.disable(ERROR)` around the preview load (`_quiet_loading`). Inserting a template still reports them. |
| 2026-12-17 | **Publication prep:** `LICENSE` (BSD-3-Clause), pyproject authors/URLs/classifiers, readme *Licence and attribution* + *Third-party data*; `examples/boptest/` (5 BOPTEST 223P models); `tests/data/HG.ifc` untracked + git-ignored (IFC tests: `$OPEN223_TEST_IFC`); old screenshots removed. Fixes found by the full run: several `s223:hasAspect` per property kept (`extra_aspects`), empty reference nodes keep their link, property anchor on a route corner stable across save/load (`snap_on_polyline`), a broken knowledge file warns once (not per pass), Inspector label/comment ignore deleted items. Whole suite green (462 tests, 50 skipped). |
| 2026-12-17 | **Editable mapsTo routes** on interior sheets: `MapsToLink` uses `RouteEditMixin` (segment handles, double click / *Reset Route* = automatic, also in the mapsTo context menu); bends in `ConnectionPoint.maps_to_bends` (`ChangeAttributeCommand.LAYOUT_ATTRIBUTES`), saved as `visu:mapsToRouteBends`, shifted on copy/paste. Test: `test_ports.test_maps_to_route_is_editable_saved_and_undoable`. |
| 2026-12-17 | **ifcopenshell no direct dependency:** removed from `requirements.txt` and extra `[ifc]` (comes with open223-ifc); new extra `[test]`; `reference.ifcopenshell_available()` moved into `test_ifc_hvac.py` (`IFC_TOOLS`, also checks open223_ifc). |
| 2026-12-17 | **Field labels = RDF terms** (`widgets.py`, `inspector.py`, `add_dialogs.py`, `datapoints.py` / `datapoint_tab.py` columns): e.g. Medium → `s223.ofMedium`, `rdfs.type` → `rdf.type` (fix), contained in → `^s223.contains`; tabs `s223.Property` / `s223.hasProperty (n)`. `test_datapoint_tab` adjusted. |
| 2026-12-17 | **Brick class without dropdown:** `BrickClassPicker` (Inspector, *Add Datapoint*) is now a button showing the current class that opens `BrickClassDialog`; combo + "all" checkbox removed (the dialog has *Only consistent* / *Deprecated*). |
| 2026-12-17 | **Automation tab removed** (moved to the open223-acd workbench): deleted `open223Builder/acd/`, `app/panels/automation_panel.py` + `automation_results.py`, `app/dialogs/template_editor.py` + `template_widgets.py` + `archive/`, `core/template_model.py`, `term_input.py`, `vocabulary.py`, tests `test_acd_panel`, `test_template_editor`, `test_template_graph_archive`; *Automation* menu + dock gone (`DOCK_STATE_VERSION` 3), extra `[acd]` and the open223-acd part of `sandbox_env.sh` removed. Kept: Brick catalog / picker, conventions A1–A5 + point-class shapes. |
