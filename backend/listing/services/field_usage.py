"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
from collections import Counter
from typing import Any, Dict, Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from listing.services.accepted_patterns import _iter_sample_attributes

FIELD_USAGE_TABLE = "amazon_pt_field_usage"
USAGE_TTL_HOURS = 12
MIN_SAMPLES = 3


_USAGE_SKIP_PREFIXES = ("main_product_image_locator", "other_product_image_locator", "swatch_product_image_locator")
_USAGE_SKIP = {
    "externally_assigned_product_identifier",
    "supplier_declared_has_product_identifier_exemption",
    "merchant_suggested_asin",
}

_tables_ready = False


def ensure_table(engine: Engine) -> None:
    global _tables_ready
    if _tables_ready:
        return
    with engine.begin() as conn:
        conn.execute(text(f"""
            CREATE TABLE IF NOT EXISTS {FIELD_USAGE_TABLE} (
              id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
              product_type VARCHAR(128) NOT NULL,
              marketplace_id VARCHAR(32) NOT NULL,
              usage_json LONGTEXT NULL,
              sample_count INT NOT NULL DEFAULT 0,
              computed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
              UNIQUE KEY uq_pt_mp (product_type, marketplace_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """))
    _tables_ready = True


def _attr_skipped(attr: str) -> bool:
    if attr in _USAGE_SKIP:
        return True
    return any(attr.startswith(p) for p in _USAGE_SKIP_PREFIXES)


def compute_field_usage(engine: Engine, *, marketplace_id: str,
                        product_type: str) -> Dict[str, Any]:
    """聚合:{attr: {n, rate}} + sampleCount(rate = 填了该属性的样本占比)。"""
    presence: Counter = Counter()
    n_samples = 0
    for attrs in _iter_sample_attributes(engine, marketplace_id=marketplace_id,
                                         product_type=product_type):
        n_samples += 1
        for attr, value in (attrs or {}).items():
            if _attr_skipped(attr) or value in (None, "", [], {}):
                continue
            presence[attr] += 1
    usage: Dict[str, Any] = {}
    if n_samples >= MIN_SAMPLES:
        for attr, n in presence.items():
            usage[attr] = {"n": n, "rate": round(n / n_samples, 3)}
    return {"usage": usage, "sampleCount": n_samples}


def refresh_field_usage(engine: Engine, *, marketplace_id: str,
                        product_type: str) -> Dict[str, Any]:
    ensure_table(engine)
    result = compute_field_usage(engine, marketplace_id=marketplace_id, product_type=product_type)
    with engine.begin() as conn:
        conn.execute(text(f"""
            INSERT INTO {FIELD_USAGE_TABLE} (product_type, marketplace_id, usage_json, sample_count, computed_at)
            VALUES (:pt, :mp, :uj, :n, NOW())
            ON DUPLICATE KEY UPDATE usage_json = :uj, sample_count = :n, computed_at = NOW()
        """), {"pt": product_type, "mp": marketplace_id,
               "uj": json.dumps(result["usage"], ensure_ascii=False), "n": result["sampleCount"]})
    return result


def get_field_usage(engine: Engine, *, marketplace_id: str, product_type: str) -> Dict[str, Any]:
    """读 (PT, 站点) 填充率;缺失或超 TTL 懒重算。任何失败返回空结果不炸调用方。"""
    try:
        ensure_table(engine)
        with engine.connect() as conn:
            row = conn.execute(text(f"""
                SELECT usage_json, sample_count,
                       TIMESTAMPDIFF(HOUR, computed_at, NOW()) AS age_h
                FROM {FIELD_USAGE_TABLE}
                WHERE marketplace_id = :mp AND product_type = :pt
            """), {"mp": marketplace_id, "pt": product_type}).mappings().first()
        if row is None or (row["age_h"] or 0) >= USAGE_TTL_HOURS:
            return refresh_field_usage(engine, marketplace_id=marketplace_id, product_type=product_type)
        return {
            "usage": json.loads(row["usage_json"] or "{}"),
            "sampleCount": int(row["sample_count"] or 0),
        }
    except Exception as exc:  # noqa: BLE001
        print(f"[field-usage] get failed ({product_type}/{marketplace_id}): {exc}")
        return {"usage": {}, "sampleCount": 0}
