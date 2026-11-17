
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple


TRANSPORT_LABELS = {
    "air": "空运",
    "sea": "海运",
    "land": "陆运",
    "rail": "铁路",
}
TRANSPORT_ORDER = ["air", "sea", "land", "rail"]


_TOKEN_TO_BUCKET = {
    "空派": "air",
    "空运": "air",
    "海派": "sea",
    "海运": "sea",
    "卡航": "land",
    "陆运": "land",
    "铁路": "rail",
    "班列": "rail",
}


_SUSPENDED = re.compile(r"停发|停运|暂停|已停|停止")


def _tokens_in(text: str) -> list:
    """按 token 长度倒序找,返回命中的 bucket 列表(保留顺序、去重)。"""
    s = str(text or "")
    hits = []
    for tok in sorted(_TOKEN_TO_BUCKET, key=len, reverse=True):
        if tok in s:
            b = _TOKEN_TO_BUCKET[tok]
            if b not in hits:
                hits.append(b)
    return hits


def is_suspended(*texts: Any) -> bool:
    """任何一处写了停发就算停发 —— 宁可漏推一个,不可推一个发不出去的。"""
    return any(_SUSPENDED.search(str(t or "")) for t in texts)


def normalize(channel: Any = None, priority_mode: Any = None,
              *extra: Any) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    for src, text in (("channel", channel), ("priority", priority_mode)):
        hits = _tokens_in(text)
        if hits:
            return {
                "transport": hits[0],
                "transport_label": TRANSPORT_LABELS[hits[0]],
                "source": src,
                "ambiguous": len(hits) > 1,
                "suspended": is_suspended(channel, priority_mode, *extra),
            }
    for text in extra:
        hits = _tokens_in(text)
        if hits:
            return {
                "transport": hits[0],
                "transport_label": TRANSPORT_LABELS[hits[0]],
                "source": "other",
                "ambiguous": len(hits) > 1,
                "suspended": is_suspended(channel, priority_mode, *extra),
            }
    
    return {"transport": None, "transport_label": None, "source": None,
            "ambiguous": False,
            "suspended": is_suspended(channel, priority_mode, *extra)}


def available_transports(rows) -> Dict[str, int]:
    """一批渠道里各类方式各有几条 —— 前端据此**只显示这个国家真有的方式**。

    澳洲/加拿大没有陆运和铁路(地理决定),把四个按钮都点亮、点进去空结果,
    是在让运营替我们试错。
    """
    out = {k: 0 for k in TRANSPORT_ORDER}
    unknown = 0
    for r in rows or []:
        t = r.get("transport") if isinstance(r, dict) else None
        if t in out:
            out[t] += 1
        else:
            unknown += 1
    if unknown:
        out["unknown"] = unknown
    return out
