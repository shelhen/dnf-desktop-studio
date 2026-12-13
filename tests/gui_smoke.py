"""Deterministic seven-tab GUI smoke run with local fixtures and no network.

Run: python -m tests.gui_smoke [--native] [--resident]
Also bundled for: DNFDesktopStudio.exe --smoke-test --native --resident
"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback
from contextlib import ExitStack
from unittest.mock import patch


def main() -> int:
    native = "--native" in sys.argv
    if not native:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    if not native:
        os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")
    from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt, qInstallMessageHandler
    from PySide6.QtGui import QFont, QPixmap
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMessageBox, QScrollArea, QTabWidget
    from core import config

    output = Path(os.environ.get("DNF_SMOKE_OUTPUT", str(config.PROJECT_ROOT / "artifacts" / "gui-smoke")))
    output.mkdir(parents=True, exist_ok=True)
    errors, qt_errors, checks, layouts, platform_notes = [], [], [], [], []
    original_hook = sys.excepthook
    sys.excepthook = lambda *args: errors.append("".join(traceback.format_exception(*args)))

    def qt_message(mode, context, message):
        # The offscreen plugin has no window-manager raise/size-hint support.
        if any(s in message for s in ("does not support propagateSizeHints", "does not support raise", "does not support grabbing")):
            return
        if "Failed to create a precise timer" in message:
            platform_notes.append(message)
            return
        qt_errors.append(message)

    previous_handler = qInstallMessageHandler(qt_message)
    result = 1
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))

    def wait(ms):
        deadline = time.monotonic() + ms / 1000
        while time.monotonic() < deadline:
            app.processEvents()
            time.sleep(min(.01, max(0, deadline - time.monotonic())))
    with tempfile.TemporaryDirectory(prefix="dnf-gui-smoke-") as directory, ExitStack() as patches:
        temp = Path(directory)
        config.SQLITE_PATH = temp / "studio.db"
        config.CONFIG_PATH = temp / "config.json"
        config.DATA_DIR = temp
        config.BACKUP_DIR = temp / "backups"
        config.ICON_CACHE_DIR = temp / "icons"
        config.BACKUP_DIR.mkdir()
        config.ICON_CACHE_DIR.mkdir()
        cfg = {"server": {"host": "127.0.0.1", "mysql_port": 1, "ssh_port": 1},
               "paths": {"client_dir": str(temp), "pvf_path": str(temp / "missing.pvf"),
                         "imagepacks2_dir": str(temp), "vmx_path": str(temp / "missing.vmx"),
                         "vmrun_path": str(temp / "missing.exe"), "launcher_name": "missing.exe"},
               "ui": {"last_charac_no": 101}}
        config.save_config(cfg)

        from core import db_local, db_mysql, ops_service, pvf_writer, workshop_service
        from core.studio_service import studio_service
        from core.async_worker import _ACTIVE_WORKERS, get_pool
        from core.repeater_service import repeater_service
        from ui.main_window import MainWindow
        from ui.theme import FLUENT_DARK_QSS
        from ui.components.tooltips import install_tooltips
        from ui.components.dialogs import StudioMessageDialog, install_dialog_localization
        from ui.widgets import format_dnf_tooltip_html

        app.setStyleSheet(FLUENT_DARK_QSS)
        tooltip = install_tooltips(app)
        install_dialog_localization(app)
        # Smoke tests must never arm the live keyboard, even if the user presses F9.
        patches.enter_context(patch.object(repeater_service, "_start_if_needed"))
        # These tripwires must stay in place even if a new page adds a service call.
        def forbidden(*args, **kwargs):
            raise AssertionError("GUI smoke attempted a live server operation")
        for module, name in ((db_mysql, "get_mysql_conn"), (ops_service, "_ssh_exec"),
                             (ops_service, "call_dp2_bridge")):
            patches.enter_context(patch.object(module, name, forbidden))
        for name in ("send_single_mail", "send_batch_mail", "run_gm_action", "vm_control",
                     "server_control", "launch_dof_login", "create_backup", "save_client_config"):
            patches.enter_context(patch.object(studio_service, name, forbidden))
        for name in ("critical", "warning"):
            patches.enter_context(patch.object(QMessageBox, name, side_effect=lambda *a, **k: errors.append(str(a[1:3])) or QMessageBox.Ok))
        def unexpected_dialog(dialog):
            errors.append("Unexpected dialog: " + dialog.windowTitle())
            return 0
        patches.enter_context(patch.object(StudioMessageDialog, "exec", unexpected_dialog))

        with db_local.get_conn() as connection:
            for i in range(180):
                connection.execute(
                    "INSERT INTO items(item_id,name,kind,category,group_name,subcategory,rarity,rarity_name,min_level,explain,durability) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (10000 + i, f"测试装备与装扮 {i:03}", "equipment", "时装装扮" if i < 120 else "武器",
                     "鬼剑士(男)" if i < 120 else "鬼剑士", "帽子" if i < 120 else "太刀", 4, "史诗", 1,
                     "力量 +100|速度 30%%\\n技能等级：[测试A] Lv +1, [测试B] Lv +2", 35),
                )
        chars = [{"charac_no": cno, "uid": uid, "charac_name": name, "lev": 85, "job": 0,
                  "job_name": "鬼剑士", "grow_type": 1, "grow_name": "剑魂", "money": 1234}
                 for cno, uid, name in ((101, 1, "回归角色 A"), (202, 2, "回归角色 B"))]
        accounts = [{"uid": uid, "accountname": f"离线测试 {uid}", "cera": 100, "cera_point": 10} for uid in (1, 2)]
        data = {"accounts": accounts, "characters": chars, "jobs": {0: "鬼剑士"}, "grows": {(0, 1): "剑魂"}}
        patches.enter_context(patch.object(studio_service, "list_accounts_and_characters", return_value=data))
        patches.enter_context(patch.object(studio_service, "get_server_status", return_value={"ports": {}, "vm_running": False, "df_processes": 0}))
        patches.enter_context(patch.object(studio_service, "check_account_online", return_value={"known": False, "online": False}))
        patches.enter_context(patch.object(studio_service, "list_backups", return_value=[]))
        patches.enter_context(patch.object(studio_service, "read_client_configs", return_value={"DNF.toml": "[assist]\nmode = 0"}))
        patches.enter_context(patch.object(workshop_service, "list_skills", return_value={
            "indexed_total": 2, "skills": [
                {"name": "上挑", "skill_id": 1, "required_level": 1},
                {"name": "鬼斩", "skill_id": 5, "required_level": 1},
            ]}))
        patches.enter_context(patch.object(pvf_writer, "list_staged_patches", return_value=[]))
        with db_local.get_conn() as connection:
            connection.execute("UPDATE items SET icon_path = ?", ("test/icon.img",))
        sample = db_local.get_item_by_id(10000)
        sample.update({"slot": 0, "count": 1, "item_type": 1, "is_equipment": True,
                       "upgrade": 10, "endurance": 35, "snapshot": bytes(61)})
        def bag(cno):
            time.sleep(.05 if cno == 101 else .01)
            return {"money": cno, "equipped": [dict(sample, name=f"角色 {cno} 装备")], "inventory": [sample], "avatars": [], "creatures": [], "mails": []}
        patches.enter_context(patch.object(studio_service, "get_character_bag_overview", side_effect=bag))
        patches.enter_context(patch.object(studio_service, "list_character_quests", side_effect=lambda cno, uid: {"mode": "offline", "quests": [{"slot": 0, "quest_id": cno, "name": f"任务 {cno}", "req_items": []}]}))
        png = temp / "sample.png"
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.yellow)
        pixmap.save(str(png))
        preview = {"ok": True, "frames": [base64.b64encode(png.read_bytes()).decode()], "delay_ms": 190, "layers": 1}
        patches.enter_context(patch.object(studio_service, "get_icon_png_path", return_value=str(png)))
        patches.enter_context(patch.object(studio_service.icon_resolver, "get_icon_png", return_value=png))
        patches.enter_context(patch.object(studio_service, "render_item_preview", return_value=preview))
        patches.enter_context(patch.object(studio_service, "render_wardrobe", return_value=preview))

        def settle(timeout=12000):
            deadline = time.monotonic() + timeout / 1000
            while time.monotonic() < deadline:
                app.processEvents()
                wait(10)
                if not _ACTIVE_WORKERS:
                    wait(40)
                    app.processEvents()
                    if not _ACTIVE_WORKERS:
                        return
            raise AssertionError("GUI workers did not settle: " + repr([getattr(w.fn, "__qualname__", str(w.fn)) for w in _ACTIVE_WORKERS]))

        window = None
        try:
            started = time.perf_counter()
            window = MainWindow(auto_connect=False)
            window.show()
            window.state.set_data(data)
            window.reload_accounts_and_status()
            wait(280)
            settle()
            checks.append(f"startup_fixture_seconds={time.perf_counter()-started:.3f}")
            for width, height in ((1280, 768), (1366, 768)):
                window.resize(width, height)
                settle()
                for index in range(7):
                    window.tabs.setCurrentIndex(index)
                    settle()
                    page = window.tabs.currentWidget()
                    layouts.append({"size": [width, height], "tab": index, "window": [window.width(), window.height()],
                                    "minimum": [page.minimumSizeHint().width(), page.minimumSizeHint().height()]})
                    assert window.width() <= width and window.height() <= height, f"Window forced beyond {width}x{height} on tab {index}"
                    nested = getattr(page, "sub_tabs", None)
                    if nested is not None:
                        for sub in range(nested.count()):
                            nested.setCurrentIndex(sub)
                            settle()
                        nested.setCurrentIndex(0)
                        settle()
                    assert window.grab().save(str(output / f"{width}-tab-{index+1}.png"))
                checks.append(f"seven_tabs_and_subtabs_{width}x{height}")

            mail = window.tab_mail_catalog
            window.tabs.setCurrentWidget(mail)
            mail.chk_job_only.setChecked(False)
            mail._load_items(2)
            mail._load_items(1)
            settle()
            assert mail._page == 1 and mail._items, "Catalog pagination did not settle on current page"
            mail.tbl_items.selectRow(0)
            settle()
            checks.append("catalog_fast_pagination_and_selection")

            wardrobe = window.tab_wardrobe
            window.tabs.setCurrentWidget(wardrobe)
            wardrobe._current_slot = "帽子"
            wardrobe._load_slot_items(2)
            wardrobe._load_slot_items(1)
            settle()
            assert wardrobe._items and wardrobe._page == 1
            wardrobe._on_card_clicked(wardrobe._items[0])
            settle()
            wardrobe._unequip_slot("帽子")
            settle()
            for width in (1040, 1366, 1280):
                window.resize(width, 768)
                wait(120)
                settle()
            window.grab().save(str(output / "wardrobe-populated.png"))
            checks.append("wardrobe_pagination_try_on_remove_resize")

            window.tabs.setCurrentWidget(window.tab_bag_mail)
            window.state.select_character(chars[0])
            window.tab_bag_mail.refresh_current()
            window.state.select_character(chars[1])
            window.tab_bag_mail.refresh_current()
            settle()
            assert window.tab_bag_mail._loaded_charac_no == 202
            assert "202" in window.tab_bag_mail._equipped_rows[0]["name"]
            checks.append("character_switch_rejects_old_bag")
            bag_page = window.tab_bag_mail
            bag_page.categories.setCurrentIndex(1)
            bag_page.grid.setCurrentRow(0)
            assert bag_page.btn_edit.isEnabled() and bag_page.btn_delete.isEnabled()
            assert sample["name"] in bag_page.details.toPlainText()
            bag_page.categories.setCurrentIndex(bag_page.categories.count() - 1)
            bag_page.grid.setCurrentRow(0)
            assert not bag_page.btn_delete.isEnabled()
            checks.append("inventory_categories_details_equipped_protection")
            window.tabs.setCurrentWidget(window.tab_task_assist)
            window.state.select_character(chars[0])
            window.tab_task_assist.refresh_quests()
            window.state.select_character(chars[1])
            window.tab_task_assist.refresh_quests()
            settle()
            assert window.tab_task_assist._quests_charac_no == 202
            checks.append("character_switch_rejects_old_quests")
            tasks = window.tab_task_assist
            tasks.sub_tabs.setCurrentIndex(1)
            tasks._select_repeater_keys(["Q", "X"])
            tasks.spin_interval.setValue(55)
            assert repeater_service.status()["keys"] == ["Q", "X"]
            assert not repeater_service.status()["enabled"]
            tasks.sub_tabs.setCurrentIndex(2)
            settle()
            combat = tasks.combat_plans
            combat.query.setText("鬼斩")
            assert combat.skill.currentData() == 5
            combat.ratios["damage"].setValue(125)
            combat.save.click()
            assert combat.store.path.parent == temp
            assert combat.store.load()["swordman"]["skills"]["5"]["damage"] == 125
            combat.restore.click()
            assert combat.ratios["damage"].value() == 100
            assert combat.horizontalScrollBar().maximum() == 0
            checks.append("repeater_settings_and_offline_combat_plan")

            screen = app.primaryScreen().availableGeometry()
            tooltip.popup.show_html(window, format_dnf_tooltip_html(dict(sample, explain="力量 +1|" * 200)), screen.bottomRight() - QPoint(10, 10))
            app.processEvents()
            assert screen.contains(tooltip.popup.frameGeometry())
            assert tooltip.popup.text.verticalScrollBar().maximum() > 0
            tooltip.popup.grab().save(str(output / "bounded-tooltip.png"))
            tooltip.popup.hide()
            checks.append("long_tooltip_bounded_and_scrollable")

            # Deliberately close with reads still in flight.
            window.tab_bag_mail.refresh_current()
            if "--resident" in sys.argv:
                (output / "resident.ready").write_text(str(os.getpid()), encoding="utf-8")
                for _ in range(100):
                    wait(100)
            window.close()
            settle()
            checks.append("close_during_pending_callback")
            assert not errors, "Unhandled Qt/Python callbacks: " + repr(errors)
            assert not qt_errors, "Qt diagnostics: " + repr(qt_errors)
            result = 0
        except Exception:
            errors.append(traceback.format_exc())
        finally:
            if window is not None:
                window.close()
            get_pool().waitForDone(10000)
            app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            report = {"ok": result == 0, "native": native, "checks": checks, "layouts": layouts,
                      "errors": errors, "qt_errors": qt_errors, "platform_notes": platform_notes}
            (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            if sys.stdout is not None:
                print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.excepthook = original_hook
    qInstallMessageHandler(previous_handler)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
