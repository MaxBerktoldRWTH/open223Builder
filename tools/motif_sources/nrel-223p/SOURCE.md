# NREL 223P templates (vendored)

Copied from BuildingMOTIF (content unchanged; trailing whitespace may differ), `libraries/ashrae/223p/nrel-templates/` (branch `develop`,
last change: commit `64f58b7`, 2024-09-03, "Update NREL 223P Templates (#343)").

- Source: https://github.com/NREL/BuildingMOTIF
- License: BSD-3-Clause, Copyright (c) Alliance for Sustainable Energy, LLC (NREL) and contributors.
- Format: BuildingMOTIF YAML templates (see https://buildingmotif.readthedocs.io/en/latest/explanations/templates.html).

These files are the input of `tools/import_motif_templates.py`, which inlines, evaluates and migrates
them to the bundled 223P and writes builder templates. Do not edit them; fixes belong in the
migration rules of `open223Builder/core/motif_templates.py`.
