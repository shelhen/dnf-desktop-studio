"""
Structured Visual PVF Schema Editor for Equipment (.equ), Skills (.skl),
Skill-to-Skill Swapper, and One-Click Dungeon Assist Buff Title Generator.
Eliminates the need for users to read or hand-edit raw #PVF_File scripts.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from . import db_local, pvf_writer, workshop_service
from .config import load_config
from .pvf_parser import PvfArchive

ELEM_PROP_OPTIONS = [
    ("none", "无属性攻击"),
    ("[fire element]", "火属性攻击"),
    ("[water element]", "冰属性攻击"),
    ("[light element]", "光属性攻击"),
    ("[dark element]", "暗属性攻击"),
]

SKILL_DATA_TYPE_LABELS = {
    "[cooltime]": "冷却时间",
    "[mp]": "MP消耗",
    "[level]": "技能伤害/参数",
    "[dungeon]": "地下城数值",
    "[attack]": "攻击力",
}


def _re_int(text: str, tag: str, default: int = 0) -> int:
    nums = workshop_service._extract_section_nums(text, f"[{tag}]")
    return int(float(nums[0])) if nums else default


def _re_float(text: str, tag: str, default: float = 0.0) -> float:
    nums = workshop_service._extract_section_nums(text, f"[{tag}]")
    return float(nums[0]) if nums else default


def _re_str(text: str, tag: str, default: str = "") -> str:
    return workshop_service._extract_section_str(text, f"[{tag}]") or default


def _set_or_insert_tag(text: str, tag: str, body: str) -> str:
    return workshop_service._replace_or_add_section(text, f"[{tag}]", body)


def _remove_tag(text: str, tag: str) -> str:
    return workshop_service._remove_section(text, f"[{tag}]")


# ==================== Structured Equipment (.equ) ====================

def parse_structured_equipment(raw_text: str) -> Dict[str, Any]:
    """Parse raw .equ text into human-friendly structured sections."""
    elem_prop = "none"
    m_ep = re.search(r"\[elemental property\]\s*\r?\n\s*`([^`]*)`", raw_text)
    if m_ep:
        elem_prop = m_ep.group(1).strip().lower()

    # Parse [skill levelup]
    skill_levelups: List[Dict[str, Any]] = []
    m_sl = re.search(r"\[skill levelup\](.*?)\[/skill levelup\]", raw_text, flags=re.S)
    if m_sl:
        for jm in re.finditer(r"`([^`]+)`\s+(\d+)\s+(-?\d+)", m_sl.group(1)):
            jtag = jm.group(1).strip()
            sid = int(jm.group(2))
            lv = int(jm.group(3))
            skill_levelups.append({"job": jtag, "skill_id": sid, "level": lv})

    # Parse [skill data up]
    skill_data_ups: List[Dict[str, Any]] = []
    m_sd = re.search(r"\[skill data up\](.*?)\[/skill data up\]", raw_text, flags=re.S)
    if m_sd:
        for sm in re.finditer(
            r"`([^`]+)`\s+(\d+)\s+`([^`]+)`\s+`([^`]+)`\s+(\d+)\s+`([^`]+)`\s+(-?\d+(?:\.\d+)?)",
            m_sd.group(1),
        ):
            skill_data_ups.append(
                {
                    "job": sm.group(1).strip(),
                    "skill_id": int(sm.group(2)),
                    "area": sm.group(3).strip(),
                    "data_type": sm.group(4).strip(),
                    "index": int(sm.group(5)),
                    "op": sm.group(6).strip(),
                    "value": float(sm.group(7)),
                }
            )

    return {
        "name": _re_str(raw_text, "name"),
        "rarity": _re_int(raw_text, "rarity", 4),
        "min_level": _re_int(raw_text, "minimum level", 1),
        "durability": _re_int(raw_text, "durability", 35),
        "basic_explain": _re_str(raw_text, "basic explain"),
        "detail_explain": _re_str(raw_text, "detail explain") or _re_str(raw_text, "flavor text"),
        "phys_atk": _re_int(raw_text, "equipment physical attack", 0),
        "mag_atk": _re_int(raw_text, "equipment magical attack", 0),
        "ind_atk": _re_int(raw_text, "separate attack", 0),
        "phys_def": _re_int(raw_text, "equipment physical defense", 0),
        "mag_def": _re_int(raw_text, "equipment magical defense", 0),
        "str": _re_int(raw_text, "physical attack", 0),
        "int": _re_int(raw_text, "magical attack", 0),
        "vit": _re_int(raw_text, "physical defense", 0),
        "spi": _re_int(raw_text, "magical defense", 0),
        "hp_max": _re_int(raw_text, "HP MAX", 0),
        "mp_max": _re_int(raw_text, "MP MAX", 0),
        "atk_spd_pct": round(_re_int(raw_text, "attack speed", 0) / 10.0, 1),
        "cast_spd_pct": round(_re_int(raw_text, "cast speed", 0) / 10.0, 1),
        "move_spd_pct": round(_re_int(raw_text, "move speed", 0) / 10.0, 1),
        "phys_crit": _re_float(raw_text, "physical critical hit", 0.0),
        "mag_crit": _re_float(raw_text, "magical critical hit", 0.0),
        "all_elem": _re_int(raw_text, "all elemental attack", 0),
        "fire_elem": _re_int(raw_text, "fire attack", 0),
        "water_elem": _re_int(raw_text, "water attack", 0),
        "light_elem": _re_int(raw_text, "light attack", 0),
        "dark_elem": _re_int(raw_text, "dark attack", 0),
        "elemental_property": elem_prop,
        "skill_levelups": skill_levelups,
        "skill_data_ups": skill_data_ups,
    }


def compile_structured_equipment(
    base_raw_text: str,
    data: Dict[str, Any],
    effect_keys: Optional[List[str]] = None,
) -> str:
    """Compile human-friendly structured dict back into valid .equ script text."""
    txt = base_raw_text

    if data.get("name"):
        txt = _set_or_insert_tag(txt, "name", f"`{data['name']}`")
    if data.get("rarity") is not None:
        txt = _set_or_insert_tag(txt, "rarity", str(int(data["rarity"])))
    if data.get("min_level") is not None:
        txt = _set_or_insert_tag(txt, "minimum level", str(int(data["min_level"])))
    if data.get("durability") is not None:
        txt = _set_or_insert_tag(txt, "durability", str(max(0, int(data["durability"]))))

    if data.get("basic_explain") is not None:
        safe_be = str(data["basic_explain"]).replace("\r\n", r"\n").replace("\n", r"\n")
        txt = _set_or_insert_tag(txt, "basic explain", f"`{safe_be}`")
    if data.get("detail_explain") is not None:
        safe_de = str(data["detail_explain"]).replace("\r\n", r"\n").replace("\n", r"\n")
        txt = _set_or_insert_tag(txt, "detail explain", f"`{safe_de}`")

    # Numeric combat stats (write when non-zero or already present)
    pair_tags = [
        ("phys_atk", "equipment physical attack"),
        ("mag_atk", "equipment magical attack"),
        ("ind_atk", "separate attack"),
        ("phys_def", "equipment physical defense"),
        ("mag_def", "equipment magical defense"),
    ]
    for key, tag in pair_tags:
        if key not in data:
            continue
        v = int(data.get(key) or 0)
        if v > 0 or f"[{tag}]" in txt:
            if v > 0:
                txt = _set_or_insert_tag(txt, tag, f"{v}\t{v}")
            else:
                txt = _remove_tag(txt, tag)

    single_int_tags = [
        ("str", "physical attack"),
        ("int", "magical attack"),
        ("vit", "physical defense"),
        ("spi", "magical defense"),
        ("hp_max", "HP MAX"),
        ("mp_max", "MP MAX"),
        ("all_elem", "all elemental attack"),
        ("fire_elem", "fire attack"),
        ("water_elem", "water attack"),
        ("light_elem", "light attack"),
        ("dark_elem", "dark attack"),
    ]
    for key, tag in single_int_tags:
        if key not in data:
            continue
        v = int(data.get(key) or 0)
        if v != 0 or f"[{tag}]" in txt:
            if v != 0:
                txt = _set_or_insert_tag(txt, tag, str(v))
            else:
                txt = _remove_tag(txt, tag)

    # Speeds: UI uses %, PVF uses per-mille (*10)
    for key, tag in [("atk_spd_pct", "attack speed"), ("cast_spd_pct", "cast speed"), ("move_spd_pct", "move speed")]:
        if key not in data:
            continue
        v = int(round(float(data.get(key) or 0.0) * 10))
        if v != 0 or f"[{tag}]" in txt:
            if v != 0:
                txt = _set_or_insert_tag(txt, tag, str(v))
            else:
                txt = _remove_tag(txt, tag)

    for key, tag in [("phys_crit", "physical critical hit"), ("mag_crit", "magical critical hit")]:
        if key not in data:
            continue
        v = float(data.get(key) or 0.0)
        if v != 0.0 or f"[{tag}]" in txt:
            if v != 0.0:
                float_text = f"{v:g}"
                if "." not in float_text and "e" not in float_text.lower():
                    float_text += ".0"
                txt = _set_or_insert_tag(txt, tag, float_text)
            else:
                txt = _remove_tag(txt, tag)

    ep = str(data.get("elemental_property") or "none").strip()
    if ep and ep != "none":
        txt = _set_or_insert_tag(txt, "elemental property", f"`{ep}`")
    elif "elemental_property" in data and "[elemental property]" in txt:
        txt = _remove_tag(txt, "elemental property")

    # Rebuild [skill levelup]
    s_lvs = data.get("skill_levelups") or []
    if "skill_levelups" in data:
        txt = re.sub(r"\r?\n?\[skill levelup\].*?\[/skill levelup\]\r?\n?", "\n", txt, flags=re.S)
    if s_lvs:
        lines = []
        for s in s_lvs:
            j = str(s["job"]).strip()
            if not j.startswith("["):
                j = f"[{j}]"
            lines.append(f"\t`{j}`\t{int(s['skill_id'])}\t{int(s['level'])}")
        txt = txt.rstrip() + "\n\n[skill levelup]\n" + "\n".join(lines) + "\n[/skill levelup]\n"

    # Rebuild [skill data up]
    s_ups = data.get("skill_data_ups") or []
    if "skill_data_ups" in data:
        txt = re.sub(r"\r?\n?\[skill data up\].*?\[/skill data up\]\r?\n?", "\n", txt, flags=re.S)
        if s_ups:
            lines = []
            for u in s_ups:
                j = str(u["job"]).strip()
                if not j.startswith("["):
                    j = f"[{j}]"
                val = u["value"]
                v_str = str(int(val)) if float(val).is_integer() else f"{float(val):g}"
                lines.append(
                    f"\t`{j}`\t{int(u['skill_id'])}\t`{u.get('area', '[dungeon]')}`\t"
                    f"`{u.get('data_type', '[level]')}`\t{int(u.get('index', 0))}\t`{u.get('op', '%')}`\t{v_str}"
                )
            txt = txt.rstrip() + "\n\n[skill data up]\n" + "\n".join(lines) + "\n[/skill data up]\n"

    # Append selected effect templates
    if effect_keys:
        tpl_map = getattr(workshop_service, "EQUIPMENT_EFFECT_TEMPLATES", {})
        for ek in effect_keys:
            ent = tpl_map.get(ek)
            if isinstance(ent, dict):
                snippet = ent.get("snippet", "")
            elif isinstance(ent, (tuple, list)) and len(ent) >= 2:
                snippet = ent[1]
            else:
                snippet = ""
            if snippet and snippet.strip() not in txt:
                txt = txt.rstrip() + "\n\n" + snippet.strip() + "\n"

    return txt


# ==================== Structured Skill (.skl) ====================

def parse_structured_skill(raw_text: str) -> Dict[str, Any]:
    """Parse raw .skl text into structured human-editable parameter cards."""
    def _block_nums(tag: str) -> List[float]:
        return [float(x) for x in workshop_service._extract_section_nums(raw_text, f"[{tag}]")]

    cool_ms = [int(x) for x in _block_nums("cool time")]
    cast_ms = [int(x) for x in _block_nums("casting time")]
    mp_list = [int(x) for x in _block_nums("consume mp")]
    static_data = _block_nums("static data")

    # Parse [level info]: first int is columns-per-level
    lvl_cols = 0
    lvl_rows: List[List[float]] = []
    m_li = re.search(r"\[level info\](.*?)\[/level info\]", raw_text, flags=re.S)
    if m_li:
        nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", m_li.group(1))]
        if nums:
            lvl_cols = max(1, int(nums[0]))
            rest = nums[1:]
            for i in range(0, len(rest), lvl_cols):
                chunk = rest[i : i + lvl_cols]
                if chunk:
                    lvl_rows.append(chunk)

    cube_cnt = 0
    m_ci = re.search(r"\[consume item\]\s*\r?\n\s*(\d+)\s+(\d+)", raw_text)
    if m_ci:
        cube_cnt = int(m_ci.group(2))

    return {
        "name": _re_str(raw_text, "name"),
        "required_level": _re_int(raw_text, "required level", 1),
        "maximum_level": _re_int(raw_text, "maximum level", 20),
        "learn_sp": _re_int(raw_text, "purchase cost", 0),
        "cube_count": cube_cnt,
        "cool_time_ms": cool_ms,
        "casting_time_ms": cast_ms,
        "consume_mp": mp_list,
        "static_data": static_data,
        "level_cols": lvl_cols,
        "level_rows": lvl_rows,
    }


def compile_structured_skill(
    base_raw_text: str,
    *,
    required_level: Optional[int] = None,
    maximum_level: Optional[int] = None,
    cd_scale: Optional[float] = None,
    cd_fixed_sec: Optional[float] = None,
    mp_zero: bool = False,
    cube_zero: bool = False,
    instant_cast: bool = False,
    damage_scale: Optional[float] = None,
    static_data_override: Optional[List[float]] = None,
) -> str:
    """Apply visual parameter edits cleanly to .skl source."""
    cd_fixed_ms = int(round(cd_fixed_sec * 1000)) if cd_fixed_sec is not None else None
    txt = workshop_service.transform_skill_script(
        raw_text=base_raw_text,
        cd_scale=cd_scale,
        cd_fixed_ms=cd_fixed_ms,
        mp_zero=mp_zero,
        cube_zero=cube_zero,
        instant_cast=instant_cast,
        max_level=maximum_level,
        required_level=required_level,
    )

    # Scale [level info] numeric damage columns if requested
    if damage_scale is not None and damage_scale > 0 and abs(damage_scale - 1.0) > 1e-4:
        def _scale_level_info(m: re.Match) -> str:
            nums = re.findall(r"-?\d+(?:\.\d+)?", m.group(1))
            if not nums:
                return m.group(0)
            cols = int(float(nums[0]))
            out = [str(cols)]
            for raw_n in nums[1:]:
                val = float(raw_n)
                # Only scale positive damage-like values (> 5) to avoid corrupting flags/booleans (0/1/2)
                if val > 5:
                    nv = val * damage_scale
                    out.append(str(int(round(nv))) if "." not in raw_n else f"{nv:.2f}")
                else:
                    out.append(raw_n)
            lines = [f"\t{out[0]}"]
            rest = out[1:]
            for i in range(0, len(rest), max(1, cols)):
                lines.append("\t" + "\t".join(rest[i : i + max(1, cols)]))
            return "[level info]\n" + "\n".join(lines) + "\n[/level info]"

        txt = re.sub(r"\[level info\](.*?)\[/level info\]", _scale_level_info, txt, flags=re.S)

    if static_data_override is not None:
        fmt_vals = "\t".join(str(int(v)) if float(v).is_integer() else f"{float(v):g}" for v in static_data_override)
        if "[static data]" in txt:
            txt = re.sub(
                r"\[static data\].*?\[/static data\]",
                f"[static data]\n\t{fmt_vals}\n[/static data]",
                txt,
                flags=re.S,
            )
    return txt


def stage_skill_swap_patch(
    src_pvf_path: str,
    dst_pvf_path: str,
    cd_fixed_sec: Optional[float] = 1.0,
    damage_scale: float = 2.0,
    zero_cost: bool = True,
) -> Dict[str, Any]:
    """
    技能改技能（魔改技能）：
    把目标强力大技能（dst_pvf_path）的执行/特效/伤害体移植到源低级技能（src_pvf_path）上，
    同时保留源技能的名称与低学习等级，让小技能直接释放大技能效果！
    """
    with PvfArchive(load_config()["paths"]["pvf_path"]) as pvf:
        src_raw = pvf.read_file(src_pvf_path)
        dst_raw = pvf.read_file(dst_pvf_path)
        if not src_raw or not dst_raw:
            raise FileNotFoundError("未能读取源技能或目标技能脚本")
        src_txt = pvf_writer.binary_to_script_text(pvf, src_raw)
        dst_txt = pvf_writer.binary_to_script_text(pvf, dst_raw)

    src_name = _re_str(src_txt, "name") or src_pvf_path
    dst_name = _re_str(dst_txt, "name") or dst_pvf_path
    src_req_lv = _re_int(src_txt, "required level", 1)

    merged = dst_txt
    merged = _set_or_insert_tag(merged, "name", f"`{src_name}（魔改·{dst_name}）`")
    merged = _set_or_insert_tag(merged, "required level", str(src_req_lv))
    merged = compile_structured_skill(
        merged,
        required_level=src_req_lv,
        cd_fixed_sec=cd_fixed_sec,
        mp_zero=zero_cost,
        cube_zero=zero_cost,
        instant_cast=True,
        damage_scale=damage_scale,
    )

    return pvf_writer.stage_patch(
        pvf_path=src_pvf_path,
        content_text=merged,
        patch_type="skill_swap",
        title=f"技能改技能：{src_name} → {dst_name}",
        is_binary_script=True,
    )


# ==================== One-Click Single-Player Assist Buff Title ====================

BUFF_TITLE_ITEM_ID = 400339999
BUFF_TITLE_PVF_PATH = "equipment/character/common/title/studio_dungeon_assist_title.equ"


def stage_dungeon_buff_title(opts: Dict[str, Any]) -> Dict[str, Any]:
    """
    Build & stage a Lv.1 all-job wearable '单机刷图助手 · 超级BUFF称号' (#400339999).
    Wear it in-game to activate selected buffs (秒杀倍攻 / 无敌减伤锁血 / 极速跑图三速 / 面板BUFF),
    take it off anytime to restore vanilla gameplay!
    """
    name = str(opts.get("name") or "单机刷图助手 · 极速神佑").strip()
    dmg_pct = int(opts.get("dmg_pct", 500))         # 秒杀倍攻白字附加伤害 %
    god_mode = bool(opts.get("god_mode", True))     # 无敌/锁血/95%减伤/每秒回血
    speed_pct = int(opts.get("speed_pct", 60))      # 攻速/移速/施放 +N%
    town_spd = int(opts.get("town_spd", 100))       # 城镇移速 +N%
    panel_stat = int(opts.get("panel_stat", 500))   # 四维/三攻加成
    crit_pct = int(opts.get("crit_pct", 50))        # 双暴 +N%
    elem_all = int(opts.get("elem_all", 100))       # 全属强 +N

    # Pick a clean existing title as template so icon/animation is 100% valid
    tpl_path = "equipment/character/common/title/chn_title_400330267.equ"
    with PvfArchive(load_config()["paths"]["pvf_path"]) as pvf:
        if tpl_path not in pvf.entries:
            # fallback to any title in equipment.lst
            eq_lst = pvf.parse_lst("equipment/equipment.lst")
            for _, p in eq_lst:
                if "/title/" in p and p.endswith(".equ"):
                    tpl_path = p
                    break
        raw = pvf.read_file(tpl_path)
        base_txt = pvf_writer.binary_to_script_text(pvf, raw) if raw else ""

    desc_parts = ["【戴上立即生效 · 摘下恢复原版】"]
    if dmg_pct > 0:
        desc_parts.append(f"秒杀倍攻：攻击附加伤害 +{dmg_pct}%")
    if god_mode:
        desc_parts.append("无敌锁血：HP+300000 / 超高双防与每秒回血 / 全异常抗性+200")
    if speed_pct > 0:
        desc_parts.append(f"极速跑图：三速 +{speed_pct}% / 城镇移速 +{town_spd}%")
    if panel_stat > 0:
        desc_parts.append(f"强力面板：四维+{panel_stat} / 三攻+{panel_stat} / 全属强+{elem_all} / 双暴+{crit_pct}%")

    desc_str = r"\n".join(desc_parts)

    # Extract [icon] and [title animation] from template to keep native visuals
    icon_m = re.search(r"\[icon\][^\[]*", base_txt)
    icon_blk = icon_m.group(0).strip() if icon_m else "[icon]\n\t`Item/Title/Title.img`\t0"

    lines = [
        "#PVF_File",
        "",
        "[name]",
        f"\t`{name}`",
        "",
        "[basic explain]",
        f"\t`{desc_str}`",
        "",
        "[detail explain]",
        f"\t`由 DNF Desktop Studio 刷图助手生成的单机可开关BUFF称号`",
        "",
        "[grade]",
        "\t1",
        "",
        "[rarity]",
        "\t4",
        "",
        "[usable job]",
        "\t`[all]`",
        "[/usable job]",
        "",
        "[attach type]",
        "\t`[free]`",
        "",
        "[minimum level]",
        "\t1",
        "",
        icon_blk,
        "",
        "[equipment type]",
        "\t`[title name]`\t20",
        "",
        "[move wav]",
        "\t`IRON_TOUCH`",
        "",
    ]

    if panel_stat > 0:
        lines += [
            "[physical attack]", f"\t{panel_stat}", "",
            "[magical attack]", f"\t{panel_stat}", "",
            "[physical defense]", f"\t{panel_stat}", "",
            "[magical defense]", f"\t{panel_stat}", "",
            "[equipment physical attack]", f"\t{panel_stat}\t{panel_stat}", "",
            "[equipment magical attack]", f"\t{panel_stat}\t{panel_stat}", "",
            "[separate attack]", f"\t{panel_stat}\t{panel_stat}", "",
        ]
    if elem_all > 0:
        lines += ["[all elemental attack]", f"\t{elem_all}", ""]
    if crit_pct > 0:
        lines += [
            "[physical critical hit]", f"\t{crit_pct}.0", "",
            "[magical critical hit]", f"\t{crit_pct}.0", "",
        ]
    if speed_pct > 0:
        spd_pm = speed_pct * 10
        lines += [
            "[attack speed]", f"\t{spd_pm}", "",
            "[cast speed]", f"\t{spd_pm}", "",
            "[move speed]", f"\t{spd_pm}", "",
            "[room list move speed rate]", f"\t{town_spd / 100.0:.2f}", "",
        ]
    if god_mode:
        lines += [
            "[HP MAX]", "\t300000", "",
            "[MP MAX]", "\t100000", "",
            "[HP regen speed]", "\t30000", "",
            "[MP regen speed]", "\t10000", "",
            "[equipment physical defense]", "\t99999\t99999", "",
            "[equipment magical defense]", "\t99999\t99999", "",
            "[all elemental resistance]", "\t200", "",
            "[all activestatus resistance]", "\t200", "",
            "[stuck resistance]", "\t95", "",
        ]
    if dmg_pct > 0:
        lines += [
            "[if]",
            "\t[attack success]",
            "\t\t1",
            "[/if]",
            "[then]",
            "\t[target]",
            "\t\t`enemy`\t-1",
            "\t[add absolute damage]",
            "\t\t`all`\t`%`",
            f"\t\t{dmg_pct}",
            "[/then]",
            "",
        ]

    equ_text = "\n".join(lines)

    # Register in equipment/equipment.lst (idempotent replace/append)
    with PvfArchive(load_config()["paths"]["pvf_path"]) as pvf:
        lst_raw = pvf.read_file("equipment/equipment.lst")
        lst_txt = pvf_writer.binary_to_script_text(pvf, lst_raw) if lst_raw else ""

    rel_path = BUFF_TITLE_PVF_PATH.replace("equipment/", "", 1)
    pat_line = rf"^\s*{BUFF_TITLE_ITEM_ID}\s+`[^`]+`\s*$"
    new_line = f"{BUFF_TITLE_ITEM_ID}\t`{rel_path}`"
    if re.search(pat_line, lst_txt, flags=re.M):
        lst_txt = re.sub(pat_line, new_line, lst_txt, flags=re.M)
    else:
        lst_txt = lst_txt.rstrip() + f"\n{new_line}\n"

    pvf_writer.stage_patch(
        pvf_path="equipment/equipment.lst",
        content_text=lst_txt,
        patch_type="equip_lst",
        title=f"注册刷图BUFF称号 #{BUFF_TITLE_ITEM_ID}",
        is_binary_script=True,
    )
    return pvf_writer.stage_patch(
        pvf_path=BUFF_TITLE_PVF_PATH,
        content_text=equ_text,
        patch_type="equip_new",
        title=f"刷图辅助称号：{name} (#{BUFF_TITLE_ITEM_ID})",
        is_binary_script=True,
    )
