"""
Local SQLite database for PVF item/quest/dungeon catalog, favorites, preset packs, and mail history.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .config import SQLITE_PATH


class _ClosingConnection(sqlite3.Connection):
    """Commit/roll back a context, then release its SQLite/WAL handles."""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(SQLITE_PATH), timeout=30, factory=_ClosingConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA cache_size=-32768")
    conn.execute("PRAGMA mmap_size=268435456")
    return conn


_category_tree_cache: Optional[List[Dict[str, Any]]] = None


def invalidate_catalog_cache() -> None:
    global _category_tree_cache
    _category_tree_cache = None


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS items (
                item_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                kind TEXT NOT NULL,           -- equipment | stackable
                category TEXT NOT NULL,
                group_name TEXT DEFAULT '',
                subcategory TEXT NOT NULL,
                rarity INTEGER DEFAULT 0,
                rarity_name TEXT DEFAULT '',
                min_level INTEGER DEFAULT 0,
                usable_job TEXT DEFAULT '',
                icon_path TEXT DEFAULT '',
                frame_no INTEGER DEFAULT 0,
                pvf_path TEXT DEFAULT '',
                explain TEXT DEFAULT '',
                durability INTEGER DEFAULT 0,
                preview_json TEXT DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_items_kind_cat ON items(kind, category, subcategory);
            CREATE INDEX IF NOT EXISTS idx_items_name ON items(name);
            CREATE INDEX IF NOT EXISTS idx_items_rarity_lev ON items(rarity, min_level);

            CREATE TABLE IF NOT EXISTS quests (
                quest_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                qtype TEXT DEFAULT '',
                grade TEXT DEFAULT '',
                level INTEGER DEFAULT 0,
                sub_type TEXT DEFAULT '',
                req_items TEXT DEFAULT '',
                pvf_path TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS dungeons (
                dungeon_id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                min_level INTEGER DEFAULT 0,
                pvf_path TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS favorites (
                item_id INTEGER PRIMARY KEY,
                note TEXT DEFAULT '',
                group_name TEXT DEFAULT '常用收藏',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS presets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                description TEXT DEFAULT '',
                items_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS mail_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                charac_no INTEGER NOT NULL,
                charac_name TEXT DEFAULT '',
                item_id INTEGER NOT NULL,
                item_name TEXT DEFAULT '',
                count INTEGER DEFAULT 1,
                upgrade INTEGER DEFAULT 0,
                amplify_option INTEGER DEFAULT 0,
                amplify_value INTEGER DEFAULT 0,
                forge INTEGER DEFAULT 0,
                gold INTEGER DEFAULT 0,
                letter_id INTEGER DEFAULT 0,
                sent_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS meta (
                k TEXT PRIMARY KEY,
                v TEXT NOT NULL
            );
            """
        )
        # Safe online schema migration for newly added columns
        existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(items)").fetchall()}
        if "group_name" not in existing_cols:
            conn.execute("ALTER TABLE items ADD COLUMN group_name TEXT DEFAULT ''")
        if "durability" not in existing_cols:
            conn.execute("ALTER TABLE items ADD COLUMN durability INTEGER DEFAULT 0")
        if "preview_json" not in existing_cols:
            conn.execute("ALTER TABLE items ADD COLUMN preview_json TEXT DEFAULT ''")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_items_cat_grp_sub ON items(kind, category, group_name, subcategory)")
        # Seed helpful default preset packs if empty
        cnt = conn.execute("SELECT COUNT(*) FROM presets").fetchone()[0]
        if cnt == 0:
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            default_presets = [
                (
                    "小号练级起步包",
                    "复活币 + 无色小晶块 + 抗疲劳药/基础材料（可按需自定义编辑）",
                    json.dumps(
                        [
                            {"item_id": 3037, "name": "无色小晶块", "count": 5000, "upgrade": 0, "forge": 0},
                            {"item_id": 8, "name": "复活币", "count": 50, "upgrade": 0, "forge": 0},
                            {"item_id": 2600014, "name": "装备品级调整箱", "count": 50, "upgrade": 0, "forge": 0},
                        ],
                        ensure_ascii=False,
                    ),
                    now,
                ),
                (
                    "DP2 本服特色功能券包",
                    "普通任务完成券 + 每日任务完成券 + 成就任务完成券 + 装备继承券",
                    json.dumps(
                        [
                            {"item_id": 1008610, "name": "普通任务完成券(DP2)", "count": 5, "upgrade": 0, "forge": 0},
                            {"item_id": 2021458808, "name": "每日任务完成券(DP2)", "count": 5, "upgrade": 0, "forge": 0},
                            {"item_id": 2021458809, "name": "成就任务完成券(DP2)", "count": 5, "upgrade": 0, "forge": 0},
                            {"item_id": 2022110505, "name": "装备继承券(DP2)", "count": 2, "upgrade": 0, "forge": 0},
                        ],
                        ensure_ascii=False,
                    ),
                    now,
                ),
            ]
            conn.executemany(
                "INSERT OR IGNORE INTO presets(name, description, items_json, created_at) VALUES (?, ?, ?, ?)",
                default_presets,
            )


def set_meta(k: str, v: str) -> None:
    with get_conn() as conn:
        conn.execute("INSERT OR REPLACE INTO meta(k, v) VALUES (?, ?)", (k, v))


def get_meta(k: str, default: str = "") -> str:
    with get_conn() as conn:
        row = conn.execute("SELECT v FROM meta WHERE k = ?", (k,)).fetchone()
        return row["v"] if row else default


def replace_catalog(
    items: List[dict],
    quests: List[dict],
    dungeons: List[dict],
) -> None:
    norm_items = []
    for it in items:
        row = dict(it)
        row.setdefault("group_name", "")
        row.setdefault("durability", 0)
        row.setdefault("preview_json", "")
        norm_items.append(row)
    with get_conn() as conn:
        conn.execute("DELETE FROM items")
        conn.executemany(
            """
            INSERT OR REPLACE INTO items(
                item_id, name, kind, category, group_name, subcategory, rarity, rarity_name,
                min_level, usable_job, icon_path, frame_no, pvf_path, explain, durability, preview_json
            ) VALUES (
                :item_id, :name, :kind, :category, :group_name, :subcategory, :rarity, :rarity_name,
                :min_level, :usable_job, :icon_path, :frame_no, :pvf_path, :explain, :durability, :preview_json
            )
            """,
            norm_items,
        )
        conn.execute("DELETE FROM quests")
        conn.executemany(
            """
            INSERT OR REPLACE INTO quests(
                quest_id, name, qtype, grade, level, sub_type, req_items, pvf_path
            ) VALUES (
                :quest_id, :name, :qtype, :grade, :level, :sub_type, :req_items, :pvf_path
            )
            """,
            quests,
        )
        conn.execute("DELETE FROM dungeons")
        conn.executemany(
            """
            INSERT OR REPLACE INTO dungeons(dungeon_id, name, min_level, pvf_path)
            VALUES (:dungeon_id, :name, :min_level, :pvf_path)
            """,
            dungeons,
        )
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute("INSERT OR REPLACE INTO meta(k, v) VALUES ('last_indexed_at', ?)", (now,))
    invalidate_catalog_cache()


def upsert_item(item: dict) -> None:
    row = dict(item)
    row.setdefault("group_name", "")
    row.setdefault("durability", 0)
    row.setdefault("preview_json", "")
    with get_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO items(
                item_id, name, kind, category, group_name, subcategory, rarity, rarity_name,
                min_level, usable_job, icon_path, frame_no, pvf_path, explain, durability, preview_json
            ) VALUES (
                :item_id, :name, :kind, :category, :group_name, :subcategory, :rarity, :rarity_name,
                :min_level, :usable_job, :icon_path, :frame_no, :pvf_path, :explain, :durability, :preview_json
            )
            """,
            row,
        )
    invalidate_catalog_cache()


def get_catalog_stats() -> Dict[str, Any]:
    with get_conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
        eq = conn.execute("SELECT COUNT(*) FROM items WHERE kind='equipment'").fetchone()[0]
        stk = conn.execute("SELECT COUNT(*) FROM items WHERE kind='stackable'").fetchone()[0]
        qst = conn.execute("SELECT COUNT(*) FROM quests").fetchone()[0]
        dgn = conn.execute("SELECT COUNT(*) FROM dungeons").fetchone()[0]
        fav = conn.execute("SELECT COUNT(*) FROM favorites").fetchone()[0]
        last_at = get_meta("last_indexed_at", "")
    return {
        "total_items": total,
        "equipments": eq,
        "stackables": stk,
        "quests": qst,
        "dungeons": dgn,
        "favorites": fav,
        "last_indexed_at": last_at,
    }


def get_category_tree() -> List[Dict[str, Any]]:
    global _category_tree_cache
    if _category_tree_cache is not None:
        return _category_tree_cache
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT kind, category, COALESCE(group_name, '') AS group_name, subcategory, COUNT(*) AS cnt
            FROM items
            GROUP BY kind, category, group_name, subcategory
            ORDER BY
                CASE WHEN category LIKE '本服特色%' THEN 0
                     WHEN category = '武器' THEN 1
                     WHEN category = '防具' THEN 2
                     WHEN category = '首饰' THEN 3
                     WHEN category = '特殊装备' THEN 4
                     WHEN category = '称号' THEN 5
                     WHEN category = '时装装扮' THEN 6
                     WHEN category = '宠物与装扮' THEN 7
                     WHEN kind='equipment' THEN 8
                     ELSE 9 END,
                category, group_name, cnt DESC
            """
        ).fetchall()
    tree: Dict[Tuple[str, str], Dict[str, Any]] = {}
    grp_maps: Dict[Tuple[str, str], Dict[str, Dict[str, Any]]] = {}
    for r in rows:
        key = (r["kind"], r["category"])
        if key not in tree:
            tree[key] = {
                "kind": r["kind"],
                "category": r["category"],
                "count": 0,
                "groups": [],
                "subcategories": [],
            }
            grp_maps[key] = {}
        tree[key]["count"] += r["cnt"]
        gname = r["group_name"] or ""
        if gname:
            gmap = grp_maps[key]
            if gname not in gmap:
                gobj = {"name": gname, "count": 0, "subcategories": []}
                gmap[gname] = gobj
                tree[key]["groups"].append(gobj)
            gmap[gname]["count"] += r["cnt"]
            gmap[gname]["subcategories"].append({"name": r["subcategory"], "count": r["cnt"]})
        else:
            tree[key]["subcategories"].append({"name": r["subcategory"], "count": r["cnt"]})
    # Sort groups by natural order or count desc
    GROUP_ORDER = {
        "鬼剑士": 1, "鬼剑士(男)": 1, "鬼剑士(女)": 2,
        "格斗家": 3, "格斗家(女)": 3, "格斗家(男)": 4,
        "神枪手": 5, "神枪手(男)": 5, "神枪手(女)": 6,
        "魔法师": 7, "魔法师(女)": 7, "魔法师(男)": 8,
        "圣职者": 9, "圣职者(男)": 9, "圣职者(女)": 10,
        "暗夜使者": 11, "其他职业": 99, "通用装扮": 99,
        "布甲": 1, "皮甲": 2, "轻甲": 3, "重甲": 4, "板甲": 5, "通用防具": 6,
        "Lv.1~30": 1, "Lv.31~55": 2, "Lv.56~70": 3, "Lv.71~85": 4, "通用称号": 5,
    }
    for node in tree.values():
        if node["groups"]:
            node["groups"].sort(key=lambda g: (GROUP_ORDER.get(g["name"], 50), -g["count"]))
    _category_tree_cache = list(tree.values())
    return _category_tree_cache


def search_items(
    q: str = "",
    kind: str = "",
    category: str = "",
    group_name: str = "",
    subcategory: str = "",
    rarity: Optional[int] = None,
    min_level: Optional[int] = None,
    max_level: Optional[int] = None,
    only_favorites: bool = False,
    page: int = 1,
    page_size: int = 40,
) -> Dict[str, Any]:
    where = ["1=1"]
    params: List[Any] = []
    if only_favorites:
        where.append("i.item_id IN (SELECT item_id FROM favorites)")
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
        q = q.strip()
        if q.isdigit():
            where.append("(i.item_id = ? OR i.name LIKE ?)")
            params.extend([int(q), f"%{q}%"])
        else:
            where.append("(i.name LIKE ? OR i.explain LIKE ? OR i.subcategory LIKE ? OR i.group_name LIKE ?)")
            params.extend([f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%"])

    where_sql = " AND ".join(where)
    offset = max(0, (page - 1) * page_size)
    with get_conn() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM items i WHERE {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT i.*, CASE WHEN f.item_id IS NOT NULL THEN 1 ELSE 0 END AS is_fav,
                   COALESCE(f.note, '') AS fav_note
            FROM items i
            LEFT JOIN favorites f ON f.item_id = i.item_id
            WHERE {where_sql}
            ORDER BY i.rarity DESC, i.min_level DESC, i.item_id ASC
            LIMIT ? OFFSET ?
            """,
            params + [page_size, offset],
        ).fetchall()
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [dict(r) for r in rows],
    }


def get_item_by_id(item_id: int) -> Optional[Dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM items WHERE item_id = ?", (item_id,)).fetchone()
        return dict(row) if row else None


def get_quests_map(quest_ids: List[int]) -> Dict[int, Dict[str, Any]]:
    if not quest_ids:
        return {}
    placeholders = ",".join("?" for _ in quest_ids)
    with get_conn() as conn:
        rows = conn.execute(f"SELECT * FROM quests WHERE quest_id IN ({placeholders})", quest_ids).fetchall()
        return {r["quest_id"]: dict(r) for r in rows}


def get_all_dungeon_ids() -> List[int]:
    with get_conn() as conn:
        rows = conn.execute("SELECT dungeon_id FROM dungeons ORDER BY dungeon_id").fetchall()
        return [r["dungeon_id"] for r in rows]


def toggle_favorite(item_id: int, note: str = "", group_name: str = "常用收藏") -> bool:
    with get_conn() as conn:
        exists = conn.execute("SELECT 1 FROM favorites WHERE item_id = ?", (item_id,)).fetchone()
        if exists:
            conn.execute("DELETE FROM favorites WHERE item_id = ?", (item_id,))
            return False
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "INSERT INTO favorites(item_id, note, group_name, created_at) VALUES (?, ?, ?, ?)",
            (item_id, note, group_name, now),
        )
        return True


def list_presets() -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM presets ORDER BY id ASC").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["items"] = json.loads(d["items_json"])
        del d["items_json"]
        out.append(d)
    return out


def save_preset(name: str, description: str, items: List[dict]) -> int:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO presets(name, description, items_json, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET description=excluded.description, items_json=excluded.items_json
            """,
            (name, description, json.dumps(items, ensure_ascii=False), now),
        )
        return cur.lastrowid or 0


def delete_preset(preset_id: int) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM presets WHERE id = ?", (preset_id,))


def add_mail_log(
    charac_no: int,
    charac_name: str,
    item_id: int,
    item_name: str,
    count: int,
    upgrade: int,
    amplify_option: int,
    amplify_value: int,
    forge: int,
    gold: int,
    letter_id: int,
) -> None:
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO mail_logs(
                charac_no, charac_name, item_id, item_name, count,
                upgrade, amplify_option, amplify_value, forge, gold, letter_id, sent_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                charac_no,
                charac_name,
                item_id,
                item_name,
                count,
                upgrade,
                amplify_option,
                amplify_value,
                forge,
                gold,
                letter_id,
                now,
            ),
        )


def list_mail_logs(limit: int = 50) -> List[Dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM mail_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
