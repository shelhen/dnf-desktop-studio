"""Single quest action UI contracts with deferred, mocked workers only."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from ui.tab_task_assist import TaskAssistTab
from ui.widgets import AppState


class QuestStepUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.pending = []
        self.worker = patch("ui.components.async_requests.run_async", side_effect=self._queue)
        self.worker.start()
        self.addCleanup(self.worker.stop)
        self.state = AppState()
        self.state.selected_char = {"charac_no": 101, "uid": 7, "charac_name": "测试甲"}
        self.messages = []
        self.state.status_message.connect(lambda text, error: self.messages.append((text, error)))
        with patch("ui.tab_task_assist.repeater_service.set_toggle_callback"):
            self.tab = TaskAssistTab(self.state, lambda: None)
        self.tab._quests_charac_no = 101
        self.tab._populate_quests({"mode": "online", "quests": [
            {"slot": 0, "quest_id": 1001, "name": "当前一项", "req_items": []},
            {"slot": 1, "quest_id": 1002, "name": "另一个任务"},
        ]})
        self.refresh = patch.object(self.tab, "refresh_quests")
        self.refresh_mock = self.refresh.start()
        self.addCleanup(self.refresh.stop)

    def tearDown(self):
        self.tab.close()
        with patch("ui.tab_task_assist.repeater_service.set_toggle_callback"):
            self.tab.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def _queue(self, fn, *args, **callbacks):
        task = {"fn": fn, "args": args, **callbacks}
        self.pending.append(task)
        return task

    def _select(self, row=0):
        self.tab.tbl_quests.selectRow(row)
        return self.pending[-1]

    def _allow(self):
        request = self._select()
        request["on_done"]({"allowed": True, "step_token": "verified-step"})
        self.assertTrue(self.tab.btn_quest_complete_one.isEnabled())

    def test_materials_and_capability_are_unknown_until_preview(self):
        self.assertFalse(self.tab.btn_quest_complete_one.isEnabled())
        self.assertEqual(self.tab.tbl_quests.item(0, 6).text(), "待服务端验证")
        self.assertEqual(self.tab.tbl_quests.item(1, 6).text(), "待服务端验证")
        request = self._select()
        self.assertFalse(self.tab.btn_quest_complete_one.isEnabled())
        with patch("ui.tab_task_assist.quest_service.preview_one", return_value={}) as preview:
            request["fn"]()
        preview.assert_called_once_with(101, 7, 1001)
        request["on_done"]({"allowed": False, "reason": "需要材料，不能完成"})
        self.assertFalse(self.tab.btn_quest_complete_one.isEnabled())
        self.assertIn("需要材料", self.tab.lbl_quest_step_status.text())

    def test_missing_token_or_preview_error_does_not_enable_write(self):
        request = self._select()
        request["on_done"]({"allowed": True})
        self.assertFalse(self.tab.btn_quest_complete_one.isEnabled())
        request["on_error"]("接口不可用")
        self.assertFalse(self.tab.btn_quest_complete_one.isEnabled())
        self.assertIn("接口不可用", self.tab.lbl_quest_step_status.text())
        before = len(self.pending)
        self.tab._on_quest_complete_one()
        self.assertEqual(len(self.pending), before)

    def test_material_label_tracks_verified_selection_and_reset(self):
        self._allow()
        self.assertEqual(self.tab.tbl_quests.item(0, 6).text(), "无需材料（已验证）")
        self.assertIn("无需材料（已验证）", self.tab.lbl_selected_quest.text())
        self.assertNotIn("待验证", self.tab.lbl_selected_quest.text())
        self._select(1)
        self.assertEqual(self.tab.tbl_quests.item(0, 6).text(), "待服务端验证")
        self.assertIn("材料条件待验证", self.tab.lbl_selected_quest.text())
        self.assertNotIn("已验证", self.tab.lbl_selected_quest.text())
        self.assertFalse(self.tab.btn_quest_complete_one.isEnabled())

    def test_old_selection_and_character_previews_are_discarded(self):
        old = self._select(0)
        new = self._select(1)
        new["on_done"]({"allowed": False, "reason": "新任务不可完成"})
        old["on_done"]({"allowed": True, "step_token": "old"})
        self.assertFalse(self.tab.btn_quest_complete_one.isEnabled())
        self.assertIn("新任务不可完成", self.tab.lbl_quest_step_status.text())
        self.state.select_character({"charac_no": 202, "uid": 8})
        new["on_done"]({"allowed": True, "step_token": "wrong-character"})
        self.assertFalse(self.tab.btn_quest_complete_one.isEnabled())
        self.assertIsNone(self.tab._quest_step_target)

    def test_one_click_runs_once_and_locks_all_task_mutations(self):
        self._allow()
        before = len(self.pending)
        self.tab.btn_quest_complete_one.click()
        self.tab.btn_quest_complete_one.click()
        self.tab._on_quest_complete_one()
        self.tab._on_quest_ready_all()
        self.tab._on_quest_ready_selected()
        self.tab._on_quest_skip_selected()
        self.tab._on_quest_clear_by_type(0, "跳主线")
        self.tab._on_quest_restore()
        self.tab._on_quest_send_req_items()
        self.assertEqual(len(self.pending), before + 1)
        self.assertFalse(self.tab._quest_page.isEnabled())
        request = self.pending[-1]
        with patch("ui.tab_task_assist.quest_service.complete_one", return_value={"changed_count": 1}) as complete:
            request["on_done"](request["fn"]())
        complete.assert_called_once_with(101, 7, 1001, step_token="verified-step")
        self.assertTrue(self.tab._quest_page.isEnabled())
        self.assertFalse(self.tab.btn_quest_complete_one.isEnabled())
        self.assertFalse(self.tab.tbl_quests.selectionModel().selectedRows())
        self.refresh_mock.assert_called_once_with()
        self.assertIn("#1001", self.messages[-1][0])
        self.assertIn("未自动接取", self.messages[-1][0])

    def test_late_success_does_not_refresh_another_character(self):
        self._allow()
        self.tab.btn_quest_complete_one.click()
        request = self.pending[-1]
        self.state.select_character({"charac_no": 202, "uid": 8})
        request["on_done"]({"changed_count": 1})
        self.refresh_mock.assert_not_called()
        self.assertTrue(self.tab._quest_page.isEnabled())
        self.assertIn("角色 #101", self.messages[-1][0])

    def test_timeout_clears_token_refreshes_and_never_retries(self):
        self._allow()
        self.tab.btn_quest_complete_one.click()
        request = self.pending[-1]
        before = len(self.pending)
        request["on_error"]("结果未知，请先刷新")
        self.tab._on_quest_complete_one()
        self.assertEqual(len(self.pending), before)
        self.refresh_mock.assert_called_once_with()
        self.assertIsNone(self.tab._quest_step_token)
        self.assertFalse(self.tab.tbl_quests.selectionModel().selectedRows())
        self.assertTrue(self.tab._quest_page.isEnabled())
        self.assertTrue(self.messages[-1][1])
        self.assertIn("未自动重试", self.messages[-1][0])

    def test_refresh_invalidates_pending_preview(self):
        old = self._select()
        TaskAssistTab.refresh_quests(self.tab)
        old["on_done"]({"allowed": True, "step_token": "stale"})
        self.assertFalse(self.tab.btn_quest_complete_one.isEnabled())
        self.assertIsNone(self.tab._quest_step_token)

    def test_close_discards_pending_write_callback(self):
        self._allow()
        self.tab.btn_quest_complete_one.click()
        request = self.pending[-1]
        self.tab.close()
        request["on_done"]({"changed_count": 1})
        self.refresh_mock.assert_not_called()
        self.assertEqual(self.messages, [])


if __name__ == "__main__":
    unittest.main()
