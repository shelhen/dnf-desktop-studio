"""
Unified Desktop Service Facade for DNF Desktop Studio.
Directly orchestrates local SQLite, MySQL pool, NPK icons, Sprite Previewer,
DP2 live bridge, VMware/SSH ops, and PVF Workshop with zero HTTP layer overhead.
"""

from __future__ import annotations

import json
import struct
import threading
import time
import zlib
from typing import Any, Callable, Dict, List, Optional

from . import db_local, db_mysql, ops_service, preview_service, pvf_writer, workshop_service
from .config import ICON_CACHE_DIR, load_config, save_config
from .npk_extractor import NpkIconResolver
from .pvf_parser import EQUIP_SLOT_MAP, PvfArchive

OFFLINE_REQUIRED_GM_ACTIONS = {
    "set_level",
    "set_job",
    "full_fatigue",
    "open_slots",
    "unlimited_weight",
    "expert_job_full",
    "max_equip_level",
    "all_hell",
    "add_sp",
    "add_tp",
    "add_qp",
    "add_money",
    "clear_bag",
    "clear_avatar",
    "clear_aura",
    "clear_creature",
}

# Only positively classified entries may be selected by an avatar cleanup.
_AVATAR_TYPES = {sub for category, sub in EQUIP_SLOT_MAP.values() if category == "时装装扮"}


def avatar_kind(item: Dict[str, Any]) -> str:
    sub = item.get("subcategory")
    if item.get("category") != "时装装扮" or sub not in _AVATAR_TYPES:
        return "其他"
    return "光环" if sub == "光环装扮" else "时装"


def _catalog_items(item_ids) -> Dict[int, Dict[str, Any]]:
    """Resolve an entire inventory without opening a SQLite connection for each slot."""
    ids = list({int(i) for i in item_ids if i and int(i) > 0})
    items = {}
    if ids:
        with db_local.get_conn() as conn:
            for start in range(0, len(ids), 500):
                batch = ids[start:start + 500]
                marks = ",".join("?" for _ in batch)
                rows = conn.execute("SELECT item_id, name, kind, category, group_name, subcategory, "
                                    "rarity, rarity_name, min_level, durability, explain "
                                    f"FROM items WHERE item_id IN ({marks})", batch)
                items.update((int(row["item_id"]), dict(row)) for row in rows)
    return items


# Mapping from MySQL charac_info.job -> weapon group, avatar group, wardrobe key
JOB_FILTER_MAP: Dict[int, Dict[str, str]] = {
    0: {"label": "鬼剑士(男)", "weapon_group": "鬼剑士", "avatar_group": "鬼剑士(男)", "wardrobe_key": "swordman"},
    1: {"label": "格斗家(女)", "weapon_group": "格斗家", "avatar_group": "格斗家(女)", "wardrobe_key": "fighter"},
    2: {"label": "神枪手(男)", "weapon_group": "神枪手", "avatar_group": "神枪手(男)", "wardrobe_key": "gunner"},
    3: {"label": "魔法师(女)", "weapon_group": "魔法师", "avatar_group": "魔法师(女)", "wardrobe_key": "mage"},
    4: {"label": "圣职者(男)", "weapon_group": "圣职者", "avatar_group": "圣职者(男)", "wardrobe_key": "priest"},
    5: {"label": "神枪手(女)", "weapon_group": "神枪手", "avatar_group": "神枪手(女)", "wardrobe_key": "atgunner"},
    6: {"label": "魔法师(男)", "weapon_group": "魔法师", "avatar_group": "魔法师(男)", "wardrobe_key": "atmage"},
    7: {"label": "暗夜使者", "weapon_group": "暗夜使者", "avatar_group": "暗夜使者", "wardrobe_key": "thief"},
    8: {"label": "格斗家(男)", "weapon_group": "格斗家", "avatar_group": "格斗家(男)", "wardrobe_key": "atfighter"},
    9: {"label": "圣职者(女)", "weapon_group": "圣职者", "avatar_group": "圣职者(女)", "wardrobe_key": "atpriest"},
    10: {"label": "鬼剑士(女)", "weapon_group": "鬼剑士", "avatar_group": "鬼剑士(女)", "wardrobe_key": "atswordman"},
    11: {"label": "鬼剑士(女)", "weapon_group": "鬼剑士", "avatar_group": "鬼剑士(女)", "wardrobe_key": "atswordman"},
}

AMPLIFY_OPTION_NAMES = {
    0: "无红字",
    1: "异次元体力",
    2: "异次元精神",
    3: "异次元力量",
    4: "异次元智力",
}


class StudioService:
    def __init__(self) -> None:
        db_local.init_db()
        cfg = load_config()
        self.icon_resolver = NpkIconResolver(cfg["paths"]["imagepacks2_dir"], ICON_CACHE_DIR)
        self._index_lock = threading.Lock()

    def reload_config_connections(self, new_cfg: Dict[str, Any]) -> None:
        save_config(new_cfg)
        db_mysql.reset_mysql_pool()
        ops_service.reset_connections()
        self.icon_resolver = NpkIconResolver(new_cfg["paths"]["imagepacks2_dir"], ICON_CACHE_DIR)
        preview_service.get_preview_service().invalidate()

    # ---- Accounts & Characters ----

    def test_mysql(self) -> Dict[str, Any]:
        return db_mysql.test_mysql()

    def list_accounts_and_characters(self) -> Dict[str, Any]:
        accounts = db_mysql.list_accounts()
        characters = db_mysql.list_characters()
        # Attach punish status map
        punish_uids = set()
        conn = db_mysql.get_mysql_conn("d_taiwan")
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT DISTINCT m_id FROM member_punish_info")
                punish_uids = {int(r["m_id"]) for r in cur.fetchall()}
        except Exception:
            pass
        finally:
            conn.close()

        for a in accounts:
            a["punished"] = int(a["uid"]) in punish_uids

        return {
            "accounts": accounts,
            "characters": characters,
            "jobs": db_mysql.JOB_NAMES,
            "grows": db_mysql.GROW_NAMES,
        }

    def check_account_online(self, uid: int) -> Dict[str, Any]:
        if not uid:
            return {"known": False, "online": False, "charac_no": 0}
        try:
            live = ops_service.call_dp2_bridge({"action": "quest_list", "uid": uid}, timeout=2.5)
            if live and live.get("ok"):
                if "online" in live:
                    return {"known": True, "online": bool(live["online"]), "charac_no": int(live.get("charac_no") or 0)}
        except Exception:
            pass
        return {"known": False, "online": False, "charac_no": 0}

    def _require_character_offline(self, charac_no: int, uid: int, *, account_wide: bool = False) -> None:
        """Every offline write uses a fresh DP2 check; unknown never means offline."""
        if not uid or not charac_no:
            raise ValueError("请先选择账号与角色，再执行离线修改。")
        status = self.check_account_online(uid)
        if not status.get("known", False):
            raise RuntimeError("暂时无法确认角色在线状态，已停止写入。请检查 SSH / DP2 连接后重试。")
        if status["online"] and (account_wide or status["charac_no"] in (0, charac_no)):
            raise RuntimeError(
                "检测到该角色当前正在频道内在线！直接改数据库会被服务端退出时的旧内存缓存覆盖。\n"
                "请先在游戏内按 Esc → 点击「选择频道」（停留在频道列表界面），再执行修改。"
            )

    # ---- Catalog & Icons ----

    def get_catalog_stats(self) -> Dict[str, Any]:
        return db_local.get_catalog_stats()

    def get_category_tree(self) -> List[Dict[str, Any]]:
        return db_local.get_category_tree()

    def search_items(self, **kwargs: Any) -> Dict[str, Any]:
        return db_local.search_items(**kwargs)

    def get_job_filter_info(self, job_id: Optional[int]) -> Optional[Dict[str, str]]:
        if job_id is None:
            return None
        return JOB_FILTER_MAP.get(int(job_id))

    def search_items_with_job_filter(
        self,
        *,
        job_id: Optional[int] = None,
        job_only: bool = False,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Search items, optionally filtering out weapons/avatars incompatible with job_id."""
        if not job_only or job_id is None or int(job_id) not in JOB_FILTER_MAP:
            return db_local.search_items(**kwargs)

        jinfo = JOB_FILTER_MAP[int(job_id)]
        q = kwargs.get("q", "")
        kind = kwargs.get("kind", "")
        category = kwargs.get("category", "")
        group_name = kwargs.get("group_name", "")
        subcategory = kwargs.get("subcategory", "")
        rarity = kwargs.get("rarity", None)
        min_level = kwargs.get("min_level", None)
        max_level = kwargs.get("max_level", None)
        only_favorites = kwargs.get("only_favorites", False)
        page = int(kwargs.get("page", 1))
        page_size = int(kwargs.get("page_size", 40))

        conn = db_local.get_conn()
        try:
            where = ["1=1"]
            params: List[Any] = []
            # Filter out incompatible weapons and avatars while keeping all shared categories!
            where.append(
                "( (i.category != '武器' OR i.group_name IN (?, '其他职业', '')) "
                "AND (i.category != '时装装扮' OR i.group_name IN (?, '通用装扮', '')) )"
            )
            params.extend([jinfo["weapon_group"], jinfo["avatar_group"]])

            if kind:
                where.append("i.kind = ?")
                params.append(kind)
            if category:
                where.append("i.category = ?")
                params.append(category)
            if group_name:
                where.append("i.group_name = ?")
                params.append(group_name)
            if subcategory:
                where.append("i.subcategory = ?")
                params.append(subcategory)
            if rarity is not None:
                where.append("i.rarity = ?")
                params.append(rarity)
            if min_level is not None:
                where.append("i.min_level >= ?")
                params.append(min_level)
            if max_level is not None:
                where.append("i.min_level <= ?")
                params.append(max_level)
            if q:
                q_strip = q.strip()
                if q_strip.isdigit():
                    where.append("(i.item_id = ? OR i.name LIKE ?)")
                    params.extend([int(q_strip), f"%{q_strip}%"])
                else:
                    where.append("(i.name LIKE ? OR i.explain LIKE ? OR i.subcategory LIKE ? OR i.group_name LIKE ?)")
                    like = f"%{q_strip}%"
                    params.extend([like, like, like, like])
            if only_favorites:
                where.append("f.item_id IS NOT NULL")

            where_sql = " AND ".join(where)
            join_sql = "LEFT JOIN favorites f ON f.item_id = i.item_id"
            total = conn.execute(f"SELECT COUNT(*) FROM items i {join_sql} WHERE {where_sql}", params).fetchone()[0]
            offset = (max(1, page) - 1) * page_size
            rows = conn.execute(
                f"""
                SELECT i.*, CASE WHEN f.item_id IS NOT NULL THEN 1 ELSE 0 END AS is_fav
                FROM items i {join_sql}
                WHERE {where_sql}
                ORDER BY i.rarity DESC, i.min_level DESC, i.item_id ASC
                LIMIT ? OFFSET ?
                """,
                params + [page_size, offset],
            ).fetchall()
            return {"total": total, "page": page, "page_size": page_size, "items": [dict(r) for r in rows]}
        finally:
            conn.close()

    def get_item_by_id(self, item_id: int) -> Optional[Dict[str, Any]]:
        return db_local.get_item_by_id(item_id)

    def get_icon_png_path(self, item_id: int) -> Optional[str]:
        it = db_local.get_item_by_id(item_id)
        if not it or not it.get("icon_path"):
            return None
        p = self.icon_resolver.get_icon_png(it["icon_path"], int(it.get("frame_no") or 0))
        return str(p) if (p and p.exists()) else None

    def run_full_pvf_index(self, progress_cb: Optional[Callable[[int, str], None]] = None) -> str:
        def emit(pct: int, msg: str) -> None:
            if progress_cb:
                progress_cb(pct, msg)

        with self._index_lock:
            t0 = time.time()
            cfg = load_config()
            pvf_path = cfg["paths"]["pvf_path"]
            emit(5, "正在读取服务端 DP2 特色道具清单...")
            dp2_ids = ops_service.fetch_dp2_item_handlers()

            emit(12, "正在解密打开 Script.pvf...")
            with PvfArchive(pvf_path) as pvf:
                emit(18, f"PVF 解密完成（{len(pvf.entries):,} 文件），加载技能名与宠物表...")
                pvf.load_auxiliary_tables()
                eq_lst = pvf.parse_lst("equipment/equipment.lst")
                stk_lst = pvf.parse_lst("stackable/stackable.lst")
                qst_lst = pvf.parse_lst("n_quest/quest.lst")
                dgn_lst = pvf.parse_lst("dungeon/dungeon.lst")

                items: List[dict] = []
                seen_ids = set()

                total_eq = max(1, len(eq_lst))
                for idx, (iid, fpath) in enumerate(eq_lst):
                    if iid in seen_ids:
                        continue
                    eq = pvf.parse_equipment(iid, fpath)
                    if eq:
                        items.append(eq)
                        seen_ids.add(iid)
                    if idx % 3500 == 0:
                        emit(22 + int(45 * idx / total_eq), f"解析装备: {idx:,}/{total_eq:,} (有效 {len(items):,})")

                total_stk = max(1, len(stk_lst))
                for idx, (iid, fpath) in enumerate(stk_lst):
                    if iid in seen_ids:
                        continue
                    stk = pvf.parse_stackable(iid, fpath, dp2_ids)
                    if stk:
                        items.append(stk)
                        seen_ids.add(iid)
                    if idx % 1800 == 0:
                        emit(68 + int(17 * idx / total_stk), f"解析道具与宝珠: {idx:,}/{total_stk:,}")

                # Backfill beads referencing cards
                for it in items:
                    if it.get("kind") == "stackable" and it.get("preview_json"):
                        try:
                            pj = json.loads(it["preview_json"])
                            mc_id = int(pj.get("monster_card_id") or 0)
                            if mc_id > 0:
                                edesc = pvf._card_enchants.get(mc_id, "")
                                if edesc and edesc not in (it.get("explain") or ""):
                                    it["explain"] = (edesc + ("\n" + it["explain"] if it.get("explain") else ""))[:2500]
                        except Exception:
                            pass

                emit(87, f"解析任务 ({len(qst_lst):,}) 与地下城 ({len(dgn_lst):,})...")
                quests = [q for qid, fp in qst_lst if (q := pvf.parse_quest(qid, fp))]
                dungeons = [d for did, fp in dgn_lst if (d := pvf.parse_dungeon(did, fp))]

            emit(93, f"写入本地 SQLite（{len(items):,} 物品 / {len(quests):,} 任务）...")
            db_local.replace_catalog(items, quests, dungeons)

            emit(97, "构建 ImagePacks2 图标索引...")
            npk_cnt = self.icon_resolver.build_index()
            elapsed = time.time() - t0
            msg = f"导入完成！耗时 {elapsed:.1f}s | 物品 {len(items):,} | 任务 {len(quests):,} | 副本 {len(dungeons):,} | 图标库 {npk_cnt:,}"
            emit(100, msg)
            return msg

    # ---- Mail Center (Native avata_flag=1 / creature_flag=1 / grade 30019 + full durability) ----

    def get_grade_presets(self) -> List[Dict[str, Any]]:
        return [{"key": k, **v} for k, v in db_mysql.EQUIPMENT_GRADE_PRESETS.items()]

    def _resolve_mail_props(self, item_id: int, req_endurance: Optional[int]) -> tuple:
        meta = db_local.get_item_by_id(item_id) if item_id else None
        if not meta or meta.get("kind") != "equipment":
            return meta, "stackable", 0
        cat = meta.get("category") or ""
        sub = meta.get("subcategory") or ""
        if cat == "时装装扮":
            return meta, "avatar", 1
        if cat == "宠物与装扮" and sub == "宠物":
            return meta, "creature", 0
        if req_endurance is not None:
            endur = max(0, int(req_endurance))
        else:
            d = int(meta.get("durability") or 0)
            endur = d if d > 0 else (35 if cat in ("武器", "防具") else 0)
        return meta, "equipment", endur

    def send_single_mail(
        self,
        charac_no: int,
        charac_name: str,
        item_id: int,
        item_name: str = "",
        count: int = 1,
        upgrade: int = 0,
        amplify_option: int = 0,
        amplify_value: int = 0,
        forge: int = 0,
        gold: int = 0,
        seal_flag: int = 0,
        grade: str = "superior_100",
        endurance: Optional[int] = None,
        letter_text: str = "DNF Desktop Studio 邮件发放",
    ) -> str:
        meta, mode, endur = self._resolve_mail_props(item_id, endurance)
        lid = db_mysql.send_postal(
            charac_no=charac_no,
            item_id=item_id,
            count=count,
            upgrade=upgrade,
            amplify_option=amplify_option,
            amplify_value=amplify_value,
            forge=forge,
            gold=gold,
            seal_flag=seal_flag,
            letter_text=letter_text,
            is_equipment=(mode == "equipment"),
            grade=grade,
            endurance=endur,
            item_mode=mode,
        )
        name = item_name or (meta["name"] if meta else f"物品#{item_id}")
        db_local.add_mail_log(
            charac_no, charac_name, item_id, name, count, upgrade, amplify_option, amplify_value, forge, gold, lid
        )
        extra = ""
        if mode == "equipment":
            glbl = (db_mysql.EQUIPMENT_GRADE_PRESETS.get(grade) or {}).get("label", grade)
            extra = f"（{glbl}" + (f" · 满耐久 {endur}" if endur > 0 else "") + "）"
        elif mode == "avatar":
            extra = "（永久时装 · avata_flag=1）"
        elif mode == "creature":
            extra = "（永久宠物 · creature_flag=1）"
        return f"已发送【{name} ×{count}】{extra}到 {charac_name} 邮箱（邮件#{lid}）"

    def send_batch_mail(
        self,
        charac_no: int,
        charac_name: str,
        items: List[Dict[str, Any]],
        grade: str = "superior_100",
        letter_text: str = "DNF Desktop Studio 批量发放",
    ) -> str:
        sent = 0
        for it in items:
            self.send_single_mail(
                charac_no=charac_no,
                charac_name=charac_name,
                item_id=int(it["item_id"]),
                item_name=str(it.get("name") or ""),
                count=int(it.get("count", 1)),
                upgrade=int(it.get("upgrade", 0)),
                amplify_option=int(it.get("amplify_option", 0)),
                amplify_value=int(it.get("amplify_value", 0)),
                forge=int(it.get("forge", 0)),
                gold=int(it.get("gold", 0)),
                seal_flag=int(it.get("seal_flag", 0)),
                grade=str(it.get("grade") or grade or "superior_100"),
                endurance=it.get("endurance"),
                letter_text=letter_text,
            )
            sent += 1
        return f"批量发送成功，共向 {charac_name} 发出 {sent} 封邮件（自动适配品级/满耐久/时装/宠物协议）"

    # ---- GM Actions (with online cache-safety guard) ----

    def run_gm_action(self, action: str, charac_no: int, uid: int, payload: Optional[Dict[str, Any]] = None) -> str:
        p = dict(payload or {})
        if action == "clear_bag":
            # Preserve header, slot count and empty records. Only remove the
            # occupied slots present when the user confirmed the operation.
            snapshots = {row["slot"]: row["snapshot"] for row in p.get("rows", [])}
            return self.delete_inventory_slots(charac_no, uid, "inventory", list(snapshots), expected=snapshots)
        if action in OFFLINE_REQUIRED_GM_ACTIONS:
            self._require_character_offline(charac_no, uid, account_wide=(action == "all_hell"))
        if action == "all_hell":
            p["dungeon_ids"] = db_local.get_all_dungeon_ids()
        elif action in ("clear_avatar", "clear_aura", "clear_creature"):
            rows = p.get("rows", [])
            if action == "clear_creature":
                # stat=0 indicates a claimed pet. It tells us nothing about
                # which pet is following the character. Require an explicit choice.
                keep = p.get("keep")
                if type(keep) is not int or (keep != 0 and keep not in {r["ui_id"] for r in rows}):
                    raise ValueError("请指定要保留的随行宠物，或明确确认没有携带宠物")
                rows = [r for r in rows if r["ui_id"] != keep]
            else:
                group = "光环" if action == "clear_aura" else "时装"
                catalog = _catalog_items(r["item_id"] for r in rows)
                rows = [r for r in rows if int(r["slot"]) >= 10
                        and avatar_kind(catalog.get(int(r["item_id"]), {})) == group]
            p = {"targets": [(int(r["ui_id"]), int(r["item_id"]), int(r["slot"])) for r in rows]}
            if not p["targets"]:
                return "没有符合条件的项目，未执行清理"
        return db_mysql.gm_action(action, charac_no, uid, p)

    def recharge_cera(self, uid: int, amount: int, is_point: bool = False) -> str:
        db_mysql.recharge_cera(uid, amount, is_point=is_point)
        lbl = "代币券(D点)" if is_point else "点券(D币)"
        return f"已为账号 UID={uid} 充值 {lbl} +{amount:,}"

    # ---- Character Bag, Avatar & Mailbox Inspector ----

    @staticmethod
    def _validated_inventory_bytes(blob: bytes) -> bytearray:
        if len(blob) <= 4:
            raise ValueError("背包数据不完整，已停止写入。")
        raw = bytearray(zlib.decompress(blob[4:]))
        expected_size = struct.unpack_from("<I", blob, 0)[0]
        if expected_size != len(raw) or len(raw) % 61:
            raise ValueError("背包长度或 61 字节槽位校验失败，已停止写入。")
        return raw

    def _decode_blob_items(self, blob: Optional[bytes], *, batch=False) -> List[Dict[str, Any]]:
        if not blob or len(blob) <= 4:
            return []
        try:
            raw = zlib.decompress(blob[4:])
        except Exception:
            return []
        catalog = _catalog_items(
            struct.unpack_from("<I", raw, idx * 61 + 2)[0] for idx in range(len(raw) // 61)
        ) if batch else None
        out: List[Dict[str, Any]] = []
        for idx in range(len(raw) // 61):
            chunk = raw[idx * 61 : (idx + 1) * 61]
            iid = struct.unpack_from("<I", chunk, 2)[0]
            if iid <= 0:
                continue
            itype = int(chunk[1])
            upg = int(chunk[6])
            add_info = int(struct.unpack_from("<I", chunk, 7)[0])
            endur = int(struct.unpack_from("<H", chunk, 11)[0])
            amp_opt = int(chunk[17])
            amp_val = int(struct.unpack_from("<H", chunk, 18)[0])
            forge = int(chunk[51])
            meta = catalog.get(iid) if catalog is not None else db_local.get_item_by_id(iid)
            is_eq = (itype == 1) or (meta and meta.get("kind") == "equipment")
            out.append(
                {
                    "slot": idx,
                    "snapshot": chunk,
                    "item_type": itype,
                    "is_equipment": bool(is_eq),
                    "item_id": iid,
                    "name": meta["name"] if meta else f"未知物品#{iid}",
                    "category": meta["category"] if meta else "未知",
                    "group_name": meta["group_name"] if meta else "",
                    "subcategory": meta["subcategory"] if meta else "",
                    "rarity": meta["rarity"] if meta else 0,
                    "rarity_name": meta["rarity_name"] if meta else "",
                    "min_level": meta["min_level"] if meta else 0,
                    "durability": meta["durability"] if meta else 0,
                    "explain": meta["explain"] if meta else "",
                    "upgrade": upg,
                    "add_info": add_info,
                    "count": 1 if is_eq else max(1, add_info),
                    "endurance": endur,
                    "amplify_option": amp_opt,
                    "amplify_value": amp_val,
                    "forge": forge,
                }
            )
        return out

    def edit_inventory_slot(
        self,
        charac_no: int,
        uid: int,
        space: str,  # "equipslot" | "inventory"
        slot: int,
        *,
        expected: Optional[bytes] = None,
        upgrade: Optional[int] = None,
        forge: Optional[int] = None,
        amplify_option: Optional[int] = None,
        amplify_value: Optional[int] = None,
        grade: Optional[str] = None,
        endurance: Optional[int] = None,
        count: Optional[int] = None,
    ) -> str:
        if space not in ("equipslot", "inventory"):
            raise ValueError("space 必须为 equipslot 或 inventory")
        if not isinstance(slot, int) or slot < 0:
            raise IndexError(f"无效槽位 #{slot}")
        self._require_character_offline(charac_no, uid)

        conn = db_mysql.get_mysql_conn("taiwan_cain_2nd")
        try:
            with conn.cursor() as cur:
                cur.execute(f"SELECT {space} FROM inventory WHERE charac_no = %s", (charac_no,))
                row = cur.fetchone()
                if not row or not row[space] or len(row[space]) <= 4:
                    raise RuntimeError("未找到角色背包数据")
                raw = self._validated_inventory_bytes(row[space])
                off = slot * 61
                if off + 61 > len(raw):
                    raise IndexError(f"槽位 #{slot} 超出范围")
                iid = struct.unpack_from("<I", raw, off + 2)[0]
                if iid <= 0:
                    raise RuntimeError(f"槽位 #{slot} 当前为空")
                if expected is not None and raw[off:off + 61] != expected:
                    raise RuntimeError(f"槽位 #{slot} 已变化，请刷新后重试")
                original = raw[off:off + 61]
                itype = int(raw[off + 1])
                meta = db_local.get_item_by_id(iid)
                is_eq = (itype == 1) or (meta and meta.get("kind") == "equipment")

                if is_eq:
                    if upgrade is not None:
                        raw[off + 6] = max(0, min(31, int(upgrade)))
                    if grade:
                        seed = db_mysql.resolve_equipment_grade_seed(grade)
                        struct.pack_into("<I", raw, off + 7, seed)
                    if endurance is not None:
                        struct.pack_into("<H", raw, off + 11, max(0, min(999, int(endurance))))
                    if amplify_option is not None:
                        raw[off + 17] = max(0, min(4, int(amplify_option)))
                    if amplify_value is not None:
                        struct.pack_into("<H", raw, off + 18, max(0, min(65535, int(amplify_value))))
                    if forge is not None:
                        raw[off + 51] = max(0, min(8, int(forge)))
                else:
                    if count is not None:
                        struct.pack_into("<I", raw, off + 7, max(1, min(999999, int(count))))

                if raw[off:off + 61] == original:
                    return "物品属性没有变化"
                new_blob = struct.pack("<I", len(raw)) + zlib.compress(bytes(raw))
                self._write_inventory(cur, charac_no, space, new_blob, row[space])
        finally:
            conn.close()
        nm = meta["name"] if meta else f"物品#{iid}"
        return f"已保存修改：【{nm}】(槽位#{slot})，重新进入频道立即生效！"

    @staticmethod
    def _write_inventory(cur, charac_no, space, new_blob, previous):
        # Optimistic concurrency also works on legacy tables without row locks.
        cur.execute(f"UPDATE inventory SET {space} = %s WHERE charac_no = %s AND {space} = %s",
                    (new_blob, charac_no, previous))
        if cur.rowcount != 1:
            raise RuntimeError("角色物品在操作期间发生变化，请刷新后重试")

    def delete_inventory_slots(self, charac_no: int, uid: int, space: str, slots: List[int],
                               *, expected: Optional[Dict[int, bytes]] = None) -> str:
        if space != "inventory":
            raise ValueError("仅可删除普通包裹物品，已穿戴装备请先卸下")
        self._require_character_offline(charac_no, uid)
        if not slots:
            return "未选择任何物品"

        conn = db_mysql.get_mysql_conn("taiwan_cain_2nd")
        try:
            with conn.cursor() as cur:
                cur.execute(f"SELECT {space} FROM inventory WHERE charac_no = %s", (charac_no,))
                row = cur.fetchone()
                if not row or not row[space] or len(row[space]) <= 4:
                    raise RuntimeError("未找到角色背包数据")
                raw = self._validated_inventory_bytes(row[space])
                deleted = 0
                for sl in set(slots):
                    if not isinstance(sl, int) or sl < 0 or (sl + 1) * 61 > len(raw):
                        raise IndexError(f"槽位 #{sl} 超出范围")
                    off = sl * 61
                    if not struct.unpack_from("<I", raw, off + 2)[0]:
                        raise RuntimeError(f"槽位 #{sl} 当前为空，请刷新后重试")
                    if expected is not None and raw[off:off + 61] != expected.get(sl):
                        raise RuntimeError(f"槽位 #{sl} 已变化，请刷新后重试")
                    raw[off : off + 61] = b"\x00" * 61
                    deleted += 1
                new_blob = struct.pack("<I", len(raw)) + zlib.compress(bytes(raw))
                self._write_inventory(cur, charac_no, space, new_blob, row[space])
        finally:
            conn.close()
        return f"已从普通包裹删除 {deleted} 件物品（重进频道生效）"

    def delete_creature_ui_ids(self, charac_no: int, uid: int, ui_ids: List[int]) -> str:
        if not ui_ids:
            return "未选择任何宠物"
        self._require_character_offline(charac_no, uid)
        if len(ui_ids) != 1:
            raise ValueError("多只宠物请通过清空宠物栏指定随行宠物")
        conn = db_mysql.get_mysql_conn("taiwan_cain_2nd")
        try:
            with conn.cursor() as cur:
                fmt = ",".join(["%s"] * len(ui_ids))
                cur.execute(f"DELETE FROM creature_items WHERE charac_no = %s AND stat = 0 AND ui_id IN ({fmt})", [charac_no, *ui_ids])
                n = cur.rowcount
        finally:
            conn.close()
        return f"已删除 {n} 个选中的宠物"

    def edit_postal_mail(
        self,
        postal_id: int,
        *,
        charac_no: int,
        upgrade: Optional[int] = None,
        forge: Optional[int] = None,
        amplify_option: Optional[int] = None,
        amplify_value: Optional[int] = None,
        grade: Optional[str] = None,
        endurance: Optional[int] = None,
        count: Optional[int] = None,
        gold: Optional[int] = None,
    ) -> str:
        conn = db_mysql.get_mysql_conn("taiwan_cain_2nd")
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT postal_id, item_id, avata_flag, creature_flag FROM postal "
                    "WHERE postal_id = %s AND receive_charac_no = %s AND delete_flag = 0",
                    (postal_id, charac_no),
                )
                row = cur.fetchone()
                if not row:
                    raise RuntimeError(f"未找到邮件 postal_id={postal_id}")
                meta = db_local.get_item_by_id(int(row["item_id"]))
                is_av_or_cre = bool(row["avata_flag"] or row["creature_flag"])
                is_eq = (not is_av_or_cre) and bool(meta and meta.get("kind") == "equipment")

                sets = []
                params: List[Any] = []
                if gold is not None:
                    sets.append("gold = %s")
                    params.append(max(0, int(gold)))
                if is_eq:
                    if upgrade is not None:
                        sets.append("upgrade = %s")
                        params.append(max(0, min(31, int(upgrade))))
                    if forge is not None:
                        sets.append("seperate_upgrade = %s")
                        params.append(max(0, min(8, int(forge))))
                    if amplify_option is not None:
                        sets.append("amplify_option = %s")
                        params.append(max(0, min(4, int(amplify_option))))
                    if amplify_value is not None:
                        sets.append("amplify_value = %s")
                        params.append(max(0, int(amplify_value)))
                    if grade:
                        sets.append("add_info = %s")
                        params.append(db_mysql.resolve_equipment_grade_seed(grade))
                    if endurance is not None:
                        sets.append("endurance = %s")
                        params.append(max(0, min(999, int(endurance))))
                elif not is_av_or_cre:
                    if count is not None:
                        sets.append("add_info = %s")
                        params.append(max(1, int(count)))

                if not sets:
                    return "时装/宠物邮件仅支持修改随信金币或删除"
                params.extend((postal_id, charac_no, row["item_id"]))
                cur.execute(f"UPDATE postal SET {', '.join(sets)} WHERE postal_id = %s "
                            "AND receive_charac_no = %s AND item_id = %s AND delete_flag = 0", params)
                if not cur.rowcount:
                    return "邮件已变化或属性未改变，请刷新核对"
        finally:
            conn.close()
        nm = meta["name"] if meta else f"物品#{row['item_id']}"
        return f"已更新邮件 #{postal_id}（{nm}），游戏内小退打开邮箱即可看到最新属性！"

    def get_character_bag_overview(self, charac_no: int) -> Dict[str, Any]:
        conn = db_mysql.get_mysql_conn("taiwan_cain_2nd")
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT equipslot, inventory, creature, money FROM inventory WHERE charac_no = %s", (charac_no,))
                inv_row = cur.fetchone() or {}

                cur.execute("SELECT ui_id, slot, it_id, stat, expire_date FROM user_items WHERE charac_no = %s AND stat = 0 ORDER BY slot", (charac_no,))
                av_rows = cur.fetchall()

                cur.execute("SELECT ui_id, slot, it_id, name, stomach, stat FROM creature_items WHERE charac_no = %s AND stat = 0 ORDER BY slot", (charac_no,))
                cre_rows = cur.fetchall()

                cur.execute(
                    """
                    SELECT postal_id, letter_id, item_id, add_info, endurance, upgrade,
                           amplify_option, amplify_value, seperate_upgrade, gold,
                           avata_flag, creature_flag, occ_time
                    FROM postal
                    WHERE receive_charac_no = %s AND delete_flag = 0
                    ORDER BY postal_id DESC LIMIT 101
                    """,
                    (charac_no,),
                )
                mail_rows = cur.fetchall()
                has_more_mail = len(mail_rows) > 100
                mail_rows = mail_rows[:100]
        finally:
            conn.close()

        catalog = _catalog_items([
            *(r["it_id"] for r in av_rows), *(r["it_id"] for r in cre_rows),
            *(r["item_id"] for r in mail_rows),
        ])
        avatars = []
        for r in av_rows:
            meta = catalog.get(int(r["it_id"]))
            avatars.append(
                {
                    "ui_id": r["ui_id"],
                    "slot": r["slot"],
                    "worn": int(r["slot"]) < 10,
                    "item_id": r["it_id"],
                    "name": meta["name"] if meta else f"时装#{r['it_id']}",
                    "category": meta["category"] if meta else "时装装扮",
                    "subcategory": meta["subcategory"] if meta else "",
                    "rarity": meta["rarity"] if meta else 0,
                    "rarity_name": meta["rarity_name"] if meta else "",
                    "min_level": meta["min_level"] if meta else 0,
                    "explain": meta["explain"] if meta else "",
                }
            )

        creatures = []
        for r in cre_rows:
            meta = catalog.get(int(r["it_id"]))
            creatures.append(
                {
                    "ui_id": r["ui_id"],
                    "slot": r["slot"],
                    "item_id": r["it_id"],
                    "name": meta["name"] if meta else f"宠物#{r['it_id']}",
                    "category": meta["category"] if meta else "宠物与装扮",
                    "subcategory": meta["subcategory"] if meta else "宠物",
                    "stomach": r["stomach"],
                    "rarity": meta["rarity"] if meta else 0,
                    "rarity_name": meta["rarity_name"] if meta else "",
                    "explain": meta["explain"] if meta else "",
                }
            )

        mails = []
        for r in mail_rows:
            meta = catalog.get(int(r["item_id"]))
            is_av_or_cre = bool(r["avata_flag"] or r["creature_flag"])
            is_eq = (not is_av_or_cre) and bool(meta and meta.get("kind") == "equipment")
            mails.append(
                {
                    "postal_id": r["postal_id"],
                    "letter_id": r["letter_id"],
                    "item_id": r["item_id"],
                    "name": meta["name"] if meta else f"物品#{r['item_id']}",
                    "category": meta["category"] if meta else "",
                    "subcategory": meta["subcategory"] if meta else "",
                    "rarity": meta["rarity"] if meta else 0,
                    "rarity_name": meta["rarity_name"] if meta else "",
                    "min_level": meta["min_level"] if meta else 0,
                    "explain": meta["explain"] if meta else "",
                    "is_equipment": is_eq,
                    "add_info": r["add_info"],
                    "count": 1 if (is_eq or is_av_or_cre) else max(1, int(r["add_info"] or 1)),
                    "endurance": r["endurance"],
                    "upgrade": r["upgrade"],
                    "amplify_option": r["amplify_option"],
                    "amplify_value": r["amplify_value"],
                    "forge": r["seperate_upgrade"],
                    "gold": r["gold"],
                    "avata_flag": r["avata_flag"],
                    "creature_flag": r["creature_flag"],
                    "occ_time": str(r["occ_time"]),
                }
            )

        return {
            "money": int(inv_row.get("money") or 0),
            "equipped": self._decode_blob_items(inv_row.get("equipslot"), batch=True),
            "inventory": self._decode_blob_items(inv_row.get("inventory"), batch=True),
            "avatars": avatars,
            "creatures": creatures,
            "mails": mails,
            "has_more_mail": has_more_mail,
        }

    def delete_avatar_ui_ids(self, charac_no: int, uid: int, ui_ids: List[int]) -> str:
        if not ui_ids:
            return "未选择任何时装"
        self._require_character_offline(charac_no, uid)
        conn = db_mysql.get_mysql_conn("taiwan_cain_2nd")
        try:
            with conn.cursor() as cur:
                fmt = ",".join(["%s"] * len(ui_ids))
                cur.execute(f"DELETE FROM user_items WHERE charac_no = %s AND stat = 0 AND slot >= 10 AND ui_id IN ({fmt})", [charac_no, *ui_ids])
                n = cur.rowcount
        finally:
            conn.close()
        return f"已精准删除 {n} 件选中的时装"

    def delete_postal_ids(self, postal_ids: List[int], *, charac_no: int) -> str:
        if not postal_ids:
            return "未选择邮件"
        conn = db_mysql.get_mysql_conn("taiwan_cain_2nd")
        try:
            with conn.cursor() as cur:
                fmt = ",".join(["%s"] * len(postal_ids))
                cur.execute(f"DELETE FROM postal WHERE receive_charac_no = %s AND delete_flag = 0 "
                            f"AND postal_id IN ({fmt})", [charac_no, *postal_ids])
                n = cur.rowcount
        finally:
            conn.close()
        return f"已删除 {n} 封未领取邮件"

    # ---- Quests (Live DP2 + Offline MySQL) ----

    def _quest_target_is_online(self, charac_no: int, uid: int, *, require_online: bool = False) -> bool:
        """Preflight the selected character before issuing a UID-based command.

        This is intentionally a fresh check, not an atomic bridge-side lock.
        """
        if not uid or not charac_no:
            raise ValueError("请先选择账号与角色，再执行任务操作。")
        status = self.check_account_online(uid)
        if not status.get("known", False):
            raise RuntimeError("暂时无法确认角色在线状态，已停止任务操作。请检查 SSH / DP2 连接后重试。")
        online = bool(status["online"])
        if online and status.get("charac_no") != charac_no:
            raise RuntimeError("当前在线角色与所选角色不一致或编号无法确认，已停止任务操作。请切换到目标角色后重试。")
        if require_online and not online:
            raise RuntimeError("此任务操作需要所选角色在城镇在线。")
        return online

    def list_character_quests(self, charac_no: int, uid: int) -> Dict[str, Any]:
        mode = "offline"
        active: List[Dict[str, Any]] = []
        if uid:
            live = ops_service.call_dp2_bridge({"action": "quest_list", "uid": uid})
            if live and live.get("ok") and live.get("online") and int(live.get("charac_no", 0)) == charac_no:
                mode = "online"
                for q in live.get("quests", []):
                    active.append(
                        {
                            "slot": int(q.get("slot", 0)),
                            "quest_id": int(q["quest_id"]),
                            "trigger": int(q.get("trigger", 0)),
                            "is_ready": bool(q.get("is_ready", False)),
                        }
                    )
        if mode == "offline":
            active = db_mysql.get_character_quests(charac_no)

        qmap = db_local.get_quests_map([q["quest_id"] for q in active])
        enriched = []
        for q in active:
            meta = qmap.get(q["quest_id"], {})
            req_list = []
            for pair in (meta.get("req_items") or "").split(","):
                if ":" in pair:
                    iid_s, cnt_s = pair.split(":", 1)
                    if iid_s.isdigit() and cnt_s.isdigit():
                        iid = int(iid_s)
                        it = db_local.get_item_by_id(iid)
                        req_list.append({"item_id": iid, "count": int(cnt_s), "name": it["name"] if it else f"物品#{iid}"})
            enriched.append(
                {
                    **q,
                    "name": meta.get("name", f"任务 #{q['quest_id']}"),
                    "qtype": meta.get("qtype", ""),
                    "grade": meta.get("grade", ""),
                    "level": meta.get("level", 0),
                    "req_items": req_list,
                }
            )
        return {"mode": mode, "quests": enriched}

    def quest_ready(self, charac_no: int, uid: int, quest_id: int, slot: int = 0) -> str:
        if self._quest_target_is_online(charac_no, uid):
            live = ops_service.call_dp2_bridge({"action": "quest_ready", "uid": uid, "quest_id": quest_id})
            if live and live.get("ok") and live.get("online"):
                return live.get("message", f"任务 #{quest_id} 子目标已完成（返回选人再进即可找 NPC 交任务领奖励）")
        if slot >= 1:
            self._require_character_offline(charac_no, uid)
            db_mysql.finish_quest(charac_no, slot)
            return f"角色当前离线，已在数据库将槽位 #{slot} 置为可交付（上线生效）"
        raise RuntimeError("角色离线且未提供有效槽位号")

    def quest_ready_all(self, charac_no: int, uid: int) -> str:
        if self._quest_target_is_online(charac_no, uid):
            live = ops_service.call_dp2_bridge({"action": "quest_ready_all", "uid": uid})
            if live and live.get("ok") and live.get("online"):
                return live.get("message", "已将全部进行中任务置为可交付")
        self._require_character_offline(charac_no, uid)
        db_mysql.finish_all_quests(charac_no)
        return "角色当前离线，已在数据库将所有任务置为可交付（上线生效）"

    def quest_skip(self, uid: int, quest_id: int, charac_no: int) -> str:
        self._quest_target_is_online(charac_no, uid, require_online=True)
        live = ops_service.call_dp2_bridge({"action": "quest_skip", "uid": uid, "quest_id": quest_id})
        if live and live.get("ok") and live.get("online"):
            return live.get("message", f"已跳过任务 #{quest_id}")
        raise RuntimeError("跳过任务需要角色在线")

    def quest_restore(self, uid: int, quest_id: int, charac_no: int) -> str:
        self._quest_target_is_online(charac_no, uid, require_online=True)
        live = ops_service.call_dp2_bridge({"action": "quest_restore", "uid": uid, "quest_id": quest_id, "set_ready": False})
        if live and live.get("ok") and live.get("online"):
            return live.get("message", f"已实时恢复/接取任务 #{quest_id}")
        raise RuntimeError("恢复/接取任务需要角色在城镇在线")

    def quest_clear_by_type(self, uid: int, quest_type: int, charac_no: int) -> str:
        self._quest_target_is_online(charac_no, uid, require_online=True)
        live = ops_service.call_dp2_bridge({"action": "quest_clear_by_type", "uid": uid, "quest_type": quest_type})
        if live and live.get("ok") and live.get("online"):
            return live.get("message", "按类型清理完成")
        raise RuntimeError("按类型实时清理需要角色在城镇在线")

    # ---- Preview & Wardrobe ----

    def list_wardrobe_jobs(self) -> List[Dict[str, str]]:
        return preview_service.get_preview_service().list_jobs()

    def render_item_preview(self, item_id: int, job_key: Optional[str] = None) -> Dict[str, Any]:
        return preview_service.get_preview_service().render_item_preview(item_id, job_key=job_key)

    def render_wardrobe(self, job_key: str, item_ids: List[int], include_body: bool = True) -> Dict[str, Any]:
        return preview_service.get_preview_service().render_wardrobe(job_key, item_ids, include_body=include_body)

    # ---- Ops & Launcher ----

    def get_server_status(self) -> Dict[str, Any]:
        return ops_service.get_server_status()

    def vm_control(self, action: str) -> str:
        return ops_service.vm_control(action)

    def server_control(self, action: str) -> str:
        return ops_service.server_control(action)

    def launch_dof_login(self) -> str:
        return ops_service.launch_client_launcher()

    def list_backups(self) -> List[Dict[str, Any]]:
        return ops_service.list_backups()

    def create_backup(self, target: str) -> Dict[str, Any]:
        return ops_service.create_backup(target)

    def read_client_configs(self) -> Dict[str, str]:
        return ops_service.read_client_configs()

    def save_client_config(self, filename: str, content: str) -> None:
        ops_service.save_client_config(filename, content)


studio_service = StudioService()
