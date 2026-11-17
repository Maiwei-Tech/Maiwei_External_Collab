
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from collections import Counter
from typing import Dict, List, Optional, Set, Tuple

from sqlalchemy import text


MSKU_MAX = 40

PATTERN_MIN_SHARE = 0.6
PATTERN_MIN_SAMPLES = 8


class ShopNaming:
    """一家店的命名习惯。kind 决定怎么生成。"""

    def __init__(self, shop: str, kind: str, prefix: str = "", suffix: str = "",
                 width: int = 0, next_seq: int = 0, share: float = 0.0, samples: int = 0):
        self.shop = shop
        self.kind = kind            
        self.prefix = prefix
        self.suffix = suffix
        self.width = width
        self.next_seq = next_seq
        self.share = share
        self.samples = samples

    def describe(self) -> str:
        if self.kind == "seq":
            return (f"{self.prefix}{str(self.next_seq).zfill(self.width)} 型递增序号"
                    f"(历史 {self.samples} 条,占比 {self.share:.0%})")
        if self.kind == "prefix_suffix":
            mid = "<源SKU>"
            return (f"{self.prefix}{mid}{self.suffix}"
                    f"(历史 {self.samples} 条,占比 {self.share:.0%})")
        return "这家店没有稳定命名习惯,直接用源 SKU"


def learn_shop_naming(engine, shop: str) -> ShopNaming:
    """从该店已成功提交的卖家 SKU 里学习命名习惯。"""
    with engine.connect() as c:
        skus = [str(r[0]) for r in c.execute(text("""
            SELECT DISTINCT sku FROM amazon_listing_records
            WHERE shop_name = :s AND sku IS NOT NULL AND sku <> ''
        """), {"s": shop})]
    n = len(skus)
    if n < PATTERN_MIN_SAMPLES:
        return ShopNaming(shop, "source_sku", samples=n)

    
    seq = Counter()
    for s in skus:
        m = re.match(r"^(.*?)(\d{2,6})$", s)
        if m and m.group(1):
            seq[(m.group(1), len(m.group(2)))] += 1
    if seq:
        (pre, width), cnt = seq.most_common(1)[0]
        share = cnt / n
        if share >= PATTERN_MIN_SHARE:
            mx = 0
            for s in skus:
                m = re.match(rf"^{re.escape(pre)}(\d{{{width}}})$", s)
                if m:
                    mx = max(mx, int(m.group(1)))
            return ShopNaming(shop, "seq", prefix=pre, width=width,
                              next_seq=mx + 1, share=share, samples=n)

    
    pre = _majority_affix(skus, head=True)
    suf = _majority_affix(skus, head=False)
    if len(pre) >= 3 or len(suf) >= 2:
        hit = sum(1 for s in skus
                  if (not pre or s.upper().startswith(pre.upper()))
                  and (not suf or s.upper().endswith(suf.upper())))
        share = hit / n
        if share >= PATTERN_MIN_SHARE:
            return ShopNaming(shop, "prefix_suffix", prefix=pre, suffix=suf,
                              share=share, samples=n)

    return ShopNaming(shop, "source_sku", samples=n)


def _majority_affix(items: List[str], *, head: bool, max_len: int = 12) -> str:
    """See the collaboration README for environment and data scope."""
    if not items:
        return ""
    n = len(items)
    for L in range(max_len, 1, -1):
        cnt = Counter()
        for s in items:
            if len(s) > L:                     
                cnt[(s[:L] if head else s[-L:]).upper()] += 1
        if not cnt:
            continue
        cand, hit = cnt.most_common(1)[0]
        if hit / n >= PATTERN_MIN_SHARE:
            
            for s in items:
                part = s[:L] if head else s[-L:]
                if part.upper() == cand:
                    return part
            return cand
    return ""


def _sanitize(s: str) -> str:
    """Amazon SellerSKU 只接受安全字符;空格和中文一律剔除。"""
    t = re.sub(r"[^A-Za-z0-9._\-]", "", str(s or ""))
    return t[:MSKU_MAX]


def load_taken(engine, shop: str) -> Set[str]:
    """该店已占用的卖家 SKU(小写)。查重的第一道。"""
    with engine.connect() as c:
        return {str(r[0]).lower() for r in c.execute(text("""
            SELECT sku FROM amazon_listing_records
            WHERE shop_name = :s AND sku IS NOT NULL AND sku <> ''
        """), {"s": shop})}




_RAND_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_RAND_LEN = 10


def random_msku(rng=None) -> str:
    """See the collaboration README for environment and data scope."""
    import secrets
    r = rng or secrets
    return "".join(r.choice(_RAND_ALPHABET) for _ in range(_RAND_LEN))


def generate(naming: ShopNaming, source_sku: str, taken: Set[str]) -> Tuple[str, str]:
    """返回 (msku, 来源说明)。taken 会被就地更新,防同批次内撞名。"""
    base = ""
    if naming.kind == "seq":
        base = f"{naming.prefix}{str(naming.next_seq).zfill(naming.width)}"
        naming.next_seq += 1
        src = "generated"
    elif naming.kind == "prefix_suffix":
        core = source_sku
        
        if naming.prefix and core.upper().startswith(naming.prefix.upper()):
            core = core[len(naming.prefix):]
        if naming.suffix and core.upper().endswith(naming.suffix.upper()):
            core = core[:len(core) - len(naming.suffix)]
        budget = MSKU_MAX - len(naming.prefix) - len(naming.suffix)
        base = f"{naming.prefix}{core[:max(budget, 1)]}{naming.suffix}"
        src = "generated"
    else:
        
        
        
        
        
        
        
        
        base = random_msku()
        src = "random"

    
    
    if src == "random":
        base = _sanitize(base) or random_msku()
    else:
        base = _sanitize(base) or _sanitize(source_sku) or "SKU"
    cand, i = base, 1
    while cand.lower() in taken:
        i += 1
        tail = f"-{i}"
        cand = _sanitize(base[:MSKU_MAX - len(tail)] + tail)
        if i > 99:                       
            raise RuntimeError(f"MSKU「{base}」连撞 99 次,人工看一下 {naming.shop}")
    taken.add(cand.lower())
    return cand, src


def assign_for_rows(engine, rows: List[dict]) -> Dict[int, Tuple[str, str]]:
    """给一批行分配 MSKU。运营已填的原样保留(只查重不改写)。

    返回 {row_id: (msku, source)}。
    ★ 运营填了就绝不改写 —— 「禁止静默改写运营输入」。真撞名了报 error 让人处理,
      不能悄悄给人家改成 xxx-2。
    """
    out: Dict[int, Tuple[str, str]] = {}
    by_shop: Dict[str, List[dict]] = {}
    for r in rows:
        by_shop.setdefault(r.get("shop_name") or "", []).append(r)

    for shop, group in by_shop.items():
        if not shop:
            continue
        naming = learn_shop_naming(engine, shop)
        taken = load_taken(engine, shop)
        
        for r in group:
            if (r.get("msku") or "").strip():
                taken.add(r["msku"].strip().lower())
        for r in group:
            given = (r.get("msku") or "").strip()
            if given:
                out[r["id"]] = (given, "operator")
                continue
            out[r["id"]] = generate(naming, r.get("source_sku") or "", taken)
    return out
