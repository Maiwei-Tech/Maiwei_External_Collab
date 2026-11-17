
"""把散在各处的「改前改后」收进 plc_change_log。

三个源,按质量排:
  ① ad_adjustment_log      37,935 行,before/after **100% 完整**,还带调整理由 —— 直接映射
  ② listing_copy_versions  17,128 个版本,**相邻版本 diff 就是文案的改前改后**
  ③ listing_product_events 13.6 万条,只有少数几类 JSON 里真带旧值(ARTWORK_ASSIGN 等)

★ 幂等:靠 uk_plc_cl (src_table, src_id, field) 唯一键 + INSERT IGNORE,
  重复跑不会灌重复数据 —— 回填脚本一定会被跑很多次,不幂等就是灾难。

★ 只记**真的变了**的字段。文案比较前先归一化空白,否则换行差异会灌出一堆假 diff。

★ 扒不出旧值的事件**不硬凑**:宁可 plc_change_log 里没有,也不要编一个
  「改前 = 空」出来 —— 那会让人以为原来就是空的。
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text

_WS = re.compile(r"\s+")
MAX_VAL = 4000          


def _norm(v: Any) -> Optional[str]:
    """归一化用于**比较**:压空白、去首尾。None 和空串区别保留。"""
    if v is None:
        return None
    s = _WS.sub(" ", str(v)).strip()
    return s


def _clip(v: Any) -> Optional[str]:
    if v is None:
        return None
    s = str(v)
    return s[:MAX_VAL] + ("…" if len(s) > MAX_VAL else "")


_INSERT = text("""
INSERT IGNORE INTO plc_change_log
  (sku, domain, field, before_value, after_value, actor_uid, actor_name,
   source, reason, src_table, src_id, occurred_at)
VALUES
  (:sku, :domain, :field, :before, :after, :actor_uid, :actor_name,
   :source, :reason, :src_table, :src_id, :at)
""")


def _write(engine, rows: List[Dict[str, Any]], *, chunk: int = 500) -> int:
    n = 0
    for i in range(0, len(rows), chunk):
        with engine.begin() as conn:
            res = conn.execute(_INSERT, rows[i:i + chunk])
            n += res.rowcount or 0
    return n












_MSKU_MAP = """
    (SELECT seller_sku, MIN(local_sku) AS local_sku FROM listing
     WHERE local_sku IS NOT NULL AND TRIM(local_sku) <> '' GROUP BY seller_sku)
"""

_UNIQ = """
    (SELECT {col} AS gid, MIN(sku) AS msku FROM sp_report_daily
     WHERE TRIM(COALESCE({col}, '')) <> '' AND TRIM(COALESCE(sku, '')) <> ''
     GROUP BY {col} HAVING COUNT(DISTINCT sku) = 1)
"""
_AD_SQL = f"""
SELECT a.id,
       COALESCE(ls.local_sku, lg.local_sku, lc.local_sku) AS sku,
       a.entity_level, a.action, a.before_value, a.after_value, a.reason,
       a.change_date,
       CASE WHEN ls.local_sku IS NOT NULL THEN 'sku'
            WHEN lg.local_sku IS NOT NULL THEN 'ad_group'
            ELSE 'campaign' END AS via
FROM ad_adjustment_log a
LEFT JOIN {_MSKU_MAP} ls ON ls.seller_sku = a.sku COLLATE utf8mb4_0900_ai_ci
LEFT JOIN {_UNIQ.format(col='ad_group_id')} ug ON ug.gid = a.ad_group_id
LEFT JOIN {_MSKU_MAP} lg ON lg.seller_sku = ug.msku COLLATE utf8mb4_0900_ai_ci
LEFT JOIN {_UNIQ.format(col='campaign_id')} uc ON uc.gid = a.campaign_id
LEFT JOIN {_MSKU_MAP} lc ON lc.seller_sku = uc.msku COLLATE utf8mb4_0900_ai_ci
WHERE a.before_value IS NOT NULL AND a.after_value IS NOT NULL
  AND a.before_value <> a.after_value
  AND COALESCE(ls.local_sku, lg.local_sku, lc.local_sku) IS NOT NULL
"""


def backfill_ad_log(engine) -> Dict[str, Any]:
    with engine.connect() as conn:
        src = conn.execute(text(_AD_SQL)).mappings().all()
    
    
    VIA = {"sku": "", "ad_group": "(按广告组唯一归属推定)", "campaign": "(按活动唯一归属推定)"}
    rows = [{
        "sku": r["sku"], "domain": "ad",
        "field": f"{r['entity_level'] or 'ad'}.{r['action'] or 'change'}",
        "before": _clip(r["before_value"]), "after": _clip(r["after_value"]),
        "actor_uid": None, "actor_name": None,        
        "source": "ad_ops",
        "reason": _clip(((r["reason"] or "") + " " + VIA.get(r["via"], "")).strip()),
        "src_table": "ad_adjustment_log", "src_id": str(r["id"]),
        "at": r["change_date"],
    } for r in src]
    by_via: Dict[str, int] = {}
    for r in src:
        by_via[r["via"]] = by_via.get(r["via"], 0) + 1
    return {"scanned": len(src), "written": _write(engine, rows), "byVia": by_via}



_COPY_FIELDS = [("title", "标题"), ("bullets", "五点"), ("description", "描述"),
                ("search_terms", "搜索词"), ("item_highlights", "商品亮点")]


def backfill_copy_versions(engine) -> Dict[str, Any]:
    cols = [c for c, _ in _COPY_FIELDS]
    
    with engine.connect() as conn:
        have = {r[0] for r in conn.execute(text("SHOW COLUMNS FROM listing_copy_versions")).all()}
        use = [c for c in cols if c in have]
        src = conn.execute(text(
            f"SELECT sku, version_no, source_type, created_by, created_at, "
            f"{', '.join(use)} FROM listing_copy_versions "
            f"ORDER BY sku, version_no, id"
        )).mappings().all()

    labels = dict(_COPY_FIELDS)
    rows: List[Dict[str, Any]] = []
    prev_sku: Optional[str] = None
    prev: Optional[Dict[str, Any]] = None
    for r in src:
        if r["sku"] != prev_sku:
            prev_sku, prev = r["sku"], r
            continue                       
        for col in use:
            b, a = _norm(prev.get(col)), _norm(r.get(col))
            if b == a:
                continue                   
            rows.append({
                "sku": r["sku"], "domain": "copy", "field": labels.get(col, col),
                "before": _clip(prev.get(col)), "after": _clip(r.get(col)),
                "actor_uid": None, "actor_name": r.get("created_by"),
                "source": str(r.get("source_type") or "copy"),
                "reason": f"v{prev['version_no']} → v{r['version_no']}",
                "src_table": "listing_copy_versions",
                "src_id": f"{r['sku']}:{r['version_no']}",
                "at": r.get("created_at"),
            })
        prev = r
    return {"scanned": len(src), "written": _write(engine, rows)}





_EVENT_RULES: Dict[str, List[Tuple[str, str, str, str]]] = {
    
    "ARTWORK_ASSIGN":        [("美工", "old_designer", "new_designer", "artwork")],
    "ARTWORK_REVISION":      [("套数", "prevSets", "newSets", "artwork")],
    "ARTWORK_ASSIGN_REVERT": [("美工", "prevTaskDesigner", "", "artwork")],
    "ARTWORK_RETURNED":      [("美工", "previous_designer", "", "artwork")],
}


def backfill_events(engine) -> Dict[str, Any]:
    kinds = list(_EVENT_RULES)
    with engine.connect() as conn:
        src = conn.execute(text(
            "SELECT id, sku, event_type, CAST(event_detail AS CHAR) d, actor, actor_uid, "
            "occurred_at FROM listing_product_events "
            "WHERE event_type IN :k AND event_detail IS NOT NULL"
        ).bindparams(__import__("sqlalchemy").bindparam("k", expanding=True)),
            {"k": kinds}).mappings().all()

    rows: List[Dict[str, Any]] = []
    for r in src:
        try:
            o = json.loads(r["d"]) if r["d"] else {}
        except Exception:                                       # noqa: BLE001
            continue
        if not isinstance(o, dict):
            continue
        for field, bkey, akey, domain in _EVENT_RULES[r["event_type"]]:
            b = o.get(bkey)
            a = o.get(akey) if akey else (o.get("designer") or None)
            if b in (None, "") and a in (None, ""):
                continue
            if _norm(b) == _norm(a):
                continue
            rows.append({
                "sku": r["sku"], "domain": domain, "field": field,
                "before": _clip(b), "after": _clip(a),
                "actor_uid": r["actor_uid"],
                "actor_name": o.get("operator") or r["actor"],
                "source": str(o.get("source") or "event"),
                "reason": _clip(o.get("reason")),
                "src_table": "listing_product_events", "src_id": str(r["id"]),
                "at": r["occurred_at"],
            })
    return {"scanned": len(src), "written": _write(engine, rows)}


def backfill_all(engine) -> Dict[str, Any]:
    return {
        "ad": backfill_ad_log(engine),
        "copy": backfill_copy_versions(engine),
        "events": backfill_events(engine),
    }


def summary(engine) -> Dict[str, Any]:
    with engine.connect() as conn:
        by_domain = [dict(r) for r in conn.execute(text(
            "SELECT domain, COUNT(*) n, COUNT(DISTINCT sku) skus, "
            "SUM(actor_uid IS NOT NULL) with_uid, "
            "SUM(actor_name IS NOT NULL) with_name, "
            "MIN(occurred_at) lo, MAX(occurred_at) hi "
            "FROM plc_change_log GROUP BY domain ORDER BY n DESC"
        )).mappings()]
        total = conn.execute(text("SELECT COUNT(*) FROM plc_change_log")).scalar()
    return {"total": int(total or 0), "byDomain": by_domain}
