"""
Live DNF MySQL operations (accounts, characters, quests, postal, GM tools, clear, recharge).
Handles DNF's classic latin1-stored UTF-8 string encoding cleanly.
"""

from __future__ import annotations

from datetime import datetime
from functools import wraps
import queue
import random
import threading
from typing import Any, Dict, List, Optional
import pymysql

from .config import load_config

# Mathematically verified via df_game_r 0x0808bcaf (3-step rand_r % 100):
#   0..19=最下级, 20..39=下级, 40..59=中级, 60..79=上级, 80..99=最上级 (99 = 100% 满属性)
EQUIPMENT_GRADE_PRESETS: Dict[str, Dict[str, Any]] = {
    "superior_100": {"label": "最上级 (100% 满属性)", "seed": 30019},
    "superior_97": {"label": "最上级 (97%)", "seed": 28074},
    "superior_85": {"label": "最上级 (85%)", "seed": 29296},
    "advanced": {"label": "上级 (78%)", "seed": 10999},
    "normal": {"label": "中级 (55%)", "seed": 19722},
    "inferior": {"label": "下级 (38%)", "seed": 24842},
    "lowest": {"label": "最下级 (19%)", "seed": 18598},
    "random": {"label": "随机品级", "seed": 0},
}


def resolve_equipment_grade_seed(grade: str = "superior_100") -> int:
    if grade == "random":
        return random.randint(1, 32767)
    info = EQUIPMENT_GRADE_PRESETS.get(grade)
    if info and info["seed"] > 0:
        return int(info["seed"])
    return 30019

JOB_NAMES = {
    0: "鬼剑士(男)",
    1: "格斗家(女)",
    2: "神枪手(男)",
    3: "魔法师(女)",
    4: "圣职者(男)",
    5: "神枪手(女)",
    6: "魔法师(男)",
    7: "暗夜使者",
    8: "格斗家(男)",
    9: "圣职者(女)",
    10: "鬼剑士(女)",
    11: "魔枪士/扩展",
}

GROW_NAMES = {
    (0, 1): "剑魂", (0, 2): "鬼泣", (0, 3): "狂战士", (0, 4): "阿修罗",
    (0, 17): "剑圣(一觉)", (0, 18): "弑魂(一觉)", (0, 19): "狱血魔神(一觉)", (0, 20): "大暗黑天(一觉)",
    (0, 33): "剑神(二觉)", (0, 34): "黑暗君主(二觉)", (0, 35): "帝血弑天(二觉)", (0, 36): "天帝(二觉)",
    (1, 1): "气功师", (1, 2): "散打", (1, 3): "街霸", (1, 4): "柔道家",
    (1, 17): "百花缭乱(一觉)", (1, 18): "武神(一觉)", (1, 19): "毒王(一觉)", (1, 20): "暴风眼(一觉)",
    (1, 33): "念帝(二觉)", (1, 34): "极武圣(二觉)", (1, 35): "毒神绝(二觉)", (1, 36): "风暴女皇(二觉)",
    (2, 1): "漫游枪手", (2, 2): "枪炮师", (2, 3): "机械师", (2, 4): "弹药专家",
    (2, 17): "枪神(一觉)", (2, 18): "狂暴者(一觉)", (2, 19): "机械战神(一觉)", (2, 20): "大将军(一觉)",
    (2, 33): "掠天之翼(二觉)", (2, 34): "毁灭者(二觉)", (2, 35): "机械元首(二觉)", (2, 36): "战场统治者(二觉)",
    (3, 1): "元素师", (3, 2): "召唤师", (3, 3): "战斗法师", (3, 4): "魔道学者",
    (3, 17): "大魔导师(一觉)", (3, 18): "月之女皇(一觉)", (3, 19): "贝亚娜斗神(一觉)", (3, 20): "魔术师(一觉)",
    (3, 33): "元素圣灵(二觉)", (3, 34): "月蚀(二觉)", (3, 35): "伊斯塔战灵(二觉)", (3, 36): "古灵精怪(二觉)",
    (4, 1): "圣骑士", (4, 2): "蓝拳圣使", (4, 3): "驱魔师", (4, 4): "复仇者",
    (4, 17): "天启者(一觉)", (4, 18): "神之手(一觉)", (4, 19): "龙斗士(一觉)", (4, 20): "末日审判者(一觉)",
    (4, 33): "神思者(二觉)", (4, 34): "正义仲裁者(二觉)", (4, 35): "真龙星君(二觉)", (4, 36): "永生者(二觉)",
    (5, 1): "漫游枪手(女)", (5, 2): "枪炮师(女)", (5, 3): "机械师(女)", (5, 4): "弹药专家(女)",
    (5, 17): "沾血蔷薇(一觉)", (5, 18): "重炮掌控者(一觉)", (5, 19): "机械之心(一觉)", (5, 20): "战争女神(一觉)",
    (5, 33): "绯红玫瑰(二觉)", (5, 34): "风暴骑兵(二觉)", (5, 35): "机械之灵(二觉)", (5, 36): "芙蕾雅(二觉)",
    (6, 1): "元素爆破师", (6, 2): "冰结师",
    (6, 17): "魔皇(一觉)", (6, 18): "冰冻之心(一觉)",
    (6, 33): "湮灭之瞳(二觉)", (6, 34): "刹那永恒(二觉)",
    (7, 1): "刺客", (7, 2): "死灵术士", (7, 3): "忍者", (7, 4): "影舞者",
    (7, 17): "银月(一觉)", (7, 18): "灵魂收割者(一觉)", (7, 19): "毕方之炎(一觉)", (7, 20): "梦魇(一觉)",
    (7, 33): "月影星劫(二觉)", (7, 34): "亡魂主宰(二觉)", (7, 35): "不知火(二觉)", (7, 36): "幽冥(二觉)",
    (8, 1): "气功师(男)", (8, 2): "散打(男)", (8, 3): "街霸(男)", (8, 4): "柔道家(男)",
    (8, 17): "狂虎帝(一觉)", (8, 18): "武极(一觉)", (8, 19): "千手罗汉(一觉)", (8, 20): "风林火山(一觉)",
    (8, 33): "念皇(二觉)", (8, 34): "极武皇(二觉)", (8, 35): "暗街之王(二觉)", (8, 36): "宗师(二觉)",
    (9, 1): "圣骑士(女)", (9, 2): "异端审判者", (9, 3): "巫女", (9, 4): "诱魔者",
    (9, 17): "福音传道者(一觉)", (9, 18): "神焰处刑官(一觉)", (9, 19): "神女(一觉)", (9, 20): "断罪者(一觉)",
    (9, 33): "炽天使(二觉)", (9, 34): "炎狱裁决者(二觉)", (9, 35): "神龙天女(二觉)", (9, 36): "救世主(二觉)",
    (10, 1): "驭剑士", (10, 2): "契魔者", (10, 3): "流浪武士", (10, 4): "暗殿骑士", (10, 5): "刃影",
    (10, 17): "剑宗(一觉)", (10, 18): "剑魔(一觉)", (10, 19): "剑豪(一觉)", (10, 20): "暗帝(一觉)", (10, 16): "刃影(一觉)",
    (10, 33): "剑皇(二觉)", (10, 34): "弑神者(二觉)", (10, 35): "剑帝(二觉)", (10, 36): "裁决女神(二觉)",
    (11, 1): "驭剑士", (11, 2): "契魔者", (11, 3): "流浪武士", (11, 4): "暗殿骑士",
    (11, 17): "剑宗(一觉)", (11, 18): "剑魔(一觉)", (11, 19): "剑豪(一觉)", (11, 20): "暗帝(一觉)",
    (11, 33): "剑皇(二觉)", (11, 34): "弑神者(二觉)", (11, 35): "剑帝(二觉)", (11, 36): "裁决女神(二觉)",
}

DEFAULT_ALL_HELL = (
    "1|1,2|3,3|3,4|3,5|3,6|3,7|3,8|3,9|3,11|3,12|3,13|3,14|3,15|3,17|3,"
    "21|3,22|3,23|3,24|3,25|3,26|3,27|3,31|3,32|3,33|3,34|3,35|3,36|3,37|3,"
    "40|3,41|2,42|3,43|3,44|3,45|3,50|3,51|3,52|3,53|3,60|3,61|3,65|2,66|1,"
    "67|2,70|3,71|3,72|3,73|3,74|3,75|3,76|3,77|3,80|3,81|3,82|3,83|3,84|3,"
    "85|3,86|3,87|3,88|3,89|3,90|3,91|2,92|3,93|3,100|3,101|3,102|3,103|3,"
    "104|3,110|3,111|3,112|3,140|3,141|3,502|3,511|3,521|3,1000|3,1500|3,"
    "1501|3,1502|3,1504|1,1506|3,3506|3,10000|3"
)


def _decode_dnf_name(raw_val: Any) -> str:
    if raw_val is None:
        return ""
    if isinstance(raw_val, bytes):
        s = None
        for enc in ("utf-8", "gb18030", "cp949"):
            try:
                s = raw_val.decode(enc)
                break
            except Exception:
                continue
        if s is None:
            s = raw_val.decode("utf-8", errors="replace")
    else:
        s = str(raw_val)
    # Unwrap DNF MySQL double-encoded UTF-8-in-latin1/cp1252 strings (e.g. 'å‹‡æ•¢çš„å¿ƒ' -> '勇敢的心')
    for _ in range(3):
        changed = False
        for enc in ("latin1", "cp1252"):
            try:
                unwrapped = s.encode(enc).decode("utf-8")
                if unwrapped != s:
                    s = unwrapped
                    changed = True
                    break
            except Exception:
                continue
        if not changed:
            break
    return s


def _encode_dnf_latin1(text: str) -> bytes:
    return text.encode("utf-8")


_POOL_MAX_SIZE = 8
_mysql_pool: "queue.LifoQueue[pymysql.Connection]" = queue.LifoQueue(maxsize=_POOL_MAX_SIZE)
_pool_lock = threading.Lock()
_pool_generation = 0
_postal_lock = threading.Lock()


def _serialize_postal(fn):
    @wraps(fn)
    def serialized(*args, **kwargs):
        # Keep MAX(letter_id)+1 allocation and commit together for this process.
        # Other tools/server processes still need their own DB coordination.
        with _postal_lock:
            return fn(*args, **kwargs)
    return serialized


def _create_raw_mysql_conn(db: str = "taiwan_cain") -> pymysql.Connection:
    cfg = load_config()["server"]
    return pymysql.connect(
        host=cfg["host"],
        port=int(cfg["mysql_port"]),
        user=cfg["mysql_user"],
        password=cfg["mysql_password"],
        database=db,
        charset="latin1",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=True,
        connect_timeout=5,
        read_timeout=15,
        write_timeout=15,
    )


class _PooledMySQLConn:
    """Transparent pooled connection wrapper: .close() returns the warm socket to the pool."""

    def __init__(self, raw: pymysql.Connection, generation: int):
        self._raw: Optional[pymysql.Connection] = raw
        self._generation = generation
        self._discard = False

    def __getattr__(self, item: str):
        return getattr(self._raw, item)

    def rollback(self):
        if self._raw is not None:
            try:
                self._raw.rollback()
            except Exception:
                self._discard = True

    def close(self) -> None:
        raw = self._raw
        self._raw = None
        if raw is None:
            return
        if self._discard or not getattr(raw, "open", False):
            try:
                raw.close()
            except Exception:
                pass
            return
        try:
            if not raw.get_autocommit():
                raw.rollback()
            raw.autocommit(True)
            with _pool_lock:
                if self._generation != _pool_generation:
                    raw.close()
                else:
                    _mysql_pool.put_nowait(raw)
        except Exception:
            try:
                raw.close()
            except Exception:
                pass


def reset_mysql_pool() -> None:
    global _pool_generation
    with _pool_lock:
        _pool_generation += 1
        while True:
            try:
                raw = _mysql_pool.get_nowait()
                try:
                    raw.close()
                except Exception:
                    pass
            except queue.Empty:
                break


def get_mysql_conn(db: str = "taiwan_cain"):
    while True:
        with _pool_lock:
            generation = _pool_generation
            try:
                raw = _mysql_pool.get_nowait()
            except queue.Empty:
                raw = None
        if raw is None:
            raw = _create_raw_mysql_conn(db)
            return _PooledMySQLConn(raw, generation)
        try:
            raw.ping(reconnect=True)
            raw.select_db(db)
            raw.autocommit(True)
            return _PooledMySQLConn(raw, generation)
        except Exception:
            try:
                raw.close()
            except Exception:
                pass


def test_mysql() -> Dict[str, Any]:
    conn = None
    try:
        conn = get_mysql_conn("d_taiwan")
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM accounts")
            cnt = cur.fetchone()["cnt"]
        return {"ok": True, "accounts": cnt}
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        if conn is not None:
            conn.close()


def list_accounts() -> List[Dict[str, Any]]:
    conn = get_mysql_conn("d_taiwan")
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT a.UID AS uid, a.accountname, a.VIP AS vip,
                       COALESCE(c.cera, 0) AS cera,
                       COALESCE(p.cera_point, 0) AS cera_point
                FROM d_taiwan.accounts a
                LEFT JOIN taiwan_billing.cash_cera c ON c.account = CAST(a.UID AS CHAR)
                LEFT JOIN taiwan_billing.cash_cera_point p ON p.account = CAST(a.UID AS CHAR)
                ORDER BY a.UID ASC
                """
            )
            rows = cur.fetchall()
        for r in rows:
            r["accountname"] = _decode_dnf_name(r["accountname"])
        return rows
    finally:
        conn.close()


def list_characters(uid: Optional[int] = None) -> List[Dict[str, Any]]:
    conn = get_mysql_conn("taiwan_cain")
    try:
        with conn.cursor() as cur:
            sql = """
                SELECT c.charac_no, c.m_id AS uid, CAST(c.charac_name AS BINARY) AS name_bin,
                       c.job, c.grow_type, c.lev, c.exp, c.fatigue, c.max_fatigue,
                       c.inven_weight, c.expert_job, c.delete_flag,
                       COALESCE(s.add_slot_flag, 0) AS add_slot_flag,
                       COALESCE(s.expert_job_exp, 0) AS expert_job_exp,
                       COALESCE(inv.money, 0) AS money,
                       COALESCE(sk.remain_sp, 0) AS remain_sp,
                       COALESCE(sk.remain_sfp_1st, 0) AS remain_tp,
                       COALESCE(qs.qp, 0) AS qp
                FROM taiwan_cain.charac_info c
                LEFT JOIN taiwan_cain.charac_stat s ON s.charac_no = c.charac_no
                LEFT JOIN taiwan_cain_2nd.inventory inv ON inv.charac_no = c.charac_no
                LEFT JOIN taiwan_cain_2nd.skill sk ON sk.charac_no = c.charac_no
                LEFT JOIN taiwan_cain.charac_quest_shop qs ON qs.charac_no = c.charac_no
                WHERE c.delete_flag = 0
            """
            params: list = []
            if uid is not None:
                sql += " AND c.m_id = %s"
                params.append(uid)
            sql += " ORDER BY c.m_id ASC, c.lev DESC, c.charac_no ASC"
            cur.execute(sql, params)
            rows = cur.fetchall()
        out = []
        for r in rows:
            name = _decode_dnf_name(r.pop("name_bin"))
            job = r["job"]
            gt = r["grow_type"]
            r["charac_name"] = name
            r["job_name"] = JOB_NAMES.get(job, f"职业{job}")
            r["grow_name"] = GROW_NAMES.get((job, gt), "未转职" if gt == 0 else f"转职#{gt}")
            out.append(r)
        return out
    finally:
        conn.close()


def get_character_quests(charac_no: int) -> List[Dict[str, Any]]:
    conn = get_mysql_conn("taiwan_cain")
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM new_charac_quest WHERE charac_no = %s", (charac_no,))
            row = cur.fetchone()
        if not row:
            return []
        quests = []
        for slot in range(1, 21):
            qid = int(row.get(f"play_{slot}") or 0)
            trig = int(row.get(f"play_{slot}_trigger") or 0)
            if qid > 0:
                quests.append(
                    {
                        "slot": slot,
                        "quest_id": qid,
                        "trigger": trig,
                        "is_ready": trig == 0,
                    }
                )
        return quests
    finally:
        conn.close()


def finish_quest(charac_no: int, slot: int) -> bool:
    if not (1 <= slot <= 20):
        raise ValueError("Invalid quest slot (must be 1..20)")
    conn = get_mysql_conn("taiwan_cain")
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE new_charac_quest SET play_{slot}_trigger = 0 WHERE charac_no = %s",
                (charac_no,),
            )
            return cur.rowcount >= 0
    finally:
        conn.close()


def finish_all_quests(charac_no: int) -> int:
    conn = get_mysql_conn("taiwan_cain")
    try:
        with conn.cursor() as cur:
            sets = ", ".join(f"play_{i}_trigger = 0" for i in range(1, 21))
            cur.execute(f"UPDATE new_charac_quest SET {sets} WHERE charac_no = %s", (charac_no,))
            return cur.rowcount
    finally:
        conn.close()


def clear_quest_slot(charac_no: int, slot: int) -> bool:
    if not (1 <= slot <= 20):
        raise ValueError("Invalid quest slot")
    conn = get_mysql_conn("taiwan_cain")
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE new_charac_quest SET play_{slot} = 0, play_{slot}_trigger = 0 WHERE charac_no = %s",
                (charac_no,),
            )
            return cur.rowcount >= 0
    finally:
        conn.close()


@_serialize_postal
def send_postal(
    charac_no: int,
    item_id: int,
    count: int = 1,
    upgrade: int = 0,
    amplify_option: int = 0,
    amplify_value: int = 0,
    forge: int = 0,
    gold: int = 0,
    seal_flag: int = 0,
    letter_text: str = "DNF Web Studio Mail",
    is_equipment: bool = False,
    grade: str = "superior_100",
    endurance: int = 0,
    item_mode: str = "",  # "avatar" | "creature" | "equipment" | "stackable"
) -> int:
    conn = get_mysql_conn("taiwan_cain_2nd")
    try:
        conn.autocommit(False)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        mode = item_mode or ("equipment" if is_equipment else "stackable")
        avata_flag = 0
        creature_flag = 0
        unlimit_flag = 0

        with conn.cursor() as cur:
            if mode == "avatar":
                # DNF 85 native avatar mail: insert stat=1 row in user_items, link via postal.add_info + avata_flag=1
                cur.execute(
                    """
                    INSERT INTO user_items (
                        charac_no, slot, it_id, expire_date, obtain_from, reg_date,
                        ability_no, ipg_agency_no, stat, jewel_socket, hidden_option, emblem_endurance
                    ) VALUES (
                        %s, 0, %s, '9999-12-31 23:59:59', 1, %s,
                        0, '', 1, '', 0, 0
                    )
                    """,
                    (charac_no, item_id, now),
                )
                add_info = int(cur.lastrowid)
                endur = 1
                avata_flag = 1
                unlimit_flag = 1
                upgrade = 0
                amplify_option = 0
                amplify_value = 0
                forge = 0
            elif mode == "creature":
                # DNF 85 native creature mail: insert stat=1 row in creature_items, link via postal.add_info + creature_flag=1
                cur.execute(
                    """
                    INSERT INTO creature_items (
                        charac_no, slot, it_id, expire_date, delete_date, reg_date,
                        name, stomach, exp, endurance, no_charge, stat, creature_type
                    ) VALUES (
                        %s, 0, %s, '9999-12-31 23:59:59', '9999-12-31 23:59:59', %s,
                        '', 100, 0, 0, 0, 1, 1
                    )
                    """,
                    (charac_no, item_id, now),
                )
                add_info = int(cur.lastrowid)
                endur = 0
                creature_flag = 1
                upgrade = 0
                amplify_option = 0
                amplify_value = 0
                forge = 0
            elif mode == "equipment":
                add_info = resolve_equipment_grade_seed(grade)
                endur = max(0, min(999, int(endurance)))
            else:
                add_info = max(1, int(count))
                endur = 0

            # Guard against MySQL 5.1 InnoDB AUTO_INCREMENT rollback after VM reboot
            cur.execute("SELECT GREATEST(COALESCE((SELECT MAX(letter_id) FROM postal), 0), COALESCE((SELECT MAX(letter_id) FROM letter), 0)) AS mx")
            mx_lid = int((cur.fetchone() or {}).get("mx") or 0)
            cur.execute(
                """
                INSERT INTO letter(letter_id, charac_no, send_charac_no, send_charac_name, letter_text, reg_date, stat)
                VALUES (%s, %s, 0, 'GM', %s, %s, 1)
                """,
                (mx_lid + 1, charac_no, _encode_dnf_latin1(letter_text), now),
            )
            letter_id = mx_lid + 1
            cur.execute(
                """
                INSERT INTO postal(
                    occ_time, send_charac_no, send_charac_name, receive_charac_no,
                    item_id, add_info, endurance, upgrade, amplify_option, amplify_value,
                    gold, receive_time, delete_flag, avata_flag, unlimit_flag,
                    seal_flag, creature_flag, postal, letter_id, extend_info,
                    ipg_db_id, ipg_transaction_id, ipg_nexon_id, auction_id,
                    random_option, seperate_upgrade, type, item_guid
                ) VALUES (
                    %s, 0, 'GM', %s,
                    %s, %s, %s, %s, %s, %s,
                    %s, '0000-00-00 00:00:00', 0, %s, %s,
                    %s, %s, 0, %s, 0,
                    0, 0, '', 0,
                    '', %s, 0, ''
                )
                """,
                (
                    now,
                    charac_no,
                    item_id,
                    add_info,
                    endur,
                    max(0, min(31, upgrade)),
                    max(0, min(4, amplify_option)),
                    max(0, amplify_value),
                    max(0, gold),
                    avata_flag,
                    unlimit_flag,
                    1 if seal_flag else 0,
                    creature_flag,
                    letter_id,
                    max(0, min(8, forge)),
                ),
            )
        conn.commit()
        return int(letter_id)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def recharge_cera(uid: int, amount: int, is_point: bool = False) -> None:
    conn = get_mysql_conn("taiwan_billing")
    try:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        acct = str(uid)
        with conn.cursor() as cur:
            if is_point:
                cur.execute("SELECT cera_point FROM cash_cera_point WHERE account = %s", (acct,))
                if cur.fetchone():
                    cur.execute(
                        "UPDATE cash_cera_point SET cera_point = cera_point + %s, mod_date = %s WHERE account = %s",
                        (amount, now, acct),
                    )
                else:
                    cur.execute(
                        "INSERT INTO cash_cera_point(account, cera_point, reg_date, mod_date) VALUES (%s, %s, %s, %s)",
                        (acct, amount, now, now),
                    )
            else:
                cur.execute("SELECT cera FROM cash_cera WHERE account = %s", (acct,))
                if cur.fetchone():
                    cur.execute(
                        "UPDATE cash_cera SET cera = cera + %s, mod_date = %s WHERE account = %s",
                        (amount, now, acct),
                    )
                else:
                    cur.execute(
                        "INSERT INTO cash_cera(account, cera, mod_tran, mod_date, reg_date) VALUES (%s, %s, 0, %s, %s)",
                        (acct, amount, now, now),
                    )
    finally:
        conn.close()


def gm_action(action: str, charac_no: int, uid: int = 0, payload: Optional[Dict[str, Any]] = None) -> str:
    payload = payload or {}
    if action == "set_level":
        lev = max(1, min(85, int(payload.get("level", 85))))
        conn = get_mysql_conn("taiwan_cain")
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE charac_info SET lev = %s, exp = 0 WHERE charac_no = %s", (lev, charac_no))
        finally:
            conn.close()
        return f"角色等级已修改为 Lv.{lev}（离线写入成功，现在重新进入频道即可生效）"

    if action == "set_job":
        job = int(payload.get("job", 0))
        grow = int(payload.get("grow_type", 0))
        conn = get_mysql_conn("taiwan_cain")
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE charac_info SET job = %s, grow_type = %s WHERE charac_no = %s",
                    (job, grow, charac_no),
                )
        finally:
            conn.close()
        return f"职业已修改为 job={job}, grow_type={grow}（离线写入成功，现在重新进入频道即可生效）"

    if action == "full_fatigue":
        conn = get_mysql_conn("taiwan_cain")
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE charac_info SET fatigue = 0, max_fatigue = 156 WHERE charac_no = %s", (charac_no,))
                cur.execute("UPDATE charac_stat SET fatigue = 0, used_fatigue = 0 WHERE charac_no = %s", (charac_no,))
        finally:
            conn.close()
        return "疲劳值已重置为满（156）"

    if action == "open_slots":
        flag = int(payload.get("flag", 3))  # 1左 2右 3左右
        conn = get_mysql_conn("taiwan_cain")
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE charac_stat SET add_slot_flag = %s WHERE charac_no = %s", (flag, charac_no))
        finally:
            conn.close()
        return "左右槽已开启"

    if action == "unlimited_weight":
        conn = get_mysql_conn("taiwan_cain")
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE charac_info SET inven_weight = 99999999 WHERE charac_no = %s", (charac_no,))
        finally:
            conn.close()
        return "已开启无限负重"

    if action == "expert_job_full":
        conn = get_mysql_conn("taiwan_cain")
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE charac_stat SET expert_job_exp = 99999999 WHERE charac_no = %s", (charac_no,))
        finally:
            conn.close()
        return "副职业经验已拉满"

    if action == "max_equip_level":
        conn = get_mysql_conn("taiwan_cain")
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE charac_manage_info SET max_equip_level = 255 WHERE charac_no = %s", (charac_no,))
        finally:
            conn.close()
        return "已解除装备穿戴等级上限"

    if action == "all_hell":
        dgn_ids = payload.get("dungeon_ids") or []
        dgn_str = ",".join(f"{d}|3" for d in dgn_ids) if dgn_ids else DEFAULT_ALL_HELL
        conn = get_mysql_conn("taiwan_cain")
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT m_id FROM member_dungeon WHERE m_id = %s", (uid,))
                if cur.fetchone():
                    cur.execute("UPDATE member_dungeon SET dungeon = %s WHERE m_id = %s", (dgn_str, uid))
                else:
                    cur.execute("INSERT INTO member_dungeon(m_id, dungeon) VALUES (%s, %s)", (uid, dgn_str))
        finally:
            conn.close()
        return f"已解锁全图地狱难度（共 {len(dgn_str.split(','))} 个副本）"

    if action == "add_sp":
        val = int(payload.get("amount", 10000))
        conn = get_mysql_conn("taiwan_cain_2nd")
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE skill SET remain_sp = remain_sp + %s, remain_sp_2nd = remain_sp_2nd + %s WHERE charac_no = %s",
                    (val, val, charac_no),
                )
        finally:
            conn.close()
        return f"已增加 SP +{val}（双技能树已同步写入，现在重新进入频道即可生效）"

    if action == "add_tp":
        val = int(payload.get("amount", 50))
        conn = get_mysql_conn("taiwan_cain_2nd")
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE skill SET remain_sfp_1st = remain_sfp_1st + %s, remain_sfp_2nd = remain_sfp_2nd + %s WHERE charac_no = %s",
                    (val, val, charac_no),
                )
        finally:
            conn.close()
        return f"已增加 TP +{val}"

    if action == "add_qp":
        val = int(payload.get("amount", 5000))
        conn = get_mysql_conn("taiwan_cain")
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE charac_quest_shop SET qp = qp + %s WHERE charac_no = %s", (val, charac_no))
        finally:
            conn.close()
        return f"已增加 QP +{val}"

    if action == "add_money":
        val = int(payload.get("amount", 10000000))
        conn = get_mysql_conn("taiwan_cain_2nd")
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE inventory SET money = money + %s WHERE charac_no = %s", (val, charac_no))
        finally:
            conn.close()
        return f"已增加金币 +{val:,}"

    if action == "clear_bag":
        conn = get_mysql_conn("taiwan_cain_2nd")
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE inventory SET inventory = '' WHERE charac_no = %s", (charac_no,))
        finally:
            conn.close()
        return "已清空角色物品栏"

    if action == "clear_avatar":
        conn = get_mysql_conn("taiwan_cain_2nd")
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM user_items WHERE charac_no = %s AND slot >= 10", (charac_no,))
                n = cur.rowcount
        finally:
            conn.close()
        return f"已清理未穿戴的时装背包（共删除 {n} 件）"

    if action == "clear_avatar_keep_aura":
        aura_ids = {int(x) for x in payload.get("aura_ids", [])}
        conn = get_mysql_conn("taiwan_cain_2nd")
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT ui_id, it_id FROM user_items WHERE charac_no = %s", (charac_no,))
                rows = cur.fetchall()
                del_ids = [r["ui_id"] for r in rows if int(r["it_id"]) not in aura_ids]
                if del_ids:
                    fmt = ",".join(["%s"] * len(del_ids))
                    cur.execute(f"DELETE FROM user_items WHERE charac_no = %s AND ui_id IN ({fmt})", [charac_no, *del_ids])
                    n = cur.rowcount
                else:
                    n = 0
                kept = len(rows) - len(del_ids)
        finally:
            conn.close()
        return f"已清空时装栏（删除 {n} 件时装，完整保留 {kept} 件光环）"

    if action == "set_vip":
        vip_val = str(payload.get("vip", "1"))
        conn = get_mysql_conn("d_taiwan")
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE accounts SET VIP = %s WHERE UID = %s", (vip_val, uid))
        finally:
            conn.close()
        return f"已为账号 UID={uid} 设置 VIP={vip_val}"

    if action == "revoke_vip":
        conn = get_mysql_conn("d_taiwan")
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE accounts SET VIP = '' WHERE UID = %s", (uid,))
        finally:
            conn.close()
        return f"已撤销账号 UID={uid} 的 VIP 状态"

    if action == "unlock_char_create":
        conn = get_mysql_conn("d_taiwan")
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE limit_create_character SET count = 0 WHERE m_id = %s", (uid,))
        finally:
            conn.close()
        return f"已解除账号 UID={uid} 的单日角色创建次数限制"

    if action == "change_password":
        import hashlib
        new_pwd = str(payload.get("password") or "").strip()
        if not new_pwd:
            raise ValueError("新密码不能为空")
        md5_pwd = hashlib.md5(new_pwd.encode("utf-8")).hexdigest()
        conn = get_mysql_conn("d_taiwan")
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE accounts SET password = %s WHERE UID = %s", (md5_pwd, uid))
        finally:
            conn.close()
        return f"已修改账号 UID={uid} 登录密码（MD5 已更新）"

    if action == "clear_creature":
        conn = get_mysql_conn("taiwan_cain_2nd")
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM creature_items WHERE charac_no = %s", (charac_no,))
        finally:
            conn.close()
        return "已清理宠物栏"

    if action == "clear_postal":
        conn = get_mysql_conn("taiwan_cain_2nd")
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM postal WHERE receive_charac_no = %s", (charac_no,))
                cur.execute("DELETE FROM letter WHERE charac_no = %s", (charac_no,))
        finally:
            conn.close()
        return "已清空角色邮箱"

    if action == "unlock_punish":
        conn = get_mysql_conn("d_taiwan")
        try:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM member_punish_info WHERE m_id = %s", (uid,))
                n = cur.rowcount
        finally:
            conn.close()
        return f"已清除账号 UID={uid} 的账户限制/交易制裁记录（共 {n} 条，重进频道立即解除）"

    if action == "release_deleted_names":
        conn = get_mysql_conn("taiwan_cain")
        try:
            with conn.cursor() as cur:
                cur.execute("UPDATE charac_info SET charac_name = CONCAT('del_', charac_name) WHERE delete_flag = 1")
                n = cur.rowcount
        finally:
            conn.close()
        return f"已释放 {n} 个已删除角色名"

    raise ValueError(f"Unknown GM action: {action}")
