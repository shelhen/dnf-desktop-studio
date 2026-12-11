"""
Phase 2 Workshop Services:
- Equipment Designer (clone & customize .equ, trigger effect templates, stage new/edited equipment)
- Skill Modification Workshop (index & edit job .skl parameters and raw scripts)
- NUT Script Browser & Editor (search & edit .nut Squirrel scripts inside Script.pvf)
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import db_local
from .config import load_config
from .pvf_parser import PvfArchive
from .pvf_writer import (
    binary_to_script_text,
    get_staged_content,
    stage_patch,
)

SKILL_JOB_LSTS = [
    ("swordman", "鬼剑士(男)", "skill/swordmanskill.lst"),
    ("atswordman", "鬼剑士(女)", "skill/atswordmanskill.lst"),
    ("fighter", "格斗家(女)", "skill/fighterskill.lst"),
    ("atfighter", "格斗家(男)", "skill/atfighterskill.lst"),
    ("gunner", "神枪手(男)", "skill/gunnerskill.lst"),
    ("atgunner", "神枪手(女)", "skill/atgunnerskill.lst"),
    ("mage", "魔法师(女)", "skill/mageskill.lst"),
    ("atmage", "魔法师(男)", "skill/atmageskill.lst"),
    ("priest", "圣职者(男)", "skill/priestskill.lst"),
    ("atpriest", "圣职者(女)", "skill/atpriestskill.lst"),
    ("thief", "暗夜使者", "skill/thiefskill.lst"),
    ("demonicswordman", "扩展职业(黑武/女圣职)", "skill/demonicswordman.lst"),
    ("creatormage", "扩展职业(缔造/女鬼剑)", "skill/creatormage.lst"),
]

# Curated 86nut-compatible .equ trigger/stat templates
EQUIPMENT_EFFECT_TEMPLATES: Dict[str, Dict[str, str]] = {
    "add_damage_20": {
        "label": "附加 20% 白字伤害",
        "snippet": "\n[if]\n\t[attack success]\n\t\t1\n[/if]\n[then]\n\t[target]\n\t\t`enemy`\t-1\n\t[add absolute damage]\n\t\t`%`\t20\n[/then]\n",
    },
    "skill_atk_25": {
        "label": "所有攻击/技能伤害 +25%",
        "snippet": "\n[damage bonus]\n\t25\n",
    },
    "super_armor_attack": {
        "label": "攻击时 15% 概率触发霸体 10 秒",
        "snippet": "\n[if]\n\t[cooltime]\n\t\t10000\n\t[attack success]\n\t\t1\n[/if]\n[then]\n\t[target]\n\t\t`myself`\t-1\n\t[probability]\n\t\t15\n\t[passive object]\n\t\t0\t0\t0\t0\t0\n\t[stat by condition]\n\t\t`super armor`\t`+`\t10000\n[/then]\n",
    },
    "heal_hp_mp": {
        "label": "攻击时 10% 概率恢复 5% HP 与 MP",
        "snippet": "\n[if]\n\t[cooltime]\n\t\t5000\n\t[attack success]\n\t\t1\n[/if]\n[then]\n\t[target]\n\t\t`myself`\t-1\n\t[probability]\n\t\t10\n\t[restore]\n\t\t`hp`\t`%`\t5\n\t[restore]\n\t\t`mp`\t`%`\t5\n[/then]\n",
    },
    "speed_on_cast": {
        "label": "施放技能时触发三速 +15%（持续 20 秒）",
        "snippet": "\n[if]\n\t[cooltime]\n\t\t20000\n\t[casting]\n\t\t1\n[/if]\n[then]\n\t[target]\n\t\t`myself`\t-1\n\t[duration]\n\t\t20000\n\t[probability]\n\t\t100\n\t[stat]\n\t\t`attack speed`\t`+`\t150\n\t\t`cast speed`\t`+`\t150\n\t\t`move speed`\t`+`\t150\n[/then]\n",
    },
    "all_elem_buff": {
        "label": "攻击时触发全属性强化 +35（持续 20 秒）",
        "snippet": "\n[if]\n\t[cooltime]\n\t\t20000\n\t[attack success]\n\t\t1\n[/if]\n[then]\n\t[target]\n\t\t`myself`\t-1\n\t[duration]\n\t\t20000\n\t[probability]\n\t\t50\n\t[stat]\n\t\t`all elemental attack`\t`+`\t35\n[/then]\n",
    },
}


def _open_pvf() -> PvfArchive:
    return PvfArchive(load_config()["paths"]["pvf_path"])


# ==================== Script Text Section Patch Helpers ====================


def _extract_section_str(text: str, tag: str) -> str:
    bounds = _section_bounds(text, tag)
    if bounds is None:
        return ""
    m = re.search(r"`([^`]*)`", text[bounds[1]:bounds[2]])
    return m.group(1).replace("\\n", "\n") if m else ""


def _extract_section_nums(text: str, tag: str) -> List[str]:
    bounds = _section_bounds(text, tag)
    if bounds is None:
        return []
    body = text[bounds[1]:bounds[2]]
    body = re.sub(r"`[^`]*`|//[^\r\n]*|#[^\r\n]*", "", body)
    return re.findall(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", body)


def _section_bounds(text: str, tag: str) -> Optional[Tuple[int, int, int, int]]:
    """Locate headers outside quoted strings, preserving nested/tag-like text."""
    tokens = list(re.finditer(r"`[^`]*`|(?P<header>^[ \t]*(?P<tag>\[[^\]\r\n]+\])[ \t]*\r?$)", text, re.M))
    headers = [match for match in tokens if match.group("header") is not None]
    for index, match in enumerate(headers):
        if match.group("tag").casefold() != tag.casefold():
            continue
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        remove_end = end
        close_tag = "[/" + tag[1:]
        if index + 1 < len(headers) and headers[index + 1].group("tag").casefold() == close_tag.casefold():
            remove_end = headers[index + 1].end()
        return match.start(), match.end(), end, remove_end
    return None


def _replace_or_add_section(text: str, tag: str, body_line: str) -> str:
    replacement = f"{tag}\n\t{body_line}\n"
    bounds = _section_bounds(text, tag)
    if bounds is not None:
        return text[:bounds[0]] + replacement + text[bounds[2]:]
    return text.rstrip() + f"\n\n{replacement}"


def _remove_section(text: str, tag: str) -> str:
    bounds = _section_bounds(text, tag)
    return text[:bounds[0]] + text[bounds[3]:] if bounds is not None else text


# ==================== Equipment Designer ====================


def suggest_next_equipment_id() -> int:
    with db_local.get_conn() as conn:
        row = conn.execute("SELECT MAX(item_id) AS mx FROM items WHERE item_id >= 90000000 AND item_id < 99000000").fetchone()
        mx = row["mx"] if row and row["mx"] else 90000000
    return int(mx) + 1


def load_equipment_for_editor(item_id: int) -> Dict[str, Any]:
    item = db_local.get_item_by_id(item_id)
    if not item or not item.get("pvf_path"):
        raise ValueError(f"未在图鉴中找到装备 ID={item_id}")

    pvf_path = item["pvf_path"]
    staged_text = get_staged_content(pvf_path)
    if staged_text is not None:
        raw_text = staged_text
    else:
        with _open_pvf() as pvf:
            raw = pvf.read_file(pvf_path)
            if not raw:
                raise FileNotFoundError(f"PVF 中未找到文件: {pvf_path}")
            raw_text = binary_to_script_text(pvf, raw)

    def _int(tag: str, default: int = 0) -> int:
        nums = _extract_section_nums(raw_text, tag)
        return int(float(nums[0])) if nums else default

    def _float(tag: str, default: float = 0.0) -> float:
        nums = _extract_section_nums(raw_text, tag)
        return float(nums[0]) if nums else default

    fields = {
        "name": _extract_section_str(raw_text, "[name]") or item["name"],
        "rarity": _int("[rarity]", item["rarity"]),
        "min_level": _int("[minimum level]", item["min_level"]),
        "phys_atk": _int("[equipment physical attack]", 0),
        "mag_atk": _int("[equipment magical attack]", 0),
        "ind_atk": _int("[separate attack]", 0),
        "str": _int("[physical attack]", 0),
        "int": _int("[magical attack]", 0),
        "vit": _int("[physical defense]", 0),
        "spi": _int("[magical defense]", 0),
        "atk_spd": _int("[attack speed]", 0),
        "cast_spd": _int("[cast speed]", 0),
        "move_spd": _int("[move speed]", 0),
        "phys_crit": _float("[physical critical hit]", 0.0),
        "mag_crit": _float("[magical critical hit]", 0.0),
        "fire_atk": _int("[fire attack]", 0),
        "water_atk": _int("[water attack]", 0),
        "light_atk": _int("[light attack]", 0),
        "dark_atk": _int("[dark attack]", 0),
        "all_elem": _int("[all elemental attack]", 0),
        "basic_explain": _extract_section_str(raw_text, "[basic explain]"),
        "detail_explain": _extract_section_str(raw_text, "[detail explain]"),
        "flavor_text": _extract_section_str(raw_text, "[flavor text]"),
    }

    return {
        "item": item,
        "pvf_path": pvf_path,
        "suggested_new_id": suggest_next_equipment_id(),
        "fields": fields,
        "raw_text": raw_text,
        "effect_templates": {k: v["label"] for k, v in EQUIPMENT_EFFECT_TEMPLATES.items()},
    }


def apply_equipment_fields_to_script(
    base_text: str,
    fields: Dict[str, Any],
    skill_levelups: Optional[List[Dict[str, Any]]] = None,
    effect_keys: Optional[List[str]] = None,
) -> str:
    txt = base_text

    # String sections
    if fields.get("name"):
        escaped = str(fields["name"]).replace("\n", "\\n")
        txt = _replace_or_add_section(txt, "[name]", f"`{escaped}`")
    for k, tag in [
        ("basic_explain", "[basic explain]"),
        ("detail_explain", "[detail explain]"),
        ("flavor_text", "[flavor text]"),
    ]:
        val = fields.get(k)
        if val is not None and str(val).strip() != "":
            escaped = str(val).replace("\r", "").replace("\n", "\\n")
            txt = _replace_or_add_section(txt, tag, f"`{escaped}`")

    # Int sections
    int_map = [
        ("rarity", "[rarity]", True),
        ("min_level", "[minimum level]", True),
        ("phys_atk", "[equipment physical attack]", False),
        ("mag_atk", "[equipment magical attack]", False),
        ("ind_atk", "[separate attack]", False),
        ("str", "[physical attack]", False),
        ("int", "[magical attack]", False),
        ("vit", "[physical defense]", False),
        ("spi", "[magical defense]", False),
        ("atk_spd", "[attack speed]", False),
        ("cast_spd", "[cast speed]", False),
        ("move_spd", "[move speed]", False),
        ("fire_atk", "[fire attack]", False),
        ("water_atk", "[water attack]", False),
        ("light_atk", "[light attack]", False),
        ("dark_atk", "[dark attack]", False),
        ("all_elem", "[all elemental attack]", False),
    ]
    for key, tag, always_write in int_map:
        if key in fields and fields[key] is not None:
            iv = int(fields[key])
            if always_write or iv != 0:
                if tag in ("[equipment physical attack]", "[equipment magical attack]", "[separate attack]"):
                    txt = _replace_or_add_section(txt, tag, f"{iv}\t{iv}")
                else:
                    txt = _replace_or_add_section(txt, tag, str(iv))

    # Float sections
    for key, tag in [("phys_crit", "[physical critical hit]"), ("mag_crit", "[magical critical hit]")]:
        if key in fields and fields[key] is not None:
            fv = float(fields[key])
            if fv != 0.0:
                fs = f"{fv:.2f}"
                txt = _replace_or_add_section(txt, tag, fs)

    # Skill levelups
    if skill_levelups:
        lines = []
        for s in skill_levelups:
            job_tag = s.get("job", "[swordman]")
            if not job_tag.startswith("["):
                job_tag = f"[{job_tag}]"
            sid = int(s.get("skill_id", 0))
            lv = int(s.get("level", 1))
            if sid > 0 and lv != 0:
                lines.append(f"`{job_tag}`\t{sid}\t{lv}")
        if lines:
            block = "[skill levelup]\n\t" + "\n\t".join(lines) + "\n[/skill levelup]\n"
            txt = _remove_section(txt, "[skill levelup]")
            txt = re.sub(r"(?im)^\[/skill levelup\]\s*\r?\n?", "", txt)
            txt = txt.rstrip() + "\n\n" + block

    # Trigger effect templates
    if effect_keys:
        for ek in effect_keys:
            tpl = EQUIPMENT_EFFECT_TEMPLATES.get(ek)
            if tpl:
                txt = txt.rstrip() + "\n" + tpl["snippet"]

    return txt


def save_equipment_design(
    mode: str,
    target_id: int,
    template_pvf_path: str,
    raw_text: Optional[str] = None,
    fields: Optional[Dict[str, Any]] = None,
    skill_levelups: Optional[List[Dict[str, Any]]] = None,
    effect_keys: Optional[List[str]] = None,
) -> dict:
    """Stage either a brand-new cloned equipment or an overwrite of an existing equipment."""
    if raw_text is not None and raw_text.strip():
        final_text = raw_text
    else:
        with _open_pvf() as pvf:
            raw = pvf.read_file(template_pvf_path)
            if not raw:
                raise FileNotFoundError(f"未找到模板文件: {template_pvf_path}")
            base_text = binary_to_script_text(pvf, raw)
        final_text = apply_equipment_fields_to_script(base_text, fields or {}, skill_levelups, effect_keys)

    if mode == "new":
        parent = template_pvf_path.rsplit("/", 1)[0] if "/" in template_pvf_path else "equipment/custom"
        pvf_path = f"{parent}/custom_{target_id}.equ"
        patch_type = "equipment_new"
        title = f"新建装备 #{target_id} {(fields or {}).get('name', '')}".strip()
    else:
        pvf_path = template_pvf_path
        patch_type = "equipment_edit"
        title = f"修改装备 #{target_id} {(fields or {}).get('name', '')}".strip()

    return stage_patch(
        pvf_path=pvf_path,
        content_text=final_text,
        patch_type=patch_type,
        title=title,
        is_binary_script=True,
        extra={"item_id": target_id, "mode": mode},
    )


# ==================== Skill Modification Workshop ====================


def ensure_skills_table() -> None:
    with db_local.get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS skills (
                job_key TEXT NOT NULL,
                job_name TEXT NOT NULL,
                skill_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                required_level INTEGER DEFAULT 0,
                max_level INTEGER DEFAULT 0,
                pvf_path TEXT NOT NULL,
                explain TEXT DEFAULT '',
                PRIMARY KEY (job_key, skill_id)
            );
            CREATE INDEX IF NOT EXISTS idx_skills_job ON skills(job_key);
            CREATE INDEX IF NOT EXISTS idx_skills_name ON skills(name);
            """
        )


def index_all_skills() -> Dict[str, Any]:
    ensure_skills_table()
    rows: List[dict] = []
    with _open_pvf() as pvf:
        for job_key, job_name, lst_path in SKILL_JOB_LSTS:
            pairs = pvf.parse_lst(lst_path)
            for sid, fpath in pairs:
                raw = pvf.read_file(fpath)
                if not raw:
                    continue
                secs = pvf.parse_script_sections(raw)
                name = pvf._first_str(secs, "[name]")
                if not name:
                    continue
                req_lv = pvf._first_int(secs, "[required level]", 0)
                max_lv = pvf._first_int(secs, "[maximum level]", 0)
                exp = pvf._first_str(secs, "[basic explain]") or pvf._first_str(secs, "[explain]")
                rows.append(
                    {
                        "job_key": job_key,
                        "job_name": job_name,
                        "skill_id": sid,
                        "name": name,
                        "required_level": req_lv,
                        "max_level": max_lv,
                        "pvf_path": fpath,
                        "explain": exp[:600],
                    }
                )
    with db_local.get_conn() as conn:
        conn.execute("DELETE FROM skills")
        conn.executemany(
            """
            INSERT OR REPLACE INTO skills(job_key, job_name, skill_id, name, required_level, max_level, pvf_path, explain)
            VALUES (:job_key, :job_name, :skill_id, :name, :required_level, :max_level, :pvf_path, :explain)
            """,
            rows,
        )
    return {"count": len(rows), "jobs": len(SKILL_JOB_LSTS)}


def list_skills(job_key: str = "", q: str = "") -> Dict[str, Any]:
    ensure_skills_table()
    with db_local.get_conn() as conn:
        total = conn.execute("SELECT COUNT(*) FROM skills").fetchone()[0]
        where = ["1=1"]
        params: list = []
        if job_key:
            where.append("job_key = ?")
            params.append(job_key)
        if q:
            q = q.strip()
            if q.isdigit():
                where.append("(skill_id = ? OR name LIKE ?)")
                params.extend([int(q), f"%{q}%"])
            else:
                where.append("(name LIKE ? OR explain LIKE ?)")
                params.extend([f"%{q}%", f"%{q}%"])
        rows = conn.execute(
            f"SELECT * FROM skills WHERE {' AND '.join(where)} ORDER BY required_level ASC, skill_id ASC LIMIT 300",
            params,
        ).fetchall()
    return {
        "indexed_total": total,
        "jobs": [{"key": k, "name": n} for k, n, _ in SKILL_JOB_LSTS],
        "skills": [dict(r) for r in rows],
    }


def load_skill_for_editor(pvf_path: str) -> Dict[str, Any]:
    norm = pvf_path.replace("\\", "/").lower().lstrip("/")
    staged = get_staged_content(norm)
    if staged is not None:
        raw_text = staged
    else:
        with _open_pvf() as pvf:
            raw = pvf.read_file(norm)
            if not raw:
                raise FileNotFoundError(f"PVF 中未找到技能文件: {norm}")
            raw_text = binary_to_script_text(pvf, raw)

    return {
        "pvf_path": norm,
        "name": _extract_section_str(raw_text, "[name]"),
        "required_level": (_extract_section_nums(raw_text, "[required level]") or ["0"])[0],
        "maximum_level": (_extract_section_nums(raw_text, "[maximum level]") or ["0"])[0],
        "master_level": (_extract_section_nums(raw_text, "[master level]") or ["0"])[0],
        "cool_time": _extract_section_nums(raw_text, "[cool time]")[:10],
        "consume_mp": _extract_section_nums(raw_text, "[consume MP]")[:10],
        "casting_time": _extract_section_nums(raw_text, "[casting time]")[:10],
        "consume_item": _extract_section_nums(raw_text, "[consume item]"),
        "raw_text": raw_text,
    }


def transform_skill_script(
    raw_text: str,
    cd_scale: Optional[float] = None,
    cd_fixed_ms: Optional[int] = None,
    mp_zero: bool = False,
    cube_zero: bool = False,
    instant_cast: bool = False,
    max_level: Optional[int] = None,
    required_level: Optional[int] = None,
) -> str:
    txt = raw_text

    if cd_fixed_ms is not None or cd_scale is not None:
        nums = _extract_section_nums(txt, "[cool time]")
        if nums:
            new_nums = []
            for v in nums:
                iv = int(float(v))
                if cd_fixed_ms is not None:
                    new_nums.append(str(max(0, cd_fixed_ms)))
                else:
                    new_nums.append(str(max(0, int(round(iv * float(cd_scale))))))
            txt = _replace_or_add_section(txt, "[cool time]", "\t".join(new_nums))

    if mp_zero:
        nums = _extract_section_nums(txt, "[consume MP]")
        if nums:
            txt = _replace_or_add_section(txt, "[consume MP]", "\t".join(["0"] * len(nums)))

    if cube_zero:
        txt = _remove_section(txt, "[consume item]")

    if instant_cast:
        nums = _extract_section_nums(txt, "[casting time]")
        if nums:
            txt = _replace_or_add_section(txt, "[casting time]", "\t".join(["0"] * len(nums)))

    if max_level is not None and max_level > 0:
        txt = _replace_or_add_section(txt, "[maximum level]", str(int(max_level)))

    if required_level is not None and required_level >= 0:
        txt = _replace_or_add_section(txt, "[required level]", str(int(required_level)))

    return txt


# ==================== NUT Script Browser & Editor ====================


def search_nut_scripts(q: str = "", limit: int = 100) -> List[Dict[str, Any]]:
    q_low = q.strip().lower()
    out: List[Dict[str, Any]] = []
    with _open_pvf() as pvf:
        for path, ent in pvf.entries.items():
            if not path.endswith(".nut"):
                continue
            if q_low and q_low not in path:
                continue
            out.append({"pvf_path": path, "size": ent.size})
            if len(out) >= limit:
                break
    return sorted(out, key=lambda x: x["pvf_path"])


def load_nut_script(pvf_path: str) -> Dict[str, Any]:
    norm = pvf_path.replace("\\", "/").lower().lstrip("/")
    staged = get_staged_content(norm)
    if staged is not None:
        return {"pvf_path": norm, "content": staged, "is_staged": True}
    with _open_pvf() as pvf:
        raw = pvf.read_file(norm)
        if raw is None:
            raise FileNotFoundError(f"PVF 中未找到脚本: {norm}")
        text = binary_to_script_text(pvf, raw)
    return {"pvf_path": norm, "content": text, "is_staged": False}
