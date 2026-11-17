"""Read-only FBA age evidence for the product diagnosis page.

The new fba_v2 fields are age buckets, not exact receipt batches. They may
qualify a current offer for the 151+ warning, but cannot open a clearance case
or establish a specific 120→150 retention date.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Tuple

from sqlalchemy import bindparam, text

from mwkj2_api.forced_clearance_rules import AgeBatch, decide


Offer = Tuple[str, str, str, str]  
_BINS = (
    ("inv_age_0_to_90_days", 0, 90),
    ("inv_age_91_to_120_days", 91, 120),
    ("inv_age_121_to_150_days", 121, 150),
    ("inv_age_151_to_180_days", 151, 180),
    ("inv_age_181_to_210_days", 181, 210),
    ("inv_age_211_to_240_days", 211, 240),
    ("inv_age_241_to_270_days", 241, 270),
    ("inv_age_271_to_300_days", 271, 300),
    ("inv_age_301_to_330_days", 301, 330),
    ("inv_age_331_to_365_days", 331, 365),
    ("inv_age_365_plus_days", 366, None),
)
_SPLITS = (
    ("inv_age_91_to_180_days", ("inv_age_91_to_120_days", "inv_age_121_to_150_days", "inv_age_151_to_180_days")),
    ("inv_age_181_to_270_days", ("inv_age_181_to_210_days", "inv_age_211_to_240_days", "inv_age_241_to_270_days")),
    ("inv_age_271_to_330_days", ("inv_age_271_to_300_days", "inv_age_301_to_330_days")),
)
_MAX_ASINS = 10000
_MAX_ROWS = 30000
_CHUNK = 200


def _integer(value: Any) -> int | None:
    try:
        parsed = int(value)
        if value is None or parsed < 0 or float(value) != parsed:
            return None
        return parsed
    except (TypeError, ValueError, OverflowError):
        return None


def _pool_decision(row: Mapping[str, Any], *, sales_30d: int, now: datetime):
    quantity = _integer(row.get("afn_fulfillable_quantity"))
    if quantity is None:
        return None, "FBA 可售量缺失或无效"
    if str(row.get("age_split_method") or "") not in ("无需拆分", "校准拆分"):
        return None, "库龄拆分方法未完成校准"
    counts = {name: _integer(row.get(name)) for name, _, _ in _BINS}
    if any(value is None for value in counts.values()):
        return None, "细分库龄数量缺失或无效"
    for parent, children in _SPLITS:
        parent_count = _integer(row.get(parent))
        if parent_count is None or parent_count != sum(counts[name] for name in children):
            return None, "细分库龄与原分档数量不一致"
    if sum(counts.values()) != quantity:
        return None, "库龄分档合计与 FBA 可售量不一致"
    if not row.get("ownership_verified"):
        return None, "库存池跨店共享或归属不唯一"
    pool_id = str(row.get("id") or "")
    source_at = row.get("sync_time")
    batches = [AgeBatch(pool_id, name, lo, hi, count)
               for name, lo, hi in _BINS for count in (counts[name],) if count]
    decision = decide(batches, pool_id=pool_id, total_fulfillable=quantity,
                      sales_30d=sales_30d, source_at=source_at, now=now,
                      ownership_verified=bool(row.get("ownership_verified")))
    return ((decision, "") if decision.data_status == "ready" else
            (None, "库存同步时间过期或库龄跨越判定边界"))


def summarize_offer_age(rows: Iterable[Mapping[str, Any]], *, sales_30d: int,
                        now: datetime) -> Dict[str, Any]:
    source_rows = list(rows)
    if not source_rows:
        return {"status": "missing", "reason": "fba_v2 未匹配到当前店铺与 Seller SKU"}
    pool_keys = [(str(r.get("seller_group_name") or ""), str(r.get("asin") or ""),
                  str(r.get("seller_sku") or ""), str(r.get("fnsku") or ""),
                  str(r.get("name") or "")) for r in source_rows]
    if any(not all(key) for key in pool_keys) or len(set(pool_keys)) != len(pool_keys):
        return {"status": "unknown", "reason": "库存池标识缺失或重复"}
    outcomes = [_pool_decision(row, sales_30d=sales_30d, now=now) for row in source_rows]
    if any(decision is None for decision, _ in outcomes):
        reasons = list(dict.fromkeys(reason for decision, reason in outcomes if decision is None))
        return {"status": "unknown", "reason": "；".join(reasons)}
    decisions = [decision for decision, _ in outcomes]
    quantity = sum(_integer(r["afn_fulfillable_quantity"]) for r in source_rows)
    aged90 = sum(d.aged_over_90 or 0 for d in decisions)
    aged120 = sum(d.aged_over_120 or 0 for d in decisions)
    aged150 = sum(d.aged_over_150 or 0 for d in decisions)
    mandatory = sum(d.mandatory_qty or 0 for d in decisions)
    return {
        "status": "ready", "source": "fba_v2", "fulfillable": quantity,
        "agedOver90": aged90, "agedOver120": aged120,
        "agedOver150": aged150, "mandatoryQty": mandatory,
        "turnoverDays": (round(quantity * 30 / sales_30d, 1)
                         if sales_30d > 0 else None),
        "action": "强制清仓" if mandatory else None,
        "reason": ("存在库龄超过150天的可售库存" if mandatory else
                   "真实库龄已核验，尚未达到强制清仓界限"),
        "retentionDeadline": None,  
        "sourceAt": min(r["sync_time"] for r in source_rows).isoformat(),
    }


def fetch_age_rows_for_offers(conn: Any, offers: Iterable[Offer]) -> Dict[Offer, List[dict]]:
    """Read only rows for caller-authorized offers. No raw pool is exposed here."""
    targets = {(str(sid).strip(), str(asin).strip().upper(),
                str(sku).strip().lower(), str(shop).strip())
               for sid, asin, sku, shop in offers}
    if any(not all(target) for target in targets):
        raise ValueError("invalid offer scope")
    asins = sorted({target[1] for target in targets})
    if len(asins) > _MAX_ASINS:
        raise ValueError("offer scope too broad")
    lookup: Dict[Tuple[str, str], List[Offer]] = {}
    for target in targets:
        lookup.setdefault((target[1], target[2]), []).append(target)
    result: Dict[Offer, List[dict]] = {target: [] for target in targets}
    columns = ("id, seller_group_name, asin, seller_sku, fnsku, name, "
               "afn_fulfillable_quantity, sync_time, age_split_method, "
               + ", ".join(name for name, _, _ in _BINS) + ", "
               + ", ".join(parent for parent, _ in _SPLITS))
    query = text("SELECT " + columns + " FROM fba_v2 WHERE asin IN :asins LIMIT 10001")
    query = query.bindparams(bindparam("asins", expanding=True))
    seen = 0
    for offset in range(0, len(asins), _CHUNK):
        selected = conn.execute(query, {"asins": asins[offset:offset + _CHUNK]}).mappings().all()
        seen += len(selected)
        if len(selected) > 10000 or seen > _MAX_ROWS:
            raise ValueError("fba_v2 age row limit exceeded")
        for raw in selected:
            row = dict(raw)
            key = (str(row.get("asin") or "").strip().upper(),
                   str(row.get("seller_sku") or "").strip().lower())
            shops = {part.strip() for part in str(row.get("seller_group_name") or "").split(",") if part.strip()}
            matches = [offer for offer in lookup.get(key, ()) if offer[3] in shops]
            for offer in matches:
                item = dict(row)
                item["ownership_verified"] = len(shops) == 1 and len(matches) == 1
                result[offer].append(item)
    return result
