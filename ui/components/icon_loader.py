"""Shared GUI-thread pixmap LRU with bounded, deduplicated background requests."""
from __future__ import annotations

import time
import sys
import weakref
from collections import OrderedDict

from PySide6.QtCore import QObject, QTimer, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from core import db_local
from core.async_worker import run_async
from core.studio_service import studio_service


class IconLoader(QObject):
    def __init__(self, parent=None, capacity: int = 512):
        super().__init__(parent)
        self.capacity = capacity
        self._cache = OrderedDict()
        self._pending = OrderedDict()
        self._running = 0
        self._context = None
        self._scheduled = False

    def _key(self, item_id):
        resolver = studio_service.icon_resolver
        context = (resolver, resolver.cache_revision)
        if context != self._context:
            self._context = context
            self._cache.clear()
        return context + (int(item_id),)

    def get(self, item_id: int):
        key = self._key(item_id)
        entry = self._cache.get(key)
        if entry is None:
            return None
        pixmap, expires = entry
        if expires and time.monotonic() >= expires:
            del self._cache[key]
            return None
        self._cache.move_to_end(key)
        return pixmap

    @staticmethod
    def _live(waiter):
        owner, _callback, valid = waiter
        obj = owner()
        if obj is None or not isValid(obj):
            return False
        if getattr(obj.window(), "_requests_closed", False):
            return False
        if getattr(getattr(obj, "_request_scope", None), "_closed", False):
            return False
        return valid is None or valid()

    def _deliver(self, waiter, item_id, pixmap):
        try:
            if self._live(waiter):
                waiter[1](item_id, pixmap)
        except Exception:
            # A failing consumer must not strand unrelated queued icon requests.
            sys.excepthook(*sys.exc_info())

    def request_many(self, owner, item_ids, callback, valid=None):
        """Invoke callback(item_id, pixmap) only while owner and optional token are valid."""
        waiter = (weakref.ref(owner), callback, valid)
        for item_id in dict.fromkeys(int(i) for i in item_ids):
            cached = self.get(item_id)
            if cached is not None:
                self._deliver(waiter, item_id, cached)
                continue
            key = self._key(item_id)
            if key not in self._pending:
                self._pending[key] = {"waiters": [], "started": False}
            self._pending[key]["waiters"].append(waiter)
        if not self._scheduled:
            self._scheduled = True
            QTimer.singleShot(0, self._drain)

    def _drain(self):
        self._scheduled = False
        while self._running < 2:
            keys = []
            for key, request in list(self._pending.items()):
                if request["started"]:
                    continue
                request["waiters"] = [w for w in request["waiters"] if self._live(w)]
                if not request["waiters"]:
                    del self._pending[key]
                    continue
                request["started"] = True
                keys.append(key)
                if len(keys) == 12:
                    break
            if not keys:
                return
            self._running += 1

            def resolve(batch=keys):
                result = {}
                item_ids = list(dict.fromkeys(key[2] for key in batch))
                marks = ",".join("?" for _ in item_ids)
                with db_local.get_conn() as connection:
                    rows = connection.execute(
                        f"SELECT item_id, icon_path, frame_no FROM items WHERE item_id IN ({marks})", item_ids
                    ).fetchall()
                    items = {int(row["item_id"]): dict(row) for row in rows}
                for key in batch:
                    resolver, _revision, item_id = key
                    try:
                        item = items.get(item_id)
                        if item and item.get("icon_path"):
                            path, revision = resolver.get_icon_png_with_revision(item["icon_path"], int(item.get("frame_no") or 0))
                        else:
                            path, revision = None, resolver.cache_revision
                        result[key] = (str(path) if path else None, revision)
                    except Exception:
                        result[key] = (None, resolver.cache_revision)
                return result

            def done(paths, batch=keys):
                self._running -= 1
                try:
                    context = (studio_service.icon_resolver, studio_service.icon_resolver.cache_revision)
                    if self._context != context:
                        self._context = context
                        self._cache.clear()
                    for key in batch:
                        request = self._pending.pop(key, None)
                        path, revision = paths.get(key, (None, key[1]))
                        # Revision belongs to the decoded file, never relabel old pixels.
                        cache_key = (key[0], revision, key[2])
                        if cache_key[:2] != context:
                            continue
                        pixmap = QPixmap(path) if path else QPixmap()
                        if pixmap.width() > 128 or pixmap.height() > 128:
                            pixmap = pixmap.scaled(128, 128, Qt.KeepAspectRatio, Qt.FastTransformation)
                        self._cache[cache_key] = (pixmap, time.monotonic() + 30 if pixmap.isNull() else 0)
                        self._cache.move_to_end(cache_key)
                        while len(self._cache) > self.capacity:
                            self._cache.popitem(last=False)
                        if request:
                            for waiter in request["waiters"]:
                                self._deliver(waiter, key[2], pixmap)
                finally:
                    for key in batch:
                        self._pending.pop(key, None)
                    self._drain()

            run_async(resolve, on_done=done, on_error=lambda _error, finish=done: finish({}))


_loader = None


def get_icon_loader() -> IconLoader:
    global _loader
    if _loader is None or not isValid(_loader):
        _loader = IconLoader(QApplication.instance())
    return _loader
