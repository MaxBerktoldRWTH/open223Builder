"""
Options of the IFC import (*File → Import IFC…*) that are handed to open223-ifc. No Qt.

Two groups of open223-ifc options, applied at different moments (plus `content`, app/import_content.ContentOptions: what kinds
of content are taken, applied to the selected graph before the layout, no re-conversion):

* **conversion** (`profiles`, `rules_files`, `ontology`) – used by `open223_ifc.convert`, i.e. *before*
  the preview; changing them needs a re-conversion (`conversion_key`).
* **layout** (`layout` dict = `open223_ifc.LayoutOptions` fields, plus `separate_networks`,
  `route_runs`) – used by `open223_ifc.plan_layout` after the preview (.ifc + floor plan only).
  The grid is never stored: it always comes from the canvas (`hvac_import.tool_layout_graph`).

The options are remembered as JSON in the QSettings key `SETTINGS_KEY` (`to_json` / `from_json`)
and can be exchanged with the open223-ifc CLI as a layout settings YAML (`load_layout_yaml`,
`save_layout_yaml`, same keys as `--layout-config`).
"""
import json
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from open223Builder.app.import_content import ContentOptions

SETTINGS_KEY = "import/ifc_options"

NO_SPOT_MODES = ("skip", "overlap", "park")

# open223_ifc.LayoutOptions fields the dialog offers (grid / networks / route_runs are handled apart)
LAYOUT_DEFAULTS: Dict[str, object] = {
    "snap": True,
    "collision": True,
    "spacing": None,          # px; None = grid / 4
    "search_radius": 30,      # grid steps
    "on_no_spot": "skip",
    "scale": None,            # px per metre; None = from page_size
    "page_size": None,        # px of the longer plan side; None = ~4000
    "box_scale": 1.0,
    "boxes": None,            # YAML with symbol sizes, merged over open223-ifc data/layout_boxes.yaml
}
_BOOL = ("snap", "collision")
_FLOAT = ("spacing", "scale", "page_size", "box_scale")


def _clean_layout(data) -> Dict[str, object]:
    """Known layout keys with sane types; anything unusable falls back to the default."""
    out = dict(LAYOUT_DEFAULTS)
    if not isinstance(data, dict):
        return out
    for key, value in data.items():
        if key not in out:
            continue
        try:
            if value is None:
                out[key] = LAYOUT_DEFAULTS[key]
            elif key in _BOOL:
                out[key] = bool(value)
            elif key in _FLOAT:
                out[key] = float(value)
            elif key == "search_radius":
                out[key] = int(value)
            elif key == "on_no_spot":
                out[key] = value if value in NO_SPOT_MODES else "skip"
            elif key == "boxes":
                out[key] = str(value) or None
        except (TypeError, ValueError):
            pass
    return out


@dataclass
class IfcImportOptions:
    profiles: Optional[List[str]] = None          # packaged profile names; None = open223-ifc default
    rules_files: List[str] = field(default_factory=list)   # own rules YAML files, applied after the profiles
    ontology: str = ""                            # 223P .ttl to check the rules against; "" = packaged
    layout: Dict[str, object] = field(default_factory=lambda: dict(LAYOUT_DEFAULTS))
    separate_networks: bool = False
    route_runs: bool = True
    content: ContentOptions = field(default_factory=ContentOptions)   # app/import_content.py (no re-conversion)

    # --- conversion ---
    def profile_list(self, defaults: Sequence[str] = ()) -> List[str]:
        """Profiles + rules files in the order open223-ifc applies them."""
        names = list(defaults) if self.profiles is None else list(self.profiles)
        return names + [p for p in self.rules_files if p]

    def conversion_key(self, defaults: Sequence[str] = ()) -> Tuple:
        """Equal keys = same conversion result (no re-conversion needed)."""
        return tuple(self.profile_list(defaults)), self.ontology or ""

    def convert_args(self, defaults: Sequence[str] = ()) -> dict:
        """Keyword arguments for ontology.ifc_converter.convert."""
        return {"profiles": self.profile_list(defaults), "ontology": self.ontology or None}

    def conversion_summary(self, defaults: Sequence[str] = ()) -> str:
        names = [os.path.basename(p) for p in self.profile_list(defaults)]
        text = "rules: base" + (" + " + " + ".join(names) if names else " only")
        if self.ontology:
            text += f"; 223P: {os.path.basename(self.ontology)}"
        return text

    # --- layout ---
    def layout_overrides(self) -> dict:
        """Keyword arguments for open223_ifc.plan_layout (None = open223-ifc default)."""
        values = _clean_layout(self.layout)
        values["networks"] = bool(self.separate_networks)
        values["route_runs"] = bool(self.route_runs)
        return values

    def layout_summary(self) -> str:
        pages = (["air / hydraulics separated"] if self.separate_networks else []) + \
            ([] if self.route_runs else ["routes not along IFC runs"])
        changed = [k for k, v in _clean_layout(self.layout).items() if v != LAYOUT_DEFAULTS[k]]
        parts = pages + (["changed: " + ", ".join(k.replace("_", " ") for k in changed)] if changed else [])
        return "; ".join(parts) if parts else "defaults"

    # --- persistence ---
    def to_dict(self) -> dict:
        return {"profiles": self.profiles, "rules_files": list(self.rules_files), "ontology": self.ontology,
                "layout": _clean_layout(self.layout), "separate_networks": self.separate_networks,
                "route_runs": self.route_runs, "content": self.content.to_dict()}

    def to_json(self) -> str:
        return json.dumps(self.to_dict())

    @classmethod
    def from_dict(cls, data) -> "IfcImportOptions":
        data = data if isinstance(data, dict) else {}
        profiles = data.get("profiles")
        if profiles is not None:
            profiles = [str(p) for p in profiles] if isinstance(profiles, list) else None
        files = data.get("rules_files")
        files = [str(p) for p in files if p] if isinstance(files, list) else []
        return cls(profiles=profiles, rules_files=files, ontology=str(data.get("ontology") or ""),
                   layout=_clean_layout(data.get("layout")),
                   separate_networks=bool(data.get("separate_networks", False)),
                   route_runs=bool(data.get("route_runs", True)),
                   content=ContentOptions.from_dict(data.get("content")))

    @classmethod
    def from_json(cls, text) -> "IfcImportOptions":
        try:
            return cls.from_dict(json.loads(text)) if text else cls()
        except (TypeError, ValueError):
            return cls()


# --- QSettings ---

def load_options(settings) -> IfcImportOptions:
    try:
        return IfcImportOptions.from_json(settings.value(SETTINGS_KEY, ""))
    except Exception:       # broken settings must never block the import
        return IfcImportOptions()


def save_options(settings, options: IfcImportOptions) -> None:
    settings.setValue(SETTINGS_KEY, options.to_json())


# --- layout settings YAML (open223-ifc --layout-config) ---

def load_layout_yaml(path: str) -> dict:
    """Layout settings file -> {"layout": {...}, "separate_networks"?, "route_runs"?, "ignored": [...]}.
    `grid` is ignored (the canvas grid is used); unknown keys are an error (like open223-ifc)."""
    import yaml
    with open(path, encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{os.path.basename(path)}: layout settings must be a mapping")
    unknown = sorted(set(data) - set(LAYOUT_DEFAULTS) - {"grid", "networks", "route_runs"})
    if unknown:
        raise ValueError(f"unknown layout setting(s): {', '.join(unknown)}")
    boxes = data.get("boxes")
    if isinstance(boxes, str) and boxes and not os.path.isabs(boxes):
        data["boxes"] = os.path.join(os.path.dirname(os.path.abspath(path)), boxes)
    layout = dict(LAYOUT_DEFAULTS)
    layout.update(_clean_layout({k: v for k, v in data.items() if k in LAYOUT_DEFAULTS}))
    out = {"layout": layout, "ignored": ["grid"] if "grid" in data else []}
    if "networks" in data:
        out["separate_networks"] = bool(data["networks"])
    if "route_runs" in data:
        out["route_runs"] = bool(data["route_runs"])
    return out


def save_layout_yaml(path: str, options: IfcImportOptions, grid: Optional[float] = None) -> None:
    """Write the layout settings in the open223-ifc --layout-config format (None values omitted)."""
    import yaml
    data = {}
    if grid:
        data["grid"] = float(grid)
    data.update({k: v for k, v in options.layout_overrides().items() if v is not None})
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("# open223-ifc layout settings (written by open223 Builder)\n")
        yaml.safe_dump(data, fh, sort_keys=False, allow_unicode=True)
