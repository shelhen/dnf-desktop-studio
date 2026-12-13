"""Verify the Studio key controls without registering for real input."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from core.repeater_service import RepeaterService
from tests.test_repeater import FakeKeyboard, X
from ui.tab_task_assist import TaskAssistTab
from ui.widgets import AppState


class RepeaterUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.io = FakeKeyboard()
        self.rep = RepeaterService(self.io)
        self.rep._start_if_needed = lambda: None
        self.enterContext(patch("ui.tab_task_assist.repeater_service", self.rep))
        self.worker = self.enterContext(patch("ui.tab_task_assist.run_for"))
        self.tab = TaskAssistTab(AppState(), lambda: None)
        self.tab.resize(1130, 510)
        self.tab.sub_tabs.setCurrentIndex(1)
        self.tab.show()
        self.app.processEvents()

    def tearDown(self):
        self.rep.stop()
        self.tab.close()
        self.tab.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_key_layout_interval_and_empty_preset(self):
        self.assertEqual(self.tab.sub_tabs.currentWidget().horizontalScrollBar().maximum(), 0)
        self.assertTrue(self.tab._key_checks["X"].isChecked())
        self.tab._key_checks["Z"].click()
        self.tab.spin_interval.setValue(53)
        self.assertEqual(self.tab.sld_interval.value(), 53)
        self.assertEqual(self.rep.status()["interval_ms"], 53)
        self.assertEqual(self.rep.status()["keys"], ["X", "Z"])
        self.tab.btn_repeater_master.click()
        self.tab._select_repeater_keys([])
        self.assertFalse(self.rep.status()["enabled"])
        self.assertEqual(self.rep.status()["keys"], [])
        self.assertFalse(self.tab.btn_repeater_master.isEnabled())
        self.tab._select_repeater_keys(["X"])
        self.assertTrue(self.tab.btn_repeater_master.isEnabled())
        self.assertFalse(self.rep.status()["enabled"])

    def test_counts_pause_and_failure_are_visible(self):
        self.tab.btn_repeater_master.click()
        self.assertTrue(self.tab._repeater_timer.isActive())
        self.assertIn("等待", self.tab.lbl_repeater_status.text())
        self.io.events = [(X, True)]
        for tick in (0, .021, .047):
            self.rep._step(tick)
        self.tab._refresh_repeater_status()
        self.assertIn("1 次", self.tab.lbl_sent.text())
        self.assertIn("正在连发", self.tab.lbl_repeater_status.text())
        self.tab.chk_pickup_pulse.setChecked(True)
        self.io.hotkey = True
        self.rep._step(.08)
        self.app.processEvents()
        self.assertFalse(self.tab.chk_pickup_pulse.isChecked())
        self.assertFalse(self.tab._repeater_timer.isActive())
        self.assertIn("已暂停", self.tab.lbl_repeater_status.text())
        self.io.hotkey = False
        self.tab.btn_repeater_master.click()
        with patch.object(self.io, "changes", side_effect=OSError("输入不可用")):
            self.rep._step(.12)
        self.app.processEvents()
        self.assertIn("输入不可用", self.tab.lbl_repeater_status.text())
        self.assertFalse(self.rep.status()["enabled"])

    def test_toml_loading_and_empty_keys_never_default_back_to_x(self):
        self.assertFalse(self.tab.btn_save_toml.isEnabled())
        self.worker.call_args.kwargs["on_done"]({"exists": True, "client_repeater_keys": []})
        self.assertEqual(self.tab.ed_toml_keys.text(), "")
        self.tab.btn_save_toml.click()
        self.assertFalse(self.tab.btn_reload_toml.isEnabled())
        with patch("ui.tab_task_assist.save_dnf_toml_assist") as save:
            self.worker.call_args.args[1]()
            self.assertEqual(save.call_args.args[0]["client_repeater_keys"], [])
        self.worker.call_args.kwargs["on_done"]("ok")
        self.assertTrue(self.tab.btn_reload_toml.isEnabled())
