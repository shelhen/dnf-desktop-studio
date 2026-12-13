"""Offscreen numeric filter tests. Never dispatch queries to the actual catalog."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from ui.components.level_filter import LevelFilter
from ui.tab_mail_catalog import MailCatalogTab
from ui.tab_wardrobe import WardrobeTab
from ui.widgets import AppState


class CatalogLevelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def widget(self, cls, *args):
        widget = cls(*args)
        def dispose():
            widget.close()
            widget.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.addCleanup(dispose)
        return widget

    def test_digits_ime_and_unbounded_values(self):
        levels = self.widget(LevelFilter)
        low, high = levels.minimum_edit, levels.maximum_edit
        self.assertEqual(levels.for_page(4), (None, None, 4))
        QTest.keyClicks(low, "abc1")
        self.assertEqual(low.text(), "1")
        self.assertEqual(levels.for_page(4), (1, None, 1))
        ime = QInputMethodEvent()
        ime.setCommitString("８５")
        QApplication.sendEvent(high, ime)
        self.assertEqual(levels.for_page(2), (1, 85, 1))
        self.assertEqual(levels.for_page(2), (1, 85, 2))
        low.clear()
        self.assertEqual(levels.for_page(4), (None, 85, 1))
        high.selectAll()
        QTest.keyClicks(high, "0")
        self.assertEqual(levels.for_page(4), (None, None, 1))

    def test_invalid_values_preserve_the_text_and_last_valid_page(self):
        levels = self.widget(LevelFilter)
        for value in ("86", "100", "９９"):
            with self.subTest(value=value):
                levels.minimum_edit.clear()
                levels.minimum_edit.insert(value)
                with self.assertRaisesRegex(ValueError, "最低等级"):
                    levels.for_page(1)
                self.assertEqual(levels.minimum_edit.selectedText(), value)
        levels.clear()
        self.assertEqual(levels.for_page(2), (None, None, 2))

    def test_both_catalogs_submit_from_either_field_and_reset_paging(self):
        for cls, service in ((MailCatalogTab, "search_items_with_job_filter"),
                             (WardrobeTab, "search_items")):
            module = cls.__module__
            with self.subTest(tab=cls.__name__), patch(module + ".run_for") as run, \
                    patch(module + ".studio_service." + service) as query:
                tab = self.widget(cls, AppState())
                tab._page, tab._total_pages = 3, 10
                levels = tab.level_filter
                low, high = levels.minimum_edit, levels.maximum_edit

                def expect_filters(minimum, maximum, page):
                    self.assertEqual(run.call_count, 1)
                    run.call_args.args[1]()
                    filters = query.call_args.kwargs
                    self.assertEqual((filters["min_level"], filters["max_level"], filters["page"]),
                                     (minimum, maximum, page))
                    run.reset_mock()

                QTest.keyClicks(low, "12")
                QTest.keyClick(low, Qt.Key_Return)
                expect_filters(12, None, 1)
                QTest.keyClicks(high, "85")
                QTest.keyClick(high, Qt.Key_Enter)
                expect_filters(12, 85, 1)
                tab._next_page()
                expect_filters(12, 85, 2)
                high.setText("20")
                tab._next_page()
                expect_filters(12, 20, 1)
                high.setText("11")
                button = tab.btn_search if cls is MailCatalogTab else tab.btn_filter
                button.click()
                run.assert_not_called()
                self.assertIn("不能低于", tab.lbl_count.text())
                high.setText("12")
                button.click()
                expect_filters(12, 12, 1)
                if cls is MailCatalogTab:
                    tab._reset_filters()
                    expect_filters(None, None, 1)

    def test_stale_wardrobe_results_stay_disabled_on_invalid_slot_switch(self):
        with patch("ui.tab_wardrobe.run_for") as run:
            tab = self.widget(WardrobeTab, AppState())
            tab._load_slot_items()
            old = run.call_args.kwargs["on_done"]
            tab.level_filter.maximum_edit.setText("90")
            tab._select_slot("头发装扮")
            old({"items": [], "total": 0})
            self.assertFalse(tab.grid_container.isEnabled())
            self.assertIn("最高等级", tab.lbl_count.text())
            tab.level_filter.maximum_edit.clear()
            tab.btn_filter.click()
            run.call_args.kwargs["on_done"]({"items": [], "total": 0})
            self.assertTrue(tab.grid_container.isEnabled())


if __name__ == "__main__":
    unittest.main()
