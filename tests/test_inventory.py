"""Offline slot, cleanup and Qt inventory tests. All records are synthetic."""
import os
import struct
import unittest
import zlib
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

from tests.test_core_protocols import FakeCursor, fake_connection, inventory_blob, studio_module
from core import db_mysql
from ui.components.inventory_grid import PetProtectionDialog, bag_kind
from ui.tab_bag_mail import BagMailTab, ItemEditDialog
from ui.widgets import AppState


def fixture():
    def avatar(i, slot, category):
        return dict(name=f"装扮 {i}", ui_id=i, slot=slot, item_id=100+i, category="时装装扮",
                    subcategory=category, worn=slot < 10)

    def row(i, category, sub=""):
        return dict(name=f"道具 {i}", item_id=i, slot=2*i, snapshot=bytes([i])*61,
                    category=category, subcategory=sub, is_equipment=i == 1,
                    count=i, explain="力量 +120", upgrade=8 if i == 1 else 0)

    return {
        "inventory": [row(1, "防具"), row(2, "消耗品"), row(3, "材料", "副本与任务材料"),
                      row(4, "材料", "副职业材料"), row(5, "材料", "任务物品"), row(6, "未知")],
        "equipped": [row(1, "防具")],
        "avatars": [avatar(1, 3, "上衣装扮"), avatar(2, 11, "上衣装扮"),
                    avatar(3, 12, "光环装扮"), avatar(4, 13, ""), avatar(5, 9, "光环装扮")],
        "creatures": [dict(name=f"宠物 {i}", item_id=i, slot=i, ui_id=i, stomach=stomach)
                      for i, stomach in enumerate((0, 10, 100), start=1)],
        "mails": [dict(name="来信", item_id=9, postal_id=15, letter_id=10,
                       gold=300, avata_flag=1, count=1)],
    }


class InventorySafetyTests(unittest.TestCase):
    def setUp(self):
        self.service = object.__new__(studio_module.StudioService)
        self.service.check_account_online = Mock(return_value={"known": True, "online": False})
        self.cur = FakeCursor()
        self.conn = fake_connection(self.cur)
        self.connect = self.enterContext(patch.object(db_mysql, "get_mysql_conn", return_value=self.conn))

    def test_wardrobe_lookup_protects_worn_unknown_and_mail(self):
        rows = fixture()["avatars"]
        catalog = {row["item_id"]: row for row in rows}
        with patch.object(studio_module, "_catalog_items", return_value=catalog):
            for action, target in (("clear_avatar", 2), ("clear_aura", 3)):
                self.service.run_gm_action(action, 9, 7, {"rows": rows})
                sql, params = self.cur.statements[-1]
                self.assertIn("stat = 0", sql)
                self.assertIn("slot >= 10", sql)
                self.assertEqual(params, [9, target, target+100, target+9])
        self.assertEqual(self.service.check_account_online.call_count, 2)

    def test_unknown_online_blocks_all_offline_cleanups(self):
        self.service.check_account_online.return_value = {"known": False}
        for action in ("clear_bag", "clear_aura", "clear_avatar", "clear_creature"):
            with self.assertRaises(RuntimeError):
                self.service.run_gm_action(action, 9, 7, {"rows": fixture()["inventory"]})
        self.connect.assert_not_called()

    def test_pet_bulk_requires_explicit_choice_and_excludes_protected(self):
        rows = fixture()["creatures"]
        for payload in ({"rows": rows}, {"rows": rows, "keep": 4}):
            with self.assertRaises(ValueError):
                self.service.run_gm_action("clear_creature", 9, 7, payload)
        self.connect.assert_not_called()
        self.service.run_gm_action("clear_creature", 9, 7, {"rows": rows, "keep": 2})
        sql, values = self.cur.statements[-1]
        self.assertIn("stat = 0", sql)
        self.assertEqual(values, [9, 1, 1, 1, 3, 3, 3])

    def test_delete_and_edit_stale_or_empty_slot_rejected_before_update(self):
        self.cur.row = {"inventory": inventory_blob(bytes(61) + bytes([9])*61)}
        for slot in (0, 1):
            with self.assertRaises(RuntimeError):
                self.service.edit_inventory_slot(9, 7, "inventory", slot, count=99, expected=bytes([7])*61)
            with self.assertRaises(RuntimeError):
                self.service.delete_inventory_slots(9, 7, "inventory", [slot], expected={slot: bytes([7])*61})
        self.assertTrue(all("UPDATE" not in sql for sql, _ in self.cur.statements))

    def test_clear_bag_preserves_blob_structure_and_detects_concurrent_update(self):
        old = bytes([99])*61
        previous = inventory_blob(old + bytes(61))
        self.cur.row = {"inventory": previous}
        args = ("clear_bag", 9, 7, {"rows": [{"slot": 0, "snapshot": old}]})
        self.service.run_gm_action(*args)
        sql, params = self.cur.statements[-1]
        self.assertIn("AND inventory = %s", sql)
        self.assertEqual(params[1:], (9, previous))
        self.assertEqual(struct.unpack("<I", params[0][:4]), (122,))
        self.assertEqual(zlib.decompress(params[0][4:]), bytes(122))
        self.cur.rowcount = 0
        with self.assertRaises(RuntimeError):
            self.service.run_gm_action(*args)

    def test_mail_deletion_scoped_to_recipient_and_unclaimed(self):
        self.service.delete_postal_ids([19, 88], charac_no=9)
        sql, params = self.cur.statements[-1]
        self.assertIn("receive_charac_no = %s AND delete_flag = 0", sql)
        self.assertEqual(params, [9, 19, 88])


class InventoryViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.loader = self.enterContext(patch("ui.components.inventory_grid.get_icon_loader")).return_value
        self.run = self.enterContext(patch("ui.tab_bag_mail.run_for"))
        self.state = AppState()
        self.state.selected_char = {"charac_no": 9, "uid": 7, "charac_name": "测试角色"}
        self.tab = BagMailTab(self.state, Mock())
        self.tab._loaded_charac_no = 9
        self.tab._populate_all(fixture(), "测试角色")
        self.tab.resize(1010, 490)
        self.tab.show()
        self.app.processEvents()

    def tearDown(self):
        self.tab.close()
        self.tab.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_filters_details_and_grid_resize(self):
        tab = self.tab
        self.assertEqual(len(tab.cleanup_buttons), 5)
        self.assertEqual(tab.grid.count(), 6)
        self.assertLessEqual(tab.width(), 1010)
        for idx, title in enumerate(("装备", "消耗品", "材料", "副职业", "任务", "其他"), 1):
            tab.categories.setCurrentIndex(idx)
            self.assertEqual(tab.grid.count(), 1)
            tab.grid.setCurrentRow(0)
            self.assertEqual(bag_kind(tab._selected()[0]), title)
            self.assertIn("力量 +120", tab.details.toPlainText())
            self.assertTrue(tab.btn_edit.isEnabled())
        tab.categories.setCurrentIndex(7)
        tab.grid.setCurrentRow(0)
        self.assertFalse(tab.btn_delete.isEnabled())
        tab.categories.setCurrentIndex(0)
        tab.search.setText("5")
        self.assertEqual(tab.grid.count(), 1)
        self.assertFalse(tab.btn_delete.isEnabled())
        tab.search.clear()
        tab.resize(1300, 630)
        self.app.processEvents()
        self.assertEqual(tab.grid.horizontalScrollBar().maximum(), 0)

    def test_avatar_pet_and_mail_groups_and_confirmation(self):
        tab = self.tab
        for top, expected in ((1, [5, 1, 1, 2, 1]), (2, [3, 1, 1, 1]), (3, [1, 0, 0, 1, 0, 1])):
            tab.sub_tabs.setCurrentIndex(top)
            for idx, count in enumerate(expected):
                tab.categories.setCurrentIndex(idx)
                self.assertEqual(tab.grid.count(), count)
                if count:
                    tab.grid.setCurrentRow(0)
                    self.assertIn(tab._selected()[0]["name"], tab.details.toPlainText())
        dlg = PetProtectionDialog(fixture()["creatures"], tab)
        self.assertFalse(dlg.next.isEnabled())
        dlg.choice.setCurrentIndex(1)
        self.assertTrue(dlg.next.isEnabled())
        self.assertEqual(dlg.choice.currentData(), 1)
        with patch.object(tab, "_pet_choice", return_value=None):
            tab._cleanup("clear_creature")
            self.run.assert_not_called()

    def test_stale_icons_and_confirmation_cannot_cross_characters(self):
        tab = self.tab
        request = self.loader.request_many.call_args
        tab.categories.setCurrentIndex(2)
        self.assertFalse(request.kwargs["valid"]())
        request.args[2](1, QPixmap(12, 12))
        self.assertTrue(tab.grid.item(0).icon().isNull())
        tab.grid.setCurrentRow(0)
        with patch("ui.tab_bag_mail.confirm_danger", side_effect=lambda *_: self.state.select_character(None) or True):
            tab._delete()
            self.run.assert_not_called()
        self.assertEqual(tab.grid.count(), 0)

    def test_multiselect_uses_real_slots_and_dialog_only_writes_changed_fields(self):
        tab = self.tab
        tab.grid.setCurrentRow(1)
        tab.grid.item(3).setSelected(True)
        with patch("ui.tab_bag_mail.confirm_danger", return_value=True), patch.object(
                studio_module.studio_service, "delete_inventory_slots") as delete:
            tab._delete()
            self.run.call_args.args[1]()
            self.assertEqual(delete.call_args.args[:3], (9, 7, "inventory"))
            self.assertEqual(set(delete.call_args.args[3]), {4, 8})
        for item, field, value in ((fixture()["inventory"][0], "upgrade", 12), (fixture()["inventory"][1], "count", 23)):
            dlg = ItemEditDialog(state=self.state, charac_no=9, uid=7, space="inventory", item=item, parent=tab)
            getattr(dlg, "sp_" + field).setValue(value)
            with patch.object(studio_module.studio_service, "edit_inventory_slot") as edit:
                dlg._on_save()
                self.run.call_args.args[1]()
                self.assertEqual(edit.call_args.kwargs, {"expected": item["snapshot"], field: value})
