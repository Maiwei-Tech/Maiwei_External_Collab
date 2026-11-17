"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
from collections import defaultdict
from typing import Any, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from listing.constants import (
    ATTR_VALUE_STATS_TABLE as VT,
    ATTR_PT_STATS_TABLE as PT,
    LISTING_RECORDS_TABLE as REC,
)


MAX_HINT_VALUE_LEN = 80
SAMPLE_KEY = "__sample__"


_SKIP_ATTRS = {
    "item_name", "product_description", "bullet_point", "generic_keyword",
    "purchasable_offer", "fulfillment_availability", "item_package_dimensions",
    "item_package_weight", "item_dimensions", "main_product_image_locator",
    "list_price", "merchant_suggested_asin", "externally_assigned_product_identifier",
    "recommended_browse_nodes", "supplier_declared_dg_hz_regulation",
    "package_contains_sku", "model_number", "part_number",
}


def ensure_attr_stats_schema(engine: Engine) -> None:
    """幂等建两张统计表。"""
    
    
    ddl_values = f"""
        CREATE TABLE IF NOT EXISTS {VT} (
            id BIGINT AUTO_INCREMENT PRIMARY KEY,
            marketplace_id VARCHAR(32) NOT NULL,
            product_type VARCHAR(64) NOT NULL,
            attribute VARCHAR(128) NOT NULL,
            value_norm VARCHAR(255) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
            freq INT NOT NULL DEFAULT 0,
            last_seen DATETIME NULL,
            UNIQUE KEY uq_attr_value (marketplace_id, product_type, attribute, value_norm),
            KEY idx_attr_lookup (marketplace_id, product_type, attribute)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """
    ddl_pt = f"""
        CREATE TABLE IF NOT EXISTS {PT} (
            id BIGINT AUTO_INCREMENT PRIMARY KEY,
            marketplace_id VARCHAR(32) NOT NULL,
            product_type VARCHAR(64) NOT NULL,
            attribute VARCHAR(128) NOT NULL,
            present_count INT NOT NULL DEFAULT 0,
            UNIQUE KEY uq_attr_present (marketplace_id, product_type, attribute),
            KEY idx_present_lookup (marketplace_id, product_type)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """
    with engine.begin() as conn:
        conn.execute(text(ddl_values))
        conn.execute(text(ddl_pt))


def _scalar_value(item: Any) -> Optional[str]:
    """从一个 attribute value 元素里抽"短标量值";抽不到返 None(跳过)。"""
    if isinstance(item, dict):
        v = item.get("value")
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (int, float)):
            return str(v)
        if isinstance(v, str):
            s = v.strip()
            if s and len(s) <= MAX_HINT_VALUE_LEN:
                return s
        return None
    if isinstance(item, (int, float, bool)):
        return str(item).lower() if isinstance(item, bool) else str(item)
    if isinstance(item, str):
        s = item.strip()
        if s and len(s) <= MAX_HINT_VALUE_LEN:
            return s
    return None



_META_SUBKEYS = {"marketplace_id", "language_tag"}


def _nested_scalars(item: Any) -> list:
    """See the collaboration README for environment and data scope."""
    if not isinstance(item, dict):
        return []
    out = []
    for k, v in item.items():
        if k in _META_SUBKEYS:
            continue
        sv = _scalar_value(v) if isinstance(v, dict) else _scalar_value(v)
        if sv is not None and len(sv) <= MAX_HINT_VALUE_LEN:
            out.append((str(k), sv))
    return out


def rebuild_stats(engine: Engine, limit_rows: int = 100000) -> Dict[str, Any]:
    """全量重算:扫 amazon_listing_records 的 attributes_json,重建两张统计表。

    行数不大(纯自建缓存,可随时重建),用 Python 聚合 + 批量 REPLACE 简单可靠。
    """
    ensure_attr_stats_schema(engine)

    
    value_freq: Dict[tuple, int] = defaultdict(int)
    value_seen: Dict[tuple, Any] = {}
    present: Dict[tuple, int] = defaultdict(int)      
    sample: Dict[tuple, int] = defaultdict(int)       

    sql = text(
        f"SELECT marketplace_id, product_type, attributes_json, updated_at "
        f"FROM {REC} WHERE attributes_json IS NOT NULL AND CHAR_LENGTH(attributes_json) > 2 "
        f"LIMIT :lim"
    )
    scanned = 0
    with engine.connect() as conn:
        for row in conn.execute(sql, {"lim": int(limit_rows)}).mappings():
            mp = (row.get("marketplace_id") or "").strip()
            pt = (row.get("product_type") or "").strip()
            if not mp or not pt:
                continue
            try:
                attrs = json.loads(row.get("attributes_json") or "{}")
            except Exception:
                continue
            if not isinstance(attrs, dict):
                continue
            scanned += 1
            sample[(mp, pt)] += 1
            seen_at = row.get("updated_at")
            for attr, vals in attrs.items():
                if not isinstance(vals, list) or not vals:
                    continue
                
                
                
                for item in vals:
                    for sub, sv in _nested_scalars(item):
                        skey = (mp, pt, f"{attr}.{sub}"[:128], sv[:255])
                        value_freq[skey] += 1
                        value_seen[skey] = seen_at
                if attr in _SKIP_ATTRS:
                    continue
                got_scalar = False
                for item in vals:
                    sv = _scalar_value(item)
                    if sv is None:
                        continue
                    got_scalar = True
                    key = (mp, pt, attr, sv[:255])
                    value_freq[key] += 1
                    value_seen[key] = seen_at
                if got_scalar:
                    present[(mp, pt, attr)] += 1

    
    with engine.begin() as conn:
        conn.execute(text(f"DELETE FROM {VT}"))
        conn.execute(text(f"DELETE FROM {PT}"))
        if value_freq:
            conn.execute(
                text(f"INSERT INTO {VT} (marketplace_id, product_type, attribute, value_norm, freq, last_seen) "
                     f"VALUES (:mp, :pt, :attr, :val, :freq, :seen)"),
                [{"mp": k[0], "pt": k[1], "attr": k[2], "val": k[3],
                  "freq": v, "seen": value_seen.get(k)} for k, v in value_freq.items()],
            )
        rows_pt = [{"mp": k[0], "pt": k[1], "attr": k[2], "cnt": v} for k, v in present.items()]
        rows_pt += [{"mp": k[0], "pt": k[1], "attr": SAMPLE_KEY, "cnt": v} for k, v in sample.items()]
        if rows_pt:
            conn.execute(
                text(f"INSERT INTO {PT} (marketplace_id, product_type, attribute, present_count) "
                     f"VALUES (:mp, :pt, :attr, :cnt)"),
                rows_pt,
            )
    return {
        "scanned": scanned,
        "attrValueRows": len(value_freq),
        "ptAttrRows": len(present),
        "ptCombos": len(sample),
    }


def get_value_hints(
    engine: Engine,
    *,
    product_type: str,
    marketplace_id: str,
    top_n: int = 8,
) -> Dict[str, Any]:
    """取某 (productType, marketplace) 的填值建议:每属性 top 值 + 填充率。

    返回 {ok, productType, marketplaceId, sampleCount, attributes:[
        {attribute, fillRate, present, topValues:[{value, freq}]}, ...]}
    """
    pt = (product_type or "").strip()
    mp = (marketplace_id or "").strip()
    if not pt or not mp:
        return {"ok": False, "sampleCount": 0, "attributes": []}
    tn = max(1, min(int(top_n or 8), 30))

    with engine.connect() as conn:
        sample = conn.execute(
            text(f"SELECT present_count FROM {PT} "
                 f"WHERE marketplace_id=:mp AND product_type=:pt AND attribute=:s"),
            {"mp": mp, "pt": pt, "s": SAMPLE_KEY},
        ).scalar() or 0
        present_rows = conn.execute(
            text(f"SELECT attribute, present_count FROM {PT} "
                 f"WHERE marketplace_id=:mp AND product_type=:pt AND attribute<>:s"),
            {"mp": mp, "pt": pt, "s": SAMPLE_KEY},
        ).mappings().all()
        present_map = {r["attribute"]: r["present_count"] for r in present_rows}

        val_rows = conn.execute(
            text(f"SELECT attribute, value_norm, freq FROM {VT} "
                 f"WHERE marketplace_id=:mp AND product_type=:pt "
                 f"ORDER BY attribute, freq DESC"),
            {"mp": mp, "pt": pt},
        ).mappings().all()

    by_attr: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in val_rows:
        lst = by_attr[r["attribute"]]
        if len(lst) < tn:
            lst.append({"value": r["value_norm"], "freq": int(r["freq"])})

    attributes = []
    for attr, present_count in sorted(present_map.items(), key=lambda x: -x[1]):
        attributes.append({
            "attribute": attr,
            "present": int(present_count),
            "fillRate": round(present_count / sample, 3) if sample else 0.0,
            "topValues": by_attr.get(attr, []),
        })
    return {
        "ok": True,
        "productType": pt,
        "marketplaceId": mp,
        "sampleCount": int(sample),
        "attributes": attributes,
    }
