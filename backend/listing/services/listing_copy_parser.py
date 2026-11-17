"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

SECTION_ALIASES = {
    "seoTitle": ["seo title", "title", "amazon title", "listing title", "product title"],
    "bullets": [
        "bullet points", "bullets", "key features", "five points", "five point",
        "5 points", "five bullet points", "5 bullet points", "bullet point",
    ],
    "longDescription": ["long description", "description", "product description", "detailed description"],
    "packageIncludes": [
        "package includes", "package include", "what's in the box", "in the box",
        "包装清单", "package contents",
    ],
    "warmTips": ["warm tips", "tips", "warm tip", "note", "notes", "warning", "注意", "温馨提示"],
    "keySellingPoints": ["key selling points", "selling points", "main features", "highlights"],
    "usageScenarios": ["usage scenarios", "use cases", "scenarios", "applications"],
    "metaDescription": ["meta description", "meta", "summary"],
    "seoKeywords": ["seo keyword list", "seo keywords", "keywords", "keyword list", "tags"],
    "searchTerms": ["search terms", "backend keywords", "backend search terms"],
}

TAGGED_BLOCKS = {
    "TITLE": "seoTitle",
    "HIGHLIGHTS": "highlights",  
    "BULLETS": "bullets",
    "DESCRIPTION": "longDescription",
    "SEARCH_TERMS": "searchTerms",
}

_BULLET_PREFIX_RE = re.compile(
    r"^[\U0001F300-\U0001FAFF☀-➿*•·●○◆■★☆※♦]|^[【\[]|^\d+[.、)）]",
    re.UNICODE,
)


def _normalize_header(header: str) -> str:
    return re.sub(r"[:：]+\s*$", "", str(header or "")) \
        .translate(str.maketrans("", "", "【】[]")) \
        .strip().lower()


def _strip_header_decoration(line: str) -> str:
    s = str(line or "")
    s = re.sub(r"^\s*#+\s*", "", s)
    s = re.sub(r"^\s*>+\s*", "", s)
    s = re.sub(r"^\s*-{3,}\s*$", "", s)
    s = re.sub(r"^\s*\*+\s*", "", s)
    s = re.sub(r"\s*\*+\s*$", "", s)
    s = s.replace("*", "")
    
    s = re.sub(
        r"^[\U0001F000-\U0001FFFF☀-➿︀-️‍⌀-⏿\s]+",
        "", s,
    )
    s = re.sub(
        r"[\U0001F000-\U0001FFFF☀-➿︀-️‍\s]+$", "", s
    )
    s = re.sub(r"[:：]+\s*$", "", s)
    return s.strip()


def _build_alias_index() -> List[Dict[str, str]]:
    lst: List[Dict[str, str]] = []
    for key, aliases in SECTION_ALIASES.items():
        for a in aliases:
            lst.append({"alias": a.lower(), "key": key})
    lst.sort(key=lambda x: -len(x["alias"]))
    return lst


_ALIAS_INDEX = _build_alias_index()


def _detect_section_header(line: str) -> Optional[Dict[str, Any]]:
    trimmed = str(line or "").strip()
    if not trimmed or len(trimmed) > 80:
        return None
    if re.search(r"[.?!。?!]\s*$", trimmed) and not re.search(r"[:：]\s*$", trimmed):
        return None
    cleaned = _strip_header_decoration(trimmed).lower()
    if not cleaned or len(cleaned) > 60:
        return None
    for a in _ALIAS_INDEX:
        if a["alias"] == cleaned:
            return {"header": trimmed, "key": a["key"], "cleaned": cleaned}
    return None


def _split_list_lines(text: str) -> List[str]:
    if not text:
        return []
    return [ln.strip() for ln in re.split(r"\r?\n+", text) if ln.strip()]


def _is_bullet_line(line: str) -> bool:
    return bool(_BULLET_PREFIX_RE.search(line))


def _clean_bullet_text(text: str) -> str:
    s = str(text or "").strip()
    s = re.sub(r"^\s*(?:\d+[.、)）]|[-*•·●○◆■★☆※♦]+)\s*", "", s)
    s = re.sub(
        r"^[\U0001F000-\U0001FFFF☀-➿︀-️‍\s]+",
        "",
        s,
    )
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    s = re.sub(r"^\s*-{2,}\s*", "", s)
    return s.strip()


def _extract_tagged_blocks(text: str) -> Dict[str, Any]:
    blocks: Dict[str, str] = {}
    text_without_blocks = text

    for tag, key in TAGGED_BLOCKS.items():
        m = re.search(
            rf"\[{tag}_START\]\s*([\s\S]*?)\s*\[{tag}_END\]",
            text,
            re.IGNORECASE,
        )
        if not m:
            continue
        blocks[key] = m.group(1).strip()
        text_without_blocks = text_without_blocks.replace(m.group(0), "")

    return {"blocks": blocks, "textWithoutBlocks": text_without_blocks}


def _apply_tagged_blocks(result: Dict[str, Any], blocks: Dict[str, str]) -> None:
    if not blocks:
        return

    result["isStructured"] = True
    for key, content in blocks.items():
        if not content:
            continue
        result["sections"][key] = content
        if key == "seoTitle":
            result[key] = re.sub(r"\s+", " ", content).strip()
        elif key == "bullets":
            list_lines = _split_list_lines(content)
            picked = (list_lines if list_lines else [content])[:10]
            result[key] = [_clean_bullet_text(b) for b in picked if _clean_bullet_text(b)]
        else:
            result[key] = content


_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*", re.S)
_MD_BOLD2_RE = re.compile(r"__(.+?)__", re.S)
_MD_HEADER_RE = re.compile(r"(?m)^[ \t]{0,3}#{1,6}[ \t]*")


def strip_markdown(s: Optional[str]) -> str:
    """See the collaboration README for environment and data scope."""
    if not s:
        return s or ""
    s = _MD_BOLD_RE.sub(r"\1", s)
    s = _MD_BOLD2_RE.sub(r"\1", s)
    s = s.replace("**", "")           
    s = _MD_HEADER_RE.sub("", s)      
    return s.strip()


def parse_listing_copy(text: Optional[str]) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    if not text or not isinstance(text, str):
        return None

    result: Dict[str, Any] = {
        "isStructured": False,
        "seoTitle": "",
        "highlights": "",
        "bullets": [],
        "longDescription": "",
        "packageIncludes": [],
        "warmTips": [],
        "keySellingPoints": [],
        "usageScenarios": [],
        "metaDescription": "",
        "seoKeywords": "",
        "searchTerms": "",
        "preamble": "",
        "sections": {},
        "unknownSections": [],
        "raw": text,
    }

    tagged = _extract_tagged_blocks(text)
    _apply_tagged_blocks(result, tagged["blocks"])

    text_without_blocks = tagged["textWithoutBlocks"]
    lines = re.split(r"\r?\n", text_without_blocks)

    segments: List[Dict[str, Any]] = []
    for i, ln in enumerate(lines):
        det = _detect_section_header(ln)
        if det:
            segments.append({**det, "lineIndex": i})

    if not segments:
        if not result["isStructured"]:
            trimmed = text.strip()
            if trimmed and "\n" not in trimmed and len(trimmed) <= 250:
                result["seoTitle"] = trimmed
            else:
                result["longDescription"] = trimmed
        return result

    result["isStructured"] = True
    preamble_lines = [ln.strip() for ln in lines[: segments[0]["lineIndex"]] if ln.strip()]
    if preamble_lines:
        result["preamble"] = "\n".join(preamble_lines)

    for i, seg in enumerate(segments):
        end = segments[i + 1]["lineIndex"] if (i + 1) < len(segments) else len(lines)
        content = "\n".join(lines[seg["lineIndex"] + 1 : end]).strip()
        if not content:
            continue
        result["sections"][seg["header"]] = content

        key = seg["key"]
        if key == "bullets":
            list_lines = _split_list_lines(content)
            bullets = [ln for ln in list_lines if _is_bullet_line(ln)]
            picked = (bullets if bullets else list_lines)[:10]
            result["bullets"] = [_clean_bullet_text(b) for b in picked if _clean_bullet_text(b)]
        elif key in ("packageIncludes", "warmTips", "keySellingPoints", "usageScenarios"):
            result[key] = _split_list_lines(content)
        else:
            result[key] = content

    if not result["longDescription"] and result["preamble"]:
        result["longDescription"] = result["preamble"]

    
    result["longDescription"] = strip_markdown(result.get("longDescription"))
    result["seoTitle"] = strip_markdown(result.get("seoTitle"))
    result["highlights"] = strip_markdown(result.get("highlights"))
    if isinstance(result.get("bullets"), list):
        result["bullets"] = [strip_markdown(b) for b in result["bullets"] if strip_markdown(b)]

    return result


def build_amazon_description(parsed: Optional[Dict[str, Any]]) -> str:
    """parsed → 单串 description (合并 longDescription + packageIncludes + warmTips)"""
    if not parsed:
        return ""
    if not parsed.get("isStructured"):
        return parsed.get("raw") or ""
    parts: List[str] = []
    if parsed.get("longDescription"):
        parts.append(parsed["longDescription"])
    if parsed.get("packageIncludes"):
        parts.append("Package Includes:\n" + "\n".join(parsed["packageIncludes"]))
    if parsed.get("warmTips"):
        parts.append("Warm Tips:\n" + "\n".join(parsed["warmTips"]))
    return "\n\n".join(parts)
