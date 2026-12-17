"""
IFC -> 223P conversion for *File → Import IFC…*, delegated to the external package **open223-ifc**
(`open223_ifc`, from PyPI: `pip install open223Builder[ifc]` or `pip install open223-ifc`). No Qt.
To develop both packages together, install the sibling checkout instead: `pip install -e ../open223-ifc`.

`convert` returns the graph form the builder loads (IRIs `bldg:<GlobalId>[_suffix]`, IFC references,
ifcOWL terms, no layout) and an `open223_ifc.ConversionReport` (`summary()`, `warnings`, `issues`).
`plan_layout` + `read_plan` give the tool's floor plan layout (`visu:` graph) used by the IFC import.
Errors of the package are re-raised as `ontology.ifc.IfcImportError`.
"""
import os
from typing import List, Optional, Sequence, Tuple

from rdflib import Graph

from open223Builder.ifc.reference import IfcImportError
from open223Builder.core.namespaces import BLDG


def _package():
    """Import the installed `open223_ifc` package."""
    try:
        import open223_ifc
        return open223_ifc
    except ImportError as e:
        missing = getattr(e, "name", None)
        if missing and missing.split(".")[0] != "open223_ifc":     # installed, but a dependency is missing
            raise IfcImportError(f"open223-ifc could not be loaded: {e}") from e
        raise IfcImportError("The IFC import needs the package 'open223-ifc' "
                             "(pip install open223-ifc, or pip install open223Builder[ifc]).") from e


def available() -> bool:
    try:
        _package()
        return True
    except IfcImportError:
        return False


def convert(path: str, profiles: Optional[Sequence[str]] = None,
            ontology: Optional[str] = None) -> Tuple[Graph, object]:
    """IFC4 / IFC4X3 file -> (223P graph, open223_ifc.ConversionReport). Raises IfcImportError.
    profiles: rules profile names / YAML paths applied to the base rules (None = package default,
    [] = base rules only); ontology: 223P .ttl to check the rules against (None = packaged)."""
    pkg = _package()
    kwargs = {"base_iri": str(BLDG)}
    if profiles is not None:
        kwargs["profiles"] = list(profiles)
    if ontology:
        if not os.path.isfile(ontology):
            raise IfcImportError(f"223P ontology file not found: {ontology}")
        kwargs["vocabulary"] = ontology
    try:
        return pkg.convert(path, **kwargs)
    except pkg.IfcImportError as e:
        raise IfcImportError(str(e)) from e
    except (OSError, ValueError) as e:      # e.g. unreadable ontology / rules file
        raise IfcImportError(str(e)) from e


def available_profiles() -> List[str]:
    """Names of the rules profiles packaged with open223-ifc ([] without the package)."""
    try:
        return list(_package().available_profiles())
    except IfcImportError:
        return []


def default_profiles() -> List[str]:
    """Profiles open223-ifc applies when none are given."""
    try:
        return list(_package().DEFAULT_PROFILES)
    except IfcImportError:
        return []


def check_layout_options(**options) -> None:
    """Raise ValueError if open223-ifc rejects the layout settings (same keys as plan_layout)."""
    pkg = _package()
    try:
        pkg.load_layout_options(None, **options)
    except TypeError as e:
        raise ValueError(str(e)) from e


def plan_layout(graph: Graph, report, plan, **options):
    """(visu: layout graph, open223_ifc LayoutReport) for a converted (and possibly filtered) graph:
    pages per storey, room footprints, equipment boxes, `visu:portSide`, routes along the IFC runs.
    options: open223_ifc.LayoutOptions fields – grid, snap, collision, spacing, search_radius, on_no_spot,
    scale, page_size, boxes, box_scale, networks, route_runs (see open223_ifc.layout.plan_layout)."""
    pkg = _package()
    return pkg.plan_layout(graph, report, plan, **options)


def read_plan(path: str):
    """Floor plan data (`open223_ifc.plan.PlanModel`) for app/layout/plan_layout.py."""
    _package()
    from open223_ifc.plan import read_plan as _read_plan
    try:
        return _read_plan(path)
    except ImportError as e:
        raise IfcImportError("The floor plan layout needs the Python package 'ifcopenshell'.") from e
