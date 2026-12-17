"""
Validation pipeline (no Qt): a matrix of knowledge files × passes. Every file is one row (`KnowledgeFile`), nothing
is special-cased – 223P, open223-flow, Brick, QUDT, REQ, the conventions and the user's own files are rows alike.
Each row says, per pass, what the file does there (`KnowledgeFile.uses`, {pass: use}):

* **checks**            – its shapes and rules run in that pass (only files with shapes, `has_shapes`),
* **knowledge (used terms / hierarchy / everything)** – background knowledge in the pass's SHAPES graph: classes,
  vocabularies, units. Known to sh:class, targets and `rdfs:subClassOf*` in SPARQL (pyshifty graph_mode "union":
  focus nodes from the data, evaluation on data ∪ shapes), never validated, never a focus node. Shape triples are
  always stripped, so knowledge never runs. *used terms* = the triples about the terms (IRIs) that the model, the
  data, the inferences so far and the pass's checks refer to (one hop further, e.g. unit -> quantity kind) + the
  superclass / superproperty chain; *hierarchy* = rdfs:subClassOf / subPropertyOf only; *everything* = all but
  shapes,
* **data**              – instance data checked together with the model (e.g. a room book),
* nothing ("").

Pass n validates model + the triples the passes before n inferred + its data rows, with the shapes of its checks
rows + its knowledge. Only model + inferences go on to the next pass. The number of passes is the highest pass a
row uses. A path may be a folder of .ttl files; a QUDT folder (data/qudt) is read as the reduced, disk-cached QUDT
index (core/qudt.py).

Measured 2026-12-11 (6 models, Brick on / off): knowledge "used terms" for Brick + QUDT gives the same findings and
inferences as loading them completely, ~800 instead of ~33,500 knowledge triples in pass 1, and is as fast as the
previous setup (nist-bdg1-1 pass 1 3.24 s; "everything" 5.25 s). Knowledge in the shapes graph instead of the data:
same findings, pass 2 2–8x faster, Brick no longer infers ~670 triples about its own classes.

`default_pipeline()` = `core_pipeline()` (223P checks 1 / hierarchy 2, open223-flow checks 1 / everything 2, Brick
and QUDT used terms 1–2) + conventions (checks 2), REQ vocabulary (everything 1–2), REQ rules (checks 2, off).
Settings of older PIPELINE_VERSIONs are converted by `decode_files` / `upgrade_pipeline`.
"""
import glob
import json
import os
import re
import time
from dataclasses import dataclass, field, replace
from typing import Dict, FrozenSet, Iterable, List, Optional, Set, Tuple

import rdflib
from rdflib.namespace import RDF, RDFS, SH

from open223Builder.core import paths
from open223Builder.core.paths import data_path

DEFAULT_SHAPES_PATH = data_path("223.ttl")
BRICK_PATH = data_path("Brick.ttl")
QUDT_PATH = data_path("qudt")
SHAPES_DIR = data_path("shapes")
CONVENTIONS_PATH = os.path.join(SHAPES_DIR, "conventions_223.ttl")
REPO_ROOT = paths.REPO_ROOT

MAIN_LABEL = "223P"             # badges of findings with this label are red / orange
BRICK_LABEL = "Brick"
CONVENTIONS_LABEL = "Conventions"
FLOW_LABEL = "open223-flow"
QUDT_LABEL = "QUDT"


def flow_dir() -> str:
    """Folder of the sibling project open223-flow: $OPEN223_FLOW_DIR or ../open223-flow (may not exist)."""
    env = os.environ.get("OPEN223_FLOW_DIR")
    if env and os.path.isdir(env):
        return os.path.abspath(env)
    return os.path.abspath(os.path.join(os.path.dirname(REPO_ROOT), "open223-flow"))


# open223-flow is referenced in place (no copy in data/): ONE graph flow.ttl = vocabulary + SHACL-AF rules
# (flow:feeds / feedsAir / …, hydraulics) + checks L1, L1a, L3, L8, H3
FLOW_PATH = os.path.join(flow_dir(), "flow.ttl")

# sibling project REQ (room-book requirements), found via $REQ_DIR or ../REQ next to this repository
REQ_ONTOLOGIES = ("vocabulary/req.ttl",)
REQ_SHAPES = ("rules/req.ttl",)          # room link (l223:) + requirement checks (c223:)
# gone from REQ; dropped from old settings (merged into rules/req.ttl 2026-12-10)
REQ_REMOVED_SHAPES = ("rules/req_rules.ttl", "rules/link_223p.ttl", "rules/requirements_223p.ttl")
REQ_SHAPES_LABEL = "REQ"                 # rules/req.ttl would otherwise be labelled "req" like the vocabulary


def req_dir() -> Optional[str]:
    """Folder of the REQ project, or None."""
    for candidate in (os.environ.get("REQ_DIR"), os.path.join(os.path.dirname(REPO_ROOT), "REQ")):
        if candidate and os.path.isdir(candidate):
            return os.path.abspath(candidate)
    return None


def req_files(relative_paths) -> List[str]:
    """Existing REQ files (absolute paths) for the given paths relative to the REQ folder."""
    root = req_dir()
    if root is None:
        return []
    out = [os.path.normpath(os.path.join(root, rel)) for rel in relative_paths]
    return [p for p in out if os.path.isfile(p)]


# --- rows -------------------------------------------------------------------------------------------------------

CHECKS, DATA = "checks", "data"
KNOWN_USED, KNOWN_HIERARCHY, KNOWN_ALL = "known:used", "known:hierarchy", "known:all"
USES = {"": "–", CHECKS: "Checks", KNOWN_USED: "Knowledge: used terms", KNOWN_HIERARCHY: "Knowledge: hierarchy",
        KNOWN_ALL: "Knowledge: everything", DATA: "Data"}
KNOWLEDGE = (KNOWN_USED, KNOWN_HIERARCHY, KNOWN_ALL)
SHORT = {CHECKS: "checks", KNOWN_USED: "used terms", KNOWN_HIERARCHY: "hierarchy", KNOWN_ALL: "everything",
         DATA: "data"}


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path)) if path else ""


def label_for(path: str) -> str:
    """Default label: fixed names for the bundled / sibling files, else the file name without extension."""
    known = {_norm(DEFAULT_SHAPES_PATH): MAIN_LABEL, _norm(CONVENTIONS_PATH): CONVENTIONS_LABEL,
             _norm(BRICK_PATH): BRICK_LABEL, _norm(FLOW_PATH): FLOW_LABEL, _norm(QUDT_PATH): QUDT_LABEL}
    if _norm(path) in known:
        return known[_norm(path)]
    parts = os.path.normpath(path).replace("\\", "/").lower().split("/")
    if parts[-2:] == ["rules", "req.ttl"]:
        return REQ_SHAPES_LABEL
    return os.path.splitext(os.path.basename(os.path.normpath(path)))[0]


@dataclass
class KnowledgeFile:
    path: str                   # .ttl file or folder of .ttl files
    uses: Dict[int, str] = field(default_factory=dict)     # {pass: CHECKS / DATA / KNOWN_*}
    label: str = ""
    color: str = ""             # "#rrggbb"; "" = default (findings of MAIN_LABEL: red / orange)
    enabled: bool = True
    project: bool = False       # saved in the model file (else in the app settings)
    session_only: bool = False  # e.g. <model>.shapes.ttl next to an opened model: never saved

    def __post_init__(self):
        if not self.label:
            self.label = label_for(self.path)
        self.uses = {int(n): u for n, u in dict(self.uses).items() if u in USES and u and int(n) >= 1}

    @property
    def key(self) -> str:
        return _norm(self.path)

    def use(self, n: int) -> str:
        return self.uses.get(n, "") if self.enabled else ""

    def runs_in(self, n: int) -> bool:
        return self.use(n) == CHECKS


def uses_all(use: str, count: int = 2) -> Dict[int, str]:
    """{1: use, …, count: use}."""
    return {n: use for n in range(1, count + 1)}


def pass_count(files: Iterable[KnowledgeFile], enabled_only: bool = True) -> int:
    """Highest pass a row uses (at least 1); enabled_only=False: also switched-off rows (window columns)."""
    return max([1] + [n for f in files if f.enabled or not enabled_only for n in f.uses])


def running_labels(files: Iterable[KnowledgeFile]) -> List[str]:
    """Labels of the enabled rows that run as checks somewhere, in pass order (each once)."""
    rows = [(min(n for n, u in f.uses.items() if u == CHECKS), f.label) for f in files
            if f.enabled and CHECKS in f.uses.values()]
    return list(dict.fromkeys(label for _n, label in sorted(rows, key=lambda r: r[0])))


# bundled files renamed since: old file name -> current one (223p.ttl -> 223.ttl, 2026-12-17: standard published)
RENAMED_BUNDLED = {"223p.ttl": "223.ttl"}


def relocate_bundled(path: str) -> str:
    """A missing path whose file name is a bundled data file (e.g. 223.ttl saved before the 2026-12 move from
    open223Builder/ontology/ to open223Builder/data/, or the former 223p.ttl) -> the bundled file; else unchanged."""
    if not path or os.path.exists(path):
        return path
    name = os.path.basename(path.replace("\\", "/").rstrip("/"))
    name = RENAMED_BUNDLED.get(name.lower(), name)
    for candidate in (data_path(name), os.path.join(SHAPES_DIR, name)):
        if os.path.exists(candidate):
            return candidate
    return path


def encode_files(files: Iterable[KnowledgeFile], base: str = "") -> List[str]:
    """One JSON object per row (session-only rows skipped). `base` (a model file): paths relative to its folder."""
    out = []
    for f in files:
        if f.session_only:
            continue
        path = f.path
        if base:
            try:
                path = os.path.relpath(f.path, os.path.dirname(os.path.abspath(base))).replace("\\", "/")
            except ValueError:          # other drive on Windows
                pass
        entry = {"path": path, "uses": {str(n): u for n, u in sorted(f.uses.items())}, "enabled": bool(f.enabled)}
        if f.label != label_for(f.path):
            entry["label"] = f.label
        if f.color:
            entry["color"] = f.color
        out.append(json.dumps(entry))
    return out


_PASSES_RE = re.compile(r"^\s*(all|\*|\d+(\s*-\s*\d+)?(\s*,\s*\d+(\s*-\s*\d+)?)*)?\s*$", re.IGNORECASE)


def _old_passes(text, count: int) -> Set[int]:
    """Pass list of the 2026-12-11 intermediate format ("2", "1,3", "2-4", "all")."""
    text = str(text or "").strip().lower()
    if not text or not _PASSES_RE.match(text):
        return set()
    if text in ("all", "*"):
        return set(range(1, count + 1))
    out = set()
    for part in text.split(","):
        a, _, b = part.partition("-")
        a, b = int(a), int(b or a)
        out.update(range(min(a, b), max(a, b) + 1))
    return {n for n in out if n >= 1}


def _old_uses(entry: dict, count: int) -> Dict[int, str]:
    """{run, known, data, mode} rows (intermediate format) -> uses."""
    mode = entry.get("mode", "all")
    known = {"hierarchy": KNOWN_HIERARCHY, "used": KNOWN_USED}.get(mode, KNOWN_ALL)
    uses = {}
    for n in _old_passes(entry.get("data", ""), count):
        uses[n] = KNOWN_USED if mode == "used" else DATA
    for n in _old_passes(entry.get("known", ""), count):
        uses[n] = known
    try:
        run = int(entry.get("run", 0))
    except (TypeError, ValueError):
        run = 0
    if run >= 1:
        uses[run] = CHECKS
    return uses


def decode_files(values: Iterable[str], base: str = "", project: bool = False) -> List[KnowledgeFile]:
    """Reads encode_files values (anything else is skipped); relative paths resolve against `base`'s folder. Rows of
    the intermediate format ({run, known, data, mode}) are converted; "all" = every pass the rows use (min. 2)."""
    entries = []
    for value in values or []:
        try:
            entry = json.loads(str(value))
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("path"):
            entries.append(entry)
    highest = [2]
    for e in entries:
        if "uses" not in e:
            highest += [int(n) for key in ("known", "data") for n in re.findall(r"\d+", str(e.get(key, "")))]
            highest.append(int(e.get("run", 0) or 0))
    count = max(highest)
    out, seen = [], set()
    for e in entries:
        path = e["path"]
        if base and not os.path.isabs(path):
            path = os.path.join(os.path.dirname(os.path.abspath(base)), path)
        key = _norm(relocate_bundled(os.path.normpath(path)))
        if key in seen:             # e.g. old 223p.ttl row + the 223.ttl default re-added after the rename
            continue
        seen.add(key)
        if isinstance(e.get("uses"), dict):
            uses = {}
            for n, u in e["uses"].items():
                try:
                    uses[int(n)] = u
                except ValueError:
                    pass
        else:
            uses = _old_uses(e, count)
        out.append(KnowledgeFile(relocate_bundled(os.path.normpath(path)), uses=uses, label=e.get("label", ""),
                                 color=e.get("color", ""), enabled=bool(e.get("enabled", True)), project=project))
    return out


@dataclass
class PassSetting:
    """Name and on / off of one pass (list index + 1 = pass number). A pass that is off is skipped completely:
    nothing runs, nothing is inferred, the next pass gets what the pass before it forwarded."""
    name: str = ""
    enabled: bool = True


def pass_setting(passes: Iterable[PassSetting], n: int) -> PassSetting:
    passes = list(passes or [])
    return passes[n - 1] if 1 <= n <= len(passes) else PassSetting()


def pass_title(passes: Iterable[PassSetting], n: int) -> str:
    """'Pass 2' or 'Pass 2 · REQ' when the pass has a name."""
    name = pass_setting(passes, n).name.strip()
    return f"Pass {n} · {name}" if name else f"Pass {n}"


def encode_passes(passes: Iterable[PassSetting]) -> List[str]:
    return [json.dumps({"n": i + 1, "name": p.name, "enabled": bool(p.enabled)}) for i, p in enumerate(passes or [])]


def decode_passes(values: Iterable[str]) -> List[PassSetting]:
    """Reads encode_passes values (ordered by "n"; anything else is skipped)."""
    entries = []
    for value in values or []:
        try:
            entry = json.loads(str(value))
        except ValueError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    entries.sort(key=lambda e: int(e.get("n", 0) or 0))
    return [PassSetting(str(e.get("name", "")), bool(e.get("enabled", True))) for e in entries]


@dataclass(frozen=True)
class ProjectPipeline:
    """Rows saved in a model file (visu:knowledgeFile): added to the app pipeline, or – override – used instead
    (then with its own pass settings, visu:pipelinePass)."""
    files: Tuple[KnowledgeFile, ...] = ()
    override: bool = False
    passes: Tuple[PassSetting, ...] = ()


def effective_passes(app_passes: Iterable[PassSetting], project: Optional[ProjectPipeline] = None) -> List[PassSetting]:
    project = project or ProjectPipeline()
    return [replace(p) for p in (project.passes if project.override else app_passes)]


def effective_pipeline(app_files: Iterable[KnowledgeFile], project: Optional[ProjectPipeline] = None,
                       session: Iterable[KnowledgeFile] = ()) -> List[KnowledgeFile]:
    """The rows a validation run uses: app rows + project rows (or only the project rows when it overrides) +
    session rows (e.g. <model>.shapes.ttl)."""
    project = project or ProjectPipeline()
    files = [] if project.override else [replace(f, project=False) for f in app_files]
    files += [replace(f, project=True) for f in project.files]
    return files + [replace(f, session_only=True) for f in session]


# --- default pipelines --------------------------------------------------------------------------------------------

PIPELINE_VERSION = 3    # 3: matrix (uses per pass); 2: one row per mode with run / known / data; 1: first rows


def core_pipeline() -> List[KnowledgeFile]:
    """What a bare S223Validator() runs: pass 1 = 223P + open223-flow on the model; pass 2 (only when checks run
    there) knows the 223P hierarchy and the open223-flow vocabulary; Brick and QUDT are known as used terms."""
    return [KnowledgeFile(DEFAULT_SHAPES_PATH, uses={1: CHECKS, 2: KNOWN_HIERARCHY}),
            KnowledgeFile(FLOW_PATH, uses={1: CHECKS, 2: KNOWN_ALL}),
            KnowledgeFile(BRICK_PATH, uses=uses_all(KNOWN_USED)),
            KnowledgeFile(QUDT_PATH, uses=uses_all(KNOWN_USED))]


def default_pipeline() -> List[KnowledgeFile]:
    """Built-in default of the app: core_pipeline + conventions (checks 2) + REQ vocabulary (everything 1–2) + REQ
    rules (checks 2, off)."""
    files = core_pipeline()
    if os.path.isfile(CONVENTIONS_PATH):
        files.append(KnowledgeFile(CONVENTIONS_PATH, uses={2: CHECKS}))
    files += [KnowledgeFile(p, uses=uses_all(KNOWN_ALL)) for p in req_files(REQ_ONTOLOGIES)]
    files += [KnowledgeFile(p, uses={2: CHECKS}, enabled=False, color="#1f8a70") for p in req_files(REQ_SHAPES)]
    return files


def upgrade_pipeline(files: List[KnowledgeFile], version: int) -> List[KnowledgeFile]:
    """Saved app rows of an older PIPELINE_VERSION -> current. Below 3: the bundled / sibling defaults (223P,
    open223-flow, Brick, QUDT, conventions, REQ) get the measured default uses (Brick keeps running in the passes
    it ran in; label, colour and on / off are kept), duplicate rows of one file are merged, the user's own rows keep
    their converted uses."""
    if version >= PIPELINE_VERSION:
        return list(files)
    defaults = {f.key: f for f in default_pipeline()}
    out, seen = [], {}
    for f in files:
        if f.key in seen:                        # several rows per file (one per mode): merge uses
            target = out[seen[f.key]]
            for n, u in f.uses.items():
                target.uses.setdefault(n, u)
            target.enabled = target.enabled or f.enabled
            continue
        seen[f.key] = len(out)
        out.append(replace(f, uses=dict(f.uses)))
    for f in out:
        default = defaults.get(f.key)
        if default is None:
            continue
        runs = {n for n, u in f.uses.items() if u == CHECKS}
        f.uses = dict(default.uses)
        if f.key == _norm(BRICK_PATH):
            for n in runs:
                f.uses[n] = CHECKS
        if f.key == _norm(QUDT_PATH):
            f.label = label_for(f.path)
            f.enabled = True
    return out


def missing_defaults(files: List[KnowledgeFile], offered: Iterable[str]) -> Tuple[List[KnowledgeFile], List[str]]:
    """Rows of default_pipeline() that `files` lacks and that were never offered before (e.g. REQ checked out
    later, a new built-in). Returns (rows to append, all offered keys). A removed default stays removed."""
    have = {f.key for f in files}
    offered = [o.split("|")[0] for o in offered]
    new = []
    for f in default_pipeline():
        if f.key in offered:
            continue
        offered.append(f.key)
        if f.key not in have:
            new.append(f)
    return new, list(dict.fromkeys(offered))


def from_legacy(shapes: Iterable[dict], ontologies: Iterable[dict], builtin_off: Iterable[str]) -> List[KnowledgeFile]:
    """Pipeline from the settings before 2026-12-11 (shapes list: [0] = 223P, others = further shapes; ontologies;
    switched-off built-ins 'flow_rules', 'brick', 'qudt', 'flow_vocab'). Entries: {'path', 'enabled', 'label',
    'color'}. 223P + open223-flow check in pass 1, everything else in pass 2."""
    off = set(builtin_off)
    files = core_pipeline()
    shapes = [s for s in shapes if s.get("path")]
    first = relocate_bundled(shapes[0]["path"]) if shapes else ""
    if first and os.path.isfile(first) and _norm(first) != _norm(DEFAULT_SHAPES_PATH) and not _is_further(first):
        files[0] = replace(files[0], path=first, label=MAIN_LABEL)
    rest = shapes[1:] if shapes and not _is_further(shapes[0]["path"]) else shapes
    removed = {os.path.basename(rel).lower() for rel in REQ_REMOVED_SHAPES}
    for s in rest:
        path = relocate_bundled(s["path"])
        if os.path.basename(path).lower() in removed:
            continue
        if _norm(path) == _norm(BRICK_PATH):
            if s.get("enabled", True):
                files[2].uses[2] = CHECKS
            files[2] = replace(files[2], color=s.get("color", ""))
            continue
        files.append(KnowledgeFile(path, uses={2: CHECKS}, label=s.get("label", ""), color=s.get("color", ""),
                                   enabled=bool(s.get("enabled", True))))
    for o in ontologies:
        if o.get("path"):
            files.append(KnowledgeFile(relocate_bundled(o["path"]), uses=uses_all(KNOWN_ALL), label=o.get("label", ""),
                                       enabled=bool(o.get("enabled", True))))
    if "flow_rules" in off:
        files[1].uses.pop(1, None)
    if "flow_vocab" in off:
        files[1].uses.pop(2, None)
    if "brick" in off:
        files[2].uses = {n: u for n, u in files[2].uses.items() if u == CHECKS}
    if "qudt" in off:
        files[3].uses = {1: KNOWN_USED}
    return files


def _is_further(path: str) -> bool:
    """Old settings only: files that never were the 223P slot (conventions, Brick, REQ rules)."""
    name = os.path.basename(path.replace("\\", "/")).lower()
    names = {os.path.basename(CONVENTIONS_PATH).lower(), os.path.basename(BRICK_PATH).lower()} | \
        {os.path.basename(rel).lower() for rel in REQ_SHAPES + REQ_REMOVED_SHAPES}
    return name in names


# --- reading files ------------------------------------------------------------------------------------------------

_GRAPH_CACHE: Dict[str, Tuple[float, rdflib.Graph]] = {}
_DATA_CACHE: Dict[Tuple[str, str], Tuple[float, rdflib.Graph]] = {}


# Seconds a looked-up modification time is reused (0 = always ask the disk; CLI / tests). The app sets a few seconds:
# a run asks 3–4 times and the QUDT folder alone costs ~0.1 s per look-up. forget_mtimes() / clear_caches() (F5,
# Knowledge Graphs window *Reload*) make the next run look again.
MTIME_TTL = 0.0
_MTIME_CACHE: Dict[str, Tuple[float, float]] = {}   # path -> (checked at, mtime)


def mtime(path: str) -> float:
    """Modification time of a file, or the newest .ttl in a folder; -1 when missing (reused for MTIME_TTL s)."""
    now = time.monotonic()
    if MTIME_TTL > 0:
        cached = _MTIME_CACHE.get(path)
        if cached is not None and now - cached[0] < MTIME_TTL:
            return cached[1]
    try:
        if os.path.isdir(path):
            value = max([os.path.getmtime(p) for p in _folder_files(path)] or [-1.0])
        else:
            value = os.path.getmtime(path)
    except OSError:
        value = -1.0
    if MTIME_TTL > 0:
        _MTIME_CACHE[path] = (now, value)
    return value


def forget_mtimes():
    """Next mtime() asks the disk again (e.g. before a manual validation)."""
    _MTIME_CACHE.clear()


def _folder_files(path: str) -> List[str]:
    return sorted(glob.glob(os.path.join(path, "*.ttl")) + glob.glob(os.path.join(path, "*.turtle")))


def _is_qudt_folder(path: str) -> bool:
    return any(os.path.basename(p).lower().startswith("qudt") for p in _folder_files(path))


def load_graph(path: str, keep: bool = True) -> rdflib.Graph:
    """Parsed Turtle file (or folder), cached until it changes on disk (keep=False: not added to the cache);
    raises on missing / broken files. A QUDT folder gives the reduced QUDT index (core/qudt.py, disk-cached)."""
    stamp = mtime(path)
    cached = _GRAPH_CACHE.get(path)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    if os.path.isdir(path):
        if _is_qudt_folder(path):
            from open223Builder.core import qudt
            graph = qudt.load_qudt_index(path)
            if graph is None:
                raise FileNotFoundError(f"No QUDT files in {path}")
        else:
            files = _folder_files(path)
            if not files:
                raise FileNotFoundError(f"No .ttl files in {path}")
            graph = rdflib.Graph()
            for f in files:
                graph.parse(f, format="turtle")
    elif not os.path.isfile(path):
        raise FileNotFoundError(f"File not found: {path}")
    else:
        graph = rdflib.Graph().parse(path, format="turtle")
    if keep:
        _GRAPH_CACHE[path] = (stamp, graph)
    return graph


def clear_caches():
    _GRAPH_CACHE.clear()
    _DATA_CACHE.clear()
    _MTIME_CACHE.clear()


_SHAPE_PREDICATES = (SH.targetClass, SH.targetNode, SH.targetSubjectsOf, SH.targetObjectsOf, SH.property,
                     SH.sparql, SH.rule, SH.node, SH.path)


def has_shapes(graph: rdflib.Graph) -> bool:
    """True if running the file as checks can do anything: a declared shape or a shape-defining sh: predicate
    (targets, properties, SPARQL constraints, rules). sh:prefixes / sh:declare alone do not count."""
    if any(True for t in (SH.NodeShape, SH.PropertyShape) for _ in graph.subjects(RDF.type, t)):
        return True
    return any(True for p in _SHAPE_PREDICATES for _ in graph.triples((None, p, None)))


def looks_like_ontology(graph: rdflib.Graph) -> bool:
    """Class / property definitions (owl:Class, rdfs:Class, subClassOf, …): a new row becomes knowledge."""
    types = (rdflib.OWL.Class, RDFS.Class, rdflib.OWL.ObjectProperty, rdflib.OWL.DatatypeProperty, RDF.Property)
    if any(True for t in types for _ in graph.subjects(RDF.type, t)):
        return True
    return any(True for _ in graph.triples((None, RDFS.subClassOf, None)))


def hierarchy_of(graph: rdflib.Graph) -> rdflib.Graph:
    out = rdflib.Graph()
    for predicate in (RDFS.subClassOf, RDFS.subPropertyOf):
        for t in graph.triples((None, predicate, None)):
            if isinstance(t[0], rdflib.URIRef) and isinstance(t[2], rdflib.URIRef):
                out.add(t)
    return out


def without_shapes(graph: rdflib.Graph) -> rdflib.Graph:
    """All triples except shape triples (sh: predicates, rdf:type sh:*) – class definitions stay, shapes cannot run."""
    out = rdflib.Graph()
    for s, p, o in graph:
        if str(p).startswith(str(SH)) or (p == RDF.type and str(o).startswith(str(SH))):
            continue
        out.add((s, p, o))
    return out


def _cached(f: KnowledgeFile, kind: str, build) -> rdflib.Graph:
    stamp = mtime(f.path)
    key = (f.key, kind)
    cached = _DATA_CACHE.get(key)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    out = build(load_graph(f.path, keep=f.path in _GRAPH_CACHE))
    _DATA_CACHE[key] = (stamp, out)
    return out


def knowledge_of(f: KnowledgeFile, use: str) -> rdflib.Graph:
    """Model-independent knowledge of a row: KNOWN_HIERARCHY / KNOWN_ALL, or for KNOWN_USED the full source
    (shapes stripped) that `used_terms` picks from. Cached per file + kind."""
    if use == KNOWN_HIERARCHY:
        return _cached(f, "hierarchy", hierarchy_of)
    return _cached(f, "all", without_shapes)


def data_of(f: KnowledgeFile) -> rdflib.Graph:
    """The triples a DATA row adds to a pass's data graph (the whole file)."""
    return load_graph(f.path)


def iris_of(*graphs: rdflib.Graph) -> Set[rdflib.URIRef]:
    """Every IRI in subject, predicate or object position."""
    out = set()
    for graph in graphs:
        for t in graph:
            out.update(x for x in t if isinstance(x, rdflib.URIRef))
    return out


def used_seed(source: rdflib.Graph, terms: Iterable[rdflib.URIRef]) -> FrozenSet[rdflib.URIRef]:
    """The terms that `source` describes + one hop further (e.g. unit -> quantity kind): what decides a used-terms
    extract (a pass is re-prepared only when this set changes)."""
    seed = {t for t in terms if (t, None, None) in source}
    hop = {o for s in seed for o in source.objects(s, None)
           if isinstance(o, rdflib.URIRef) and (o, None, None) in source}
    return frozenset(seed | hop)


def used_terms(source: rdflib.Graph, nodes: Iterable[rdflib.URIRef]) -> rdflib.Graph:
    """Triples of `source` about `nodes` (used_seed) + the superclass / superproperty chain of them and their types."""
    nodes = set(nodes)
    out = rdflib.Graph()
    for s in nodes:
        for t in source.triples((s, None, None)):
            out.add(t)
    todo = set(nodes) | {o for s in nodes for o in source.objects(s, RDF.type)}
    seen = set()
    while todo:
        n = todo.pop()
        if n in seen:
            continue
        seen.add(n)
        for p in (RDFS.subClassOf, RDFS.subPropertyOf):
            for o in source.objects(n, p):
                if isinstance(o, rdflib.URIRef):
                    out.add((n, p, o))
                    todo.add(o)
    return out
