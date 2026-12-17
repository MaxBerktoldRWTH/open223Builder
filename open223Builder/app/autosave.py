"""
Autosave and crash recovery.

Every `files/autosave_minutes` (default 3, 0 = off; *Edit → Preferences…*) the model is written to
`~/.open223builder/autosave/<session>.ttl` – only if it has unsaved changes that were not autosaved yet.
`<session>.json` remembers the original file and the time; `<session>.lock` (QLockFile) is held while the
session runs. Save, New, Open and a normal close discard the session's autosave.

At start-up (`offer_recovery`, called from `__main__` once the window is shown) every autosave whose
lock is free belongs to a session that crashed: the user can recover it (opened as an unsaved, modified
model that remembers its original file) or discard it.
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid
from typing import List, Optional

from PySide6.QtCore import QLockFile, QObject, QTimer

log = logging.getLogger(__name__)

AUTOSAVE_DIR = os.path.join(os.path.expanduser("~"), ".open223builder", "autosave")
SETTINGS_KEY = "files/autosave_minutes"
DEFAULT_MINUTES = 3


def interval_minutes(settings) -> int:
    try:
        return max(0, int(settings.value(SETTINGS_KEY, DEFAULT_MINUTES)))
    except (TypeError, ValueError):
        return DEFAULT_MINUTES


class Autosaver(QObject):
    """Owns the timer and the session's autosave files. `window` must provide `is_modified()`,
    `current_file`, `canvas.scene`, `canvas.command_history.state()` and `settings`."""

    def __init__(self, window, directory: str = AUTOSAVE_DIR):
        super().__init__(window)
        self.window = window
        self.directory = directory
        self.session = uuid.uuid4().hex[:12]
        self._lock: Optional[QLockFile] = None
        self._saved_state = None          # history state of the last autosave
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.autosave)
        self.apply_settings()

    # --- paths ---------------------------------------------------------------------------------
    def path(self, ext: str, session: Optional[str] = None) -> str:
        return os.path.join(self.directory, f"{session or self.session}.{ext}")

    def apply_settings(self):
        minutes = interval_minutes(self.window.settings)
        if minutes:
            self.timer.start(minutes * 60_000)
        else:
            self.timer.stop()

    # --- writing -------------------------------------------------------------------------------
    def autosave(self) -> bool:
        """Write the model if it has changes not yet autosaved. Returns True if a file was written."""
        if not self.window.is_modified():
            return False
        state = self.window.canvas.command_history.state()
        if state == self._saved_state:
            return False
        from open223Builder.app.persistence import save_to_turtle
        try:
            os.makedirs(self.directory, exist_ok=True)
            if self._lock is None:
                self._lock = QLockFile(self.path("lock"))
                self._lock.setStaleLockTime(0)
                self._lock.tryLock(0)
            tmp = self.path("ttl.tmp")
            if not save_to_turtle(self.window.canvas.scene, tmp):
                return False
            os.replace(tmp, self.path("ttl"))
            with open(self.path("json"), "w", encoding="utf-8") as f:
                json.dump({"original": self.window.current_file, "time": time.time()}, f)
        except OSError as e:
            log.warning("Autosave failed: %s", e)
            return False
        self._saved_state = state
        log.info("Autosaved to %s", self.path("ttl"))
        return True

    def discard(self):
        """Forget this session's autosave (after Save / New / Open / normal close)."""
        self._saved_state = None
        for ext in ("ttl", "json", "ttl.tmp"):
            _remove(self.path(ext))

    def shutdown(self):
        self.timer.stop()
        self.discard()
        if self._lock is not None:
            self._lock.unlock()
            self._lock = None


class Orphan:
    """Autosave of a session that did not end normally."""

    def __init__(self, directory: str, session: str):
        self.session = session
        self.ttl = os.path.join(directory, f"{session}.ttl")
        self.lock_path = os.path.join(directory, f"{session}.lock")
        self.original: Optional[str] = None
        self.time = os.path.getmtime(self.ttl)
        try:
            with open(os.path.join(directory, f"{session}.json"), encoding="utf-8") as f:
                meta = json.load(f)
            self.original = meta.get("original")
            self.time = float(meta.get("time", self.time))
        except (OSError, ValueError):
            pass

    def describe(self) -> str:
        name = os.path.basename(self.original) if self.original else "Untitled"
        return f"{name} – autosaved {time.strftime('%Y-%m-%d %H:%M', time.localtime(self.time))}"

    def remove(self):
        for ext in ("ttl", "json", "lock", "ttl.tmp"):
            _remove(os.path.splitext(self.ttl)[0] + "." + ext)


def find_orphans(directory: str = AUTOSAVE_DIR, exclude: str = "") -> List[Orphan]:
    """Autosaves whose session lock is free (that session crashed or was killed), newest first."""
    if not os.path.isdir(directory):
        return []
    out = []
    for name in os.listdir(directory):
        session, ext = os.path.splitext(name)
        if ext != ".ttl" or session == exclude:
            continue
        lock = QLockFile(os.path.join(directory, f"{session}.lock"))
        if not lock.tryLock(0):          # held by a running session (stale locks are taken over)
            continue
        lock.unlock()
        try:
            out.append(Orphan(directory, session))
        except OSError:
            continue
    return sorted(out, key=lambda o: o.time, reverse=True)


def offer_recovery(window) -> bool:
    """Ask about each crashed session's autosave; recover the first one accepted. Returns True if recovered."""
    from PySide6.QtWidgets import QMessageBox

    autosaver = getattr(window, "autosaver", None)
    recovered = False
    for orphan in find_orphans(exclude=autosaver.session if autosaver else ""):
        if recovered:
            break
        box = QMessageBox(window)
        box.setIcon(QMessageBox.Question)
        box.setWindowTitle("Recover unsaved changes")
        box.setText("open223 Builder did not close normally.\nRecover the unsaved changes?")
        box.setInformativeText(orphan.describe())
        recover = box.addButton("Recover", QMessageBox.AcceptRole)
        box.addButton("Discard", QMessageBox.DestructiveRole)
        later = box.addButton("Ask Again Next Time", QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is later:
            continue
        if clicked is recover:
            recovered = window.recover_autosave(orphan.ttl, orphan.original)
            if not recovered:
                continue                    # keep the file
        orphan.remove()
    return recovered


def _remove(path: str):
    try:
        os.remove(path)
    except OSError:
        pass
