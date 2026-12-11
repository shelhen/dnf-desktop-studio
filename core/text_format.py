"""Pure text formatting for PVF descriptions; safe to import without Qt."""
from typing import Any, List


def format_explain_lines(raw: Any) -> List[str]:
    txt = str(raw or "").strip()
    if not txt:
        return []
    txt = txt.replace("\\r\\n", "\n").replace("\\n", "\n")
    txt = txt.replace("\r\n", "\n").replace("\r", "\n")
    txt = txt.replace("%%", "%").replace("+-", "-")
    out = []
    for line in txt.splitlines():
        for segment in (s.strip() for s in line.split("|") if s.strip()):
            if segment.startswith(("技能等级：", "技能强化：")):
                head, body = segment.split("：", 1)
                parts = [p.strip() for p in body.split(",") if p.strip()]
                if len(parts) > 1:
                    out.append(head + "：")
                    out.extend("  • " + p for p in parts)
                    continue
            out.append(segment)
    return out


def format_explain_plaintext(raw: Any) -> str:
    return "\n".join(format_explain_lines(raw))
