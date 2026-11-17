
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from typing import Dict, List, Sequence, Tuple



_SKU_TOKEN = re.compile(r"\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{5,24}\b")


_NEGATIVE = re.compile(r"(不绑|不是变体|非变体|单独建|独立建|不做变体)")


def extract_skus(note: str, known: Sequence[str]) -> List[str]:
    """从一句备注里挑出**本批次真实存在**的源 SKU。大小写不敏感。"""
    if not note:
        return []
    idx = {str(k).strip().upper(): str(k).strip() for k in known if str(k or "").strip()}
    out, seen = [], set()
    for m in _SKU_TOKEN.finditer(str(note)):
        real = idx.get(m.group(0).upper())
        if real and real not in seen:
            seen.add(real)
            out.append(real)
    return out


class _Union:
    def __init__(self):
        self.p: Dict[str, str] = {}

    def find(self, a: str) -> str:
        self.p.setdefault(a, a)
        while self.p[a] != a:
            self.p[a] = self.p[self.p[a]]
            a = self.p[a]
        return a

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def parse(rows: Sequence) -> Tuple[Dict[int, str], List[str]]:
    """把各行的变体备注解析成 {excel_row: 变体族}。返回 (分组, 给运营看的说明/告警)。

    rows 里每个元素要有 .excel_row / .source_sku / .variation_note / .variation_group。
    """
    notes: List[str] = []
    known = [r.source_sku for r in rows if getattr(r, "source_sku", "")]
    by_sku = {r.source_sku: r for r in rows if getattr(r, "source_sku", "")}

    u = _Union()
    unknown_tokens: List[str] = []
    for r in rows:
        note = str(getattr(r, "variation_note", "") or "").strip()
        if not note:
            continue
        if _NEGATIVE.search(note):
            notes.append(f"第 {r.excel_row} 行备注写了「不绑/单独建」,这一行不做变体")
            continue
        mates = extract_skus(note, known)
        
        if r.source_sku:
            mates = [r.source_sku] + [m for m in mates if m != r.source_sku]
        if len(mates) < 2:
            
            raw = [m.group(0) for m in _SKU_TOKEN.finditer(note)]
            miss = [x for x in raw if x.upper() not in {k.upper() for k in known}]
            if miss:
                unknown_tokens.extend(miss)
                notes.append(f"★ 第 {r.excel_row} 行备注里的 {miss[:3]} 不在本表内,已忽略"
                             f"(只认这张表里真实存在的源 SKU,避免绑错)")
            continue
        for m in mates[1:]:
            u.union(mates[0], m)

    fam: Dict[str, List[str]] = {}
    for sku in known:
        if sku in u.p:
            fam.setdefault(u.find(sku), []).append(sku)
    fam = {k: v for k, v in fam.items() if len(v) > 1}

    out: Dict[int, str] = {}
    for i, (_root, members) in enumerate(sorted(fam.items(), key=lambda kv: kv[0]), 1):
        gid = f"VN{i}"
        kept = []
        for sku in members:
            r = by_sku.get(sku)
            if r is None:
                continue
            if str(getattr(r, "variation_group", "") or "").strip():
                continue                      
            out[r.excel_row] = gid
            kept.append(sku)
        if kept:
            notes.append(f"按备注绑成一组「{gid}」:{' + '.join(kept)}")
    return out, notes
