"""Prepare a model from https://models.open223.info for the builder.

Adds the connection-point links the loader needs, derived from s223:cnx (hasConnectionPoint /
isConnectionPointOf / connectsAt / connectsThrough), splits connections with > 2 ends into a junction
plus two-ended branches (the builder draws point-to-point only), drops redundant superclasses
(s223:Connection, s223:Equipment) and adds rough visu: positions (grid; tidy by hand).
Usage: python tools/import_open223_model.py SRC.ttl DST.ttl SOURCE_URL
"""
import sys
import rdflib
from rdflib import RDF, RDFS, Literal, URIRef, XSD

from open223Builder.core.namespaces import S223, VISU

CONN = {S223.Connection, S223.Duct, S223.Pipe, S223.ElectricWire, S223.Conductor}
SKIP = {S223.Zone, S223.System, S223.PhysicalSpace, S223.DomainSpace}


def local(t):
    return str(t).split("#")[-1]


JUNCTION_CP = {S223.OutletConnectionPoint: S223.InletConnectionPoint,      # end flows into the branch
               S223.InletConnectionPoint: S223.OutletConnectionPoint}


def split_branches(g, types, is_conn):
    """The builder draws point-to-point connections only. A connection with n > 2 ends becomes a
    s223:Junction (named <connection>-junction) plus n two-ended connections of the same class/medium;
    the original connection IRI is kept for the first branch (so its properties stay attached)."""
    for conn in sorted(n for n in list(types) if is_conn(n)):
        ends = sorted(g.objects(conn, S223.connectsAt), key=str)
        if len(ends) <= 2:
            continue
        medium = g.value(conn, S223.hasMedium)
        label = str(g.value(conn, RDFS.label) or local(conn))
        conn_types = [t for t in g.objects(conn, RDF.type)]
        junction = URIRef(f"{conn}-junction")
        g.add((junction, RDF.type, S223.Junction))
        g.add((junction, RDFS.label, Literal(f"{label} junction")))
        if medium is not None:
            g.add((junction, S223.hasMedium, medium))
        types[junction] = {S223.Junction}
        # branches inside one piece of equipment (e.g. the mixing box of an AHU): the junction is too
        containers = {g.value(predicate=S223.contains, object=g.value(e, S223.isConnectionPointOf)) for e in ends}
        if len(containers) == 1 and None not in containers:
            g.add((containers.pop(), S223.contains, junction))
        for i, end in enumerate(ends, 1):
            branch = conn if i == 1 else URIRef(f"{conn}-{i}")
            if i > 1:
                for t in conn_types:
                    g.add((branch, RDF.type, t))
                g.add((branch, RDFS.label, Literal(f"{label} {i}")))
                if medium is not None:
                    g.add((branch, S223.hasMedium, medium))
                types[branch] = set(conn_types)
                for p in (S223.connectsAt, S223.cnx):
                    g.remove((conn, p, end))
                for p in (S223.connectsThrough, S223.cnx):
                    g.remove((end, p, conn))
                g.add((branch, S223.connectsAt, end)); g.add((end, S223.connectsThrough, branch))
            end_type = next((t for t in g.objects(end, RDF.type) if t in JUNCTION_CP), None)
            cp = URIRef(f"{junction}-cp{i}")
            g.add((cp, RDF.type, JUNCTION_CP.get(end_type, S223.BidirectionalConnectionPoint)))
            g.add((cp, RDFS.label, Literal(f"{label} junction cp{i}")))
            cp_medium = g.value(end, S223.hasMedium) or medium
            if cp_medium is not None:
                g.add((cp, S223.hasMedium, cp_medium))
            g.add((junction, S223.hasConnectionPoint, cp)); g.add((cp, S223.isConnectionPointOf, junction))
            g.add((branch, S223.connectsAt, cp)); g.add((cp, S223.connectsThrough, branch))


def main(src, dst, source_url):
    g = rdflib.Graph()
    g.parse(src)
    types = {}
    for s, o in g.subject_objects(RDF.type):
        types.setdefault(s, set()).add(o)
    for n, ts in types.items():     # s223:Connection next to Duct/Pipe/...: redundant, builder keeps one class
        if S223.Connection in ts and len(ts & CONN) > 1:
            g.remove((n, RDF.type, S223.Connection))
    is_cp = lambda n: any(local(t).endswith("ConnectionPoint") for t in types.get(n, ()))
    is_conn = lambda n: bool(types.get(n, set()) & CONN)

    # explicit links in the source: complete the inverse the loader reads
    # (hasBoundaryConnectionPoint / hasOptionalConnectionPoint of systems are not ownership: kept as they are)
    for x, y in list(g.subject_objects(S223.hasConnectionPoint)):
        g.add((y, S223.isConnectionPointOf, x))
    for x, y in list(g.subject_objects(S223.isConnectionPointOf)):
        g.add((y, S223.hasConnectionPoint, x))
    for x, y in list(g.subject_objects(S223.connectsThrough)):
        g.add((y, S223.connectsAt, x))
    for x, y in list(g.subject_objects(S223.connectsAt)):
        g.add((y, S223.connectsThrough, x))

    for a, b in list(g.subject_objects(S223.cnx)):
        for x, y in ((a, b), (b, a)):
            if is_cp(x) and is_conn(y):
                g.add((x, S223.connectsThrough, y)); g.add((y, S223.connectsAt, x))
            elif is_cp(y) and not is_cp(x) and not is_conn(x) and x in types:
                g.add((x, S223.hasConnectionPoint, y)); g.add((y, S223.isConnectionPointOf, x))

    for n, ts in types.items():     # s223:Equipment next to a more specific class (e.g. s223:Filter): redundant
        if S223.Equipment in ts and len({t for t in ts if str(t).startswith(str(S223))}) > 1:
            g.remove((n, RDF.type, S223.Equipment))
            ts.discard(S223.Equipment)

    split_branches(g, types, is_conn)

    # properties without an owner (the builder draws a property as a tag on its owner): an actuated
    # property belongs to the equipment it commands, an observed one to the observation location
    owned = set(g.objects(None, S223.hasProperty))
    for owner_of, pred in ((lambda s: s, S223.actuatedByProperty),
                           (lambda s: g.value(s, S223.hasObservationLocation), S223.observes)):
        for s, prop in sorted(g.subject_objects(pred)):
            owner = owner_of(s)
            if prop not in owned and owner is not None:
                g.add((owner, S223.hasProperty, prop))
                owned.add(prop)
    loose = [p for p, t in g.subject_objects(RDF.type) if "Property" in local(t) and p not in owned]
    if loose:
        print(f"  {len(set(loose))} properties without owner (not drawn):",
              ", ".join(sorted({local(p) for p in loose})[:8]))

    # the builder saves a connection with the medium of its outlet end; align the file with that
    for conn in [n for n in list(types) if is_conn(n)]:
        outlet = next((e for e in g.objects(conn, S223.connectsAt)
                       if (e, RDF.type, S223.OutletConnectionPoint) in g), None)
        cp_medium = g.value(outlet, S223.hasMedium) if outlet is not None else None
        if cp_medium is not None and g.value(conn, S223.hasMedium) != cp_medium:
            g.set((conn, S223.hasMedium, cp_medium))

    def is_equipment(n):
        ts = types.get(n, set())
        s223 = {t for t in ts if str(t).startswith(str(S223))}
        return bool(s223) and not (s223 & (CONN | SKIP)) and not is_cp(n) \
            and not any("Property" in local(t) for t in s223)

    def pos(n, x, y, w=None, h=None):
        g.add((n, VISU.positionX, Literal(float(x), datatype=XSD.float)))
        g.add((n, VISU.positionY, Literal(float(y), datatype=XSD.float)))
        if w: g.add((n, VISU.width, Literal(float(w), datatype=XSD.float)))
        if h: g.add((n, VISU.height, Literal(float(h), datatype=XSD.float)))

    spaces = sorted(n for n, ts in types.items() if S223.PhysicalSpace in ts)
    domains = sorted(n for n, ts in types.items() if S223.DomainSpace in ts)
    for i, n in enumerate(spaces):
        pos(n, i * 300, 0, 250, 100)
    for i, n in enumerate(domains):
        pos(n, i * 300, 150, 200, 75)

    equipment = sorted(n for n in types if is_equipment(n))
    devices = [n for n in equipment if types[n] & {S223.Sensor, S223.Actuator, S223.DifferentialSensor, S223.Controller}]
    main_eq = [n for n in equipment if n not in devices]
    y0 = 350
    for rows in (main_eq, devices):
        for i, n in enumerate(rows):
            pos(n, (i % 8) * 200, y0 + (i // 8) * 175)
        y0 += ((len(rows) + 7) // 8) * 175 + 100

    g.bind("visu", VISU)
    g.serialize(dst, format="turtle")
    with open(dst, encoding="utf-8") as f:
        body = f.read()
    with open(dst, "w", encoding="utf-8") as f:
        f.write(f"# Source: {source_url}\n# Added for open223 Builder: connection-point links derived from s223:cnx "
                f"and rough visu: layout (positions guessed).\n\n" + body)
    print(dst, len(g), "triples,", len(equipment), "equipment,", len(spaces), "spaces")


if __name__ == "__main__":
    main(*sys.argv[1:4])
