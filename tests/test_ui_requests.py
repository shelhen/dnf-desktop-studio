import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtWidgets import QApplication, QWidget

from ui.components.async_requests import RequestScope
from core.text_format import format_explain_lines


class RequestScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.owner = QWidget()
        self.scope = RequestScope(self.owner)

    def tearDown(self):
        self.owner.close()
        self.owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_old_read_and_old_error_are_dropped(self):
        calls, seen = [], []
        with patch("ui.components.async_requests.run_async", side_effect=lambda *a, **k: calls.append(k)):
            self.scope.run(lambda: 1, key="page", on_done=seen.append, on_error=seen.append)
            self.scope.run(lambda: 2, key="page", on_done=seen.append)
        calls[1]["on_done"]("new")
        calls[0]["on_done"]("old")
        calls[0]["on_error"]("old failure")
        self.assertEqual(seen, ["new"])

    def test_unrelated_read_does_not_hide_mutation_completion(self):
        seen = []
        write_callback = self.scope.guard(seen.append)
        self.scope.invalidate("bag")
        write_callback("saved")
        self.assertEqual(seen, ["saved"])

    def test_close_and_deleted_owner_reject_callback(self):
        seen = []
        callback = self.scope.guard(seen.append)
        self.owner.close()
        callback("closed")
        self.owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        callback("deleted")
        self.assertEqual(seen, [])
        self.owner = QWidget()  # tearDown owns a valid widget

    def test_parent_window_close_rejects_child_callback(self):
        child = QWidget(self.owner)
        seen = []
        callback = RequestScope(child).guard(seen.append)
        self.owner._requests_closed = True
        callback("late")
        self.assertEqual(seen, [])

    def test_worker_queued_delivery_and_gc_cleanup(self):
        from core.async_worker import _ACTIVE_WORKERS, get_pool
        from PySide6.QtTest import QTest
        seen = []
        self.scope.run(lambda: {1: "integer key", (2, 3): "tuple key"}, on_done=seen.append)
        self.assertTrue(get_pool().waitForDone(3000))
        for _ in range(20):
            self.app.processEvents()
            if seen and not _ACTIVE_WORKERS:
                break
            QTest.qWait(5)
        self.assertEqual(seen[0][(2, 3)], "tuple key")
        self.assertFalse(_ACTIVE_WORKERS)


class ExplainTextTests(unittest.TestCase):
    def test_empty_and_escaped_newlines(self):
        self.assertEqual(format_explain_lines(None), [])
        self.assertEqual(format_explain_lines(r"攻击力 +10|速度 30%%\n力量 +-5"), ["攻击力 +10", "速度 30%", "力量 -5"])

    def test_skill_list(self):
        self.assertEqual(format_explain_lines("技能等级：[A] Lv +1, [B] Lv +2"), ["技能等级：", "  • [A] Lv +1", "  • [B] Lv +2"])


if __name__ == "__main__":
    unittest.main()
