import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from core.combat_plans import PlanStore, new_plan
from ui.components.combat_plans import CombatPlansPage
from ui.widgets import AppState


class CombatPlansTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "plans.json"
        self.store = PlanStore(self.path)

    def page(self):
        page = CombatPlansPage(AppState(), self.store)
        self.addCleanup(page.close)
        return page

    def test_persist_by_job_and_skill(self):
        page = self.page()
        page.fields["strength"].setValue(120)
        page.fields["attack_speed"].setValue(13)
        page.fields["cast_speed"].setValue(55)
        page.armor.setChecked(True)
        page._skills = [{"skill_id": 5, "name": "鬼斩"}, {"skill_id": 1, "name": "上挑"}]
        page._filter()
        page.ratios["damage"].setValue(125)
        page.ratios["cooldown"].setValue(80)
        self.assertIn("× 1.25", page.summary.text())
        page.query.setText("1")
        self.assertEqual(page.ratios["damage"].value(), 100)
        page.ratios["size"].setValue(115)
        page.query.setText("鬼斩")
        self.assertEqual(page.ratios["damage"].value(), 125)
        page.save.click()
        jobs = PlanStore(self.path).load()
        self.assertTrue(jobs["swordman"]["buffs"]["super_armor"])
        self.assertEqual(jobs["swordman"]["buffs"]["attack_speed"], 13)
        self.assertEqual(jobs["swordman"]["buffs"]["cast_speed"], 55)
        self.assertEqual(jobs["swordman"]["skills"]["5"], {"cooldown": 80, "damage": 125, "size": 100})
        self.assertEqual(jobs["swordman"]["skills"]["1"]["size"], 115)
        page.restore.click()
        self.assertEqual(page.ratios["damage"].value(), 100)
        page.state.select_character({"job": 1})
        self.assertEqual(page.job.currentData(), "fighter")
        self.assertFalse(page.armor.isChecked())
        self.assertEqual(page.fields["strength"].value(), 0)
        self.assertFalse(page.restore.isEnabled())
        page.state.select_character({"job": 0})
        self.assertEqual(page.fields["strength"].value(), 120)
        page._reset_buffs()
        self.assertEqual(page.plan["buffs"], new_plan()["buffs"])

    def test_stale_job_reply(self):
        page = self.page()
        results = []
        def capture(_fn, *args, **kwargs):
            results.append(kwargs["on_done"])
        with patch("ui.components.async_requests.run_async", side_effect=capture):
            page.refresh_current()
            page.job.setCurrentIndex(1)
            page.refresh_current()
            results[1]({"skills": [{"skill_id": 0, "name": "新职业"}]})
            results[0]({"skills": [{"skill_id": 5, "name": "旧职业"}]})
        self.assertEqual(page.skill.currentData(), 0)
        self.assertIn("新职业", page.skill.currentText())
        page.query.setText("无结果")
        self.assertFalse(page.ratios["damage"].isEnabled())

    def test_never_overwrite_corrupt_or_updated_plan(self):
        self.path.write_text("incomplete", encoding="utf8")
        self.assertFalse(self.page().save.isEnabled())
        self.assertEqual(self.path.read_text(encoding="utf8"), "incomplete")
        self.path.unlink()
        self.store.load()
        other = PlanStore(self.path)
        other.save({"fighter": new_plan()})
        with self.assertRaises(ValueError):
            self.store.save({})
        invalid = new_plan()
        invalid["buffs"]["critical"] = 101
        with self.assertRaises(ValueError):
            other.save({"fighter": invalid})
        self.assertEqual(other.load(), {"fighter": new_plan()})
