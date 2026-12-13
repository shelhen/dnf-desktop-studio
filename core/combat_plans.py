"""Local planning data only. No database, game, or PVF write path."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

from core import config


# Integer points for primary stats. Other additions are percentages.
ADDITIONS = {
    "strength": ("力量", 99999),
    "intelligence": ("智力", 99999),
    "vitality": ("体力", 99999),
    "spirit": ("精神", 99999),
    "damage": ("伤害增加", 1000),
    "critical": ("暴击率", 100),
    "attack_speed": ("攻击速度", 500),
    "cast_speed": ("施放速度", 500),
    "move_speed": ("移动速度", 500),
}
SKILL_RATIOS = {
    "cooldown": ("冷却时间", 1, 500),
    "damage": ("技能伤害", 1, 2000),
    "size": ("技能大小", 1, 500),
}


def default_buffs() -> dict:
    return dict.fromkeys(ADDITIONS, 0) | {"super_armor": False}


def default_skill() -> dict:
    return dict.fromkeys(SKILL_RATIOS, 100)


def new_plan() -> dict:
    return {"buffs": default_buffs(), "skills": {}, "selected": None}


def _valid_int(value, lo, hi):
    return type(value) is int and lo <= value <= hi


def _validate(plans):
    if not isinstance(plans, dict):
        raise ValueError("方案格式错误")
    for job, plan in plans.items():
        if not isinstance(job, str) or not job.isidentifier() or not isinstance(plan, dict) or plan.keys() != new_plan().keys():
            raise ValueError("职业方案格式错误")
        buffs, skills, selected = plan["buffs"], plan["skills"], plan["selected"]
        if (not isinstance(buffs, dict) or buffs.keys() != default_buffs().keys()
                or type(buffs["super_armor"]) is not bool
                or not all(_valid_int(buffs[k], 0, limit) for k, (_, limit) in ADDITIONS.items())):
            raise ValueError("角色增益参数超出范围")
        if not isinstance(skills, dict) or (selected is not None and not _valid_int(selected, 0, 2147483647)):
            raise ValueError("技能选择无效")
        for sid, values in skills.items():
            if (not isinstance(sid, str) or not sid.isascii() or not sid.isdigit() or len(sid) > 10
                    or not isinstance(values, dict) or values.keys() != SKILL_RATIOS.keys()
                    or not all(_valid_int(values[k], lo, hi) for k, (_, lo, hi) in SKILL_RATIOS.items())):
                raise ValueError("技能参数超出范围")


class PlanStore:
    """Preserve unreadable plans and reject stale saves from a second Studio instance."""

    def __init__(self, path: Path | None = None):
        self.path = path or config.DATA_DIR / "combat_plans.json"
        self._original = None

    def _read(self):
        try:
            return self.path.read_bytes()
        except FileNotFoundError:
            return None

    def load(self) -> dict:
        raw = self._read()
        if raw is None:
            self._original = None
            return {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict) or data.get("version") != 1 or "jobs" not in data:
            raise ValueError("无法识别的方案版本")
        _validate(data["jobs"])
        self._original = raw
        return data["jobs"]

    def save(self, plans: dict) -> None:
        _validate(plans)
        content = json.dumps({"version": 1, "jobs": plans}, indent=2).encode("utf-8")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.path.parent, prefix=".plans-") as temp:
            draft = Path(temp) / self.path.name
            draft.write_bytes(content)
            if self._read() != self._original:
                raise ValueError("本地方案已在其他窗口更改，请重新打开 Studio")
            os.replace(draft, self.path)
        self._original = content
