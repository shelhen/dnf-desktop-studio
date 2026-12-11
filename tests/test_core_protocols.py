"""Offline regression tests. No MySQL, SSH, PVF publish, or game input is used."""
from __future__ import annotations

import importlib
import re
import sqlite3
import struct
import tempfile
import threading
import time
import unittest
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from core import db_local, db_mysql, ops_service, pvf_schema_editor, pvf_writer, workshop_service
from core.pvf_parser import decrypt_pvf_bytes
from core.text_format import format_explain_lines

# Importing the application facade initializes a catalog. Keep that side effect
# in a temporary database, never the user's catalog or mail history.
with tempfile.TemporaryDirectory() as _import_dir:
    with patch.object(db_local, "SQLITE_PATH", Path(_import_dir) / "catalog.db"):
        studio_module = importlib.import_module("core.studio_service")


class FakeCursor:
    def __init__(self, row=None, fail_postal=False):
        self.row = row or {}
        self.statements = []
        self.lastrowid = 321
        self.rowcount = 1
        self.fail_postal = fail_postal

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, sql, params=None):
        self.statements.append((sql, params))
        if self.fail_postal and "INSERT INTO postal(" in sql:
            raise RuntimeError("simulated postal insert failure")

    def fetchone(self):
        return self.row


def fake_connection(cursor):
    connection = Mock()
    connection.cursor.return_value = cursor
    return connection


def inventory_blob(raw):
    return struct.pack("<I", len(raw)) + zlib.compress(raw)


class InventoryProtocolTests(unittest.TestCase):
    def setUp(self):
        self.service = object.__new__(studio_module.StudioService)
        self.service.check_account_online = Mock(return_value={"known": True, "online": False, "charac_no": 0})
        self.raw = bytearray(b"\xA5" * (61 * 2))
        self.raw[1] = 1
        struct.pack_into("<I", self.raw, 2, 12345)
        self.raw[6] = 7
        struct.pack_into("<I", self.raw, 7, 30019)
        struct.pack_into("<H", self.raw, 11, 35)
        self.raw[17] = 3
        struct.pack_into("<H", self.raw, 18, 100)
        self.raw[51] = 8
        self.raw[62] = 2
        struct.pack_into("<I", self.raw, 63, 3037)
        struct.pack_into("<I", self.raw, 68, 1000)

    def test_decode_verified_61_byte_offsets(self):
        with patch.object(db_local, "get_item_by_id", return_value=None):
            first, second = self.service._decode_blob_items(inventory_blob(self.raw))
        self.assertEqual((first["item_id"], first["upgrade"], first["add_info"], first["endurance"]), (12345, 7, 30019, 35))
        self.assertEqual((first["amplify_option"], first["amplify_value"], first["forge"]), (3, 100, 8))
        self.assertEqual((second["slot"], second["item_id"], second["count"]), (1, 3037, 1000))

    def test_edit_changes_only_contract_bytes_and_keeps_other_slot(self):
        cursor = FakeCursor({"equipslot": inventory_blob(self.raw)})
        with patch.object(db_mysql, "get_mysql_conn", return_value=fake_connection(cursor)), patch.object(db_local, "get_item_by_id", return_value=None):
            self.service.edit_inventory_slot(91, 7, "equipslot", 0, upgrade=99, grade="superior_100", endurance=99, amplify_option=4, amplify_value=200, forge=7)
        result = zlib.decompress(cursor.statements[-1][1][0][4:])
        allowed = {6, *range(7, 13), 17, 18, 19, 51}
        self.assertEqual(len(result), len(self.raw))
        self.assertEqual(result[61:], self.raw[61:])
        self.assertTrue(all(result[index] == old for index, old in enumerate(self.raw) if index not in allowed))
        self.assertEqual(result[6], 31)
        self.assertEqual(struct.unpack_from("<I", result, 7)[0], 30019)
        self.assertEqual((struct.unpack_from("<H", result, 11)[0], result[17], struct.unpack_from("<H", result, 18)[0], result[51]), (99, 4, 200, 7))

    def test_stackable_count_uses_exact_same_four_bytes(self):
        cursor = FakeCursor({"inventory": inventory_blob(self.raw)})
        with patch.object(db_mysql, "get_mysql_conn", return_value=fake_connection(cursor)), patch.object(db_local, "get_item_by_id", return_value=None):
            self.service.edit_inventory_slot(91, 7, "inventory", 1, count=54321, upgrade=31, forge=8)
        result = zlib.decompress(cursor.statements[-1][1][0][4:])
        expected = bytearray(self.raw)
        struct.pack_into("<I", expected, 61 + 7, 54321)
        self.assertEqual(result, expected)

    def test_negative_slot_rejected_before_connection(self):
        with patch.object(db_mysql, "get_mysql_conn") as connect:
            with self.assertRaises(IndexError):
                self.service.edit_inventory_slot(91, 7, "inventory", -1, upgrade=5)
            connect.assert_not_called()

    def test_bad_length_and_partial_slots_rejected_for_writes(self):
        for blob in (b"\x00", struct.pack("<I", 1) + zlib.compress(self.raw), inventory_blob(self.raw[:-1])):
            with self.subTest(size=len(blob)), self.assertRaises(ValueError):
                self.service._validated_inventory_bytes(blob)

    def test_delete_zeroes_only_selected_slot(self):
        cursor = FakeCursor({"inventory": inventory_blob(self.raw)})
        with patch.object(db_mysql, "get_mysql_conn", return_value=fake_connection(cursor)):
            self.service.delete_inventory_slots(91, 7, "inventory", [1])
        result = zlib.decompress(cursor.statements[-1][1][0][4:])
        self.assertEqual(result, bytes(self.raw[:61]) + b"\x00" * 61)

    def test_unknown_and_online_states_stop_every_offline_write(self):
        operations = [
            lambda: self.service.run_gm_action("set_level", 91, 7),
            lambda: self.service.edit_inventory_slot(91, 7, "inventory", 0, upgrade=5),
            lambda: self.service.delete_inventory_slots(91, 7, "inventory", [0]),
            lambda: self.service.delete_avatar_ui_ids(91, 7, [1]),
            lambda: self.service.delete_creature_ui_ids(91, 7, [1]),
        ]
        states = [{"known": False, "online": False, "charac_no": 0}, {"known": True, "online": True, "charac_no": 0}, {"known": True, "online": True, "charac_no": 91}]
        with patch.object(db_mysql, "get_mysql_conn") as connect:
            for state in states:
                self.service.check_account_online.return_value = state
                for operation in operations:
                    with self.subTest(state=state, operation=operation), self.assertRaises(RuntimeError):
                        operation()
            connect.assert_not_called()

    def test_bridge_failure_is_unknown_and_not_offline_confirmation(self):
        service = object.__new__(studio_module.StudioService)
        with patch.object(ops_service, "call_dp2_bridge", return_value=None):
            self.assertFalse(service.check_account_online(7)["known"])
        with patch.object(ops_service, "call_dp2_bridge", return_value={"ok": True, "online": False}):
            self.assertTrue(service.check_account_online(7)["known"])


class MailProtocolTests(unittest.TestCase):
    def test_avatar_creature_equipment_and_stackable_routes(self):
        for mode, expected_info, endurance, avata, creature, unlimit in [
            ("avatar", 321, 1, 1, 0, 1),
            ("creature", 321, 0, 0, 1, 0),
            ("equipment", 30019, 35, 0, 0, 0),
            ("stackable", 12, 0, 0, 0, 0),
        ]:
            with self.subTest(mode=mode):
                cursor = FakeCursor({"mx": 900})
                connection = fake_connection(cursor)
                with patch.object(db_mysql, "get_mysql_conn", return_value=connection):
                    letter = db_mysql.send_postal(91, 12345, count=12, upgrade=10, forge=5, endurance=35, item_mode=mode, letter_text="测试邮件")
                self.assertEqual(letter, 901)
                maximum_sql = next(sql for sql, _ in cursor.statements if "GREATEST" in sql)
                self.assertIn("MAX(letter_id) FROM postal", maximum_sql)
                self.assertIn("MAX(letter_id) FROM letter", maximum_sql)
                letter_params = next(params for sql, params in cursor.statements if "INSERT INTO letter(" in sql)
                self.assertEqual(letter_params[:3], (901, 91, "测试邮件".encode("utf-8")))
                params = next(params for sql, params in cursor.statements if "INSERT INTO postal(" in sql)
                self.assertEqual((params[3], params[4], params[9], params[10], params[12], params[13]), (expected_info, endurance, avata, unlimit, creature, 901))
                if mode in ("avatar", "creature"):
                    entity_sql = cursor.statements[0][0]
                    self.assertIn("user_items" if mode == "avatar" else "creature_items", entity_sql)
                    self.assertIn("stat", entity_sql)
                    entity_parts = re.search(r"\((.*?)\)\s*VALUES\s*\((.*?)\)", entity_sql, re.S)
                    columns = [value.strip() for value in entity_parts.group(1).split(",")]
                    values = [value.strip() for value in entity_parts.group(2).split(",")]
                    self.assertEqual(values[columns.index("stat")], "1")
                    self.assertEqual((params[5], params[6], params[7], params[14]), (0, 0, 0, 0))
                connection.commit.assert_called_once()
                connection.close.assert_called_once()

    def test_failed_postal_insert_rolls_back_and_closes(self):
        cursor = FakeCursor({"mx": 900}, fail_postal=True)
        connection = fake_connection(cursor)
        with patch.object(db_mysql, "get_mysql_conn", return_value=connection), self.assertRaises(RuntimeError):
            db_mysql.send_postal(91, 12345, item_mode="avatar")
        connection.rollback.assert_called_once()
        connection.commit.assert_not_called()
        connection.close.assert_called_once()

    def test_metadata_routes_skin_aura_pet_and_full_durability(self):
        service = object.__new__(studio_module.StudioService)
        cases = [
            ({"kind": "equipment", "category": "时装装扮", "subcategory": "皮肤装扮"}, "avatar", 1),
            ({"kind": "equipment", "category": "时装装扮", "subcategory": "光环装扮"}, "avatar", 1),
            ({"kind": "equipment", "category": "宠物与装扮", "subcategory": "宠物"}, "creature", 0),
            ({"kind": "equipment", "category": "武器", "durability": 52}, "equipment", 52),
            ({"kind": "equipment", "category": "防具"}, "equipment", 35),
            ({"kind": "stackable", "category": "消耗品"}, "stackable", 0),
        ]
        for metadata, mode, endurance in cases:
            with self.subTest(metadata=metadata), patch.object(db_local, "get_item_by_id", return_value=metadata):
                self.assertEqual(service._resolve_mail_props(123, None)[1:], (mode, endurance))

    def test_same_process_mail_operations_are_serial(self):
        active = 0
        maximum = 0
        counter_lock = threading.Lock()

        @db_mysql._serialize_postal
        def transaction():
            nonlocal active, maximum
            with counter_lock:
                active += 1
                maximum = max(maximum, active)
            time.sleep(0.01)
            with counter_lock:
                active -= 1

        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(lambda _: transaction(), range(8)))
        self.assertEqual(maximum, 1)


class PvfSchemaTests(unittest.TestCase):
    EQUIPMENT = """#PVF_File
[name]
    `旧名 [专属]`
[basic explain]
    `路径 C:\\test\\n[说明]`
[rarity]
    4
[physical attack]
    100
[elemental property]
    `[fire element]`
[skill levelup]
    `[swordman]` 12 2
[/skill levelup]
[unknown field]
    8123
"""

    def test_equipment_brackets_and_backslashes_preserved(self):
        data = pvf_schema_editor.parse_structured_equipment(self.EQUIPMENT)
        data.update(name="新名 [测试]", basic_explain="第一行\n第二行 C:\\test", elemental_property="[water element]", atk_spd_pct=12.5, phys_crit=5.0)
        compiled = pvf_schema_editor.compile_structured_equipment(self.EQUIPMENT, data)
        parsed = pvf_schema_editor.parse_structured_equipment(compiled)
        self.assertEqual(parsed["name"], data["name"])
        self.assertEqual(parsed["basic_explain"], data["basic_explain"])
        self.assertEqual(parsed["elemental_property"], "[water element]")
        self.assertNotIn("[fire element]", compiled)
        self.assertNotIn("[专属]", compiled)
        self.assertIn("[unknown field]\n    8123", compiled)
        self.assertEqual(parsed["atk_spd_pct"], 12.5)
        self.assertEqual(parsed["skill_levelups"], [{"job": "[swordman]", "skill_id": 12, "level": 2}])
        self.assertIn("5.0", compiled)

    def test_partial_equipment_edit_keeps_unmentioned_stats(self):
        text = pvf_schema_editor.compile_structured_equipment(self.EQUIPMENT, {"name": "仅改名字"})
        parsed = pvf_schema_editor.parse_structured_equipment(text)
        self.assertEqual(parsed["str"], 100)
        self.assertEqual(parsed["elemental_property"], "[fire element]")
        self.assertEqual(len(parsed["skill_levelups"]), 1)

    def test_skill_parse_compile_case_and_block_boundaries(self):
        text = """#PVF_File
[name]
    `技能 [测试]`
[cool time]
    1000 2000
[/cool time]
[consume MP]
    10 20
[/consume MP]
[consume item]
    3037 2
[/consume item]
[casting time]
    300 400
[/casting time]
[level info]
    2
    100 1
    200 2
[/level info]
[static data]
    3 4.5
[/static data]
"""
        self.assertEqual(pvf_schema_editor.parse_structured_skill(text)["consume_mp"], [10, 20])
        edited = pvf_schema_editor.compile_structured_skill(text, cd_fixed_sec=0.5, mp_zero=True, cube_zero=True, instant_cast=True, maximum_level=30, static_data_override=[7, 8.5])
        result = pvf_schema_editor.parse_structured_skill(edited)
        self.assertEqual(result["cool_time_ms"], [500, 500])
        self.assertEqual(result["consume_mp"], [0, 0])
        self.assertEqual(result["casting_time_ms"], [0, 0])
        self.assertEqual(result["maximum_level"], 30)
        self.assertEqual(result["level_rows"], [[100, 1], [200, 2]])
        self.assertEqual(result["static_data"], [7, 8.5])
        self.assertNotIn("consume item", edited)

    def test_scientific_float_is_binary_float_and_roundtrips(self):
        table = pvf_writer.MutableStringTable(struct.pack("<II", 0, 4))
        raw = pvf_writer.script_text_to_binary("#PVF_File\n[value]\n1e+06 -2.5e-3 .5\n", table)
        self.assertEqual([raw[offset] for offset in (7, 12, 17)], [4, 4, 4])
        self.assertAlmostEqual(struct.unpack_from("<f", raw, 8)[0], 1e6)
        self.assertAlmostEqual(struct.unpack_from("<f", raw, 13)[0], -0.0025)
        archive = Mock()
        archive.get_str_ascii.side_effect = lambda index: table.strings[index].decode("ascii")
        archive.get_str.side_effect = archive.get_str_ascii.side_effect
        text = pvf_writer.binary_to_script_text(archive, raw)
        self.assertEqual(pvf_writer.script_text_to_binary(text, table), raw)

    def test_pad4_and_crypto_roundtrip(self):
        for size in range(0, 20):
            raw = bytes(range(size))
            padded = pvf_writer.pad4(raw)
            self.assertEqual(len(padded) % 4, 0)
            self.assertEqual(padded[:size], raw)
            self.assertEqual(decrypt_pvf_bytes(pvf_writer.encrypt_pvf_bytes(raw, 0x5A17B2C3), 0x5A17B2C3, size), raw)


class ConnectionLifecycleTests(unittest.TestCase):
    def test_sqlite_context_releases_handle_after_commit_and_rollback(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(db_local, "SQLITE_PATH", Path(folder) / "test.db"):
            with db_local.get_conn() as connection:
                connection.execute("CREATE TABLE sample (value INTEGER)")
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")
            with self.assertRaises(ValueError):
                with db_local.get_conn() as failed:
                    failed.execute("INSERT INTO sample VALUES (1)")
                    raise ValueError("rollback")
            with db_local.get_conn() as check:
                self.assertEqual(check.execute("SELECT count(*) FROM sample").fetchone()[0], 0)

    def test_old_generation_connection_cannot_reenter_pool(self):
        db_mysql.reset_mysql_pool()
        raw = Mock(open=True)
        raw.get_autocommit.return_value = True
        connection = db_mysql._PooledMySQLConn(raw, db_mysql._pool_generation)
        db_mysql.reset_mysql_pool()
        connection.close()
        raw.close.assert_called_once()
        self.assertTrue(db_mysql._mysql_pool.empty())

    def test_pool_return_rolls_back_unfinished_transaction(self):
        db_mysql.reset_mysql_pool()
        raw = Mock(open=True)
        raw.get_autocommit.return_value = False
        db_mysql._PooledMySQLConn(raw, db_mysql._pool_generation).close()
        raw.rollback.assert_called_once()
        db_mysql.reset_mysql_pool()

    def test_mysql_protocol_stays_latin1_and_utf8_bytes(self):
        config = {"server": {"host": "example.invalid", "mysql_port": 3306, "mysql_user": "test", "mysql_password": "test"}}
        with patch.object(db_mysql, "load_config", return_value=config), patch.object(db_mysql.pymysql, "connect") as connect:
            db_mysql._create_raw_mysql_conn()
        self.assertEqual(connect.call_args.kwargs["charset"], "latin1")
        self.assertEqual(db_mysql._decode_dnf_name(db_mysql._encode_dnf_latin1("角色名")), "角色名")

    def test_mysql_probe_closes_even_after_error(self):
        connection = Mock()
        connection.cursor.side_effect = RuntimeError("mock failure")
        with patch.object(db_mysql, "get_mysql_conn", return_value=connection):
            self.assertFalse(db_mysql.test_mysql()["ok"])
        connection.close.assert_called_once()

    def test_failed_ssh_connect_closes_partial_transport(self):
        config = {"server": {"host": "example.invalid", "ssh_port": 22, "ssh_user": "test", "ssh_password": "test"}}
        client = Mock()
        client.connect.side_effect = RuntimeError("simulated connection failure")
        with patch.object(ops_service, "_ssh_client", None), patch.object(ops_service, "load_config", return_value=config), patch.object(ops_service.paramiko, "SSHClient", return_value=client):
            with self.assertRaises(RuntimeError):
                ops_service._get_persistent_ssh()
        client.close.assert_called_once()

    def test_status_singleflight_shares_result_without_aliasing(self):
        ops_service._status_cache.update(ts=0.0, data=None)
        calls = []

        def probe():
            calls.append(1)
            time.sleep(0.02)
            return {"host": "example.invalid", "ports": {"ssh_22": True}}

        with patch.object(ops_service, "_probe_server_status", side_effect=probe), ThreadPoolExecutor(max_workers=6) as executor:
            results = list(executor.map(lambda _: ops_service.get_server_status(), range(6)))
        self.assertEqual(len(calls), 1)
        results[0]["ports"]["ssh_22"] = False
        self.assertTrue(results[1]["ports"]["ssh_22"])
        ops_service._status_cache.update(ts=0.0, data=None)

    def test_status_probe_respects_configured_ports_and_exact_vm_path(self):
        config = {"server": {"host": "example.invalid", "ssh_port": 2222, "mysql_port": 3333}, "paths": {"vmrun_path": "vmrun", "vmx_path": "C:/selected/server.vmx"}}
        with patch.object(ops_service, "load_config", return_value=config), patch.object(ops_service, "check_port", return_value=False) as port, patch.object(ops_service.subprocess, "run", return_value=Mock(stdout="Total running VMs: 1\nC:\\other\\server.vmx\n")):
            result = ops_service._probe_server_status()
        self.assertFalse(result["vm_running"])
        self.assertIn(("example.invalid", 2222), [call.args for call in port.call_args_list])
        self.assertIn(("example.invalid", 3333), [call.args for call in port.call_args_list])


class QuestSafetyTests(unittest.TestCase):
    def setUp(self):
        self.service = object.__new__(studio_module.StudioService)
        self.service.check_account_online = Mock()

    def test_unknown_and_other_online_character_block_all_commands(self):
        operations = [
            lambda: self.service.quest_ready(91, 7, 123, 1),
            lambda: self.service.quest_ready_all(91, 7),
            lambda: self.service.quest_skip(7, 123, charac_no=91),
            lambda: self.service.quest_restore(7, 123, charac_no=91),
            lambda: self.service.quest_clear_by_type(7, 0, charac_no=91),
        ]
        states = [{"known": False, "online": False, "charac_no": 0},
                  {"known": True, "online": True, "charac_no": 0},
                  {"known": True, "online": True, "charac_no": 92}]
        with patch.object(ops_service, "call_dp2_bridge") as bridge, patch.object(db_mysql, "finish_quest") as finish, patch.object(db_mysql, "finish_all_quests") as finish_all:
            for state in states:
                self.service.check_account_online.return_value = state
                for operation in operations:
                    with self.subTest(state=state, operation=operation), self.assertRaises(RuntimeError):
                        operation()
            bridge.assert_not_called()
            finish.assert_not_called()
            finish_all.assert_not_called()

    def test_bridge_failure_cannot_fall_back_when_status_unknown_or_still_online(self):
        online = {"known": True, "online": True, "charac_no": 91}
        unknown = {"known": False, "online": False, "charac_no": 0}
        with patch.object(ops_service, "call_dp2_bridge", return_value=None), patch.object(db_mysql, "finish_quest") as finish, patch.object(db_mysql, "finish_all_quests") as finish_all:
            for after in (unknown, online):
                for operation in (lambda: self.service.quest_ready(91, 7, 123, 1), lambda: self.service.quest_ready_all(91, 7)):
                    self.service.check_account_online.side_effect = [online, after]
                    with self.subTest(after=after), self.assertRaises(RuntimeError):
                        operation()
            finish.assert_not_called()
            finish_all.assert_not_called()

    def test_confirmed_offline_uses_database_only_after_fresh_guard(self):
        self.service.check_account_online.return_value = {"known": True, "online": False, "charac_no": 0}
        with patch.object(ops_service, "call_dp2_bridge") as bridge, patch.object(db_mysql, "finish_quest") as finish, patch.object(db_mysql, "finish_all_quests") as finish_all:
            self.service.quest_ready(91, 7, 123, 1)
            self.service.quest_ready_all(91, 7)
            self.assertEqual(self.service.check_account_online.call_count, 4)
            bridge.assert_not_called()
            finish.assert_called_once_with(91, 1)
            finish_all.assert_called_once_with(91)
            for operation in (lambda: self.service.quest_skip(7, 123, 91), lambda: self.service.quest_restore(7, 123, 91), lambda: self.service.quest_clear_by_type(7, 0, 91)):
                with self.assertRaises(RuntimeError):
                    operation()
            bridge.assert_not_called()

    def test_matching_online_character_uses_live_command_without_database_write(self):
        self.service.check_account_online.return_value = {"known": True, "online": True, "charac_no": 91}
        with patch.object(ops_service, "call_dp2_bridge", return_value={"ok": True, "online": True, "message": "done"}) as bridge, patch.object(db_mysql, "finish_quest") as finish, patch.object(db_mysql, "finish_all_quests") as finish_all:
            self.assertEqual(self.service.quest_ready(91, 7, 123, 1), "done")
            self.assertEqual(self.service.quest_ready_all(91, 7), "done")
            self.assertEqual(self.service.quest_skip(7, 123, 91), "done")
            self.assertEqual(self.service.quest_restore(7, 123, 91), "done")
            self.assertEqual(self.service.quest_clear_by_type(7, 0, 91), "done")
            self.assertEqual(bridge.call_count, 5)
            finish.assert_not_called()
            finish_all.assert_not_called()


class ExplainFormattingTests(unittest.TestCase):
    def test_empty_and_escaped_lines(self):
        self.assertEqual(format_explain_lines(None), [])
        self.assertEqual(format_explain_lines("力量 +100 | 攻击速度 +-10%%\\n技能等级：[技能A] +1,[技能B] +2"), ["力量 +100", "攻击速度 -10%", "技能等级：", "  • [技能A] +1", "  • [技能B] +2"])


if __name__ == "__main__":
    unittest.main()
