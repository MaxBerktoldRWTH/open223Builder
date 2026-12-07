"""Old import paths (before the 2026-12 restructuring) -> new modules.

Installed by ``open223Builder/__init__.py``. ``import open223Builder.app.items`` or
``from open223Builder.ontology import brick`` still work: the old name is bound to the
*same module object* as the new one (so ``mock.patch.object`` and module state behave as
before). New code must use the new paths; delete this file once no external script
(e.g. ../boptest-knowledge-graphs/generators) uses the old ones.
``open223Builder/validation.py`` is a real file so that ``python -m open223Builder.validation``
keeps working.
"""
import importlib
import importlib.abc
import importlib.util
import sys

_PKG = __name__.rpartition(".")[0]

#: old module (relative to the package) -> new module
MOVED_MODULES = {
    "app.auto_layout": "app.layout.auto_layout",
    "app.bactwin_ui": "app.panels.bactwin_ui",
    "app.brick_widgets": "app.panels.brick_widgets",
    "app.bulk_datapoints": "app.dialogs.bulk_datapoints",
    "app.bulk_points": "app.dialogs.bulk_points",
    "app.canvas_settings": "app.scene.canvas_settings",
    "app.commands": "app.scene.commands",
    "app.datapoint_tab": "app.panels.datapoint_tab",
    "app.datapoints": "app.panels.datapoints",
    "app.hvac_import": "app.dialogs.hvac_import",
    "app.ifc_link": "app.scene.ifc_link",
    "app.ifc_options": "ifc.options",
    "app.ifc_options_ui": "app.dialogs.ifc_options_ui",
    "app.ifc_tab": "app.panels.ifc_tab",
    "app.import_content": "ifc.content",
    "app.items": "app.scene.items",
    "app.knowledge_ui": "app.dialogs.knowledge_ui",
    "app.layers": "app.scene.layers",
    "app.model_io": "core.model_io",
    "app.pages": "app.scene.pages",
    "app.plan_layout": "app.layout.plan_layout",
    "app.points": "app.panels.points",
    "app.port_layout": "app.layout.port_layout",
    "app.preferences": "app.dialogs.preferences",
    "app.proxies": "app.scene.proxies",
    "app.query_panel": "app.panels.query_panel",
    "app.rdf_export_dialog": "app.dialogs.rdf_export_dialog",
    "app.relation_picker": "app.scene.relation_picker",
    "app.relations": "app.scene.relations",
    "app.shapes_ui": "app.dialogs.shapes_ui",
    "app.sheets": "app.scene.sheets",
    "app.spatial": "app.panels.spatial",
    "app.templates": "app.panels.templates",
    "app.view_options": "app.panels.view_options",
    "app.widgets": "app.panels.widgets",
    "enumerations": "core.enumerations",
    "library": "core.library",
    "ontology.bactwin": "core.bactwin",
    "ontology.brick": "core.brick",
    "ontology.catalog": "core.catalog",
    "ontology.datapoint_presets": "core.datapoint_presets",
    "ontology.ifc": "ifc.reference",
    "ontology.ifc_converter": "ifc.converter",
    "ontology.media": "core.media",
    "ontology.motif_templates": "core.motif_templates",
    "ontology.namespaces": "core.namespaces",
    "ontology.polygon": "core.polygon",
    "ontology.qudt": "core.qudt",
    "rdf_export": "core.rdf_export",
}

#: old package -> new package
MOVED_PACKAGES = {
    "ontology": "core",
}

_ALIASES = {f"{_PKG}.{k}": f"{_PKG}.{v}" for k, v in {**MOVED_PACKAGES, **MOVED_MODULES}.items()}


class _AliasLoader(importlib.abc.Loader):
    def __init__(self, target):
        self.target = target

    def create_module(self, spec):
        return importlib.import_module(self.target)

    def exec_module(self, module):
        pass  # already executed under its new name


class _AliasFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        new = _ALIASES.get(fullname)
        if new is None:
            return None
        return importlib.util.spec_from_loader(fullname, _AliasLoader(new))


def install():
    if not any(isinstance(f, _AliasFinder) for f in sys.meta_path):
        sys.meta_path.insert(0, _AliasFinder())
