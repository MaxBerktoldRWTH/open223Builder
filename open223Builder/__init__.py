"""open223 Builder: ASHRAE 223P diagram editor.

Packages: ``core`` (no Qt: 223P/Brick/QUDT knowledge, validation, export),
``ifc`` (no Qt: IFC import via open223-ifc), ``app`` (PySide6 GUI), ``data`` (bundled files).
See documentation/DEVELOPER_GUIDE.md.
"""
from open223Builder import _compat

_compat.install()  # old import paths (open223Builder.ontology.*, app.items, ...)
