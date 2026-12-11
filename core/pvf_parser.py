"""
Pure-Python DNF Script.pvf reader and full catalog extractor.
Parses standard DNF PVF archives (CRC32 + ROR6 decrypted), stringtable.bin,
.lst indices, .equ equipment, .stk stackables, .qst quests, and .dgn dungeons.
"""

from __future__ import annotations

import json
import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import zhconv

XOR_KEY = 0x81A79011

ELEMENT_MAP = {
    "[fire element]": "火属性攻击",
    "[water element]": "冰属性攻击",
    "[light element]": "光属性攻击",
    "[dark element]": "暗属性攻击",
}

ENCHANT_SLOT_LABELS = {
    "[weapon]": "武器",
    "[coat]": "上衣",
    "[pants]": "下装",
    "[shoulder]": "头肩",
    "[waist]": "腰带",
    "[shoes]": "鞋",
    "[amulet]": "项链",
    "[wrist]": "手镯",
    "[ring]": "戒指",
    "[support]": "辅助装备",
    "[magic stone]": "魔法石",
    "[title name]": "称号",
}

SKILL_LST_BY_JOB_TAG = {
    "[swordman]": "skill/swordmanskill.lst",
    "[at swordman]": "skill/atswordmanskill.lst",
    "[creator mage]": "skill/atswordmanskill.lst",
    "[fighter]": "skill/fighterskill.lst",
    "[at fighter]": "skill/atfighterskill.lst",
    "[gunner]": "skill/gunnerskill.lst",
    "[at gunner]": "skill/atgunnerskill.lst",
    "[mage]": "skill/mageskill.lst",
    "[at mage]": "skill/atmageskill.lst",
    "[priest]": "skill/priestskill.lst",
    "[at priest]": "skill/atpriestskill.lst",
    "[demonic swordman]": "skill/demonicswordman.lst",
    "[thief]": "skill/thiefskill.lst",
    "[theif]": "skill/thiefskill.lst",
}

WEAPON_JOB_MAP = {
    "swordman": "鬼剑士",
    "demonicswordman": "鬼剑士",
    "atswordman": "鬼剑士",
    "fighter": "格斗家",
    "atfighter": "格斗家",
    "gunner": "神枪手",
    "atgunner": "神枪手",
    "mage": "魔法师",
    "atmage": "魔法师",
    "creatormage": "魔法师",
    "priest": "圣职者",
    "atpriest": "圣职者",
    "thief": "暗夜使者",
}

AVATAR_JOB_LABELS = {
    "[swordman]": "鬼剑士(男)",
    "[at swordman]": "鬼剑士(女)",
    "[creator mage]": "鬼剑士(女)",
    "[fighter]": "格斗家(女)",
    "[at fighter]": "格斗家(男)",
    "[gunner]": "神枪手(男)",
    "[at gunner]": "神枪手(女)",
    "[mage]": "魔法师(女)",
    "[at mage]": "魔法师(男)",
    "[priest]": "圣职者(男)",
    "[at priest]": "圣职者(女)",
    "[demonic swordman]": "圣职者(女)",
    "[thief]": "暗夜使者",
    "[theif]": "暗夜使者",
}

RARITY_MAP = {
    0: "普通",
    1: "高级",
    2: "稀有",
    3: "神器",
    4: "史诗",
    5: "勇者",
    6: "传说",
    7: "神话",
}

EQUIP_SLOT_MAP = {
    "[weapon]": ("武器", "武器"),
    "[title name]": ("称号", "称号"),
    "[coat]": ("防具", "上衣"),
    "[shoulder]": ("防具", "头肩"),
    "[pants]": ("防具", "下装"),
    "[shoes]": ("防具", "鞋"),
    "[waist]": ("防具", "腰带"),
    "[amulet]": ("首饰", "项链"),
    "[wrist]": ("首饰", "手镯"),
    "[ring]": ("首饰", "戒指"),
    "[support]": ("特殊装备", "辅助装备"),
    "[magic stone]": ("特殊装备", "魔法石"),
    "[creature]": ("宠物与装扮", "宠物"),
    "[artifact red]": ("宠物与装扮", "宠物装备(红)"),
    "[artifact blue]": ("宠物与装扮", "宠物装备(蓝)"),
    "[artifact green]": ("宠物与装扮", "宠物装备(绿)"),
    "[hat avatar]": ("时装装扮", "帽子装扮"),
    "[hair avatar]": ("时装装扮", "头发装扮"),
    "[face avatar]": ("时装装扮", "脸部装扮"),
    "[breast avatar]": ("时装装扮", "胸部装扮"),
    "[coat avatar]": ("时装装扮", "上衣装扮"),
    "[skin avatar]": ("时装装扮", "皮肤装扮"),
    "[waist avatar]": ("时装装扮", "腰部装扮"),
    "[pants avatar]": ("时装装扮", "下装装扮"),
    "[shoes avatar]": ("时装装扮", "鞋部装扮"),
    "[aurora avatar]": ("时装装扮", "光环装扮"),
    "[weapon avatar]": ("时装装扮", "武器装扮"),
}

WEAPON_SUBTYPE_MAP = {
    "ssword": "短剑",
    "katana": "太刀",
    "club": "钝器",
    "lswd": "巨剑",
    "hsword": "巨剑",
    "beamswd": "光剑",
    "beamsword": "光剑",
    "knuckle": "手套",
    "gauntlet": "臂铠",
    "claw": "爪",
    "bglove": "拳套",
    "boxglove": "拳套",
    "tonfa": "东方棍",
    "revolver": "左轮枪",
    "auto": "自动手枪",
    "automatic": "自动手枪",
    "musket": "步枪",
    "hcannon": "手炮",
    "bowgun": "手弩",
    "spear": "矛",
    "pole": "棍棒",
    "rod": "魔杖",
    "staff": "法杖",
    "broom": "扫把",
    "cross": "十字架",
    "rosary": "念珠",
    "totem": "图腾",
    "scythe": "镰刀",
    "axe": "战斧",
    "dagger": "匕首",
    "twinswd": "双剑",
    "twinsword": "双剑",
    "wand": "权杖",
    "chakra": "苦无",
}

STACKABLE_TYPE_MAP = {
    "[waste]": ("消耗品", "消耗药剂"),
    "[material]": ("材料", "副本与任务材料"),
    "[quest]": ("材料", "任务物品"),
    "[booster]": ("礼盒与随机罐", "礼盒/袖珍罐"),
    "[booster selection]": ("礼盒与随机罐", "自选礼盒"),
    "[card]": ("附魔与徽章", "附魔卡片"),
    "[enchant waste]": ("附魔与徽章", "附魔宝珠"),
    "[emblem]": ("附魔与徽章", "徽章"),
    "[recipe]": ("设计图与卷轴", "设计图"),
    "[upgrade]": ("强化与功能券", "强化/增幅/锻造券"),
    "[creature]": ("宠物与契约", "宠物蛋"),
    "[creature expitem]": ("宠物与契约", "宠物饲料"),
    "[feed]": ("宠物与契约", "宠物饲料"),
    "[contract]": ("宠物与契约", "契约/商城道具"),
    "[avatar]": ("时装与装扮券", "装扮礼盒/券"),
    "[throw]": ("消耗品", "投掷物"),
    "[expert material]": ("材料", "副职业材料"),
    "[material expert job]": ("材料", "副职业材料"),
    "[legacy]": ("材料", "传承/远古材料"),
    "[cera booster]": ("礼盒与随机罐", "商城礼盒"),
    "[cera package]": ("礼盒与随机罐", "商城礼包"),
    "[compound]": ("附魔与徽章", "合成道具"),
    "[etc]": ("其他道具", "综合道具"),
}


def decrypt_pvf_bytes(data: bytes, crc: int, real_size: Optional[int] = None) -> bytes:
    """Decrypt PVF block using XOR(crc ^ 0x81A79011) and ROR32(6)."""
    n = len(data) // 4
    if n == 0:
        return data[:real_size] if real_size is not None else data
    key = (crc ^ XOR_KEY) & 0xFFFFFFFF
    vals = struct.unpack(f"<{n}I", data[: n * 4])
    out = [(((v ^ key) >> 6) | (((v ^ key) << 26) & 0xFFFFFFFF)) for v in vals]
    raw = struct.pack(f"<{n}I", *out)
    if real_size is not None:
        return raw[:real_size]
    return raw


def decode_pvf_text(raw: bytes) -> str:
    """Decode PVF string bytes (Big5/CP950/GB18030/CP949) and convert Traditional -> Simplified."""
    if not raw:
        return ""
    text = None
    for enc in ("cp950", "gb18030", "cp949", "utf-8"):
        try:
            text = raw.decode(enc)
            break
        except Exception:
            continue
    if text is None:
        text = raw.decode("cp950", errors="replace")
    return zhconv.convert(text, "zh-cn")


@dataclass
class PvfEntry:
    path: str
    size: int
    crc32: int
    offset: int


class PvfArchive:
    def __init__(self, pvf_path: str | Path):
        self.pvf_path = Path(pvf_path)
        self.entries: Dict[str, PvfEntry] = {}
        self.data_base: int = 0
        self.revision: int = 0
        self.file_count: int = 0
        self._fp = None
        self._str_raw: List[bytes] = []
        self._str_cache: Dict[int, str] = {}
        self._skill_names: Dict[Tuple[str, int], str] = {}
        self._creature_imgs: Dict[int, str] = {}
        self._card_enchants: Dict[int, str] = {}

    def __enter__(self) -> "PvfArchive":
        self.open()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    def open(self) -> None:
        self._fp = open(self.pvf_path, "rb")
        guid_len = struct.unpack("<I", self._fp.read(4))[0]
        _guid = self._fp.read(guid_len)
        self.revision, dir_size, dir_crc, self.file_count = struct.unpack("<IIII", self._fp.read(16))
        enc_tree = self._fp.read(dir_size)
        self.data_base = 4 + guid_len + 16 + dir_size

        dec_tree = decrypt_pvf_bytes(enc_tree, dir_crc, dir_size)
        pos = 0
        mv = memoryview(dec_tree)
        entries: Dict[str, PvfEntry] = {}
        for _ in range(self.file_count):
            _fhash, name_len = struct.unpack_from("<II", mv, pos)
            pos += 8
            name_bytes = bytes(mv[pos : pos + name_len])
            pos += name_len
            fsize, fcrc, foff = struct.unpack_from("<III", mv, pos)
            pos += 12
            fpath = name_bytes.decode("cp949", errors="ignore").replace("\\", "/").lower().lstrip("/")
            entries[fpath] = PvfEntry(fpath, fsize, fcrc, foff)
        self.entries = entries
        self._load_stringtable()

    def close(self) -> None:
        if self._fp:
            self._fp.close()
            self._fp = None

    def read_file(self, path: str) -> Optional[bytes]:
        key = path.replace("\\", "/").lower().lstrip("/")
        ent = self.entries.get(key)
        if not ent or not self._fp:
            return None
        aligned = (ent.size + 3) & ~3
        self._fp.seek(self.data_base + ent.offset)
        enc = self._fp.read(aligned)
        return decrypt_pvf_bytes(enc, ent.crc32, ent.size)

    def _load_stringtable(self) -> None:
        raw = self.read_file("stringtable.bin")
        if not raw:
            return
        count = struct.unpack_from("<I", raw, 0)[0]
        offsets = struct.unpack_from(f"<{count + 1}I", raw, 4)
        base = 4
        self._str_raw = [raw[base + offsets[i] : base + offsets[i + 1]] for i in range(count)]

    def get_str(self, idx: int) -> str:
        if idx < 0 or idx >= len(self._str_raw):
            return ""
        cached = self._str_cache.get(idx)
        if cached is not None:
            return cached
        s = decode_pvf_text(self._str_raw[idx])
        self._str_cache[idx] = s
        return s

    def get_str_ascii(self, idx: int) -> str:
        if idx < 0 or idx >= len(self._str_raw):
            return ""
        return self._str_raw[idx].decode("cp949", errors="ignore")

    def parse_lst(self, lst_path: str) -> List[Tuple[int, str]]:
        """Parse binary .lst file into [(id, relative_path), ...]."""
        raw = self.read_file(lst_path)
        if not raw or len(raw) < 2 or raw[:2] != b"\xb0\xd0":
            return []
        base_dir = lst_path.rsplit("/", 1)[0] if "/" in lst_path else ""
        res: List[Tuple[int, str]] = []
        pos = 2
        n = len(raw)
        last_id: Optional[int] = None
        while pos + 5 <= n:
            tag = raw[pos]
            val = struct.unpack_from("<I", raw, pos + 1)[0]
            pos += 5
            if tag == 2:
                last_id = struct.unpack("<i", struct.pack("<I", val))[0]
            elif tag in (7, 8) and last_id is not None:
                rel = self.get_str_ascii(val).replace("\\", "/").lstrip("/")
                full = f"{base_dir}/{rel}".lower() if base_dir else rel.lower()
                res.append((last_id, full))
                last_id = None
        return res

    def parse_script_sections(self, raw: bytes) -> Dict[str, List[Tuple[int, object]]]:
        """Parse binary DNF script (0xB0 0xD0) into {section_tag: [(token_type, value), ...]}."""
        if not raw or len(raw) < 2 or raw[:2] != b"\xb0\xd0":
            return {}
        sections: Dict[str, List[Tuple[int, object]]] = {}
        cur_sec: Optional[str] = None
        pos = 2
        n = len(raw)
        while pos + 5 <= n:
            tag = raw[pos]
            val = struct.unpack_from("<I", raw, pos + 1)[0]
            pos += 5
            if tag == 5:
                sec = self.get_str_ascii(val).strip().lower()
                if sec.startswith("[/"):
                    cur_sec = None
                else:
                    cur_sec = sec
                    sections.setdefault(cur_sec, [])
            elif cur_sec is not None:
                if tag == 2:
                    sval = struct.unpack("<i", struct.pack("<I", val))[0]
                    sections[cur_sec].append((2, sval))
                elif tag == 4:
                    fval = struct.unpack("<f", struct.pack("<I", val))[0]
                    sections[cur_sec].append((4, round(fval, 4)))
                elif tag in (6, 7, 8):
                    sections[cur_sec].append((tag, val))
                elif tag in (9, 10):
                    # Extended string link (2nd token is string idx)
                    sections[cur_sec].append((tag, val))
        return sections

    def _first_str(self, sections: Dict[str, List[Tuple[int, object]]], key: str) -> str:
        toks = sections.get(key)
        if not toks:
            return ""
        for t, v in toks:
            if t in (6, 7, 8):
                return self.get_str(int(v)).strip()
        return ""

    def _first_ascii(self, sections: Dict[str, List[Tuple[int, object]]], key: str) -> str:
        toks = sections.get(key)
        if not toks:
            return ""
        for t, v in toks:
            if t in (6, 7, 8):
                return self.get_str_ascii(int(v)).strip()
        return ""

    def _first_int(self, sections: Dict[str, List[Tuple[int, object]]], key: str, default: int = 0) -> int:
        toks = sections.get(key)
        if not toks:
            return default
        for t, v in toks:
            if t == 2:
                return int(v)
        return default

    def _extract_icon(self, sections: Dict[str, List[Tuple[int, object]]]) -> Tuple[str, int]:
        toks = sections.get("[icon]") or sections.get("[field image]") or []
        img_path = ""
        frame_no = 0
        for t, v in toks:
            if t in (6, 7, 8) and not img_path:
                img_path = self.get_str_ascii(int(v)).replace("\\", "/").lower()
            elif t == 2:
                frame_no = int(v)
                break
        return img_path, frame_no

    def load_auxiliary_tables(self) -> None:
        """Preload skill names, creature stay animations, and monster card enchant summaries."""
        # 1. Load job skill names for [skill levelup] / [skill data up] descriptions
        loaded_lsts: Dict[str, Dict[int, str]] = {}
        for jtag, lst_path in SKILL_LST_BY_JOB_TAG.items():
            if lst_path not in loaded_lsts:
                smap: Dict[int, str] = {}
                for sid, spath in self.parse_lst(lst_path):
                    raw = self.read_file(spath)
                    if not raw:
                        continue
                    secs = self.parse_script_sections(raw)
                    nm = self._first_str(secs, "[name]")
                    if nm:
                        smap[sid] = nm
                loaded_lsts[lst_path] = smap
            for sid, nm in loaded_lsts[lst_path].items():
                self._skill_names[(jtag, sid)] = nm

        # 2. Load creature species -> stay.ani .img path for pet animated preview
        for cid, cpath in self.parse_lst("creature/creature.lst"):
            raw = self.read_file(cpath)
            if not raw:
                continue
            secs = self.parse_script_sections(raw)
            mot = self._first_ascii(secs, "[basic motion]").replace("\\", "/").lower()
            if mot:
                base_dir = cpath.rsplit("/", 1)[0] if "/" in cpath else ""
                ani_path = f"{base_dir}/{mot}".lstrip("/") if base_dir else mot
                ani_raw = self.read_file(ani_path)
                if ani_raw and len(ani_raw) > 12:
                    m = re.search(rb"[A-Za-z0-9_/\-\.]+\.img", ani_raw[:256], re.IGNORECASE)
                    if m:
                        img_rel = m.group(0).decode("ascii", errors="ignore").replace("\\", "/").lower()
                        self._creature_imgs[cid] = img_rel

    def _format_stats_from_sections(self, secs: Dict[str, List[Tuple[int, object]]]) -> List[str]:
        stat_lines: List[str] = []
        elem = self._first_ascii(secs, "[elemental property]").lower()
        if elem in ELEMENT_MAP:
            stat_lines.append(ELEMENT_MAP[elem])

        stat_fields = [
            ("[equipment physical attack]", "物理攻击力", False),
            ("[equipment magical attack]", "魔法攻击力", False),
            ("[separate attack]", "独立攻击力", False),
            ("[equipment physical defense]", "物理防御力", False),
            ("[equipment magical defense]", "魔法防御力", False),
            ("[physical attack]", "力量", False),
            ("[magical attack]", "智力", False),
            ("[physical defense]", "体力", False),
            ("[magical defense]", "精神", False),
            ("[hp max]", "HP 最大值", False),
            ("[mp max]", "MP 最大值", False),
            ("[attack speed]", "攻击速度", True),
            ("[cast speed]", "施放速度", True),
            ("[move speed]", "移动速度", True),
            ("[physical critical hit]", "物理暴击", False),
            ("[magical critical hit]", "魔法暴击", False),
            ("[fire attack]", "火属性强化", False),
            ("[water attack]", "冰属性强化", False),
            ("[light attack]", "光属性强化", False),
            ("[dark attack]", "暗属性强化", False),
            ("[all elemental attack]", "所有属性强化", False),
            ("[anti evil]", "抗魔值", False),
        ]
        for k, label, div10 in stat_fields:
            if k in secs:
                ints = [int(v) for t, v in secs[k] if t == 2]
                floats = [float(v) for t, v in secs[k] if t == 4]
                if ints and ints[0] != 0:
                    if div10:
                        val_str = f"{ints[0] / 10.0:g}%"
                    elif len(ints) >= 2 and ints[0] != ints[1]:
                        val_str = f"{ints[0]}~{ints[1]}"
                    elif "暴击" in label:
                        val_str = f"{ints[0]}%"
                    else:
                        val_str = str(ints[0])
                    stat_lines.append(f"{label} +{val_str}")
                elif floats and floats[0] != 0:
                    stat_lines.append(f"{label} +{floats[0]:g}%")

        # [skill levelup] triples: (job_tag, skill_id, +level)
        if "[skill levelup]" in secs:
            toks = secs["[skill levelup]"]
            lv_parts: List[str] = []
            i = 0
            while i + 2 < len(toks):
                t0, v0 = toks[i]
                t1, v1 = toks[i + 1]
                t2, v2 = toks[i + 2]
                if t0 in (6, 7, 8) and t1 == 2 and t2 == 2:
                    jtag = self.get_str_ascii(int(v0)).strip().lower()
                    sid, dlv = int(v1), int(v2)
                    sname = self._skill_names.get((jtag, sid)) or f"技能#{sid}"
                    lv_parts.append(f"[{sname}] Lv {'+' if dlv >= 0 else ''}{dlv}")
                    i += 3
                else:
                    i += 1
            if lv_parts:
                stat_lines.append("技能等级：" + ", ".join(lv_parts[:10]))

        # [skill data up] 7-tuples: (job_tag, sid, scope, dtype, idx, op, val)
        if "[skill data up]" in secs:
            toks = secs["[skill data up]"]
            sd_parts: List[str] = []
            seen_sd = set()
            i = 0
            while i + 6 < len(toks):
                t0, v0 = toks[i]
                t1, v1 = toks[i + 1]
                t3, v3 = toks[i + 3]
                t5, v5 = toks[i + 5]
                t6, v6 = toks[i + 6]
                if t0 in (6, 7, 8) and t1 == 2 and t3 in (6, 7, 8) and t5 in (6, 7, 8) and t6 in (2, 4):
                    jtag = self.get_str_ascii(int(v0)).strip().lower()
                    sid = int(v1)
                    dtype = self.get_str_ascii(int(v3)).strip().lower()
                    op = self.get_str_ascii(int(v5)).strip()
                    val = v6
                    if sid == 169:
                        entry_str = f"攻击附加伤害 +{val}%"
                    else:
                        sname = self._skill_names.get((jtag, sid)) or f"技能#{sid}"
                        if dtype == "[cooltime]":
                            unit = "%" if op == "%" else "ms"
                            entry_str = f"[{sname}] 冷却 {'+' if val > 0 else ''}{val}{unit}"
                        elif dtype == "[mp]":
                            unit = "%" if op == "%" else ""
                            entry_str = f"[{sname}] MP消耗 {'+' if val > 0 else ''}{val}{unit}"
                        else:
                            unit = "%" if op == "%" else ""
                            entry_str = f"[{sname}] 效果 {'+' if val > 0 else ''}{val}{unit}"
                    if entry_str not in seen_sd:
                        seen_sd.add(entry_str)
                        sd_parts.append(entry_str)
                    i += 7
                else:
                    i += 1
            if sd_parts:
                stat_lines.append("技能强化：" + ", ".join(sd_parts[:10]))

        return stat_lines

    def _extract_preview_meta(self, raw: bytes, eq_type: str, fpath: str, secs: Dict[str, List[Tuple[int, object]]]) -> str:
        """Extract animation job / variation / layer variations (or creature img) for live NPK preview."""
        if eq_type == "[creature]":
            sp_id = self._first_int(secs, "[creature species]", 0)
            cimg = self._creature_imgs.get(sp_id, "")
            if cimg or sp_id:
                return json.dumps({"kind": "creature", "species": sp_id, "img": cimg}, ensure_ascii=False)
            return ""

        if not raw or len(raw) < 2 or raw[:2] != b"\xb0\xd0":
            return ""
        is_previewable = eq_type == "[weapon]" or "avatar" in eq_type
        if not is_previewable:
            return ""

        jobs_meta: Dict[str, Dict[str, object]] = {}
        cur_job = ""
        cur_sec = ""
        pos = 2
        n = len(raw)
        var_nums: List[int] = []
        lv_z: Optional[int] = None

        while pos + 5 <= n:
            tag = raw[pos]
            val = struct.unpack_from("<I", raw, pos + 1)[0]
            pos += 5
            if tag == 5:
                sec = self.get_str_ascii(val).strip().lower()
                cur_sec = sec
                if sec == "[variation]":
                    var_nums = []
                elif sec == "[layer variation]":
                    lv_z = None
            elif cur_sec == "[animation job]" and tag in (6, 7, 8):
                cur_job = self.get_str_ascii(val).strip().lower()
                if cur_job not in jobs_meta:
                    jobs_meta[cur_job] = {"variation": [0, 0], "layers": []}
            elif cur_sec == "[variation]" and tag == 2 and cur_job:
                sval = struct.unpack("<i", struct.pack("<I", val))[0]
                var_nums.append(sval)
                if len(var_nums) == 1:
                    jobs_meta[cur_job]["variation"] = [var_nums[0], 0]
                elif len(var_nums) >= 2:
                    jobs_meta[cur_job]["variation"] = [var_nums[0], var_nums[1]]
            elif cur_sec == "[layer variation]" and cur_job:
                if tag == 2 and lv_z is None:
                    lv_z = struct.unpack("<i", struct.pack("<I", val))[0]
                elif tag in (6, 7, 8) and lv_z is not None:
                    lname = self.get_str_ascii(val).strip().lower()
                    jobs_meta[cur_job]["layers"].append([lv_z, lname])
                    lv_z = None

        if not jobs_meta:
            return ""
        return json.dumps(
            {
                "kind": "weapon" if eq_type == "[weapon]" else "avatar",
                "slot": eq_type.strip("[]"),
                "jobs": jobs_meta,
            },
            ensure_ascii=False,
        )

    def parse_equipment(self, item_id: int, fpath: str) -> Optional[dict]:
        raw = self.read_file(fpath)
        if not raw:
            return None
        secs = self.parse_script_sections(raw)
        name = self._first_str(secs, "[name]")
        if not name:
            return None

        rarity = self._first_int(secs, "[rarity]", 0)
        min_lev = self._first_int(secs, "[minimum level]", 0)
        durability = self._first_int(secs, "[durability]", 0)
        icon_path, frame_no = self._extract_icon(secs)
        eq_type = self._first_ascii(secs, "[equipment type]").lower()
        cat, subcat = EQUIP_SLOT_MAP.get(eq_type, ("其他装备", eq_type or "其他"))
        group_name = ""

        usable_jobs = []
        for t, v in secs.get("[usable job]", []):
            if t in (6, 7, 8):
                usable_jobs.append(self.get_str_ascii(int(v)).strip())
        usable_low = [j.lower() for j in usable_jobs]

        # Multi-level refinement for 武器 / 防具 / 时装装扮 / 称号 / 宠物
        if cat == "武器":
            parts = fpath.split("/")
            for part in parts:
                if part in WEAPON_SUBTYPE_MAP:
                    subcat = WEAPON_SUBTYPE_MAP[part]
                    break
            for part in parts:
                if part in WEAPON_JOB_MAP:
                    group_name = WEAPON_JOB_MAP[part]
                    break
            if not group_name:
                if any("swordman" in j or "creator" in j for j in usable_low):
                    group_name = "鬼剑士"
                elif any("fighter" in j for j in usable_low):
                    group_name = "格斗家"
                elif any("gunner" in j for j in usable_low):
                    group_name = "神枪手"
                elif any("mage" in j for j in usable_low):
                    group_name = "魔法师"
                elif any("priest" in j for j in usable_low):
                    group_name = "圣职者"
                elif any("thief" in j or "theif" in j for j in usable_low):
                    group_name = "暗夜使者"
                else:
                    group_name = "其他职业"
        elif cat == "防具":
            if "cloth" in fpath:
                group_name = "布甲"
            elif "leather" in fpath:
                group_name = "皮甲"
            elif "larmor" in fpath:
                group_name = "轻甲"
            elif "harmor" in fpath:
                group_name = "重甲"
            elif "plate" in fpath:
                group_name = "板甲"
            else:
                group_name = "通用防具"
        elif cat == "时装装扮":
            for uj in usable_low:
                if uj in AVATAR_JOB_LABELS:
                    group_name = AVATAR_JOB_LABELS[uj]
                    break
            if not group_name:
                if "at_avatar" in fpath or "atequipment" in fpath:
                    if "swordman" in fpath:
                        group_name = "鬼剑士(女)"
                    elif "fighter" in fpath:
                        group_name = "格斗家(男)"
                    elif "gunner" in fpath:
                        group_name = "神枪手(女)"
                    elif "mage" in fpath:
                        group_name = "魔法师(男)"
                    elif "priest" in fpath:
                        group_name = "圣职者(女)"
                else:
                    if "swordman" in fpath:
                        group_name = "鬼剑士(男)"
                    elif "fighter" in fpath:
                        group_name = "格斗家(女)"
                    elif "gunner" in fpath:
                        group_name = "神枪手(男)"
                    elif "mage" in fpath:
                        group_name = "魔法师(女)"
                    elif "priest" in fpath:
                        group_name = "圣职者(男)"
                    elif "thief" in fpath:
                        group_name = "暗夜使者"
            if not group_name:
                group_name = "通用装扮"
        elif cat == "称号":
            if min_lev <= 1:
                group_name = "通用称号"
            elif min_lev <= 30:
                group_name = "Lv.1~30"
            elif min_lev <= 55:
                group_name = "Lv.31~55"
            elif min_lev <= 70:
                group_name = "Lv.56~70"
            else:
                group_name = "Lv.71~85"
            subcat = RARITY_MAP.get(rarity, "称号")
        elif cat == "宠物与装扮":
            group_name = "宠物本体" if subcat == "宠物" else "宠物装备"

        stat_lines = self._format_stats_from_sections(secs)

        explain_parts = []
        for ek in ("[basic explain]", "[detail explain]", "[explain]", "[flavor text]"):
            txt = self._first_str(secs, ek)
            if txt and txt not in explain_parts:
                explain_parts.append(txt)
        if stat_lines:
            explain_parts.insert(0, " | ".join(stat_lines))

        preview_json = self._extract_preview_meta(raw, eq_type, fpath, secs)

        return {
            "item_id": item_id,
            "name": name,
            "kind": "equipment",
            "category": cat,
            "group_name": group_name,
            "subcategory": subcat,
            "rarity": rarity,
            "rarity_name": RARITY_MAP.get(rarity, str(rarity)),
            "min_level": min_lev,
            "usable_job": ",".join(usable_jobs),
            "icon_path": icon_path,
            "frame_no": frame_no,
            "pvf_path": fpath,
            "explain": "\n".join(explain_parts)[:2500],
            "durability": durability,
            "preview_json": preview_json,
        }

    def _extract_enchant_summary(self, secs: Dict[str, List[Tuple[int, object]]]) -> str:
        """Build human-readable enchant slot + stat description for Monster Cards & Enchant Beads."""
        slots: List[str] = []
        for t, v in secs.get("[string data]", []):
            if t in (6, 7, 8):
                s = self.get_str_ascii(int(v)).strip().lower()
                if s in ENCHANT_SLOT_LABELS:
                    slots.append(ENCHANT_SLOT_LABELS[s])
        stats = self._format_stats_from_sections(secs)
        parts: List[str] = []
        if slots:
            parts.append("附魔部位：" + " / ".join(dict.fromkeys(slots)))
        if stats:
            parts.append("附魔属性：" + " | ".join(stats))
        return "\n".join(parts)

    def parse_stackable(self, item_id: int, fpath: str, dp2_ids: Dict[int, str]) -> Optional[dict]:
        raw = self.read_file(fpath)
        if not raw:
            return None
        secs = self.parse_script_sections(raw)
        name = self._first_str(secs, "[name]")
        if not name:
            return None

        rarity = self._first_int(secs, "[rarity]", self._first_int(secs, "[grade]", 0))
        min_lev = self._first_int(secs, "[minimum level]", 0)
        icon_path, frame_no = self._extract_icon(secs)
        stk_type = self._first_ascii(secs, "[stackable type]").lower()
        group_name = ""

        # Check if this is a Monster Card (cache its enchant summary for beads)
        is_card = "[enchant]" in secs or "monster card" in self._first_ascii(secs, "[item category]").lower()
        enchant_desc = self._extract_enchant_summary(secs) if is_card else ""
        if is_card and enchant_desc:
            self._card_enchants[item_id] = enchant_desc

        # Check if this is an Enchant Bead referencing [monster card id]
        mc_id = self._first_int(secs, "[monster card id]", 0)
        if mc_id > 0 and not enchant_desc:
            enchant_desc = self._card_enchants.get(mc_id, "")

        if item_id in dp2_ids:
            cat, subcat = "本服特色功能券(DP2)", dp2_ids[item_id]
        elif is_card:
            cat, subcat = "附魔与徽章", "附魔卡片"
        else:
            cat, subcat = STACKABLE_TYPE_MAP.get(stk_type, ("其他道具", stk_type or "综合道具"))
            if cat == "其他道具" or cat == "消耗品":
                if any(k in name for k in ("礼盒", "自选", "袖珍罐", "宝盒", "宝箱")):
                    cat, subcat = "礼盒与随机罐", "礼盒/自选箱"
                elif any(k in name for k in ("宝珠", "卡片", "徽章")):
                    cat, subcat = "附魔与徽章", "附魔宝珠" if "宝珠" in name else "宝珠/卡片/徽章"
                elif any(k in name for k in ("强化券", "增幅券", "增幅书", "锻造券", "保护券", "跨界石", "继承券", "调整箱")):
                    cat, subcat = "强化与功能券", "强化/增幅/功能券"
                elif any(k in name for k in ("疲劳", "复活币", "升级券", "经验胶囊", "契约")):
                    cat, subcat = "消耗品", "成长与疲劳药"

        explain_parts = []
        if item_id in dp2_ids:
            explain_parts.append(f"【DP2 服务端热重载道具】{dp2_ids[item_id]}")
        if enchant_desc:
            explain_parts.append(enchant_desc)
        for ek in ("[explain]", "[basic explain]", "[detail explain]", "[flavor text]"):
            txt = self._first_str(secs, ek)
            if txt and txt not in explain_parts:
                explain_parts.append(txt)

        return {
            "item_id": item_id,
            "name": name,
            "kind": "stackable",
            "category": cat,
            "group_name": group_name,
            "subcategory": subcat,
            "rarity": rarity,
            "rarity_name": RARITY_MAP.get(rarity, str(rarity)),
            "min_level": min_lev,
            "usable_job": "",
            "icon_path": icon_path,
            "frame_no": frame_no,
            "pvf_path": fpath,
            "explain": "\n".join(explain_parts)[:2500],
            "durability": 0,
            "preview_json": json.dumps({"monster_card_id": mc_id}) if mc_id > 0 else "",
        }

    def parse_quest(self, quest_id: int, fpath: str) -> Optional[dict]:
        raw = self.read_file(fpath)
        if not raw:
            return None
        secs = self.parse_script_sections(raw)
        name = self._first_str(secs, "[name]")
        if not name:
            return None
        qtype = self._first_ascii(secs, "[type]")
        grade = self._first_ascii(secs, "[grade]")
        lev = self._first_int(secs, "[level]", 0)
        sub_type = self._first_ascii(secs, "[sub type]")
        # Extract required items from [int data] for [seeking] quests
        req_items: List[str] = []
        if "seeking" in qtype.lower() or "item" in qtype.lower():
            ints = [int(v) for t, v in secs.get("[int data]", []) if t == 2]
            for i in range(0, len(ints) - 1, 2):
                if ints[i] > 0 and ints[i + 1] > 0:
                    req_items.append(f"{ints[i]}:{ints[i + 1]}")
        return {
            "quest_id": quest_id,
            "name": name,
            "qtype": qtype,
            "grade": grade,
            "level": lev,
            "sub_type": sub_type,
            "req_items": ",".join(req_items),
            "pvf_path": fpath,
        }

    def parse_dungeon(self, dgn_id: int, fpath: str) -> Optional[dict]:
        raw = self.read_file(fpath)
        if not raw:
            return None
        secs = self.parse_script_sections(raw)
        name = self._first_str(secs, "[name]")
        if not name:
            return None
        min_lev = self._first_int(secs, "[minimum required level]", 0)
        return {
            "dungeon_id": dgn_id,
            "name": name,
            "min_level": min_lev,
            "pvf_path": fpath,
        }
