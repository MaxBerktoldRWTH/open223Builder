"""
*Reasoned Graph* dock: SPARQL queries on the reasoned model.

The graph comes from live validation (piggyback, see LiveValidator / S223Validator.validate_and_reason):
model without layout + 223P rule inferences (cnx, connectedTo, hasMedium, inverse relations, ...) + QUDT
context + 223P/Brick class hierarchy. Each run delivers a new graph that is only read afterwards, so
queries run in their own worker thread while the next validation builds the next graph.

Pure helpers (`run_query`, `term_text`, `EXAMPLES`, `PREFIXES`) are usable without widgets.
"""

import time

import rdflib
from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot
from PySide6.QtGui import QColor, QFont, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QHBoxLayout, QLabel, QMenu, QPlainTextEdit, QPushButton, QSplitter,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget
)
from PySide6.QtGui import QShortcut

from open223Builder.core.namespaces import (
    BACNET, BLDG, BRICK, FLOW, IFCOWL, OWL, QUDT, QUDTQK, QUDTU, RDF, RDFS, REF, S223, XSD,
)

MAX_ROWS = 5000

PREFIXES = {
    prefix: str(ns) for prefix, ns in {
        "s223": S223, "bldg": BLDG, "rdf": RDF, "rdfs": RDFS, "owl": OWL, "xsd": XSD,
        "qudt": QUDT, "unit": QUDTU, "quantitykind": QUDTQK,
        "brick": BRICK, "ref": REF, "bacnet": BACNET, "ifc": IFCOWL, "flow": FLOW,
    }.items()
}

EXAMPLES = [
    ("Equipment (incl. subclasses)",
     "SELECT ?equipment ?label ?class WHERE {\n"
     "  ?equipment a ?class .\n"
     "  ?class rdfs:subClassOf* s223:Equipment .\n"
     "  OPTIONAL { ?equipment rdfs:label ?label }\n"
     "} ORDER BY ?class ?label"),
    ("Flow: what feeds what (connectedTo)",
     "SELECT ?from ?fromLabel ?to ?toLabel WHERE {\n"
     "  ?from s223:connectedTo ?to .\n"
     "  OPTIONAL { ?from rdfs:label ?fromLabel }\n"
     "  OPTIONAL { ?to rdfs:label ?toLabel }\n"
     "} ORDER BY ?fromLabel"),
    # open223-flow relations (../open223-flow/flow.ttl): one edge per Connection, typed by medium and role,
    # through the parts of containers, never out of a room – so `+` paths stay meaningful
    ("Flow: direct edges by medium / role (open223-flow)",
     "SELECT ?from ?fromLabel ?relation ?to ?toLabel WHERE {\n"
     "  ?from ?relation ?to .\n"
     "  FILTER (STRSTARTS(STR(?relation), \"" + str(FLOW) + "\") && ?relation != flow:feeds)\n"
     "  OPTIONAL { ?from rdfs:label ?fromLabel }\n"
     "  OPTIONAL { ?to rdfs:label ?toLabel }\n"
     "} ORDER BY ?relation ?fromLabel"),
    ("Flow: terminal units supplied by each AHU",
     "SELECT DISTINCT ?ahu ?ahuLabel ?terminal ?terminalLabel WHERE {\n"
     "  ?ahu a/rdfs:subClassOf* s223:AirHandlingUnit ; s223:contains* ?part .\n"
     "  ?part flow:suppliesAir+ ?terminal .\n"
     "  ?terminal a/rdfs:subClassOf* s223:TerminalUnit .\n"
     "  OPTIONAL { ?ahu rdfs:label ?ahuLabel }\n"
     "  OPTIONAL { ?terminal rdfs:label ?terminalLabel }\n"
     "} ORDER BY ?ahuLabel ?terminalLabel"),
    ("Flow: rooms reached downstream of each terminal",
     "SELECT DISTINCT ?terminal ?terminalLabel ?room ?roomLabel WHERE {\n"
     "  ?terminal a/rdfs:subClassOf* s223:TerminalUnit ; flow:feeds+ ?ds .\n"
     "  ?ds a s223:DomainSpace .\n"
     "  OPTIONAL { ?room s223:encloses ?ds . OPTIONAL { ?room rdfs:label ?roomLabel } }\n"
     "  OPTIONAL { ?terminal rdfs:label ?terminalLabel }\n"
     "} ORDER BY ?terminalLabel"),
    ("Flow: coils on each water supply path",
     "SELECT DISTINCT ?source ?sourceLabel ?coil ?coilLabel WHERE {\n"
     "  ?source flow:suppliesWater ?first .\n"
     "  FILTER NOT EXISTS { ?upstream flow:suppliesWater ?source }\n"
     "  ?source flow:suppliesWater+ ?coil .\n"
     "  ?coil a/rdfs:subClassOf* s223:Coil .\n"
     "  OPTIONAL { ?source rdfs:label ?sourceLabel }\n"
     "  OPTIONAL { ?coil rdfs:label ?coilLabel }\n"
     "} ORDER BY ?sourceLabel ?coilLabel"),
    ("Medium of every connection (inferred)",
     "SELECT ?connection ?label ?medium WHERE {\n"
     "  ?connection a/rdfs:subClassOf* s223:Connection ;\n"
     "              s223:hasMedium ?medium .\n"
     "  OPTIONAL { ?connection rdfs:label ?label }\n"
     "} ORDER BY ?medium"),
    ("Sensors: observed property and location",
     "SELECT ?sensor ?label ?property ?location WHERE {\n"
     "  ?sensor a/rdfs:subClassOf* s223:Sensor .\n"
     "  OPTIONAL { ?sensor rdfs:label ?label }\n"
     "  OPTIONAL { ?sensor s223:observes ?property }\n"
     "  OPTIONAL { ?sensor s223:hasObservationLocation ?location }\n"
     "}"),
    ("Equipment per room (hasPhysicalLocation)",
     "SELECT ?room ?roomLabel ?equipment ?label WHERE {\n"
     "  ?equipment s223:hasPhysicalLocation ?room .\n"
     "  OPTIONAL { ?room rdfs:label ?roomLabel }\n"
     "  OPTIONAL { ?equipment rdfs:label ?label }\n"
     "} ORDER BY ?roomLabel"),
    ("Properties with unit and BACnet reference",
     "SELECT ?owner ?property ?label ?unit ?reference WHERE {\n"
     "  ?owner s223:hasProperty ?property .\n"
     "  OPTIONAL { ?property rdfs:label ?label }\n"
     "  OPTIONAL { ?property qudt:hasUnit ?unit }\n"
     "  OPTIONAL { ?property s223:hasExternalReference ?reference }\n"
     "}"),
    ("Triples per predicate",
     "SELECT ?predicate (COUNT(*) AS ?count) WHERE {\n"
     "  ?s ?predicate ?o .\n"
     "} GROUP BY ?predicate ORDER BY DESC(?count)"),
]


def run_query(graph: rdflib.Graph, text: str, max_rows: int = MAX_ROWS):
    """
    Runs SPARQL on `graph` (PREFIXES predeclared). Returns (columns, rows, truncated); rows hold rdflib
    terms (None for unbound). ASK gives one row [Literal(bool)], CONSTRUCT/DESCRIBE rows (s, p, o).
    """
    result = graph.query(text, initNs=PREFIXES)
    if result.type == "ASK":
        return ["ask"], [[rdflib.Literal(bool(result.askAnswer))]], False
    if result.type in ("CONSTRUCT", "DESCRIBE"):
        columns, source = ["subject", "predicate", "object"], (list(t) for t in result.graph)
    else:
        columns = [str(v) for v in result.vars]
        source = ([row[i] if i < len(row) else None for i in range(len(columns))] for row in result)
    rows = []
    for row in source:
        if len(rows) >= max_rows:
            return columns, rows, True
        rows.append(row)
    return columns, rows, False


def term_text(term, namespace_manager=None) -> str:
    """Short display form: prefixed IRI, plain literal value, '' for unbound."""
    if term is None:
        return ""
    if isinstance(term, rdflib.URIRef):
        if namespace_manager is not None:
            try:
                return term.n3(namespace_manager)
            except Exception:
                pass
        return str(term)
    if isinstance(term, rdflib.BNode):
        return f"_:{term}"
    return str(term)


class _QueryWorker(QObject):
    finished = Signal(int, object, object, bool, float)   # id, columns, rows, truncated, seconds
    failed = Signal(int, str)

    @Slot(int, object, str)
    def run(self, query_id, graph, text):
        start = time.time()
        try:
            columns, rows, truncated = run_query(graph, text)
            self.finished.emit(query_id, columns, rows, truncated, time.time() - start)
        except Exception as e:
            self.failed.emit(query_id, f"{type(e).__name__}: {e}")


class QueryPanel(QWidget):
    """
    Editor + result table. `reveal(uri)` (from the main window) selects a model element; `refresh()`
    asks for a new reasoned graph (runs validation now). Call `set_graph(graph, token)` with every new
    reasoned graph and `set_model_token(token)` after every model change (marks the graph outdated).
    """
    _request = Signal(int, object, str)

    def __init__(self, reveal=None, refresh=None, parent=None):
        super().__init__(parent)
        self.reveal = reveal
        self.refresh = refresh
        self.graph = None
        self.graph_token = None
        self.model_token = None
        self.graph_time = None
        self._query_id = 0
        self.columns, self.rows = [], []

        self._thread = QThread(self)
        self._worker = _QueryWorker()
        self._worker.moveToThread(self._thread)
        self._request.connect(self._worker.run)
        self._worker.finished.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._thread.start()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        top = QHBoxLayout()
        self.graph_label = QLabel("No reasoned graph yet – validate the model (F5).")
        self.graph_label.setToolTip("Model without layout + 223P rule inferences + QUDT context + "
                                    "223P/Brick class hierarchy, produced by every validation run")
        top.addWidget(self.graph_label, 1)
        self.examples = QComboBox()
        self.examples.addItem("Examples…")
        for title, _ in EXAMPLES:
            self.examples.addItem(title)
        self.examples.activated.connect(self._load_example)
        top.addWidget(self.examples)
        self.update_button = QPushButton("Update Graph")
        self.update_button.setToolTip("Validate now; the reasoned graph is produced by every validation run")
        self.update_button.clicked.connect(lambda: self.refresh and self.refresh())
        top.addWidget(self.update_button)
        self.export_button = QPushButton("Save Graph…")
        self.export_button.setToolTip("Write the reasoned graph as Turtle")
        self.export_button.clicked.connect(self._save_graph)
        top.addWidget(self.export_button)
        self.run_button = QPushButton("Run (Ctrl+Enter)")
        self.run_button.clicked.connect(self.run_query)
        top.addWidget(self.run_button)
        layout.addLayout(top)

        splitter = QSplitter(Qt.Vertical)
        self.editor = QPlainTextEdit()
        font = QFont("Consolas")
        font.setStyleHint(QFont.Monospace)
        self.editor.setFont(font)
        self.editor.setPlainText(EXAMPLES[0][1])
        self.editor.setToolTip("SPARQL; prefixes " + ", ".join(sorted(PREFIXES)) + " are predeclared")
        splitter.addWidget(self.editor)
        bottom = QWidget()
        bottom_layout = QVBoxLayout(bottom)
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        self.status = QLabel("")
        bottom_layout.addWidget(self.status)
        self.table = QTreeWidget()
        self.table.setRootIsDecorated(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.itemDoubleClicked.connect(self._on_double_click)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        bottom_layout.addWidget(self.table)
        splitter.addWidget(bottom)
        splitter.setSizes([120, 240])
        layout.addWidget(splitter)

        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(keys), self, self.run_query, context=Qt.WidgetWithChildrenShortcut)
        self._update_label()

    # --- graph state -------------------------------------------------------------------

    def set_graph(self, graph, token=None):
        self.graph = graph
        self.graph_token = token
        self.graph_time = time.strftime("%H:%M:%S")
        self._update_label()

    def set_model_token(self, token):
        self.model_token = token
        self._update_label()

    def is_outdated(self) -> bool:
        return self.graph is not None and self.graph_token != self.model_token

    def _update_label(self):
        if self.graph is None:
            self.graph_label.setText("No reasoned graph yet – validate the model (F5).")
            return
        text = f"Reasoned graph: {len(self.graph)} triples, {self.graph_time}"
        if self.is_outdated():
            text += " – <span style='color:#c88200'>outdated (model changed since)</span>"
        self.graph_label.setText(text)

    # --- queries -----------------------------------------------------------------------

    def _load_example(self, index):
        if index > 0:
            self.editor.setPlainText(EXAMPLES[index - 1][1])
            self.examples.setCurrentIndex(0)
            self.run_query()

    def run_query(self):
        if self.graph is None:
            self.status.setText("No reasoned graph yet – click *Update Graph* or validate (F5).")
            return
        self._query_id += 1
        self.status.setText("Running…")
        self._request.emit(self._query_id, self.graph, self.editor.toPlainText())

    @Slot(int, object, object, bool, float)
    def _on_finished(self, query_id, columns, rows, truncated, elapsed):
        if query_id != self._query_id:
            return      # an older query finished after a newer one was started
        self.columns, self.rows = columns, rows
        nm = self.graph.namespace_manager if self.graph is not None else None
        self.table.setSortingEnabled(False)
        self.table.clear()
        self.table.setColumnCount(len(columns))
        self.table.setHeaderLabels(columns)
        for index, row in enumerate(rows):
            item = QTreeWidgetItem([term_text(term, nm) for term in row])
            item.setData(0, Qt.UserRole, index)
            for column, term in enumerate(row):
                if isinstance(term, rdflib.URIRef):
                    item.setToolTip(column, str(term))
            self.table.addTopLevelItem(item)
        for column in range(len(columns)):
            self.table.resizeColumnToContents(column)
        self.table.setSortingEnabled(True)
        more = f" (first {len(rows)} shown)" if truncated else ""
        self.status.setText(f"{len(rows)} result(s){more} in {elapsed:.2f} s – double-click a row to "
                            "select its element")

    @Slot(int, str)
    def _on_failed(self, query_id, message):
        if query_id == self._query_id:
            self.status.setText(f"<span style='color:#c82828'>{message}</span>")

    # --- results -----------------------------------------------------------------------

    def _row_terms(self, item):
        index = item.data(0, Qt.UserRole) if item else None
        return self.rows[index] if index is not None and index < len(self.rows) else []

    def _on_double_click(self, item, column):
        terms = self._row_terms(item)
        # the clicked cell first, then the other IRIs of the row
        ordered = ([terms[column]] if column < len(terms) else []) + list(terms)
        for term in ordered:
            if isinstance(term, rdflib.URIRef) and self.reveal and self.reveal(term):
                return

    def _context_menu(self, pos):
        item = self.table.itemAt(pos)
        if item is None:
            return
        column = self.table.columnAt(pos.x())
        terms = self._row_terms(item)
        term = terms[column] if 0 <= column < len(terms) else None
        menu = QMenu(self)
        select = menu.addAction("Select Element")
        select.triggered.connect(lambda: self._on_double_click(item, max(column, 0)))
        copy_cell = menu.addAction("Copy Value")
        copy_cell.setEnabled(term is not None)
        copy_cell.triggered.connect(lambda: QApplication.clipboard().setText(str(term)))
        copy_all = menu.addAction("Copy Results as Table (TSV)")
        copy_all.triggered.connect(self._copy_table)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _copy_table(self):
        lines = ["\t".join(self.columns)]
        lines += ["\t".join("" if t is None else str(t) for t in row) for row in self.rows]
        QApplication.clipboard().setText("\n".join(lines))

    def _save_graph(self):
        if self.graph is None:
            self.status.setText("No reasoned graph yet.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save Reasoned Graph", "reasoned.ttl",
                                              "Turtle Files (*.ttl);;All Files (*)")
        if path:
            self.graph.serialize(destination=path, format="turtle")
            self.status.setText(f"Reasoned graph written to {path}")

    def shutdown(self):
        self._thread.quit()
        self._thread.wait(5000)
