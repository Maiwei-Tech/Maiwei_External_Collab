"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Sequence

import requests
from requests import RequestException
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine

from config import config
from listing.db import get_db_engine
from listing.services.feishu_listing import _NO_PROXY, _get_tenant_access_token


LINK_FIELDS = ("purchase_url", "supplier_url1", "amazon_ref1", "amazon_ref2", "amazon_ref3")


_FEISHU_LINK_FIELD_NAMES = {
    "purchase_url": "采购链接",
    "supplier_url1": "供应商链接1",
    "amazon_ref1": "Amazon参考链接1",
    "amazon_ref2": "Amazon参考链接2",
    "amazon_ref3": "Amazon参考链接3",
}


def _fs_text(value: Any) -> str:
    """提取飞书字段文本值。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, list):
        parts = []
        for item in value:
            if item is None:
                continue
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("name") or item.get("value") or ""))
            else:
                parts.append(str(item))
        return "".join(parts).strip()
    if isinstance(value, dict):
        if value.get("type") == 1 and isinstance(value.get("value"), list):
            return _fs_text(value["value"])
        return str(value.get("text") or value.get("name") or value.get("value") or "").strip()
    return str(value).strip()


def record_to_row(record: Dict[str, Any]) -> Dict[str, Any]:
    """飞书一条 record → 本脚本要写的 fs_data 列(record_id / sku / 链接列 / raw_fields)。"""
    f = record.get("fields") or {}
    row: Dict[str, Any] = {
        "record_id": record.get("record_id"),
        "sku": _fs_text(f.get("SKU")) or None,
        "raw_fields": json.dumps(f, ensure_ascii=False),
    }
    for column, feishu_name in _FEISHU_LINK_FIELD_NAMES.items():
        row[column] = _fs_text(f.get(feishu_name)) or None
    return row


@dataclass
class BackfillItem:
    sku: str
    record_id: str
    values: Dict[str, Any]
    existing: Dict[str, Any] | None
    fields_to_write: List[str]

    @property
    def is_insert(self) -> bool:
        return self.existing is None


def _has_value(value: Any) -> bool:
    if value is None:
        return False
    text_value = str(value).strip()
    return text_value not in {"", "[]", "null", "NULL", "None"}


def _clean(value: Any) -> str:
    return str(value or "").strip()


def _chunks(values: Sequence[str], size: int) -> Iterable[List[str]]:
    for idx in range(0, len(values), size):
        yield list(values[idx:idx + size])


def _parse_sku_args(values: Sequence[str]) -> List[str]:
    result: List[str] = []
    seen = set()
    for raw in values:
        for part in str(raw or "").replace("\n", ",").split(","):
            sku = part.strip()
            if sku and sku not in seen:
                seen.add(sku)
                result.append(sku)
    return result


def fetch_target_skus(engine: Engine, *, limit: int | None = None) -> List[str]:
    """Return artwork-task SKUs whose Feishu link cache is missing."""
    limit_sql = "LIMIT :limit" if limit else ""
    sql = text(f"""
        SELECT DISTINCT t.sku
        FROM listing_artwork_tasks t
        LEFT JOIN fs_data f ON f.sku = t.sku COLLATE utf8mb4_general_ci
        WHERE t.designer IS NOT NULL
          AND t.designer <> ''
          AND t.designer NOT IN ('不做','先不做','无','未分配','待分配')
          AND COALESCE(t.artwork_required, 1) = 1
          AND (
            f.sku IS NULL
            OR (
              NULLIF(TRIM(COALESCE(f.purchase_url, '')), '') IS NULL
              AND NULLIF(TRIM(COALESCE(f.supplier_url1, '')), '') IS NULL
            )
            OR (
              NULLIF(TRIM(COALESCE(f.amazon_ref1, '')), '') IS NULL
              AND NULLIF(TRIM(COALESCE(f.amazon_ref2, '')), '') IS NULL
              AND NULLIF(TRIM(COALESCE(f.amazon_ref3, '')), '') IS NULL
            )
          )
        ORDER BY t.sku
        {limit_sql}
    """)
    params = {"limit": limit} if limit else {}
    with engine.connect() as conn:
        return [_clean(row[0]) for row in conn.execute(sql, params).all() if _clean(row[0])]


def fetch_existing_rows(engine: Engine, skus: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    if not skus:
        return {}
    sql = text(f"""
        SELECT sku, record_id, {", ".join(LINK_FIELDS)}, raw_fields
        FROM fs_data
        WHERE sku IN :skus
    """).bindparams(bindparam("skus", expanding=True))
    existing: Dict[str, Dict[str, Any]] = {}
    with engine.connect() as conn:
        for chunk in _chunks(list(skus), 500):
            for row in conn.execute(sql, {"skus": chunk}).mappings().all():
                existing[_clean(row.get("sku"))] = dict(row)
    return existing


def _feishu_search_records(skus: Sequence[str], *, timeout_s: int = 60) -> List[Dict[str, Any]]:
    cfg = (config.get("listing") or {}).get("feishu") or {}
    app_token = cfg.get("app_token")
    table_id = cfg.get("table_id")
    if not app_token or not table_id:
        raise RuntimeError("listing.feishu.app_token / table_id is not configured")

    token = _get_tenant_access_token()
    url = f"https://open.feishu.cn/open-apis/bitable/v1/apps/{app_token}/tables/{table_id}/records/search"
    body = {
        "filter": {
            "conjunction": "or",
            "conditions": [
                {"field_name": "SKU", "operator": "is", "value": [sku]}
                for sku in skus
            ],
        },
        "automatic_fields": False,
    }
    records: List[Dict[str, Any]] = []
    page_token = None
    while True:
        params: Dict[str, Any] = {"page_size": min(max(len(skus), 1), 500)}
        if page_token:
            params["page_token"] = page_token
        res = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json; charset=utf-8",
            },
            params=params,
            json=body,
            timeout=timeout_s,
            proxies=_NO_PROXY,
        )
        res.raise_for_status()
        data = res.json()
        if data.get("code") != 0:
            raise RuntimeError(f"Feishu search failed: {data}")
        payload = data.get("data") or {}
        records.extend(payload.get("items") or [])
        if not payload.get("has_more"):
            return records
        page_token = payload.get("page_token")


def fetch_feishu_rows_by_sku(
    skus: Sequence[str],
    *,
    batch_size: int = 20,
    timeout_s: int = 60,
    sleep_s: float = 0.15,
    retries: int = 3,
    backoff_s: float = 1.5,
    failed_skus: List[str] | None = None,
) -> Dict[str, Dict[str, Any]]:
    """Search Feishu records by exact SKU and return parsed fs_data rows."""
    rows_by_sku: Dict[str, Dict[str, Any]] = {}
    for batch in _chunks(list(skus), batch_size):
        records = _feishu_search_records_resilient(
            batch,
            timeout_s=timeout_s,
            retries=max(1, retries),
            backoff_s=backoff_s,
            failed_skus=failed_skus,
        )
        for record in records:
            row = record_to_row(record)
            sku = _clean(row.get("sku"))
            if not sku:
                continue
            prev = rows_by_sku.get(sku)
            if prev is None or _link_score(row) > _link_score(prev):
                rows_by_sku[sku] = row
        if sleep_s > 0:
            time.sleep(sleep_s)
    return rows_by_sku


def _feishu_search_records_resilient(
    skus: Sequence[str],
    *,
    timeout_s: int,
    retries: int,
    backoff_s: float,
    failed_skus: List[str] | None,
) -> List[Dict[str, Any]]:
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            return _feishu_search_records(skus, timeout_s=timeout_s)
        except RequestException as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(backoff_s * attempt)

    if len(skus) > 1:
        records: List[Dict[str, Any]] = []
        for sku in skus:
            records.extend(_feishu_search_records_resilient(
                [sku],
                timeout_s=timeout_s,
                retries=retries,
                backoff_s=backoff_s,
                failed_skus=failed_skus,
            ))
        return records

    if failed_skus is not None:
        failed_skus.extend(skus)
    print(f"[warn] Feishu search failed for {','.join(skus)}: {last_error}", file=sys.stderr)
    return []


def _link_score(row: Dict[str, Any]) -> int:
    return sum(1 for field in LINK_FIELDS if _has_value(row.get(field)))


def build_backfill_plan(
    skus: Sequence[str],
    feishu_rows: Dict[str, Dict[str, Any]],
    existing_rows: Dict[str, Dict[str, Any]],
    *,
    overwrite: bool = False,
) -> List[BackfillItem]:
    plan: List[BackfillItem] = []
    for sku in skus:
        source = feishu_rows.get(sku)
        if not source:
            continue
        record_id = _clean(source.get("record_id"))
        if not record_id:
            continue

        existing = existing_rows.get(sku)
        values = {field: source.get(field) for field in LINK_FIELDS}
        values["raw_fields"] = source.get("raw_fields")
        fields_to_write: List[str] = []
        for field in LINK_FIELDS:
            if not _has_value(values.get(field)):
                continue
            if overwrite or existing is None or not _has_value(existing.get(field)):
                fields_to_write.append(field)
        if _has_value(values.get("raw_fields")) and (
            overwrite or existing is None or not _has_value(existing.get("raw_fields"))
        ):
            fields_to_write.append("raw_fields")
        if fields_to_write:
            plan.append(BackfillItem(
                sku=sku,
                record_id=record_id,
                values=values,
                existing=existing,
                fields_to_write=fields_to_write,
            ))
    return plan


UPSERT_LINKS_SQL = text("""
    INSERT INTO fs_data (
      record_id, sku, purchase_url, supplier_url1, amazon_ref1, amazon_ref2,
      amazon_ref3, raw_fields, synced_at
    )
    VALUES (
      :record_id, :sku, :purchase_url, :supplier_url1, :amazon_ref1, :amazon_ref2,
      :amazon_ref3, :raw_fields, NOW()
    )
    ON DUPLICATE KEY UPDATE
      purchase_url = CASE
        WHEN (:overwrite = 1 OR purchase_url IS NULL OR TRIM(purchase_url) = '')
          AND VALUES(purchase_url) IS NOT NULL AND TRIM(VALUES(purchase_url)) <> ''
        THEN VALUES(purchase_url) ELSE purchase_url END,
      supplier_url1 = CASE
        WHEN (:overwrite = 1 OR supplier_url1 IS NULL OR TRIM(supplier_url1) = '')
          AND VALUES(supplier_url1) IS NOT NULL AND TRIM(VALUES(supplier_url1)) <> ''
        THEN VALUES(supplier_url1) ELSE supplier_url1 END,
      amazon_ref1 = CASE
        WHEN (:overwrite = 1 OR amazon_ref1 IS NULL OR TRIM(amazon_ref1) = '')
          AND VALUES(amazon_ref1) IS NOT NULL AND TRIM(VALUES(amazon_ref1)) <> ''
        THEN VALUES(amazon_ref1) ELSE amazon_ref1 END,
      amazon_ref2 = CASE
        WHEN (:overwrite = 1 OR amazon_ref2 IS NULL OR TRIM(amazon_ref2) = '')
          AND VALUES(amazon_ref2) IS NOT NULL AND TRIM(VALUES(amazon_ref2)) <> ''
        THEN VALUES(amazon_ref2) ELSE amazon_ref2 END,
      amazon_ref3 = CASE
        WHEN (:overwrite = 1 OR amazon_ref3 IS NULL OR TRIM(amazon_ref3) = '')
          AND VALUES(amazon_ref3) IS NOT NULL AND TRIM(VALUES(amazon_ref3)) <> ''
        THEN VALUES(amazon_ref3) ELSE amazon_ref3 END,
      raw_fields = CASE
        WHEN (:overwrite = 1 OR raw_fields IS NULL OR TRIM(raw_fields) = '')
          AND VALUES(raw_fields) IS NOT NULL AND TRIM(VALUES(raw_fields)) <> ''
        THEN VALUES(raw_fields) ELSE raw_fields END,
      synced_at = NOW()
""")


def execute_plan(engine: Engine, plan: Sequence[BackfillItem], *, overwrite: bool = False) -> int:
    if not plan:
        return 0
    with engine.begin() as conn:
        for item in plan:
            params = {
                "record_id": item.record_id,
                "sku": item.sku,
                "overwrite": 1 if overwrite else 0,
                **{field: item.values.get(field) for field in LINK_FIELDS},
                "raw_fields": item.values.get("raw_fields"),
            }
            conn.execute(UPSERT_LINKS_SQL, params)
    return len(plan)


def summarize(skus: Sequence[str], feishu_rows: Dict[str, Dict[str, Any]], plan: Sequence[BackfillItem]) -> Dict[str, Any]:
    missing_in_feishu = [sku for sku in skus if sku not in feishu_rows]
    field_counts = {field: 0 for field in LINK_FIELDS}
    for item in plan:
        for field in item.fields_to_write:
            if field in field_counts:
                field_counts[field] += 1
    samples = [
        {
            "sku": item.sku,
            "mode": "insert" if item.is_insert else "update",
            "fields": item.fields_to_write,
        }
        for item in list(plan)[:10]
    ]
    return {
        "target_skus": len(skus),
        "matched_feishu_rows": len(feishu_rows),
        "missing_in_feishu": len(missing_in_feishu),
        "planned_rows": len(plan),
        "planned_inserts": sum(1 for item in plan if item.is_insert),
        "planned_updates": sum(1 for item in plan if not item.is_insert),
        "field_counts": field_counts,
        "samples": samples,
        "missing_in_feishu_samples": missing_in_feishu[:10],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backfill Feishu link fields into fs_data.")
    parser.add_argument("--execute", action="store_true", help="Write updates. Default is dry-run.")
    parser.add_argument("--sku", action="append", default=[], help="Only process these SKUs. Can repeat or comma-separate.")
    parser.add_argument("--limit", type=int, default=None, help="Limit auto-discovered target SKUs.")
    parser.add_argument("--batch-size", type=int, default=20, help="Feishu search batch size.")
    parser.add_argument("--timeout-s", type=int, default=60, help="Feishu request timeout.")
    parser.add_argument("--retries", type=int, default=3, help="Feishu request retries per batch.")
    parser.add_argument("--overwrite", action="store_true", help="Replace existing non-empty link values.")
    args = parser.parse_args(argv)

    engine = get_db_engine()
    skus = _parse_sku_args(args.sku)
    if not skus:
        skus = fetch_target_skus(engine, limit=args.limit)
    if not skus:
        print(json.dumps({"target_skus": 0, "planned_rows": 0}, ensure_ascii=False, indent=2))
        return 0

    existing = fetch_existing_rows(engine, skus)
    failed_skus: List[str] = []
    feishu_rows = fetch_feishu_rows_by_sku(
        skus,
        batch_size=max(1, args.batch_size),
        timeout_s=args.timeout_s,
        retries=max(1, args.retries),
        failed_skus=failed_skus,
    )
    plan = build_backfill_plan(skus, feishu_rows, existing, overwrite=args.overwrite)
    summary = summarize(skus, feishu_rows, plan)
    summary["feishu_failed_sku_count"] = len(failed_skus)
    summary["feishu_failed_sku_samples"] = failed_skus[:10]
    summary["dry_run"] = not args.execute
    if args.execute:
        summary["written_rows"] = execute_plan(engine, plan, overwrite=args.overwrite)
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
