"""Conservative, read-only allowlist for completing one simple dialogue quest.

An empty item list is not evidence that a quest requires no materials. This
policy recognizes only a narrow dialogue shape and rejects every unknown field.
The generated manifest contains IDs and a PVF fingerprint, never game text.
"""
from __future__ import annotations

import hashlib
import struct
from collections.abc import Callable, Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from .pvf_parser import PvfArchive


# These describe eligibility, display, or rewards. The DP2 operation used by the
# caller does not distribute rewards. Fields that trigger other actions, create
# items, or link additional quests deliberately do not appear here.
_ALLOWED_SECTIONS = frozenset({
    "[grade]", "[difficulty]", "[gold multiple]", "[npc index]",
    "[complete npc index]", "[job]", "[grow type]", "[level]",
    "[pre required quest]", "[quest point]", "[type]", "[sub type]",
    "[int data]", "[reward type]", "[reward int data]",
    "[reward selection int data]", "[name]", "[depend message]",
    "[condition message]", "[solve message]", "[dungeon info]",
    "[ignore quest level 4 exp]", "[job message]", "[substitutive names]",
})
_STRING_TOKENS = frozenset({6, 7, 8})
_KNOWN_TOKENS = frozenset({2, 4, 5, 6, 7, 8, 9, 10})
_QUEST_INDEX = "n_quest/quest.lst"


def classify_quest_sections(
    sections: Mapping[str, list[tuple[int, object]]],
    ascii_value: Callable[[str], str],
) -> tuple[bool, str]:
    """Return eligibility and an explanation; unsupported shapes fail closed."""
    if not isinstance(sections, Mapping) or not sections:
        return False, "任务定义缺失，无法确认材料条件"
    if any(not isinstance(key, str) for key in sections):
        return False, "任务定义包含未知字段"
    unknown = set(sections) - _ALLOWED_SECTIONS
    if unknown:
        return False, "任务包含未验证的条件或附加动作"
    try:
        kind = ascii_value("[type]").strip().lower()
        subtype = ascii_value("[sub type]").strip()
    except (TypeError, ValueError, KeyError, AttributeError):
        return False, "任务类型无法解析"
    type_tokens = sections.get("[type]", [])
    if (not isinstance(type_tokens, (list, tuple)) or len(type_tokens) != 1
            or not isinstance(type_tokens[0], (list, tuple))
            or len(type_tokens[0]) != 2 or type_tokens[0][0] not in _STRING_TOKENS):
        return False, "任务类型格式未验证"
    if kind != "[meet npc]":
        return False, "目前仅支持已验证的无材料对话任务"
    subtype_tokens = sections.get("[sub type]", [])
    # This deployment represents an absent dialogue subtype as the signed -1
    # sentinel. No numeric zero/other subtype is inferred to be equivalent.
    absent_subtype = (not subtype_tokens or (
        isinstance(subtype_tokens, (list, tuple)) and len(subtype_tokens) == 1
        and isinstance(subtype_tokens[0], (list, tuple)) and len(subtype_tokens[0]) == 2
        and type(subtype_tokens[0][0]) is int and subtype_tokens[0][0] == 2
        and type(subtype_tokens[0][1]) is int and subtype_tokens[0][1] == -1
    ))
    if subtype or not absent_subtype:
        return False, "任务含子类型，材料与附加条件尚未验证"
    values = sections.get("[int data]", [])
    if (not isinstance(values, (list, tuple)) or len(values) != 1
            or not isinstance(values[0], (list, tuple)) or len(values[0]) != 2):
        return False, "对话任务目标格式未验证"
    tag, npc_id = values[0]
    if type(tag) is not int or tag != 2 or type(npc_id) is not int or not 0 < npc_id <= 0x7FFFFFFF:
        return False, "对话任务目标必须是一个有效 NPC 编号"
    return True, "已验证为单一 NPC 对话任务，无材料条件"


def _strict_script(archive: PvfArchive, raw: bytes) -> bool:
    """Reject structures the general display parser might otherwise skip."""
    if not raw.startswith(b"\xb0\xd0") or (len(raw) - 2) % 5:
        return False
    seen: set[str] = set()
    current: str | None = None
    for offset in range(2, len(raw), 5):
        tag = raw[offset]
        if tag not in _KNOWN_TOKENS:
            return False
        if tag == 5:
            index = struct.unpack_from("<I", raw, offset + 1)[0]
            name = archive.get_str_ascii(index).strip().lower()
            if name.startswith("[/"):
                if current is None or name != "[/" + current[1:]:
                    return False
                current = None
            else:
                if name not in _ALLOWED_SECTIONS or name in seen:
                    return False
                seen.add(name)
                current = name
        elif current is None:
            return False
    return True


def _signature(path: Path) -> tuple[int, int, int, int, int]:
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def build_manifest(pvf_path: str | Path) -> dict[str, Any]:
    """Read the real quest index and fingerprint one unchanged PVF archive.

    The caller must compare this fingerprint with the server PVF before enabling
    the manifest; this function neither connects to the server nor changes PVF.
    """
    path = Path(pvf_path).resolve(strict=True)
    before = _signature(path)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if _signature(path) != before:
        raise RuntimeError("生成任务白名单期间 PVF 已变化，请重试")
    allowed: list[int] = []
    seen: set[int] = set()
    with PvfArchive(path) as archive:
        index = archive.parse_lst(_QUEST_INDEX)
        if not index:
            raise ValueError("PVF 缺少有效的 n_quest/quest.lst 索引")
        for quest_id, script_path in index:
            if type(quest_id) is not int or not 0 < quest_id <= 0x7FFFFFFF or quest_id in seen:
                raise ValueError("任务索引含重复或无效编号，不能生成白名单")
            seen.add(quest_id)
            relative = PurePosixPath(script_path)
            if (relative.is_absolute() or ".." in relative.parts
                    or not script_path.startswith("n_quest/") or relative.suffix.lower() != ".qst"):
                raise ValueError("任务索引包含未验证的脚本路径")
            raw = archive.read_file(script_path)
            if not raw or not _strict_script(archive, raw):
                continue
            sections = archive.parse_script_sections(raw)
            ok, _reason = classify_quest_sections(
                sections, lambda key: archive._first_ascii(sections, key),
            )
            if ok:
                allowed.append(quest_id)
    if _signature(path) != before:
        raise RuntimeError("生成任务白名单期间 PVF 已变化，请重试")
    return {
        "schema": 1,
        "pvf_sha256": digest.hexdigest(),
        "pvf_size": before[2],
        "allowed_quest_ids": sorted(allowed),
    }
