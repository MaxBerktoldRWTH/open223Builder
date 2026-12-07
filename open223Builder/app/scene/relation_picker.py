"""
Sensor / actuator / location relations: pick targets on the canvas and draw relation lines.

Kinds (`KINDS`; attribute on ConnectableItem, soft reference by IRI):

    key          relation                     source     target                                    attr
    location     s223:hasPhysicalLocation     equipment  PhysicalSpace                             physical_location_uri
    observation  s223:hasObservationLocation  Sensor     Connectable / Connection / ConnectionPoint observation_location_uri
    reference    s223:hasReferenceLocation    Sensor     Connectable / Connection / ConnectionPoint reference_location_uri
    observes     s223:observes                Sensor     observable Property (tag)                 observes_uri
    actuates     s223:actuates                Actuator   equipment                                 actuates_uri
    actuated_by  s223:actuatedByProperty      Equipment  actuatable Property (tag), 0..n           actuated_by_uris (tuple)
    internal     s223:hasInternalReference    Property   another Property (tag)                    internal_reference (on Property)

`applies_to(kind, item)` decides which element shows a row (Sensor / Actuator subclasses via the
223P class tree; actuatedByProperty on all equipment except junctions, required only for Actuators).
Adding an actuatable datapoint to equipment (or one of its ports) links it via actuatedByProperty
automatically (`actuated_equipment`, used by `AddPropertyCommand`; not on paste). Setting a reference location sets qudt:isDeltaQuantity on the observed quantifiable property (and
clearing it clears the flag): 223P requires both together. Picking `observes` also sets the observation location to the owner of the
property when the sensor has none yet (same undo step).

Pick mode: `start_pick(scene, sources, kind)` stores a `PickMode` on the scene (`scene.relation_pick`),
so every canvas of the scene (pages, interior sheets) takes part; `Canvas` forwards mouse/key events
to it. Hover highlights valid targets, a left click sets the relation for all sources as one undo
step, Esc / right click / the pick button again cancels. Proxies stand for their model element
(`proxies.model_item`).

Overlay (`paint`, from DiagramScene.drawForeground): pick highlight and relation lines – for the
selected items always, for all items when `scene.show_sensor_lines` / `scene.show_actuator_lines`
is on. A target not drawn on the source's view gets a small tag instead.

File I/O helpers: `saved_relations(item)` (scene_to_graph), `load_relations(g, subject, item)`
(load_from_turtle), `copy_relations(original, new, uri_map)` (paste).
"""

from dataclasses import dataclass
from typing import Callable, Optional

import rdflib
from PySide6.QtCore import Qt, QPointF, QRectF, QLineF
from PySide6.QtGui import QPainter, QPen, QColor, QBrush, QFont, QPainterPath

from open223Builder.core.namespaces import S223
from open223Builder.app.scene.items import (
    ConnectableItem, Connection, ConnectionPoint, PhysicalSpace, DomainSpace, Property, port_scene_pos,
)
from open223Builder.app.scene.commands import ChangeAttributeCommand, CompoundCommand
from open223Builder.app.scene.proxies import model_item, is_proxy
from open223Builder.app.scene import relations
from open223Builder.app.scene import layers

PICK_COLOR = QColor(0, 150, 136)          # teal: hover highlight while picking
SENSOR_COLOR = QColor(200, 90, 0)         # orange: sensor relations (location lines are grey)
ACTUATOR_COLOR = QColor(40, 90, 200)      # blue: actuator relations
PICK_TOLERANCE = 4                         # px (view) around the cursor for thin targets

OBSERVABLE_TYPES = {S223.ObservableProperty, S223.QuantifiableObservableProperty,
                    S223.EnumeratedObservableProperty}
ACTUATABLE_TYPES = {S223.ActuatableProperty, S223.QuantifiableActuatableProperty,
                    S223.EnumeratedActuatableProperty}


# --- classes -----------------------------------------------------------------------------------

def _is_a(item, class_name: str) -> bool:
    type_uri = getattr(item, 'type_uri', None)
    if type_uri is None:
        return False
    try:
        from open223Builder.core.catalog import load_catalog
        catalog = load_catalog()
        if type_uri in catalog:
            return catalog.is_a(type_uri, class_name)
    except Exception:       # no catalog (scripts without 223p.ttl): fall back to the class name
        pass
    return str(type_uri).split('#')[-1].endswith(class_name)


def is_sensor(item) -> bool:
    return relations.is_equipment(item) and _is_a(item, "Sensor")


def is_actuator(item) -> bool:
    return relations.is_equipment(item) and _is_a(item, "Actuator")


def _is_equipment_target(item) -> bool:
    return relations.is_equipment(item) and not _is_a(item, "Junction")


def actuated_equipment(prop, owner=None):
    """Equipment that should be `actuatedByProperty` an actuatable datapoint: its owner, or the
    owner's equipment for a datapoint on a port; None otherwise (223P shape
    ActuatablePropertyShape warns about actuatable properties nobody refers to)."""
    if getattr(prop, 'property_type', None) not in ACTUATABLE_TYPES:
        return None
    owner = owner if owner is not None else getattr(prop, 'parent_item', None)
    if isinstance(owner, ConnectionPoint):
        owner = owner.connectable
    return owner if _is_equipment_target(owner) else None


# --- kinds -------------------------------------------------------------------------------------

def _location_target(item, sources) -> bool:
    """Observation / reference location: Connectable, Connection or ConnectionPoint (not the sources)."""
    if isinstance(item, ConnectionPoint):
        return item.connectable not in sources
    if isinstance(item, PhysicalSpace):
        return False
    return isinstance(item, (ConnectableItem, Connection)) and item not in sources


def _property_target(types):
    def accepts(item, sources) -> bool:
        return isinstance(item, Property) and item.property_type in types
    return accepts


@dataclass(frozen=True)
class PickKind:
    key: str
    title: str                                  # "observation location"
    attr: str                                   # attribute on ConnectableItem
    predicate: rdflib.URIRef
    applies: Callable[[object], bool]           # source item -> row shown / relation allowed?
    accepts: Callable[[object, list], bool]     # (model item, sources) -> valid target?
    hint: str                                   # what can be clicked
    group: str = "sensor"                       # line color / display toggle: sensor, actuator, None
    multi: bool = False                         # several targets (tuple of IRIs)


KINDS = {
    "location": PickKind("location", "physical location", "physical_location_uri", S223.hasPhysicalLocation,
                         relations.is_equipment, lambda i, s: isinstance(i, PhysicalSpace),
                         "room (PhysicalSpace)", group=None),
    "observation": PickKind("observation", "observation location", "observation_location_uri",
                            S223.hasObservationLocation, is_sensor, _location_target,
                            "equipment, connection point or connection"),
    "reference": PickKind("reference", "reference location", "reference_location_uri",
                          S223.hasReferenceLocation, is_sensor, _location_target,
                          "equipment, connection point or connection"),
    "observes": PickKind("observes", "observed property", "observes_uri", S223.observes, is_sensor,
                         _property_target(OBSERVABLE_TYPES), "observable property tag"),
    "actuates": PickKind("actuates", "actuated equipment", "actuates_uri", S223.actuates, is_actuator,
                         lambda i, s: _is_equipment_target(i) and i not in s, "equipment", group="actuator"),
    # 223P: any Equipment may respond to an ActuatableProperty (a pump's start/stop command);
    # required (min 1) only for Actuators
    "actuated_by": PickKind("actuated_by", "commanding property", "actuated_by_uris",
                            S223.actuatedByProperty, _is_equipment_target, _property_target(ACTUATABLE_TYPES),
                            "actuatable property tag", group="actuator", multi=True),
    # on a datapoint (Property): another datapoint that stands for it (zone temperature = one
    # room's temperature); written by scene_to_graph's property code, no relation line
    "internal": PickKind("internal", "internal reference", "internal_reference", S223.hasInternalReference,
                         lambda i: isinstance(i, Property), lambda i, s: isinstance(i, Property) and i not in s,
                         "datapoint tag", group=None),
}

# relations written by saved_relations (location and observation location have their own code)
SAVED_KINDS = ("reference", "observes", "actuates", "actuated_by")


def applies_to(kind: str, items) -> bool:
    """True if every item may carry the relation (the panel row is shown)."""
    items = list(items)
    return bool(items) and all(KINDS[kind].applies(i) for i in items)


def _uri(target):
    return getattr(target, 'inst_uri', None) if target is not None else None


def _owner(prop):
    """Element a property belongs to (equipment, DomainSpace, connection point or connection)."""
    owner = getattr(prop, 'parent_item', None)
    return owner if isinstance(owner, (ConnectableItem, Connection, ConnectionPoint)) else None


def set_relation_command(sources, kind: str, target):
    """Sets (target) or clears (None) a single-valued relation of all sources; None if nothing changes.
    'observes' also fills an empty observation location with the property's owner."""
    spec = KINDS[kind]
    sources = [s for s in sources if spec.applies(s)]
    if spec.multi:
        return add_target_command(sources, kind, target) if target is not None else \
            _set_multi(sources, spec, lambda old: ())
    if kind == "location":
        return relations.set_location_command(sources, target)
    uri = _uri(target)
    items = [s for s in sources if getattr(s, spec.attr) != uri]
    if not items:
        return None
    command = ChangeAttributeCommand(items, spec.attr, uri)
    extra = []
    if kind == "observes":
        owner = _owner(target) if target is not None else None
        empty = [s for s in items if s.observation_location_uri is None and s is not owner]
        if owner is not None and empty:
            extra.append(ChangeAttributeCommand(empty, 'observation_location_uri', owner.inst_uri))
        if target is not None and any(s.reference_location_uri is not None for s in items):
            extra += _delta_commands([target], True)
    elif kind == "reference":
        scene = items[0].scene()
        observed = [relations.find_by_uri(scene, s.observes_uri) for s in items]
        extra += _delta_commands(observed, target is not None)
    if not extra:
        return command
    compound = CompoundCommand(f"Set {spec.title}")
    compound.add_command(command)
    for sub in extra:
        compound.add_command(sub)
    return compound


def _delta_commands(props, value: bool) -> list:
    """qudt:isDeltaQuantity of observed quantifiable properties: 223P requires it exactly when the
    sensor has a reference location."""
    changed = [p for p in dict.fromkeys(props) if isinstance(p, Property)
               and "Quantifiable" in str(p.property_type) and p.delta_quantity != value]
    return [ChangeAttributeCommand(changed, 'delta_quantity', value)] if changed else []


def _set_multi(sources, spec, change):
    compound = CompoundCommand(f"Change {spec.title}")
    for item in sources:
        old = tuple(getattr(item, spec.attr))
        new = tuple(change(old))
        if new != old:
            compound.add_command(ChangeAttributeCommand([item], spec.attr, new))
    return compound if compound.commands else None


def add_target_command(sources, kind: str, target):
    """Multi-valued relation: add target to every source that does not have it yet."""
    spec, uri = KINDS[kind], _uri(target)
    return _set_multi([s for s in sources if spec.applies(s)], spec,
                      lambda old: old if uri in old else old + (uri,))


def remove_target_command(sources, kind: str, uri):
    """Multi-valued relation: remove the target IRI from every source."""
    spec = KINDS[kind]
    return _set_multi(sources, spec, lambda old: tuple(u for u in old if u != uri))


def current_target(items, kind: str):
    """Single-valued kinds: (target or None, mixed). Unknown IRIs (not in the scene) count as None."""
    if not items:
        return None, False
    scene = items[0].scene()
    spec = KINDS[kind]
    uris = {getattr(i, spec.attr) for i in items}
    if len(uris) > 1:
        return None, True
    if kind == "location":
        return relations.location_of(items[0], scene), False
    return relations.find_by_uri(scene, next(iter(uris))), False


def current_targets(items, kind: str) -> list:
    """Multi-valued kinds: [(target item or None, IRI, on all items?)] in first-seen order."""
    spec = KINDS[kind]
    order, counts = [], {}
    for item in items:
        for uri in getattr(item, spec.attr):
            if uri not in counts:
                order.append(uri)
            counts[uri] = counts.get(uri, 0) + 1
    scene = items[0].scene() if items else None
    return [(relations.find_by_uri(scene, uri), uri, counts[uri] == len(items)) for uri in order]


# --- file I/O --------------------------------------------------------------------------------

def saved_relations(item):
    """(predicate, IRI) of the sensor / actuator relations of an item (scene_to_graph filters by
    exported targets)."""
    result = []
    for key in SAVED_KINDS:
        spec = KINDS[key]
        value = getattr(item, spec.attr, None)
        for uri in (value if spec.multi else (value,)):
            if uri is not None:
                result.append((spec.predicate, uri))
    return result


def load_relations(g: rdflib.Graph, subject, item):
    """Read the sensor / actuator relations of `subject` into the item (load_from_turtle)."""
    for key in SAVED_KINDS:
        spec = KINDS[key]
        values = sorted(o for o in g.objects(subject, spec.predicate) if isinstance(o, rdflib.URIRef))
        if spec.multi:
            setattr(item, spec.attr, tuple(values))
        elif values:
            setattr(item, spec.attr, values[0])


def copy_relations(original, new, uri_map: dict):
    """Paste: take over relations whose target was copied too (mapped to the pasted target)."""
    for key in ("observation",) + SAVED_KINDS:
        spec = KINDS[key]
        value = getattr(original, spec.attr, None)
        if spec.multi:
            setattr(new, spec.attr, tuple(uri_map[u] for u in value if u in uri_map))
        elif value in uri_map:
            setattr(new, spec.attr, uri_map[value])


# --- pick mode ---------------------------------------------------------------------------------

def active_pick(scene) -> Optional['PickMode']:
    return getattr(scene, 'relation_pick', None) if scene is not None else None


def start_pick(scene, sources, kind: str, on_end=None) -> 'PickMode':
    """Start picking `kind` for `sources` (ends a running pick first)."""
    cancel_pick(scene)
    mode = PickMode(scene, list(sources), KINDS[kind], on_end)
    scene.relation_pick = mode
    mode._begin()
    return mode


def cancel_pick(scene):
    mode = active_pick(scene)
    if mode is not None:
        mode.cancel()


class PickMode:
    def __init__(self, scene, sources: list, kind: PickKind, on_end=None):
        self.scene = scene
        self.sources = sources
        self.kind = kind
        self.on_end = on_end
        self.hover_rep = None       # canvas item under the mouse (home item, proxy, port, tag, …)
        self.hover_target = None    # its model item (valid target)
        self.done = False

    # --- targets ---

    def accepts(self, item) -> bool:
        return item is not None and item.scene() is self.scene and self.kind.accepts(item, self.sources)

    def _candidate(self, item):
        """(drawn item, model item) for the first valid target in the item's parent chain."""
        while item is not None:
            if not layers.shown(item):
                return None
            target = model_item(item)
            if self.accepts(target):
                return item, target
            item = item.parentItem()
        return None

    def target_at(self, scene_pos: QPointF, tolerance: float = PICK_TOLERANCE):
        """(drawn item, model target) at a scene position, or (None, None)."""
        for item in self.scene.items(scene_pos):
            found = self._candidate(item)
            if found:
                return found
        if tolerance > 0:     # thin pipes, small ports and tags
            area = QRectF(scene_pos.x() - tolerance, scene_pos.y() - tolerance, 2 * tolerance, 2 * tolerance)
            for item in self.scene.items(area):
                found = self._candidate(item)
                if found:
                    return found
        return None, None

    # --- events (called by Canvas) ---

    def hover(self, scene_pos: QPointF, tolerance: float = PICK_TOLERANCE):
        rep, target = self.target_at(scene_pos, tolerance)
        if rep is not self.hover_rep:
            self.hover_rep, self.hover_target = rep, target
            self.scene.update()
        cursor = Qt.PointingHandCursor if target is not None else Qt.CrossCursor
        for view in self.scene.views():
            view.viewport().setCursor(cursor)
        if target is not None:
            self._status(f"Click to set {self.kind.title}: {target_name(target)}   (Esc to cancel)")
        else:
            self._status(self._prompt())
        return target

    def click(self, scene_pos: QPointF, tolerance: float = PICK_TOLERANCE) -> bool:
        """Left click: set the relation if there is a valid target (True), else keep picking."""
        _, target = self.target_at(scene_pos, tolerance)
        if target is None:
            self._status(f"Not a valid {self.kind.title} – click a {self.kind.hint} (Esc to cancel)")
            return False
        self.finish(target)
        return True

    def finish(self, target):
        command = set_relation_command(self.sources, self.kind.key, target)
        if command is not None and self.sources:
            self.sources[0].scene().command_history.push(command)
        verb = "added" if self.kind.multi else "set"
        self._end(f"{self.kind.title.capitalize()} of {self._source_names()} {verb}: {target_name(target)}")

    def cancel(self):
        self._end(f"Picking {self.kind.title} cancelled")

    # --- internals ---

    def _source_names(self) -> str:
        names = [target_name(s) for s in self.sources]
        return names[0] if len(names) == 1 else f"{len(names)} items"

    def _prompt(self) -> str:
        return f"Pick {self.kind.title} for {self._source_names()}: click a {self.kind.hint} (Esc to cancel)"

    def _begin(self):
        for view in self.scene.views():
            view.viewport().setCursor(Qt.CrossCursor)
        self._status(self._prompt())
        view = _current_view(self.scene)
        if view is not None:
            view.setFocus()
        self.scene.update()

    def _end(self, message: str):
        if self.done:
            return
        self.done = True
        if active_pick(self.scene) is self:
            self.scene.relation_pick = None
        for view in self.scene.views():
            view.viewport().unsetCursor()
        self.hover_rep = self.hover_target = None
        self._status(message, 4000)
        self.scene.update()
        if self.on_end is not None:
            self.on_end()

    def _status(self, text: str, timeout: int = 0):
        for view in self.scene.views():
            window = view.window()
            if hasattr(window, 'statusBar'):
                window.statusBar().showMessage(text, timeout)
                return


def _current_view(scene):
    views = scene.views()
    if not views:
        return None
    tabs = getattr(views[0].window(), 'canvas_tabs', None)
    current = tabs.currentWidget() if tabs is not None else None
    return current if current in views else views[0]


def target_name(item) -> str:
    if isinstance(item, Property):
        owner = _owner(item)
        label = item.label or str(item.inst_uri).split('#')[-1]
        return f"{label} ({relations.display_name(owner)})" if owner is not None else label
    return relations.display_name(item)


# --- geometry: where an element is drawn on a view ------------------------------------------------

def _rect_of(rep) -> QRectF:
    if is_proxy(rep) and hasattr(rep, 'width'):
        return rep.mapRectToScene(QRectF(0, 0, rep.width, rep.height))
    return rep.sceneBoundingRect()


def _connection_view(pages, conn):
    view = pages.drawn_view(conn)
    if view is None and not hasattr(conn, '_drawn_view'):
        view = pages.home_view(conn.source.connectable)
    return view


def _outline(rect: QRectF, margin=4) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect.adjusted(-margin, -margin, margin, margin), 5, 5)
    return path


def target_on(scene, target, view):
    """(anchor point, outline path) of `target` as drawn on `view` (a Page or sheet owner), or None."""
    pages = scene.pages
    if isinstance(target, Property):
        # tags are drawn on the home item only (or on the drawn connection)
        owner = _owner(target)
        if owner is None or not target.isVisible() or not layers.shown(target):
            return None
        top = owner.connectable if isinstance(owner, ConnectionPoint) else owner
        home = _connection_view(pages, top) if isinstance(top, Connection) else pages.home_view(top)
        if home is not view:
            return None
        rect = target.sceneBoundingRect()
        return rect.center(), _outline(rect, 3)
    if isinstance(target, ConnectionPoint):
        rep = pages.representation_on(target.connectable, view)
        if rep is None or not layers.shown(rep):
            return None
        point = port_scene_pos(target, rep if is_proxy(rep) else None)
        path = QPainterPath()
        path.addEllipse(point, 9, 9)
        return point, path
    if isinstance(target, Connection):
        rep = target if _connection_view(pages, target) is view else next(
            (p for p in pages.connection_proxies(target) if p.page is view and p.isVisible()), None)
        if rep is None or not rep.isVisible() or not layers.shown(target):
            return None
        point = rep.mapToScene(rep.path().pointAtPercent(0.5))
        return point, rep.mapToScene(rep.shape())
    rep = pages.representation_on(target, view)
    if rep is None or not layers.shown(rep):
        return None
    rect = _rect_of(rep)
    return rect.center(), _outline(rect)


def where_text(scene, element) -> str:
    """Where an element is drawn: page names / 'inside <equipment>' / 'not drawn'."""
    pages = scene.pages
    base = _owner(element) if isinstance(element, Property) else element
    if base is None:
        return "not drawn"
    base = base.connectable if isinstance(base, ConnectionPoint) else base
    if isinstance(base, Connection):
        view = _connection_view(pages, base)
        views = [view] if view is not None else []
        if not isinstance(element, Property):
            views += [p.page for p in pages.connection_proxies(base) if p.isVisible()]
    elif isinstance(element, Property):
        views = [pages.home_view(base)] if base.isVisible() else []
    else:
        views = [v for v, _ in pages.representations(base)]
    names = []
    for view in views:
        if view is None:
            continue
        label = getattr(view, 'label', None)
        names.append(label if label is not None else f"inside {relations.display_name(view)}")
    return ", ".join(dict.fromkeys(names)) or "not drawn"


def _clip(rect: QRectF, inside: QPointF, outside: QPointF) -> QPointF:
    """Point where the segment inside -> outside leaves rect (inside if outside is in the rect)."""
    if rect.contains(outside):
        return inside
    line = QLineF(inside, outside)
    edges = [QLineF(rect.topLeft(), rect.topRight()), QLineF(rect.topRight(), rect.bottomRight()),
             QLineF(rect.bottomRight(), rect.bottomLeft()), QLineF(rect.bottomLeft(), rect.topLeft())]
    for edge in edges:
        kind, point = line.intersects(edge)
        if kind == QLineF.BoundedIntersection:
            return point
    return inside


# line style per kind: (dash pattern, short label at the target end)
LINE_STYLES = {
    "observation": (Qt.DashLine, ""),
    "reference": (Qt.DashDotLine, "ref"),
    "observes": (Qt.DotLine, ""),
    "actuates": (Qt.DashLine, ""),
    "actuated_by": (Qt.DotLine, ""),
}
TAG_TEXT = {"observation": "observes at", "reference": "reference", "observes": "observes",
            "actuates": "actuates", "actuated_by": "commanded by"}


@dataclass
class RelationLine:
    kind: str
    source: object
    start: QPointF
    end: Optional[QPointF]      # None: target not drawn on this view, tag instead
    target: object
    view: object
    rect: QRectF                # source rectangle on this view
    text: str = ""


def relation_lines(scene, kinds=None, only_selected=False, items=None) -> list:
    """RelationLine per (relation, view of the source) for drawing. `items`: scene.items() if
    already at hand (one scan per repaint)."""
    kinds = kinds or tuple(LINE_STYLES)
    selected = {model_item(i) for i in scene.selectedItems()}
    result = []
    items = scene.items() if items is None else items
    sources = [i for i in items if isinstance(i, ConnectableItem) and not isinstance(i, DomainSpace)]
    by_uri = None      # inst_uri -> first item in stacking order, like relations.find_by_uri
    for source in sources:
        if only_selected and source not in selected:
            continue
        pairs = []
        for key in kinds:
            spec = KINDS[key]
            value = getattr(source, spec.attr, None)
            for uri in (value if spec.multi else (value,)):
                if uri is None:
                    continue
                if by_uri is None:
                    by_uri = {}
                    for item in items:
                        item_uri = getattr(item, 'inst_uri', None)
                        if item_uri is not None:
                            by_uri.setdefault(item_uri, item)
                target = by_uri.get(uri)
                if target is not None:
                    pairs.append((key, target))
        if not pairs:
            continue
        for view, rep in scene.pages.representations(source):
            if not layers.shown(rep):
                continue
            rect = _rect_of(rep)
            for key, target in pairs:
                found = target_on(scene, target, view)
                if found is not None:
                    end = found[0]
                    result.append(RelationLine(key, source, _clip(rect, rect.center(), end), end, target, view, rect))
                else:
                    text = f"{TAG_TEXT[key]}: {target_name(target)} ({where_text(scene, target)})"
                    result.append(RelationLine(key, source, rect.center(), None, target, view, rect, text))
    return result


def observation_lines(scene, only_selected: bool) -> list:
    """Relation lines of the sensor relations only (kept for callers/tests of the first version)."""
    return relation_lines(scene, ("observation", "reference", "observes"), only_selected)


def _lines_to_draw(scene, items=None) -> list:
    """`items`: optional callable returning scene.items() (shared by the overlays of one repaint)."""
    groups = {"sensor": getattr(scene, 'show_sensor_lines', False),
              "actuator": getattr(scene, 'show_actuator_lines', False)}
    all_kinds = tuple(k for k in LINE_STYLES if groups[KINDS[k].group])
    rest = tuple(k for k in LINE_STYLES if k not in all_kinds)
    selected = scene.selectedItems()
    if not all_kinds and not (rest and selected):
        return []
    every = items() if items is not None else scene.items()
    lines = relation_lines(scene, all_kinds, items=every) if all_kinds else []
    if rest and selected:
        lines += relation_lines(scene, rest, only_selected=True, items=every)
    return lines


# --- painting ----------------------------------------------------------------------------------

def paint(scene, painter: QPainter, exposed: QRectF, items=None):
    """Overlay of DiagramScene.drawForeground: pick highlight and relation lines. `items`: optional
    callable returning scene.items()."""
    painter.save()
    margin = exposed.adjusted(-400, -100, 400, 100)
    font = QFont()
    font.setPixelSize(10)
    painter.setFont(font)
    metrics = painter.fontMetrics()
    selected = {model_item(i) for i in scene.selectedItems()}
    tags = {}    # source rect -> number of tags drawn (stacked above the source)
    for line in _lines_to_draw(scene, items):
        if not margin.intersects(line.rect):
            continue
        color = ACTUATOR_COLOR if KINDS[line.kind].group == "actuator" else SENSOR_COLOR
        dash, label = LINE_STYLES[line.kind]
        if line.end is not None:
            painter.setPen(QPen(color, 1.4, dash))
            painter.setBrush(Qt.NoBrush)
            painter.drawLine(line.start, line.end)
            painter.setBrush(QBrush(color))
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(line.end, 3, 3)
            if label:
                painter.setPen(color.darker(130))
                painter.drawText(QRectF(line.end.x() + 4, line.end.y() - 14, 30, 12),
                                 Qt.AlignLeft | Qt.AlignVCenter, label)
            if line.source in selected:
                found = target_on(scene, line.target, line.view)
                if found is not None:
                    painter.setPen(QPen(color, 1.5))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawPath(found[1])
        else:
            key = (line.rect.left(), line.rect.top())
            n = tags.get(key, 0)
            tags[key] = n + 1
            width = metrics.horizontalAdvance(line.text) + 10
            box = QRectF(line.rect.left(), line.rect.top() - 18 - 17 * n, width, 15)
            painter.setPen(QPen(color, 1))
            painter.setBrush(QBrush(QColor(255, 255, 255, 235)))
            painter.drawRoundedRect(box, 7, 7)
            painter.setPen(color.darker(130))
            painter.drawText(box, Qt.AlignCenter, line.text)

    mode = active_pick(scene)
    if mode is not None:
        # sources: dashed outline on every view that draws them
        painter.setPen(QPen(PICK_COLOR, 1.5, Qt.DashLine))
        painter.setBrush(Qt.NoBrush)
        for source in mode.sources:
            if source.scene() is not scene:
                continue
            if isinstance(source, Property):        # datapoint tag (internal reference)
                if source.isVisible():
                    painter.drawPath(_outline(source.sceneBoundingRect(), 3))
                continue
            for _, rep in scene.pages.representations(source):
                painter.drawRoundedRect(_rect_of(rep).adjusted(-6, -6, 6, 6), 6, 6)
        # hovered target
        rep = mode.hover_rep
        if rep is not None and rep.scene() is scene:
            target = model_item(rep)
            if isinstance(target, ConnectionPoint):
                path = QPainterPath()
                path.addEllipse(rep.sceneBoundingRect().center(), 9, 9)
            elif isinstance(target, Connection):
                path = rep.mapToScene(rep.shape())
            elif isinstance(target, Property):
                path = _outline(rep.sceneBoundingRect(), 3)
            else:
                path = _outline(_rect_of(rep))
            fill = QColor(PICK_COLOR)
            fill.setAlpha(50)
            painter.setPen(QPen(PICK_COLOR, 2.5))
            painter.setBrush(QBrush(fill))
            painter.drawPath(path)
    painter.restore()
