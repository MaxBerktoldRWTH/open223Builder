"""
First layout for a model without a (good) diagram, split into pages by discipline.

Every top-level element goes onto one page – Air, Hydronic, Electrical or Lighting – chosen by the
media of its ports (domain spaces: by domain; sensors/actuators: page of what they observe/actuate;
rooms: page of most of their domain spaces). The first non-empty page is the main page. Each page is
then laid out with the app's auto layout (app/layout/auto_layout.place_now), contained equipment on
interior sheets as usual. Connections between pages show as page-reference stubs in the app.

Usage (needs PySide6; runs headless):
    python tools/layout_pages.py IN.ttl OUT.ttl
OUT may equal IN. Existing visu: layout of IN is replaced.
"""
import contextlib
import io
import os
import sys
from collections import Counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QPointF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from open223Builder.app.window import DiagramScene, load_from_turtle, scene_to_graph  # noqa: E402
from open223Builder.app.scene.commands import CommandHistory  # noqa: E402
from open223Builder.app.scene.items import (  # noqa: E402
    ConnectableItem, Connection, ConnectionPoint, DomainSpace, PhysicalSpace)
from open223Builder.app.scene import relations  # noqa: E402
from open223Builder.app.scene.pages import PAGE_STRIDE  # noqa: E402
from open223Builder.app.scene.canvas_settings import grow_to_content  # noqa: E402
from open223Builder.app.layout import auto_layout  # noqa: E402

PAGES = ("Air", "Hydronic", "Electrical", "Lighting")
DOMAINS = {"Domain-HVAC": "Air", "Domain-Lighting": "Lighting", "Domain-Electrical": "Electrical"}
PARK_X = 40000          # unplaced items wait here (inside their page band, away from the layout)


def medium_page(medium) -> str:
    name = str(medium or "").split("#")[-1]
    if "Air" in name:
        return "Air"
    if "Light" in name:
        return "Lighting"
    if any(k in name for k in ("Water", "Glycol", "Refrigerant", "Steam", "Fluid")):
        return "Hydronic"
    if any(k in name for k in ("Electric", "AC-", "DC-")):
        return "Electrical"
    return ""


def item_page(item) -> str:
    if isinstance(item, DomainSpace):
        return DOMAINS.get(str(item.domain).split("#")[-1], "")
    pages = Counter(medium_page(cp.medium) for cp in getattr(item, 'connection_points', []))
    pages.pop("", None)
    for name in PAGES:          # air handling wins over the coils' water, light over the supply
        if name in pages and name in ("Air", "Lighting"):
            return name
    return pages.most_common(1)[0][0] if pages else ""


def main(src, dst):
    app = QApplication.instance() or QApplication([])  # noqa: F841
    scene = DiagramScene()
    scene.command_history = CommandHistory()
    with contextlib.redirect_stdout(io.StringIO()):
        if not load_from_turtle(scene, src, remap_uris=False):
            sys.exit(f"could not load {src}")

    sheets = scene.sheets
    by_uri, cp_owner = {}, {}
    for it in scene.items():
        if isinstance(it, ConnectionPoint):
            cp_owner[it.inst_uri] = it.connectable
        elif isinstance(it, (ConnectableItem, PhysicalSpace)) and it.parentItem() is None:
            by_uri[it.inst_uri] = it
    on_sheet = {i for i in by_uri.values() if sheets.sheet_of(i) is not None or relations.container_of(i, scene)}

    def top(item):
        while item is not None and item in on_sheet:
            item = relations.container_of(item, scene)
        return item

    elements = [i for i in by_uri.values() if i not in on_sheet]
    page_of = {i: item_page(i) for i in elements if not isinstance(i, PhysicalSpace)}
    # equipment on sheets decides for its container if the container itself has no ports
    for kid in on_sheet:
        container = top(kid)
        if container is not None and not page_of.get(container):
            page_of[container] = item_page(kid)
    for _ in range(2):          # sensors/actuators follow their target (targets may be sensors too)
        for i in elements:
            if page_of.get(i) or isinstance(i, (PhysicalSpace, DomainSpace)):
                continue
            for attr in ('observation_location_uri', 'actuates_uri'):
                uri = getattr(i, attr, None)
                target = top(by_uri.get(uri) or cp_owner.get(uri))
                if target is not None and page_of.get(target):
                    page_of[i] = page_of[target]
                    break
    for room in [i for i in elements if isinstance(i, PhysicalSpace)]:
        votes = Counter(page_of.get(by_uri.get(d)) for d in room.enclosed_domain_spaces)
        votes.pop(None, None)
        votes.pop("", None)
        page_of[room] = votes.most_common(1)[0][0] if votes else ""
    used = [p for p in PAGES if p in page_of.values()] or ["Main"]
    for i in elements:
        if page_of.get(i) not in used:
            page_of[i] = used[0]
    # junctions go where most of their branches end (e.g. a lighting circuit onto the Lighting page)
    links = [(c.source.connectable, c.target.connectable) for c in scene.items() if isinstance(c, Connection)]
    for j in [i for i in elements if getattr(i, 'is_junction', False)]:
        votes = Counter(page_of.get(top(b if a is j else a)) for a, b in links if j in (a, b))
        votes.pop(None, None)
        if votes:
            page_of[j] = votes.most_common(1)[0][0]

    # pages: the first discipline is the main page
    pages = {used[0]: scene.pages.main}
    scene.pages.main.label = used[0]
    for name in used[1:]:
        page = scene.pages.new_page(name)
        scene.pages.pages.append(page)
        pages[name] = page

    # park everything inside its page band, then lay out page by page
    for name, page in pages.items():
        members = [i for i in elements if page_of[i] == name]
        for i in members:
            i.setPos(QPointF(page.origin.x() + PARK_X, i.pos().y()))
    grid = 25.0
    for name, page in pages.items():
        members = [i for i in elements if page_of[i] == name]
        targets = members + [k for k in on_sheet if top(k) in members]
        with contextlib.redirect_stdout(io.StringIO()):
            auto_layout.place_now(scene, targets, origin=(page.origin.x() + 2 * grid, 2 * grid))
        print(f"page {name}: {len(members)} elements")

    # pages start small and grow to their content
    scene.canvas_width, scene.canvas_height = 1000, 700
    for page in pages.values():
        if not page.is_main:
            page.width, page.height = 1000, 700
    scene.pages.refresh()
    for it in scene.items():
        if isinstance(it, (ConnectableItem, PhysicalSpace)) and it.parentItem() is None and it not in on_sheet:
            x = it.pos().x() % PAGE_STRIDE
            if x > 5000:
                print("  warning: not placed:", type(it).__name__, it.label, round(it.pos().x()), round(it.pos().y()), it.isVisible())
    grow_to_content(scene)

    with contextlib.redirect_stdout(io.StringIO()):
        g = scene_to_graph(scene)
    import rdflib
    for prefix, ns in rdflib.Graph().parse(src).namespaces():     # keep the source's prefixes (psm:, g36:, …)
        if prefix and not any(str(n) == str(ns) for _, n in g.namespaces()):
            g.bind(prefix, ns)
    header = ""
    with open(src, encoding="utf-8") as f:
        for line in f:
            if not line.startswith("#"):
                break
            header += line
    body = g.serialize(format="turtle")
    with open(dst, "w", encoding="utf-8") as f:
        f.write(header + ("\n" if header else "") + body)
    print(dst, "pages:", ", ".join(f"{p.label} {p.width}x{p.height}" for p in scene.pages.ordered()))


if __name__ == "__main__":
    main(*sys.argv[1:3])
