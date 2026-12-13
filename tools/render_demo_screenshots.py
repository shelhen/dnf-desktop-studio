"""Capture public Qt screenshots using fictional data and original drawn assets.

Run in a fresh process: python -m tools.render_demo_screenshots
No game resources or real account database are loaded. Network and server writes
are blocked. Only docs/screenshots PNG files persist after this tool exits.
"""
from __future__ import annotations

import base64
from contextlib import ExitStack
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
import traceback
from unittest.mock import patch

from PIL import Image, ImageDraw


PALETTES = [
    ("#62C9FF", "#3060A6"), ("#B29AFF", "#6353A5"),
    ("#E9BE68", "#9E6B38"), ("#77D4B1", "#347E76"),
    ("#E7A2C7", "#9C527D"), ("#A8BCE9", "#536887"),
]


def draw_icon(path: Path, kind: str, variant: int) -> None:
    """Small original geometric inventory illustrations, not extracted sprites."""
    light, dark = PALETTES[variant % len(PALETTES)]
    image = Image.new("RGBA", (64, 64))
    draw = ImageDraw.Draw(image)
    outline = "#111C30"
    if kind == "weapon":
        draw.polygon([(43, 5), (53, 11), (28, 43), (21, 36)], fill=light, outline=outline)
        draw.line([(46, 10), (25, 38)], fill="#F0F8FF", width=2)
        draw.polygon([(14, 32), (36, 44), (33, 49), (11, 37)], fill="#D7AA59", outline=outline)
        draw.polygon([(22, 42), (28, 46), (19, 59), (12, 55)], fill=dark, outline=outline)
    elif kind == "crown":
        draw.polygon([(12, 21), (22, 29), (31, 12), (41, 29), (53, 20), (47, 48), (17, 48)], fill=dark, outline=outline)
        draw.polygon([(15, 23), (22, 32), (31, 17), (41, 32), (50, 24), (45, 43), (19, 43)], fill=light)
        draw.rectangle((18, 43, 46, 49), fill="#E4BE72", outline=outline)
        draw.polygon([(31, 30), (36, 36), (31, 41), (26, 36)], fill="#EAF6FF")
    elif kind == "boots":
        for shift in (0, 22):
            draw.polygon([(12+shift, 12), (28+shift, 12), (27+shift, 41), (35+shift, 48), (35+shift, 54), (11+shift, 54)], fill=dark, outline=outline)
            draw.rectangle((13+shift, 14, 26+shift, 23), fill=light)
            draw.line([(13+shift, 49), (30+shift, 49)], fill="#E7BE76", width=3)
    elif kind == "gem":
        draw.polygon([(19, 14), (44, 14), (54, 29), (32, 55), (10, 29)], fill=dark, outline=outline)
        draw.polygon([(19, 15), (32, 24), (44, 15), (53, 29), (32, 54), (11, 29)], fill=light)
        draw.line([(19, 15), (24, 29), (32, 54), (41, 29), (44, 15)], fill="#E8F5FF", width=2)
        draw.line([(11, 29), (53, 29)], fill="#E8F5FF", width=2)
    else:
        draw.polygon([(23, 10), (15, 16), (5, 35), (16, 42), (20, 30), (18, 55), (46, 55), (44, 30), (49, 42), (59, 35), (49, 16), (40, 10)], fill=dark, outline=outline)
        draw.polygon([(24, 11), (31, 18), (39, 11), (42, 48), (22, 48)], fill=light)
        draw.line([(31, 19), (31, 52)], fill="#EEF5FF", width=2)
        draw.rectangle((20, 38, 44, 42), fill="#E3B668")
        draw.rectangle((29, 37, 34, 43), fill="#F5DE9E")
    image.save(path)


def draw_model(path: Path, variant: int = 0) -> None:
    """Original faceless mannequin with a cloak; a documentation placeholder only."""
    light, dark = PALETTES[variant % len(PALETTES)]
    image = Image.new("RGBA", (112, 180))
    draw = ImageDraw.Draw(image)
    draw.ellipse((12, 161, 100, 174), fill=(45, 58, 83, 120))
    draw.polygon([(37, 49), (73, 49), (93, 146), (63, 151), (23, 146)], fill=dark)
    draw.polygon([(30, 62), (77, 62), (83, 112), (65, 124), (35, 115)], fill=light, outline="#233249")
    draw.polygon([(42, 109), (54, 109), (53, 155), (37, 160), (35, 150)], fill="#293A55")
    draw.polygon([(59, 109), (70, 109), (77, 154), (64, 160), (60, 151)], fill="#354A66")
    draw.polygon([(34, 153), (52, 153), (51, 164), (30, 164)], fill="#D5AF69", outline="#28354B")
    draw.polygon([(64, 153), (78, 152), (84, 163), (64, 165)], fill="#D5AF69", outline="#28354B")
    draw.polygon([(33, 59), (23, 63), (15, 96), (25, 101), (36, 79)], fill=dark, outline="#1C2B40")
    draw.polygon([(74, 59), (85, 64), (93, 94), (83, 100), (72, 77)], fill=dark, outline="#1C2B40")
    draw.rectangle((37, 99, 74, 106), fill="#D5AF69")
    draw.rectangle((51, 97, 60, 108), fill="#F6DF9C", outline="#8D6539")
    draw.polygon([(41, 27), (50, 17), (65, 19), (74, 31), (70, 51), (45, 52)], fill="#C3D3E4", outline="#31455F")
    draw.polygon([(42, 34), (70, 34), (65, 42), (46, 42)], fill="#273B57")
    draw.line((45, 35, 66, 35), fill=light, width=3)
    draw.polygon([(52, 18), (57, 8), (64, 18)], fill="#EBD18D")
    draw.polygon([(17, 99), (22, 101), (10, 151), (5, 159), (6, 145)], fill="#C6E7F7", outline="#415A74")
    draw.line((7, 101, 29, 107), fill="#E1B86C", width=4)
    image.resize((56, 90), Image.Resampling.NEAREST).save(path)


def demo_inventory(rows: list[dict]) -> dict:
    """Build a fictional bag from the geometric icons already in the demo index."""
    by_type = {}
    for row in rows:
        by_type.setdefault(row["subcategory"], []).append(row)
    inventory = []
    gear = [("太刀", "武器", "星穹长刃"), ("上衣装扮", "防具", "远行轻甲"),
            ("帽子装扮", "称号", "巡夜之冠"), ("鞋部装扮", "防具", "踏云短靴")]
    for i in range(5):
        for j, (kind, category, name) in enumerate(gear):
            base = by_type[kind][(i + j) % 6]
            inventory.append({
                **base, "slot": len(inventory) + 1, "category": category,
                "subcategory": {"上衣装扮": "上衣", "帽子装扮": "", "鞋部装扮": "鞋"}.get(kind, kind),
                "group_name": "鬼剑士" if kind == "太刀" else "",
                "name": base["name"].split("·")[0] + "·" + name,
                "is_equipment": True, "count": 1, "endurance": 32,
                "upgrade": (12, 8, 0, 6, 10, 0, 9)[len(inventory) % 7],
            })
    inventory[0].update(rarity=4, rarity_name="史诗", forge=5, amplify_option=3, amplify_value=45,
                        explain="物理攻击力 +920|魔法攻击力 +880|独立攻击力 +520|力量 +55|"
                                "攻击速度 +3%|移动速度 +3%|所有属性强化 +12|【星河旅者】|演示用虚构装备")
    for i, (name, category, count) in enumerate([
        ("晨露结晶", "材料", 36), ("星辉护符", "消耗品", 12), ("彩晶碎片", "材料", 155),
        ("回城符石", "消耗品", 8), ("星尘粉末", "副职业", 53), ("寒霜晶核", "材料", 67),
        ("旅团信物", "任务", 3), ("淬炼宝石", "副职业", 28),
    ]):
        inventory.append({"item_id": by_type["项链"][i]["item_id"], "slot": len(inventory) + 1,
                          "name": name, "category": category, "count": count, "rarity": 1 + i % 3})
    return {"money": 1250000, "inventory": inventory, "equipped": inventory[5:14],
            "avatars": [{**row, "slot": i, "worn": i < 3} for i, row in enumerate(rows[:12])],
            "creatures": [{"name": "星辉灵兽", "slot": 0, "stomach": 85}],
            "mails": [{**row, "postal_id": 200 + i, "letter_id": 300 + i} for i, row in enumerate(inventory[:5])]}


def main() -> int:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    if os.name == "nt":
        os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"))
    from PySide6.QtCore import QCoreApplication, QEvent, Qt, qInstallMessageHandler
    from PySide6.QtGui import QFont
    from PySide6.QtWidgets import QApplication, QMessageBox
    from core import config

    output = Path(__file__).resolve().parents[1] / "docs" / "screenshots"
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    errors = []
    original_hook = sys.excepthook
    sys.excepthook = lambda *args: errors.append("".join(traceback.format_exception(*args)))
    def qt_message(mode, context, message):
        if "does not support" not in message and "Failed to create a precise timer" not in message:
            errors.append(message)
    previous_handler = qInstallMessageHandler(qt_message)

    with tempfile.TemporaryDirectory(prefix="dnf-public-demo-") as directory, ExitStack() as patches:
        temp = Path(directory)
        for name, value in {"SQLITE_PATH": temp / "studio.db", "CONFIG_PATH": temp / "config.json", "DATA_DIR": temp,
                            "BACKUP_DIR": temp / "backups", "ICON_CACHE_DIR": temp / "icons"}.items():
            setattr(config, name, value)
        config.BACKUP_DIR.mkdir()
        config.ICON_CACHE_DIR.mkdir()
        cfg = json.loads((Path(__file__).resolve().parents[1] / "config.example.json").read_text(encoding="utf-8"))
        cfg["server"].update({"mysql_user": "demo_local", "ssh_user": "demo_local"})
        cfg["paths"].update({"client_dir": str(temp), "pvf_path": str(temp / "missing.pvf"), "imagepacks2_dir": str(temp)})
        cfg["ui"].update({"last_account_uid": 1001, "last_charac_no": 101})
        config.save_config(cfg)

        from core import db_local, db_mysql, ops_service, pvf_writer, quest_service, workshop_service
        from core.async_worker import _ACTIVE_WORKERS, get_pool
        from core.studio_service import studio_service
        from ui import tab_task_assist
        from ui.main_window import MainWindow
        from ui.widgets import SettingsDialog
        from ui.theme import FLUENT_DARK_QSS
        from ui.components.dialogs import StudioMessageDialog, install_dialog_localization
        from ui.components.tooltips import install_tooltips
        app.setStyleSheet(FLUENT_DARK_QSS)
        install_dialog_localization(app)
        install_tooltips(app)

        def forbidden(*args, **kwargs):
            raise AssertionError("Public demo attempted a live operation")
        for target, name in ((db_mysql, "get_mysql_conn"), (ops_service, "_ssh_exec"),
                             (ops_service, "call_dp2_bridge"), (socket.socket, "connect"), (socket.socket, "connect_ex")):
            patches.enter_context(patch.object(target, name, forbidden))
        for name in ("send_single_mail", "send_batch_mail", "run_gm_action", "vm_control", "server_control",
                     "launch_dof_login", "create_backup", "save_client_config", "quest_ready", "quest_ready_all",
                     "quest_skip", "quest_clear_by_type", "quest_restore", "edit_inventory_slot",
                     "edit_postal_mail", "delete_inventory_slots", "delete_creature_ui_ids",
                     "delete_avatar_ui_ids", "delete_postal_ids"):
            patches.enter_context(patch.object(studio_service, name, forbidden))
        # The normal toggle callback starts a native keyboard worker on Windows.
        # Replace the entire page service before constructing the window.
        repeater = patches.enter_context(patch.object(tab_task_assist, "repeater_service"))
        repeater.configure.side_effect = forbidden
        repeater.status.return_value = {
            "enabled": False, "auto_pickup_pulse": False, "foreground": False,
            "held_count": 0, "sent_count": 0, "error": "", "keys": list("XZASDF"),
            "interval_ms": 45, "hotkey": "F9",
        }
        patches.enter_context(patch.object(tab_task_assist, "save_dnf_toml_assist", forbidden))
        patches.enter_context(patch.object(tab_task_assist, "read_dnf_toml_assist", return_value={
            "exists": True, "path": "演示配置（未关联客户端）", "pickup_mode": 0,
        }))
        patches.enter_context(patch.object(quest_service, "complete_one", forbidden))
        patches.enter_context(patch.object(quest_service, "preview_one", return_value={
            "allowed": True, "reason": "演示：无材料对话任务，允许单项完成", "step_token": "fictional-preview-only",
        }))
        for name in ("critical", "warning"):
            patches.enter_context(patch.object(QMessageBox, name, side_effect=lambda *a, **k: errors.append(str(a[1:3])) or QMessageBox.Ok))

        labels = ["星河", "暮色", "霜月", "晨曦", "流光", "远行"]
        rows = []
        specifications = [("上衣装扮", "时装装扮", "鬼剑士(男)", "coat", "旅者外套", 30),
                          ("帽子装扮", "时装装扮", "鬼剑士(男)", "crown", "星纹礼冠", 12),
                          ("鞋部装扮", "时装装扮", "鬼剑士(男)", "boots", "轻行长靴", 12),
                          ("太刀", "武器", "鬼剑士", "weapon", "星穹长刃", 24),
                          ("项链", "首饰", "", "gem", "辉石吊坠", 12)]
        for subcategory, category, group, kind, label, count in specifications:
            for i in range(count):
                item_id = 10000 + len(rows)
                icon_path = temp / f"icon-{item_id}.png"
                draw_icon(icon_path, kind, i)
                rows.append({"item_id": item_id, "name": f"{labels[i % 6]}·{label}" + (f" {i // 6 + 1}" if i >= 6 else ""),
                             "kind": "equipment", "category": category, "group_name": group, "subcategory": subcategory,
                             "rarity": 4 if i % 3 else 3, "rarity_name": "史诗" if i % 3 else "神器", "min_level": 85,
                             "icon_path": str(icon_path), "frame_no": 0, "durability": 35,
                             "explain": "力量 +45|智力 +45|攻击速度 +3%|移动速度 +3%|这是一件虚构的界面演示物品。",
                             "pvf_path": f"equipment/demo/item_{item_id}.equ", "preview_json": json.dumps({"kind": "avatar", "jobs": {"[swordman]": {}}})})
        with db_local.get_conn() as connection:
            fields = list(rows[0])
            connection.executemany(f"INSERT INTO items ({','.join(fields)}) VALUES ({','.join(':'+f for f in fields)})", rows)

        characters = []
        for index, (name, job, job_name, grow_name) in enumerate([
            ("星河旅人", 0, "鬼剑士", "剑魂"), ("暮光守望", 1, "格斗家", "散打"),
            ("晨曦信使", 3, "魔法师", "元素师"), ("远山行者", 4, "圣职者", "圣骑士"),
            ("霜月游侠", 2, "神枪手", "漫游枪手"), ("流萤之歌", 7, "暗夜使者", "刺客"),
        ]):
            characters.append({"charac_no": 101 + index, "uid": 1001 + index // 3, "charac_name": name,
                               "lev": 85, "job": job, "job_name": job_name, "grow_type": 1, "grow_name": grow_name,
                               "money": 1250000, "fatigue": 156, "max_fatigue": 156})
        accounts = [{"uid": uid, "accountname": name, "cera": 50000, "cera_point": 12000, "vip": 1}
                    for uid, name in ((1001, "demo_studio"), (1002, "demo_explorer"))]
        data = {"accounts": accounts, "characters": characters, "jobs": db_mysql.JOB_NAMES, "grows": db_mysql.GROW_NAMES}
        mocks = {"list_accounts_and_characters": data, "get_server_status": {"ports": {}, "vm_running": False, "df_processes": 0},
                 "check_account_online": {"known": False, "online": False}, "list_backups": [],
                 "read_client_configs": {"DNF.toml": "# Public demonstration only\n[assist]\nmode = 0"},
                 "get_character_bag_overview": demo_inventory(rows),
                 "list_character_quests": {"mode": "online", "quests": [
                     {"slot": 0, "quest_id": 900001, "name": "第一步：与村口向导交谈（演示）", "level": 1,
                      "qtype": "主线", "trigger": 0, "req_items": []},
                     {"slot": 1, "quest_id": 900015, "name": "问候酒馆主人（演示）", "level": 5,
                      "qtype": "普通", "trigger": 0, "req_items": []},
                     {"slot": 2, "quest_id": 900021, "name": "收集维修零件（演示）", "level": 10,
                      "qtype": "普通", "trigger": 0, "req_items": [{"item_id": 900201, "name": "演示零件", "count": 3}]},
                 ]}}
        for name, value in mocks.items():
            patches.enter_context(patch.object(studio_service, name, return_value=value))
        skills = [{"skill_id": 5, "name": "鬼斩", "required_level": 1},
                  {"skill_id": 90001, "name": "星河剑舞", "required_level": 20},
                  {"skill_id": 90002, "name": "晨光斩", "required_level": 35}]
        patches.enter_context(patch.object(workshop_service, "list_skills",
                                           return_value={"indexed_total": len(skills), "skills": skills}))
        patches.enter_context(patch.object(pvf_writer, "list_staged_patches", return_value=[]))
        patches.enter_context(patch.object(studio_service.icon_resolver, "get_icon_png", side_effect=lambda path, frame=0: Path(path)))
        patches.enter_context(patch.object(studio_service, "get_icon_png_path", side_effect=lambda iid: next(r["icon_path"] for r in rows if r["item_id"] == iid)))
        model = temp / "model.png"
        draw_model(model)
        preview = {"ok": True, "frames": [base64.b64encode(model.read_bytes()).decode()], "delay_ms": 190, "layer_count": 1}
        patches.enter_context(patch.object(studio_service, "render_item_preview", return_value=preview))
        patches.enter_context(patch.object(studio_service, "render_wardrobe", return_value=preview))

        def settle():
            deadline = time.monotonic() + 15
            quiet = 0
            while time.monotonic() < deadline:
                app.processEvents()
                time.sleep(.01)
                quiet = quiet + 1 if not _ACTIVE_WORKERS else 0
                if quiet >= 30:
                    return
            raise AssertionError("Demo workers did not finish")

        window = MainWindow(auto_connect=False)
        try:
            window.resize(1460, 900)
            window.show()
            window.state.set_data(data)
            window.reload_accounts_and_status()
            settle()
            window.state.select_character(characters[0])
            settle()

            def capture(name, page):
                window.tabs.setCurrentWidget(page)
                settle()
                window.pill_mysql.setText("演示数据")
                window.pill_server.setText("未连接服务器")
                window.sb.showMessage("演示数据 · 虚构账号与物品 · 原创示意图 · 未连接服务器")
                app.processEvents()
                assert window.sb.rect().contains(window.lbl_sb_right.geometry())
                image = window.grab()
                if name in {"tasks.png", "inventory.png", "repeater.png", "combat.png"}:
                    assert image.size().toTuple() == (1280, 768), image.size()
                if not image.save(str(output / name)):
                    raise OSError("Could not save demo screenshot")

            window.resize(1280, 768)
            tasks = window.tab_task_assist
            window.tabs.setCurrentWidget(tasks)
            tasks.sub_tabs.setCurrentIndex(0)
            tasks.refresh_quests()
            settle()
            tasks.tbl_quests.selectRow(0)
            settle()
            assert tasks.btn_quest_complete_one.isEnabled()
            assert "无奖励" in tasks.btn_quest_complete_one.text()
            assert tasks.width() <= 1280
            for button in (tasks.btn_quest_complete_one, tasks.btn_quest_ready, tasks.btn_quest_send_req, tasks.btn_quest_skip):
                assert tasks._quest_page.rect().contains(button.mapTo(tasks._quest_page, button.rect().bottomRight()))
            capture("tasks.png", tasks)
            if "--tasks-only" in sys.argv:
                if errors:
                    raise AssertionError("Demo diagnostics: " + repr(errors))
                print("Saved fictional task screenshot to docs/screenshots/tasks.png (1280 x 768)")
                return 0
            tasks.sub_tabs.setCurrentIndex(1)
            settle()
            assert tasks.lbl_repeater_status.text() == "已暂停"
            assert tasks.lbl_sent.text() == "已发 0 次" and not tasks.chk_pickup_pulse.isChecked()
            assert "演示配置" in tasks.lbl_toml_path.text()
            capture("repeater.png", tasks)

            tasks.sub_tabs.setCurrentWidget(tasks.combat_plans)
            settle()
            plans = tasks.combat_plans
            assert plans.skill.currentData() == 5 and plans.store.path.parent == temp
            for key, value in {"strength": 150, "intelligence": 120, "vitality": 80, "spirit": 60,
                               "damage": 15, "critical": 10, "attack_speed": 12, "cast_speed": 18,
                               "move_speed": 8}.items():
                plans.fields[key].setValue(value)
            plans.armor.setChecked(True)
            for key, value in {"cooldown": 80, "damage": 125, "size": 110}.items():
                plans.ratios[key].setValue(value)
            assert "1.25" in plans.summary.text()
            capture("combat.png", tasks)

            bag = window.tab_bag_mail
            window.tabs.setCurrentWidget(bag)
            settle()
            assert bag.grid.count() == 28 and all(not bag.grid.item(i).icon().isNull() for i in range(28))
            bag.grid.setCurrentRow(0)
            assert "+12" in bag.details.toPlainText() and bag.btn_edit.isEnabled()
            capture("inventory.png", bag)

            window.resize(1460, 900)
            capture("dashboard.png", window.tab_dashboard)
            mail = window.tab_mail_catalog
            window.tabs.setCurrentWidget(mail)
            mail.chk_job_only.setChecked(False)
            mail.level_filter.minimum_edit.setText("70")
            mail.level_filter.maximum_edit.setText("85")
            mail._load_items(1)
            settle()
            mail.tbl_items.selectRow(0)
            settle()
            mail._populate_mail_form(mail._items[0])
            for row in rows[1:4]:
                window.state.add_to_cart({"item_id": row["item_id"], "name": row["name"], "count": 1, "upgrade": 0})
            capture("catalog.png", mail)

            wardrobe = window.tab_wardrobe
            window.tabs.setCurrentWidget(wardrobe)
            wardrobe.ensure_initialized()
            wardrobe.level_filter.minimum_edit.setText("1")
            wardrobe.level_filter.maximum_edit.setText("85")
            wardrobe._select_slot("上衣装扮")
            settle()
            for row in (rows[0], rows[30], rows[42]):
                wardrobe.try_item(row, "swordman")
            wardrobe._select_slot("上衣装扮")
            settle()
            wardrobe.lbl_mirror_job.setText("原创示意模型")
            capture("wardrobe.png", wardrobe)

            workshop = window.tab_workshop_ops
            template = next(row for row in rows if row["category"] == "武器")
            structured = {"name": "星河·星穹长刃", "rarity": 4, "min_level": 85, "durability": 35,
                          "phys_atk": 920, "mag_atk": 880, "ind_atk": 520, "str": 55, "int": 55,
                          "atk_spd_pct": 3.0, "move_spd_pct": 3.0, "all_elem": 12,
                          "basic_explain": "用于展示编辑器的虚构装备模板。", "detail_explain": "调整参数后可检查生成内容；本演示不会发布资源。"}
            workshop._populate_equipment_editor({"item": template, "pvf_path": "equipment/demo/star_blade.equ",
                                                "structured": structured, "raw_text": "[name]\n`星河·星穹长刃`\n", "suggested_new_id": 90020001})
            capture("workshop.png", workshop)
            if "--pages-only" in sys.argv:
                if errors:
                    raise AssertionError("Demo diagnostics: " + repr(errors))
                print("Saved eight fictional Qt page screenshots to docs/screenshots/")
                return 0

            dialog = SettingsDialog(window)
            for edit in (dialog.ed_client_dir, dialog.ed_pvf, dialog.ed_ip2, dialog.ed_vmx, dialog.ed_vmrun):
                edit.clear()
                edit.setPlaceholderText("请选择自己环境中的路径（演示未配置）")
            dialog.resize(752, 700)
            dialog.show()
            settle()
            dialog.grab().save(str(output / "settings-dialog.png"))
            dialog.reject()
            confirmation = StudioMessageDialog(
                window, "删除所选物品",
                "目标角色：星河旅人（演示数据）\n已选择：3 件物品\n\n请再次核对目标角色和物品清单。\n此截图只展示确认交互，不会执行删除。",
                kind="danger", confirm=True,
            )
            confirmation.show()
            settle()
            confirmation.grab().save(str(output / "confirmation-dialog.png"))
            confirmation.reject()
            if errors:
                raise AssertionError("Demo diagnostics: " + repr(errors))
            print("Saved fictional Qt screenshots to docs/screenshots/")
        finally:
            window.close()
            get_pool().waitForDone(10000)
            app.processEvents()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            sys.excepthook = original_hook
            qInstallMessageHandler(previous_handler)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
