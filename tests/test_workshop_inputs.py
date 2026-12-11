"""Workshop validation and preview checks; no PVF or server writes."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QTextBrowser
from ui.tab_workshop_ops import WorkshopOpsTab
from ui.widgets import AppState


class WorkshopInputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.state = AppState()
        self.page = WorkshopOpsTab(self.state, lambda: None, lambda: None)

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_invalid_skill_level_is_not_silently_omitted(self):
        self.page._append_eq_skill_lv_row("[swordman]", 1, 2)
        self.page.tbl_eq_skill_lv.item(0, 1).setText("1.5")
        with self.assertRaisesRegex(ValueError, "第 1 行"):
            self.page._collect_eq_structured_data()

    def test_nonfinite_skill_modifier_is_rejected(self):
        self.page._append_eq_skill_data_row({"job": "[swordman]", "skill_id": 1, "value": 30})
        self.page.tbl_eq_skill_data.item(0, 7).setText("nan")
        with self.assertRaisesRegex(ValueError, "技能强化表第 1 行"):
            self.page._collect_eq_structured_data()

    def test_static_parameters_require_finite_numbers(self):
        self.page._skill_orig_static = [10.0]
        self.page._fill_static_data_table([10.0])
        for raw in ("", "abc", "nan", "inf", "-inf"):
            with self.subTest(raw=raw):
                self.page.tbl_sk_static.item(0, 1).setText(raw)
                with self.assertRaisesRegex(ValueError, "参数 #0"):
                    self.page._collect_static_data_override()
        self.page.tbl_sk_static.item(0, 1).setText("-3.5")
        self.assertEqual(self.page._collect_static_data_override(), [-3.5])

    def test_invalid_form_reports_error_without_staging(self):
        self.page._eq_template_path = "equipment/example.equ"
        self.page._eq_base_text = "#PVF_File\n"
        self.page._append_eq_skill_lv_row("[swordman]", 1, 2)
        self.page.tbl_eq_skill_lv.item(0, 3).setText("invalid")
        messages = []
        self.state.status_message.connect(lambda text, error: messages.append((text, error)))
        with patch("ui.tab_workshop_ops.run_for") as run:
            self.page._on_stage_eq_from_form()
        run.assert_not_called()
        self.assertTrue(messages and messages[-1][1])
        self.assertIn("第 1 行", messages[-1][0])

    def test_equipment_preview_escapes_literal_markup(self):
        self.page._eq_base_text = "#PVF_File\n"
        self.page.ed_eq_name.setText("<b>测试 & 名称</b>")
        self.page.ed_basic_explain.setPlainText('<img src="missing">')
        data, effects = self.page._collect_eq_structured_data()
        markup = []
        with patch.object(self.page, "_compile_eq_from_cards", return_value=("#PVF_File\n", data, effects)), \
             patch.object(QDialog, "exec", return_value=0), \
             patch.object(QTextBrowser, "setHtml", lambda _browser, text: markup.append(text)):
            self.page._on_preview_eq_result()
        self.assertIn("&lt;b&gt;测试 &amp; 名称&lt;/b&gt;", markup[0])
        self.assertIn("&lt;img src=&quot;missing&quot;&gt;", markup[0])
        self.assertNotIn('<img src="missing">', markup[0])


if __name__ == "__main__":
    unittest.main()
