"""UI request generations without changing the GC-safe worker implementation.

Keys are for replaceable reads. Mutations deliberately have no key: discarding a
callback never cancels a database write or an operation already running.
"""
from __future__ import annotations

import weakref
from collections import defaultdict

from PySide6.QtCore import QObject, QEvent
from shiboken6 import isValid

from core.async_worker import run_async


class RequestScope(QObject):
    def __init__(self, owner: QObject):
        super().__init__(owner)
        self._owner = weakref.ref(owner)
        self._generations = defaultdict(int)
        self._epoch = 0
        self._closed = False
        owner.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Close:
            self.close()
        return False

    def close(self):
        self._closed = True
        self.invalidate()

    def invalidate(self, key=None):
        if key is None:
            self._epoch += 1
        else:
            self._generations[key] += 1

    def guard(self, callback, key=None):
        if callback is None:
            return None
        epoch = self._epoch
        generation = self._generations[key] if key is not None else None

        def deliver(*args):
            owner = self._owner()
            if self._closed or owner is None or not isValid(owner):
                return
            window = getattr(owner, "window", lambda: owner)()
            if getattr(window, "_requests_closed", False):
                return
            if epoch != self._epoch:
                return
            if key is not None and generation != self._generations[key]:
                return
            callback(*args)

        return deliver

    def run(self, fn, *args, key=None, on_done=None, on_error=None,
            on_progress=None, with_progress=False, **kwargs):
        if self._closed:
            return None
        if key is not None:
            self.invalidate(key)
        return run_async(
            fn, *args, on_done=self.guard(on_done, key),
            on_error=self.guard(on_error, key),
            on_progress=self.guard(on_progress, key),
            with_progress=with_progress, **kwargs,
        )


def scope_for(owner):
    scope = getattr(owner, "_request_scope", None)
    if scope is None:
        scope = RequestScope(owner)
        owner._request_scope = scope
    return scope


def run_for(owner, fn, *args, **kwargs):
    return scope_for(owner).run(fn, *args, **kwargs)
