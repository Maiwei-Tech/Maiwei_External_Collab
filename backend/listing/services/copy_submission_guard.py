"""Creation-time copy checks. Report problems without changing operator text."""
from __future__ import annotations

import html
import re
from typing import Any


_CLOSING = "\"'”’»)]}）】」』"
_DANGLING_ENGLISH = {
    
    "a", "an", "the", "and", "or", "but", "because", "although",
}
_ENGLISH_CONTEXT = re.compile(r"\b(?:the|your|this|these|is|are|with|for|and|you)\b", re.I)


def _sentence_incomplete(value: str, language: str, *, bullet: bool = False) -> bool:
    
    text = html.unescape(re.sub(r"<[^>]*>", "", value)).strip()
    tail = text.rstrip(_CLOSING + " \t\r\n")
    if not tail:
        return False
    if tail.endswith(("...", "…", ",", ";", ":", "，", "；", "：", "-", "–", "—")):
        return True
    english = language.lower().startswith("en") if language else bool(_ENGLISH_CONTEXT.search(text))
    if english:
        words = re.findall(r"[A-Za-z]+", tail.rstrip(".!?。！？").rstrip(_CLOSING))
        if words and words[-1].lower() in _DANGLING_ENGLISH:
            return True
    if tail[-1] not in ".!?。！？":
        
        
        lines = html.unescape(re.sub(r"<[^>]*>", "\n", value)).strip().splitlines()
        labelled = bool(re.match(r"^[^:：\n]{1,60}[:：]\s*\S", lines[-1].strip()))
        return not (labelled or (bullet and len(text.split()) >= 8))
    return False


def check_copy_attributes(attributes: dict[str, Any]) -> list[dict[str, Any]]:
    """Check nonempty bullet/description values in an SP-API attributes object.

    Missing/empty values retain the existing required-field behavior. Title,
    highlights, offers and all other attributes are deliberately out of scope.
    """
    issues = []
    for name, limit, prefix, label in (
        ("bullet_point", 255, "BR_BULLET", "五点"),
        ("product_description", 2000, "BR_DESC", "详情"),
    ):
        supplied = attributes.get(name)
        values = supplied if isinstance(supplied, list) else [supplied]
        for index, item in enumerate(values):
            value = item.get("value") if isinstance(item, dict) else item
            if not isinstance(value, str) or not value.strip():
                continue
            language = str(item.get("language_tag") or "") if isinstance(item, dict) else ""
            path = f"{name}.{index}.value" if isinstance(supplied, list) else name
            field = f"第 {index + 1} 条五点" if name == "bullet_point" else label
            if len(value) > limit:
                issues.append({"code": prefix + "_LEN", "severity": "ERROR",
                    "message": f"{field}共 {len(value)} 字符，上限 {limit}；请运营精简为完整句子，系统不会自动截断。",
                    "attributeNames": [name], "fieldPath": path})
            if _sentence_incomplete(value, language, bullet=name == "bullet_point"):
                issues.append({"code": prefix + "_INCOMPLETE", "severity": "ERROR",
                    "message": f"{field}末句可能不完整；请运营修改为完整句子，不要只补标点。",
                    "attributeNames": [name], "fieldPath": path})
    return issues
