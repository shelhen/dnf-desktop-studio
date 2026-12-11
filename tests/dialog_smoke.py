"""Render representative dialogs with synthetic data; never calls live services."""
import copy
import json
import os
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QDialogButtonBox
from ui.components.dialogs import StudioMessageDialog, install_dialog_localization
from ui.theme import FLUENT_DARK_QSS
from ui.widgets import AppState, SettingsDialog
from ui.tab_bag_mail import ItemEditDialog
from ui.tab_mail_catalog import _SavePresetDialog
from tests.test_dialogs import FIXTURE_CONFIG


def main():
    app = QApplication.instance() or QApplication([])
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet(FLUENT_DARK_QSS)
    install_dialog_localization(app)
    output = Path(__file__).resolve().parents[1] / "artifacts" / "dialogs"
    output.mkdir(parents=True, exist_ok=True)
    with patch("ui.widgets.load_config", return_value=copy.deepcopy(FIXTURE_CONFIG)):
        settings = SettingsDialog()
    item = {"item_id": 10001, "name": "测试 · 荒古遗尘巨剑", "rarity": 4, "slot": 12,
            "is_equipment": True, "endurance": 35, "upgrade": 12, "forge": 8,
            "amplify_option": 3, "amplify_value": 100, "explain": "力量 +100\n物理攻击力 +300"}
    dialogs = {
        "danger-confirmation": StudioMessageDialog(None, "确认删除选中物品", "目标角色：测试角色 · Lv.85\n\n即将删除选中的 3 件背包物品。\n删除后无法恢复，是否继续？", kind="danger", confirm=True),
        "long-error": StudioMessageDialog(None, "操作未完成", "连接暂时不可用，请检查服务端后重试。\n\n" + "详细信息：这是本地测试说明，不包含真实连接信息。\n" * 80, kind="error"),
        "settings": settings,
        "item-editor": ItemEditDialog(state=AppState(), charac_no=1, uid=1, space="inventory", item=item),
        "save-template": _SavePresetDialog(12),
    }
    report = {"ok": True, "dialogs": []}
    for name, dialog in dialogs.items():
        dialog.show()
        app.processEvents()
        dialog.grab().save(str(output / f"{name}.png"))
        bounded = dialog.screen().availableGeometry().contains(dialog.frameGeometry())
        report["ok"] = report["ok"] and bounded
        report["dialogs"].append({"name": name, "size": list(dialog.size().toTuple()), "bounded": bounded,
                                  "buttons": [button.text() for box in dialog.findChildren(QDialogButtonBox) for button in box.buttons()]})
        dialog.close()
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
