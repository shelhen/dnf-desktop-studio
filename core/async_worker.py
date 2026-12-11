"""
Qt ThreadPool async worker utilities — GC-safe lifetime management for PySide6.
Keeps active Worker + WorkerSignals references pinned until queued signals finish
delivering on the GUI main thread, preventing premature Shiboken wrapper GC crashes.
"""

from __future__ import annotations

import traceback
from typing import Any, Callable, Optional, Set

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal, Slot


class WorkerSignals(QObject):
    finished = Signal(object)
    error = Signal(str)
    progress = Signal(int, str)
    cleanup = Signal()


_ACTIVE_WORKERS: Set["Worker"] = set()


class Worker(QRunnable):
    def __init__(self, fn: Callable[..., Any], *args: Any, with_progress: bool = False, **kwargs: Any):
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.with_progress = with_progress
        self.signals = WorkerSignals()
        # Keep Python ownership until main-thread cleanup runs after signal delivery
        self.setAutoDelete(False)

    @Slot()
    def run(self) -> None:
        def _safe_emit(sig: Any, *vals: Any) -> None:
            try:
                sig.emit(*vals)
            except RuntimeError:
                pass

        try:
            if self.with_progress:
                self.kwargs["progress_cb"] = lambda pct, msg: _safe_emit(self.signals.progress, int(pct), str(msg))
            result = self.fn(*self.args, **self.kwargs)
        except Exception as e:
            err_msg = str(e) or traceback.format_exc(limit=3)
            _safe_emit(self.signals.error, err_msg)
        else:
            _safe_emit(self.signals.finished, result)
        finally:
            _safe_emit(self.signals.cleanup)


_pool: Optional[QThreadPool] = None


def get_pool() -> QThreadPool:
    global _pool
    if _pool is None:
        _pool = QThreadPool.globalInstance()
        _pool.setMaxThreadCount(max(8, _pool.maxThreadCount()))
    return _pool


def run_async(
    fn: Callable[..., Any],
    *args: Any,
    on_done: Optional[Callable[[Any], None]] = None,
    on_error: Optional[Callable[[str], None]] = None,
    on_progress: Optional[Callable[[int, str], None]] = None,
    with_progress: bool = False,
    **kwargs: Any,
) -> Worker:
    w = Worker(fn, *args, with_progress=with_progress, **kwargs)
    _ACTIVE_WORKERS.add(w)

    if on_done is not None:
        w.signals.finished.connect(on_done, Qt.QueuedConnection)
    if on_error is not None:
        w.signals.error.connect(on_error, Qt.QueuedConnection)
    if on_progress is not None:
        w.signals.progress.connect(on_progress, Qt.QueuedConnection)

    def _release() -> None:
        _ACTIVE_WORKERS.discard(w)
        w.signals.deleteLater()

    w.signals.cleanup.connect(_release, Qt.QueuedConnection)
    get_pool().start(w)
    return w
