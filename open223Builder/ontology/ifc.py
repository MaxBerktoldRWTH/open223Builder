"""
IFC reference pattern on 223P nodes and the ifcOWL class terms, used by save/load, the IFC import
(the graph comes from open223-ifc, ontology/ifc_converter.py), the *IFC Metadata* tab and the export filter.

    GlobalId -> ref:hasExternalReference [ a ref:IFCReference ; ref:ifcGlobalID ; ref:ifcName ;
                                           ref:hasIfcProjectReference <project> ;
                                           ifc:longName ; ifc:description ; ifc:objectType ; ifc:tag ;
                                           ifc:typeName ; ifc:spatialContainer ]   (optional strings)
    IFC class / PredefinedType -> extra `rdf:type ifc:<IfcClass>` and `ifc:predefinedType ifc:<VALUE>`
                                  on the 223P node (ifcOWL IFC4 ADD2_TC1, see `IFCOWL`)

No ifcopenshell needed (reading IFC files is done by open223-ifc).
"""
from dataclasses import dataclass
from typing import Optional

from rdflib import BNode, Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, RDFS, XSD

from open223Builder.ontology.brick import REF

IFC_PROJECT_PREFIX = "urn:ifc:project:"
# ifcOWL namespace for the IFC class of an element. buildingSMART publishes ifcOWL up to IFC4 only (no
# official IFC4X3 ifcOWL yet), so IFC4X3 files use it too; classes / enum values that do not exist in
# IFC4 are left out (by open223-ifc).
IFCOWL = Namespace("https://standards.buildingsmart.org/IFC/DEV/IFC4/ADD2_TC1/OWL#")
# short property for the PredefinedType (ifcOWL itself only has one per class, predefinedType_<IfcClass>;
# that long form is still read)
PREDEFINED_TYPE = IFCOWL["predefinedType"]


class IfcImportError(Exception):
    """File cannot be read (ifcopenshell missing, wrong schema, parse error)."""


def ifcopenshell_available() -> bool:
    try:
        import ifcopenshell  # noqa: F401
        return True
    except ImportError:
        return False


def _text(value) -> str:
    return str(value).strip() if value is not None else ""


# --- IFC reference on a 223P node (Brick ref: vocabulary) --------------------------------------

@dataclass
class IfcReference:
    global_id: str
    name: str = ""
    project_id: str = ""
    file_location: str = ""
    ifc_class: str = ""             # e.g. "IfcAirTerminal" -> rdf:type ifc:IfcAirTerminal
    predefined_type: str = ""       # e.g. "DIFFUSER" -> ifc:predefinedType ifc:DIFFUSER
    # descriptive IFC attributes, kept for display only (IFC metadata tab); see METADATA_PREDICATES
    long_name: str = ""             # IfcSpatialElement.LongName (rooms: "Office")
    description: str = ""           # IfcRoot.Description
    object_type: str = ""           # IfcObject.ObjectType (USERDEFINED types, Revit family:type)
    tag: str = ""                   # IfcElement.Tag (Revit: element id)
    type_name: str = ""             # Name of the IfcTypeObject (IfcRelDefinesByType)
    container: str = ""             # spatial parent, e.g. "IfcBuildingStorey 01 OG"

    def copy(self) -> "IfcReference":
        return IfcReference(**self.__dict__)


# Short ifc: predicates on the ref:IFCReference node for the descriptive attributes. Like
# ifc:predefinedType they are NOT ifcOWL terms (ifcOWL has e.g. ifc:longName_IfcSpatialElement with an
# IfcLabel node as value); they carry plain xsd:string literals. Field name -> predicate.
METADATA_PREDICATES = {
    "long_name": IFCOWL["longName"],
    "description": IFCOWL["description"],
    "object_type": IFCOWL["objectType"],
    "tag": IFCOWL["tag"],
    "type_name": IFCOWL["typeName"],
    "container": IFCOWL["spatialContainer"],
}


def project_iri(project_id: str) -> URIRef:
    return URIRef(IFC_PROJECT_PREFIX + project_id)


def write_ifc_reference(g: Graph, subject, ref: IfcReference):
    """subject ref:hasExternalReference [ a ref:IFCReference ; ... ] (+ the ref:ifcProject node),
    and the ifcOWL class / PredefinedType of the element on the subject itself."""
    if ref.ifc_class:
        g.bind("ifc", IFCOWL)
        g.add((subject, RDF.type, IFCOWL[ref.ifc_class]))
        if ref.predefined_type:
            g.add((subject, PREDEFINED_TYPE, IFCOWL[ref.predefined_type]))
    node = BNode()
    g.add((subject, REF.hasExternalReference, node))
    g.add((node, RDF.type, REF.IFCReference))
    g.add((node, REF.ifcGlobalID, Literal(ref.global_id, datatype=XSD.string)))
    if ref.name:
        g.add((node, REF.ifcName, Literal(ref.name, datatype=XSD.string)))
    for field_name, predicate in METADATA_PREDICATES.items():
        value = getattr(ref, field_name, "")
        if value:
            g.bind("ifc", IFCOWL)
            g.add((node, predicate, Literal(value, datatype=XSD.string)))
    if ref.project_id:
        project = project_iri(ref.project_id)
        g.add((node, REF.hasIfcProjectReference, project))
        g.add((project, RDF.type, REF.ifcProject))
        g.add((project, REF.ifcProjectID, Literal(ref.project_id, datatype=XSD.string)))
        if ref.file_location:
            g.add((project, REF.ifcFileLocation, Literal(ref.file_location, datatype=XSD.string)))


DCTERMS_IDENTIFIER = URIRef("http://purl.org/dc/terms/identifier")


def looks_like_global_id(text: str) -> bool:
    """IFC GlobalId: 22 characters of the IFC base64 alphabet (0-9 A-Z a-z _ $)."""
    return len(text) == 22 and all(c.isalnum() or c in "_$" for c in text)


def reference_from_identifier(g: Graph, subject) -> Optional[IfcReference]:
    """dcterms:identifier = GlobalId (as a mapping may write it) -> IfcReference without project."""
    for value in g.objects(subject, DCTERMS_IDENTIFIER):
        text = str(value)
        if looks_like_global_id(text):
            label = g.value(subject, RDFS.label)
            ifc_class, predefined = read_ifc_class(g, subject)
            return IfcReference(global_id=text, name=str(label) if label is not None else "",
                                ifc_class=ifc_class, predefined_type=predefined)
    return None


def read_ifc_class(g: Graph, subject) -> tuple:
    """(IFC class, PredefinedType) from the subject's ifcOWL type, ("", "") if none."""
    ns = str(IFCOWL)
    for t in g.objects(subject, RDF.type):
        if isinstance(t, URIRef) and str(t).startswith(ns):
            cls = str(t)[len(ns):]
            value = g.value(subject, PREDEFINED_TYPE) or g.value(subject, IFCOWL["predefinedType_" + cls])
            predefined = str(value)[len(ns):] if value is not None and str(value).startswith(ns) else ""
            return cls, predefined
    return "", ""


def is_ifc_owl(term) -> bool:
    return isinstance(term, URIRef) and str(term).startswith(str(IFCOWL))


def read_ifc_reference(g: Graph, subject) -> Optional[IfcReference]:
    for node in g.objects(subject, REF.hasExternalReference):
        if (node, RDF.type, REF.IFCReference) not in g:
            continue
        global_id = g.value(node, REF.ifcGlobalID)
        if global_id is None:
            continue
        project = g.value(node, REF.hasIfcProjectReference)
        project_id = g.value(project, REF.ifcProjectID) if project is not None else None
        location = g.value(project, REF.ifcFileLocation) if project is not None else None
        name = g.value(node, REF.ifcName)
        ifc_class, predefined = read_ifc_class(g, subject)
        meta = {}
        for field_name, predicate in METADATA_PREDICATES.items():
            value = g.value(node, predicate)
            if value is not None:
                meta[field_name] = str(value)
        return IfcReference(global_id=str(global_id), name=str(name) if name is not None else "",
                            project_id=str(project_id) if project_id is not None else "",
                            file_location=str(location) if location is not None else "",
                            ifc_class=ifc_class, predefined_type=predefined, **meta)
    return None
