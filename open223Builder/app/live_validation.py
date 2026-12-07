"""
Background (live) 223P validation.

The RDF graph is built on the GUI thread (fast), the SHACL validation runs in a worker
thread so editing stays responsive. Edits are debounced; if an edit happens while a run
is in progress, one more run is scheduled after it finishes.
"""

import time

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from open223Builder.core.validation import S223Validator


class _ValidationWorker(QObject):
    finished = Signal(int, object, float, object)   # run id, findings, seconds, reasoned graph or None
    failed = Signal(int, str)
    prepared = Signal()

    def __init__(self, validator: S223Validator):
        super().__init__()
        self.validator = validator
        self.keep_reasoned = True     # piggyback: keep the graph pyshifty infers before validating

    @Slot()
    def prepare(self):
        try:
            self.validator._prepare()
            self.prepared.emit()
        except Exception as e:
            self.failed.emit(0, str(e))

    @Slot(int, object)
    def run(self, run_id, graph):
        start = time.time()
        try:
            if self.keep_reasoned:
                findings, _reports, reasoned = self.validator.validate_and_reason(graph)
            else:
                findings, reasoned = self.validator.validate(graph), None
            self.finished.emit(run_id, findings, time.time() - start, reasoned)
        except Exception as e:
            self.failed.emit(run_id, str(e))


class LiveValidator(QObject):
    """
    Besides the findings, every run publishes the reasoned graph (`reasoned` signal, `reasoned_graph`):
    the model + what the 223P rules infer + class hierarchy (S223Validator.validate_and_reason). It is a
    new graph per run and never changed afterwards, so other threads may query it while the next run
    builds its successor. `reasoned_token` is the token_provider() value of the model state it belongs to.
    """
    started = Signal()
    results = Signal(object, float)   # findings, seconds
    reasoned = Signal(object, object)  # reasoned rdflib.Graph, token of the model state
    error = Signal(str)

    _request_run = Signal(int, object)
    _request_prepare = Signal()

    def __init__(self, validator: S223Validator, graph_provider, delay_ms: int = 700, parent=None,
                 token_provider=None):
        super().__init__(parent)
        self.graph_provider = graph_provider
        self.token_provider = token_provider or (lambda: None)
        self.enabled = True
        self.reasoned_graph = None
        self.reasoned_token = None
        self._run_tokens = {}

        self._busy = False
        self._pending = False
        self._run_id = 0

        self._thread = QThread(self)
        self._worker = _ValidationWorker(validator)
        self._worker.moveToThread(self._thread)
        self._request_run.connect(self._worker.run)
        self._request_prepare.connect(self._worker.prepare)
        self._worker.finished.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)
        self._thread.start()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(delay_ms)
        self._timer.timeout.connect(self._dispatch)

    def warm_up(self):
        """Load the 223P shapes in the background so the first validation is fast."""
        self._request_prepare.emit()

    def schedule(self):
        """Call after every edit; validation runs once editing pauses."""
        if self.enabled:
            self._timer.start()

    def run_now(self):
        self._timer.stop()
        self._dispatch()

    def set_enabled(self, enabled: bool):
        self.enabled = enabled
        if enabled:
            self.schedule()
        else:
            self._timer.stop()

    def _dispatch(self):
        if self._busy:
            self._pending = True
            return
        try:
            graph = self.graph_provider()
        except Exception as e:
            self.error.emit(f"Could not build graph: {e}")
            return
        self._busy = True
        self._run_id += 1
        self._run_tokens = {self._run_id: self.token_provider()}
        self.started.emit()
        self._request_run.emit(self._run_id, graph)

    def _finish_run(self):
        self._busy = False
        if self._pending:
            self._pending = False
            self._dispatch()

    @property
    def keep_reasoned(self) -> bool:
        return self._worker.keep_reasoned

    @keep_reasoned.setter
    def keep_reasoned(self, value: bool):
        self._worker.keep_reasoned = bool(value)    # read by the worker at the start of each run

    @Slot(int, object, float, object)
    def _on_finished(self, run_id, findings, elapsed, reasoned):
        if reasoned is not None:
            self.reasoned_graph = reasoned
            self.reasoned_token = self._run_tokens.get(run_id)
            self.reasoned.emit(reasoned, self.reasoned_token)
        self.results.emit(findings, elapsed)
        self._finish_run()

    @Slot(int, str)
    def _on_failed(self, run_id, message):
        self.error.emit(message)
        if run_id:
            self._finish_run()

    def shutdown(self):
        self._timer.stop()
        self._thread.quit()
        self._thread.wait(5000)
