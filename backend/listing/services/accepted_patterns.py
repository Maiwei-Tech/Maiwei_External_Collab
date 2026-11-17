"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.engine import Engine

PATTERNS_TABLE = "amazon_pt_accepted_patterns"
LIVE_SAMPLES_TABLE = "amazon_pt_live_samples"


MIN_SAMPLES = 3          
MIN_SHARE = 0.60         
MAX_SCALAR_LEN = 40      
PATTERN_TTL_HOURS = 12   


_ATTR_BLACKLIST = {
    "item_name", "product_description", "bullet_point", "generic_keyword",
    "brand", "manufacturer", "model_name", "model_number", "part_number", "spu",
    "merchant_suggested_asin", "externally_assigned_product_identifier",
    "supplier_declared_has_product_identifier_exemption",  
    "color", "size", "style", "material", "pattern", "theme",
    "included_components",  
    "subject_character", "team_name", "league_name",
    "title_differentiation", "item_highlights",
    "item_package_dimensions", "item_package_weight",  
}

_SUBKEY_SKIP = {"marketplace_id", "language_tag"}




_LEAF_BLACKLIST = {
    "purchasable_offer[].audience",
}


def initialize_tables(engine: Engine) -> None:
    """Explicit bootstrap only; runtime readers never create tables."""
    with engine.begin() as conn:
        conn.execute(text(f"""
            CREATE TABLE IF NOT EXISTS {PATTERNS_TABLE} (
              id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
              product_type VARCHAR(128) NOT NULL,
              marketplace_id VARCHAR(32) NOT NULL,
              patterns_json LONGTEXT NULL,
              sample_count INT NOT NULL DEFAULT 0,
              computed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              UNIQUE KEY uq_pt_mp (product_type, marketplace_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """))
        conn.execute(text(f"""
            CREATE TABLE IF NOT EXISTS {LIVE_SAMPLES_TABLE} (
              id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
              product_type VARCHAR(128) NOT NULL,
              marketplace_id VARCHAR(32) NOT NULL,
              sku VARCHAR(128) NOT NULL,
              attributes_json LONGTEXT NOT NULL,
              fetched_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              UNIQUE KEY uq_pt_mp_sku (product_type, marketplace_id, sku)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """))


def ensure_tables(engine: Engine) -> None:
    with engine.connect() as conn:
        conn.execute(text(f"SELECT product_type, patterns_json, sample_count, computed_at FROM {PATTERNS_TABLE} LIMIT 0"))
        conn.execute(text(f"SELECT product_type, marketplace_id, sku, attributes_json FROM {LIVE_SAMPLES_TABLE} LIMIT 0"))




def _is_learnable_scalar(v: Any) -> bool:
    if isinstance(v, bool):
        return True
    if isinstance(v, (int, float)):
        return False  
    if isinstance(v, str):
        s = v.strip()
        if not s or len(s) > MAX_SCALAR_LEN or "://" in s:
            return False
        return True
    return False


def _walk_leaves(node: Any, path: str, out: List[Tuple[str, Any]]) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            if k in _SUBKEY_SKIP:
                continue
            _walk_leaves(v, f"{path}.{k}" if path else k, out)
    elif isinstance(node, list):
        for item in node:
            _walk_leaves(item, f"{path}[]", out)
    else:
        if _is_learnable_scalar(node):
            out.append((path, node))


def extract_leaves(attributes: Dict[str, Any]) -> List[Tuple[str, Any]]:
    """attributes → [(叶子路径, 标量值)];身份/内容字段整棵跳过。"""
    out: List[Tuple[str, Any]] = []
    for attr, value in (attributes or {}).items():
        if attr in _ATTR_BLACKLIST or "image_locator" in attr:
            continue
        _walk_leaves(value, attr, out)
    return out




def _iter_sample_attributes(engine: Engine, *, marketplace_id: str,
                            product_type: Optional[str]) -> Iterable[Dict[str, Any]]:
    """样本流:ACCEPTED 提交 payload.attributes + 在线 listing 反填样本。
    product_type=None → 该站点全部 PT(用于 '*' 站点级回退模板)。"""
    pt_where = "AND product_type = :pt" if product_type else ""
    params: Dict[str, Any] = {"mp": marketplace_id}
    if product_type:
        params["pt"] = product_type
    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT payload_json FROM amazon_listing_submission_events
            WHERE marketplace_id = :mp AND status = 'ACCEPTED' AND ok = 1
              AND operation IN ('SUBMIT', 'PATCH', 'PUT') {pt_where}
            ORDER BY id DESC LIMIT 1200
        """), params).all()
        live = conn.execute(text(f"""
            SELECT attributes_json FROM {LIVE_SAMPLES_TABLE}
            WHERE marketplace_id = :mp {pt_where}
            ORDER BY id DESC LIMIT 800
        """), params).all()
    for (payload_json,) in rows:
        try:
            attrs = (json.loads(payload_json) or {}).get("attributes")
            if isinstance(attrs, dict) and attrs:
                yield attrs
        except Exception:
            continue
    for (attributes_json,) in live:
        try:
            attrs = json.loads(attributes_json)
            if isinstance(attrs, dict) and attrs:
                yield attrs
        except Exception:
            continue




def compute_patterns(engine: Engine, *, marketplace_id: str,
                     product_type: Optional[str]) -> Tuple[Dict[str, Any], int]:
    """聚合多数值:{叶子路径: {value, share, n}};返回 (patterns, 样本数)。"""
    counters: Dict[str, Counter] = defaultdict(Counter)
    leaf_samples: Counter = Counter()
    n_samples = 0
    for attrs in _iter_sample_attributes(engine, marketplace_id=marketplace_id,
                                         product_type=product_type):
        n_samples += 1
        seen_in_sample = set()
        for path, val in extract_leaves(attrs):
            if path in _LEAF_BLACKLIST:
                continue
            key = json.dumps(val, ensure_ascii=False) if isinstance(val, bool) else str(val)
            counters[path][key] += 1
            if path not in seen_in_sample:
                seen_in_sample.add(path)
                leaf_samples[path] += 1
    patterns: Dict[str, Any] = {}
    for path, counter in counters.items():
        n = leaf_samples[path]
        if n < MIN_SAMPLES:
            continue
        top_key, top_n = counter.most_common(1)[0]
        share = top_n / max(1, sum(counter.values()))
        if share < MIN_SHARE:
            continue
        value: Any = top_key
        if top_key in ("true", "false"):
            value = top_key == "true"
        patterns[path] = {"value": value, "share": round(share, 3), "n": n}
    return patterns, n_samples


def refresh_patterns(engine: Engine, *, marketplace_id: str,
                     product_type: Optional[str]) -> Dict[str, Any]:
    """重算并落库;product_type=None 存成 '*'(站点级回退)。"""
    ensure_tables(engine)
    patterns, n = compute_patterns(engine, marketplace_id=marketplace_id,
                                   product_type=product_type)
    with engine.begin() as conn:
        conn.execute(text(f"""
            INSERT INTO {PATTERNS_TABLE} (product_type, marketplace_id, patterns_json, sample_count, computed_at)
            VALUES (:pt, :mp, :pj, :n, NOW())
            ON DUPLICATE KEY UPDATE patterns_json = :pj, sample_count = :n, computed_at = NOW()
        """), {"pt": product_type or "*", "mp": marketplace_id,
               "pj": json.dumps(patterns, ensure_ascii=False), "n": n})
    return {"patterns": patterns, "sampleCount": n}


def get_patterns(engine: Engine, *, marketplace_id: str, product_type: str,
                 allow_refresh: bool = True) -> Dict[str, Any]:
    """读模板；批量建品只读缓存，不在提交关键路径扫描历史 JSON。"""
    ensure_tables(engine)
    out: Dict[str, Any] = {"patterns": {}, "fallback": {}, "sampleCount": 0}
    with engine.connect() as conn:
        rows = conn.execute(text(f"""
            SELECT product_type, patterns_json, sample_count,
                   TIMESTAMPDIFF(HOUR, computed_at, NOW()) AS age_h
            FROM {PATTERNS_TABLE}
            WHERE marketplace_id = :mp AND product_type IN (:pt, '*')
        """), {"mp": marketplace_id, "pt": product_type}).mappings().all()
    by_pt = {r["product_type"]: r for r in rows}

    def _load(key: str, refresh_pt: Optional[str]) -> Tuple[Dict[str, Any], int]:
        row = by_pt.get(key)
        if allow_refresh and (row is None or (row["age_h"] or 0) >= PATTERN_TTL_HOURS):
            fresh = refresh_patterns(engine, marketplace_id=marketplace_id, product_type=refresh_pt)
            return fresh["patterns"], fresh["sampleCount"]
        if row is None:
            return {}, 0
        try:
            cached = json.loads(row["patterns_json"] or "{}")
            
            
            cached = {path: value for path, value in cached.items()
                      if path.split(".", 1)[0].split("[", 1)[0] not in _ATTR_BLACKLIST}
            return cached, int(row["sample_count"] or 0)
        except Exception:
            return {}, 0

    out["patterns"], out["sampleCount"] = _load(product_type, product_type)
    out["fallback"], _ = _load("*", None)
    return out




def record_live_sample(engine: Engine, *, marketplace_id: str, product_type: str,
                       sku: str, attributes: Any) -> None:
    """在线 listing(live=1)反填到的真实 attributes 入样本库。静默失败,不影响主流程。"""
    if not (marketplace_id and product_type and sku) or not isinstance(attributes, dict) or not attributes:
        return
    try:
        ensure_tables(engine)
        with engine.begin() as conn:
            conn.execute(text(f"""
                INSERT INTO {LIVE_SAMPLES_TABLE} (product_type, marketplace_id, sku, attributes_json)
                VALUES (:pt, :mp, :sku, :aj)
                ON DUPLICATE KEY UPDATE attributes_json = :aj, fetched_at = NOW()
            """), {"pt": product_type, "mp": marketplace_id, "sku": sku,
                   "aj": json.dumps(attributes, ensure_ascii=False)})
    except Exception as exc:  # noqa: BLE001
        print(f"[accepted-patterns] live sample skipped: {exc}")


def on_accepted_submission(engine: Engine, *, marketplace_id: str, product_type: str) -> None:
    """ACCEPTED 提交后增量刷新该 (PT, 站点) 模板。静默失败,不影响提交主流程。"""
    if not (marketplace_id and product_type):
        return
    try:
        refresh_patterns(engine, marketplace_id=marketplace_id, product_type=product_type)
    except Exception as exc:  # noqa: BLE001
        print(f"[accepted-patterns] refresh skipped: {exc}")
