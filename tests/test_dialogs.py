"""Dialog wording, focus, bounds and form behavior without service mutations."""
import copy
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QFileDialog, QMessageBox
from ui.components.dialogs import (
    StudioMessageDialog, install_dialog_localization, localize_file_dialog,
    localize_standard_buttons, make_button_box,
)
from ui.theme import FLUENT_DARK_QSS


FIXTURE_CONFIG = {
    "server": {"host": "192.168.0.100", "mysql_port": 3306, "mysql_user": "game",
               "mysql_password": "example", "ssh_port": 22, "ssh_user": "root", "ssh_password": "example"},
    "paths": {"client_dir": "C:\\DNF\\客户端", "pvf_path": "C:\\DNF\\客户端\\Script.pvf",
              "imagepacks2_dir": "C:\\DNF\\客户端\\ImagePacks2", "vmx_path": "C:\\DNF\\虚拟机\\Server.vmx",
              "vmrun_path": "C:\\Program Files\\VMware\\vmrun.exe", "launcher_name": "DOFLogin.exe"},
    "ui": {},
}


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyleSheet(FLUENT_DARK_QSS)
        install_dialog_localization(cls.app)

    def tearDown(self):
        for widget in self.app.topLevelWidgets():
            if isinstance(widget, QDialog):
                widget.close()
                widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_standard_buttons_are_chinese_and_custom_labels_survive(self):
        box = make_button_box(QDialogButtonBox.Yes | QDialogButtonBox.No | QDialogButtonBox.Cancel)
        self.assertEqual([box.button(b).text() for b in (QDialogButtonBox.Yes, QDialogButtonBox.No, QDialogButtonBox.Cancel)], ["是", "否", "取消"])
        box.button(QDialogButtonBox.Yes).setText("保存模板")
        localize_standard_buttons(box)
        self.assertEqual(box.button(QDialogButtonBox.Yes).text(), "保存模板")
        box.deleteLater()

    def test_danger_confirmation_defaults_to_no_and_enter_rejects(self):
        dialog = StudioMessageDialog(None, "确认删除", "目标角色：测试角色\n是否删除选中的物品？", kind="danger", confirm=True)
        dialog.show()
        self.app.processEvents()
        no = dialog.button_box.button(QDialogButtonBox.No)
        yes = dialog.button_box.button(QDialogButtonBox.Yes)
        self.assertTrue(no.isDefault())
        self.assertFalse(yes.isDefault())
        self.assertEqual(yes.property("variant"), "danger")
        QTest.keyClick(dialog, Qt.Key_Return)
        self.assertEqual(dialog.result(), QDialog.Rejected)
        self.assertFalse(dialog.isVisible())

    def test_yes_accepts_once(self):
        dialog = StudioMessageDialog(None, "操作确认", "是否继续？", confirm=True)
        results = []
        dialog.finished.connect(results.append)
        dialog.show()
        dialog.button_box.button(QDialogButtonBox.Yes).click()
        self.assertEqual(results, [QDialog.Accepted])

    def test_escape_closes_as_rejected(self):
        dialog = StudioMessageDialog(None, "操作确认", "是否继续？", confirm=True)
        dialog.show()
        QTest.keyClick(dialog, Qt.Key_Escape)
        self.assertEqual(dialog.result(), QDialog.Rejected)
        self.assertFalse(dialog.isVisible())

    def test_long_plain_text_is_scrollable_and_screen_bounded(self):
        content = "<原始文字> & 不解析 HTML\n" + "这是需要完整保留的详细说明。\n" * 200
        dialog = StudioMessageDialog(None, "详细错误信息", content, kind="error")
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.body.toPlainText(), content)
        self.assertGreater(dialog.body.verticalScrollBar().maximum(), 0)
        self.assertTrue(dialog.screen().availableGeometry().contains(dialog.frameGeometry()))

    def test_legacy_message_box_buttons_are_localized_on_show(self):
        box = QMessageBox(QMessageBox.Warning, "测试", "测试说明", QMessageBox.Yes | QMessageBox.No)
        box.button(QMessageBox.Yes).setText("&Yes")
        box.button(QMessageBox.No).setText("&No")
        box.show()
        self.app.processEvents()
        self.assertEqual(box.button(QMessageBox.Yes).text(), "是")
        self.assertEqual(box.button(QMessageBox.No).text(), "否")

    def test_file_picker_has_chinese_action_labels(self):
        dialog = QFileDialog()
        dialog.setOption(QFileDialog.DontUseNativeDialog, True)
        dialog.setFileMode(QFileDialog.ExistingFile)
        localize_file_dialog(dialog)
        self.assertEqual(dialog.labelText(QFileDialog.Accept), "打开")
        self.assertEqual(dialog.labelText(QFileDialog.Reject), "取消")

    def test_settings_preserves_config_contract(self):
        from ui.widgets import SettingsDialog
        with patch("ui.widgets.load_config", return_value=copy.deepcopy(FIXTURE_CONFIG)):
            dialog = SettingsDialog()
        self.assertEqual(dialog.get_updated_config(), FIXTURE_CONFIG)
        buttons = dialog.findChild(QDialogButtonBox)
        self.assertEqual(buttons.button(QDialogButtonBox.Save).text(), "保存配置并重连")
        self.assertEqual(buttons.button(QDialogButtonBox.Cancel).text(), "取消")

    def test_template_empty_name_stays_open_with_feedback(self):
        from ui.tab_mail_catalog import _SavePresetDialog
        dialog = _SavePresetDialog(3)
        dialog.show()
        dialog._on_accept()
        self.assertTrue(dialog.isVisible())
        self.assertTrue(dialog.lbl_validation.isVisible())
        dialog.ed_name.setText("测试补给包")
        dialog._on_accept()
        self.assertEqual(dialog.result(), QDialog.Accepted)


if __name__ == "__main__":
    unittest.main()
