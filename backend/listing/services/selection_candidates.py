"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine


def load_candidates(
    engine: Engine,
    *,
    marketplace: str = "UK",
    limit: int = 50,
    exclude_asins_in: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """闸门1 通过的候选，统一字段 + source 标记。

    exclude_asins_in: 已进入下游某表的 ASIN 不再重复取（如 'selection_demand_persona'）。
    """
    rows: List[Dict[str, Any]] = []
    excl_sql = ""
    if exclude_asins_in:
        if not re.fullmatch(r"[A-Za-z0-9_]+", exclude_asins_in):
            raise ValueError("bad table name")
        excl_sql = f"AND p.asin NOT IN (SELECT asin FROM {exclude_asins_in} WHERE marketplace = :mk)"

    with engine.connect() as conn:
        
        
        
        mcp = conn.execute(text(f"""
            SELECT p.asin, p.title, p.price, p.units AS monthly_units, p.image_url,
                   p.node_label_path, p.listing_age_days, p.ratings, p.variations
            FROM ai_product_pool p
            WHERE p.marketplace = :mk AND p.status = 'candidate' AND p.grade = 'ok'
              AND (p.variations IS NULL OR p.variations <= 6)
              {excl_sql}
            ORDER BY p.units DESC
            LIMIT :lim
        """), {"mk": marketplace, "lim": limit}).mappings().all()
        for r in mcp:
            d = dict(r)
            d["source"] = "mcp_pool"
            rows.append(d)

        if len(rows) < limit:
            excl_sql2 = excl_sql.replace("p.asin", "s.asin")
            aba = conn.execute(text(f"""
                SELECT s.asin, s.title, s.price, s.monthly_sales AS monthly_units,
                       s.image_url, NULL AS node_label_path, s.listing_age_days,
                       s.num_ratings AS ratings, NULL AS variations
                FROM ai_sourcing_products s
                WHERE s.ai_review_decision != 'hold'
                  AND (s.margin_pass = 1 OR s.ai_review_decision = '')
                  AND s.monthly_sales >= 31 AND s.is_fba = 1
                  {excl_sql2}
                ORDER BY s.margin_pass DESC, s.monthly_sales DESC
                LIMIT :lim
            """), {"mk": marketplace, "lim": limit - len(rows)}).mappings().all()
            seen = {r["asin"] for r in rows}
            for r in aba:
                if r["asin"] in seen:
                    continue
                d = dict(r)
                d["source"] = "aba_weekly"
                rows.append(d)
    return rows


_PUHUO_TEAMS = ("演示业务组01", "演示业务组02", "演示业务组03", "演示业务组04", "演示业务组05", "PH")


_STOPWORDS = {"for", "with", "the", "and", "set", "kit", "pack", "uk", "large",
              "small", "mini", "new", "pcs", "premium", "gift", "party"}


def catalog_overlap(engine: Engine, keywords_en: List[str]) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    tokens: List[str] = []
    for phrase in keywords_en or []:
        for w in re.split(r"[^a-z0-9]+", str(phrase).lower()):
            if len(w) >= 3 and w not in _STOPWORDS and w not in tokens:
                tokens.append(w)
    terms = tokens[:6]
    if not terms:
        return {"status": "new", "evidence": []}
    min_hit = 2 if len(terms) <= 3 else 3

    def _like_clause(col: str) -> str:
        return " + ".join([f"(LOWER({col}) REGEXP :t{i})" for i in range(len(terms))])

    
    params: Dict[str, Any] = {f"t{i}": f"\\b{t}" for i, t in enumerate(terms)}
    evidence: List[str] = []
    with engine.connect() as conn:
        own = conn.execute(text(f"""
            SELECT s.shop_name, s.asin, s.item_name,
                   ({_like_clause('s.item_name')}) AS hits
            FROM puhuo_listing_grade_snapshot s
            JOIN (SELECT shop_name, MAX(snapshot_date) d
                  FROM puhuo_listing_grade_snapshot GROUP BY shop_name) m
              ON m.shop_name = s.shop_name AND m.d = s.snapshot_date
            WHERE s.shop_name LIKE '%-UK'
            HAVING hits >= :mh ORDER BY hits DESC LIMIT 3
        """), {**params, "mh": min_hit}).mappings().all()
        if own:
            for r in own:
                evidence.append(f"we_sell:{r['shop_name']}/{r['asin']}:{(r['item_name'] or '')[:60]}")
            return {"status": "we_sell_it", "evidence": evidence}

        pool = conn.execute(text(f"""
            SELECT asin, title, ({_like_clause('title')}) AS hits
            FROM ai_product_pool WHERE marketplace = 'UK'
            HAVING hits >= :mh ORDER BY hits DESC LIMIT 3
        """), {**params, "mh": min_hit}).mappings().all()
        if pool:
            for r in pool:
                evidence.append(f"in_pool:{r['asin']}:{(r['title'] or '')[:60]}")
            return {"status": "in_pool", "evidence": evidence}
    return {"status": "new", "evidence": []}
