"""Deterministic out-of-order callbacks using a real offscreen Qt event loop."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from ui.tab_mail_catalog import MailCatalogTab
from ui.tab_wardrobe import WardrobeTab
from ui.widgets import AppState


def item(item_id):
    return {"item_id": item_id, "name": f"物品{item_id}", "category": "时装装扮", "subcategory": "上衣装扮", "rarity": 4}


class CatalogAsyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.requests = []
        def dispatch(owner, fn, *args, **kwargs):
            self.requests.append(kwargs)
        for module in ("ui.tab_mail_catalog", "ui.tab_wardrobe"):
            patcher = patch(module + ".run_for", side_effect=dispatch)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.icons = Mock()
        self.icons.get.return_value = None
        for module in ("ui.tab_mail_catalog", "ui.tab_wardrobe"):
            patcher = patch(module + ".get_icon_loader", return_value=self.icons)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tab(self, cls):
        tab = cls(AppState())
        def dispose():
            tab.close()
            tab.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.addCleanup(dispose)
        return tab

    def test_mail_late_page_cannot_replace_new_page(self):
        tab = self.tab(MailCatalogTab)
        tab._load_items(1)
        old = self.requests[-1]["on_done"]
        tab._load_items(2)
        new = self.requests[-1]["on_done"]
        new({"items": [item(2)], "total": 80})
        old({"items": [item(1)], "total": 80})
        self.assertEqual(tab._items[0]["item_id"], 2)
        self.assertEqual(tab.tbl_items.item(0, 1).text(), "2")

    def test_wardrobe_ignores_old_cards_while_switching_slot(self):
        tab = self.tab(WardrobeTab)
        tab._render_items_grid({"items": [item(1)], "total": 1})
        tab._select_slot("头发装扮")
        tab._on_card_clicked(item(1))
        self.assertEqual(tab._worn, {})

    def test_removed_pet_ignores_late_render(self):
        tab = self.tab(WardrobeTab)
        tab._worn["宠物"] = item(1)
        tab._render_pet_async()
        done = self.requests[-1]["on_done"]
        tab._unequip_slot("宠物")
        with patch.object(tab.pet_stage, "load_payload") as load:
            done({"ok": True, "frames": []})
            load.assert_not_called()

    def test_favorite_completion_does_not_change_another_items_button(self):
        tab = self.tab(MailCatalogTab)
        tab._show_item_detail(item(1))
        tab._on_toggle_favorite()
        done = self.requests[-1]["on_done"]
        tab._show_item_detail(item(2))
        done(True)
        self.assertEqual(tab.btn_det_fav.text(), "★ 收藏")



if __name__ == "__main__":
    unittest.main()
