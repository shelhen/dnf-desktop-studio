"""Labels and curated effect definitions for the visual workshop."""

from typing import Dict

RARITY_LABELS = [
    (0, "0 - 普通 (白)"),
    (1, "1 - 高级 (蓝)"),
    (2, "2 - 稀有 (紫)"),
    (3, "3 - 神器 (粉)"),
    (4, "4 - 史诗 (橙)"),
    (5, "5 - 勇者 (红)"),
    (6, "6 - 传说 (橘)"),
    (7, "7 - 神话/特色 (粉紫)"),
]

PATCH_TYPE_LABELS = {
    "equipment_new": "新建装备",
    "equip_new": "新建装备",
    "equip_lst": "装备注册表",
    "equipment_edit": "修改装备",
    "skill_edit": "修改技能",
    "skill_swap": "技能魔改",
    "nut_edit": "修改 NUT",
}

SKILL_AREA_OPTIONS = [
    ("[dungeon]", "地下城 [dungeon]"),
    ("[pvp]", "决斗场 [pvp]"),
    ("[all]", "全场景 [all]"),
]

SKILL_OP_OPTIONS = [
    ("%", "% (百分比)"),
    ("+", "+ (固定值)"),
    ("-", "- (减少)"),
    ("*", "* (倍率)"),
]

EXTRA_EFFECT_TEMPLATES: Dict[str, Dict[str, str]] = {
    "add_damage_50": {
        "label": "高额白字附加伤害 +50%",
        "desc": "攻击命中敌人时额外附加 50% 白字伤害",
        "snippet": (
            "\n[if]\n\t[attack success]\n\t\t1\n[/if]\n"
            "[then]\n\t[target]\n\t\t`enemy`\t-1\n"
            "\t[add absolute damage]\n\t\t`%`\t50\n[/then]\n"
        ),
    },
    "crit_damage_25": {
        "label": "暴击附加伤害 +25%（暴伤）",
        "desc": "暴击命中敌人时额外触发 25% 暴击附加伤害",
        "snippet": (
            "\n[if]\n\t[attack success]\n\t\t1\n\t[critical]\n\t\t1\n[/if]\n"
            "[then]\n\t[target]\n\t\t`enemy`\t-1\n"
            "\t[add absolute damage]\n\t\t`%`\t25\n[/then]\n"
        ),
    },
    "def_ignore_25": {
        "label": "攻击削弱敌人 25% 双防（无视/破防）",
        "desc": "攻击时降低目标 25% 物理与魔法防御力，持续 10 秒",
        "snippet": (
            "\n[if]\n\t[cooltime]\n\t\t10000\n\t[attack success]\n\t\t1\n[/if]\n"
            "[then]\n\t[target]\n\t\t`enemy`\t-1\n\t[duration]\n\t\t10000\n"
            "\t[probability]\n\t\t100\n\t[stat]\n"
            "\t\t`equipment physical defense`\t`%`\t-25\n"
            "\t\t`equipment magical defense`\t`%`\t-25\n[/then]\n"
        ),
    },
    "town_move_50": {
        "label": "城镇移动速度 +50%",
        "desc": "大幅提升城镇跑图速度",
        "snippet": "\n[room list move speed rate]\n\t0.50\n",
    },
}
