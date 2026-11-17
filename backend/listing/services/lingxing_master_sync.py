"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import time
from typing import Any, Dict, List

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine
from listing.services.product_identity import identity_sql, KEY



_S = "CONVERT({expr} USING utf8mb4) COLLATE utf8mb4_0900_ai_ci"


def _str_set(mcol: str, pexpr: str) -> str:
    conv = _S.format(expr=pexpr)
    if mcol == "developer":
        return (f"m.developer = CASE WHEN JSON_EXTRACT(m.source_json, '$.artwork_deadline_transfer') IS NOT NULL "
                f"THEN m.developer ELSE COALESCE(NULLIF(TRIM({conv}), ''), m.developer) END")
    return f"m.{mcol} = COALESCE(NULLIF(TRIM({conv}), ''), m.{mcol})"



_PRICE_SETS = [
    "m.cg_price = COALESCE(NULLIF(p.cg_price, 0), m.cg_price)",
    "m.purchase_cost = COALESCE(NULLIF(p.cg_price, 0), m.purchase_cost)",
]
_NUM_SETS = [
    "m.lingxing_product_id = COALESCE(p.id, m.lingxing_product_id)",
    "m.brand_id = COALESCE(NULLIF(p.bid, 0), m.brand_id)",
    "m.category_id = COALESCE(NULLIF(p.cid, 0), m.category_id)",
    
    "m.product_status = COALESCE(p.status, m.product_status)",
    "m.open_status = COALESCE(p.open_status, m.open_status)",
    "m.is_combo = COALESCE(p.is_combo, m.is_combo)",
    "m.developer_uid = CASE WHEN JSON_EXTRACT(m.source_json, '$.artwork_deadline_transfer') IS NOT NULL "
    "THEN m.developer_uid ELSE COALESCE(NULLIF(p.product_developer_uid, 0), m.developer_uid) END",
    "m.purchaser_uid = COALESCE(NULLIF(p.cg_opt_uid, 0), m.purchaser_uid)",
]
_STR_SETS = [
    _str_set("product_name", "p.product_name"),
    _str_set("brand_name", "p.brand_name"),
    _str_set("category_name", "p.category_name"),
    _str_set("spu", "p.spu"),
    _str_set("product_status_text", "p.status_text"),
    _str_set("package_length", "p.cg_package_length"),
    _str_set("package_width", "p.cg_package_width"),
    _str_set("package_height", "p.cg_package_height"),
    _str_set("gross_weight", "p.cg_product_gross_weight"),
    _str_set("developer", "p.product_developer"),
    _str_set("purchaser", "p.cg_opt_username"),
    _str_set("sku_list", "p.sku_list"),
]


_SUPPLIER_SET = (
    "m.supplier_quote_json = CASE WHEN p.supplier_quote IS NOT NULL "
    "AND JSON_VALID(p.supplier_quote) AND JSON_LENGTH(p.supplier_quote) > 0 "
    "THEN p.supplier_quote ELSE m.supplier_quote_json END"
)

_IMAGE_SET = (
    "m.main_image_url = CASE WHEN p.pic_url LIKE 'http%' "
    "AND p.pic_url NOT LIKE '%feishu%' AND p.pic_url NOT LIKE '%larksuite%' "
    "AND p.pic_url NOT LIKE '%feishucdn%' AND UPPER(p.pic_url) NOT LIKE '%DISPIMG%' "
    "THEN p.pic_url ELSE m.main_image_url END"
)
_WATERMARK_SETS = [
    "m.source_product_update_time = p.update_time",
    "m.source_synced_at = NOW()",
]

_ALL_SETS = _PRICE_SETS + _NUM_SETS + _STR_SETS + [_SUPPLIER_SET, _IMAGE_SET] + _WATERMARK_SETS


_JOIN_SQL = f"""
    listing_product_master m
    JOIN (
      SELECT sku, MAX(id) AS max_id FROM productList
      WHERE sku IS NOT NULL AND TRIM(sku) <> ''
      GROUP BY sku
    ) pick ON m.sku = CONVERT(TRIM(pick.sku) USING utf8mb4) COLLATE utf8mb4_0900_ai_ci
    JOIN productList p ON p.id = COALESCE(
      CAST(JSON_UNQUOTE(JSON_EXTRACT(m.source_json, '$.{KEY}.product_id')) AS UNSIGNED), pick.max_id)
      AND {identity_sql()}
"""


_WATERMARK_WHERE = "p.update_time > COALESCE(m.source_product_update_time, 0)"


def sync_productlist_to_master(engine: Engine, *, full: bool = False, dry_run: bool = False) -> Dict[str, Any]:
    """把领星 productList 权威字段回灌进 master 已存在行。

    full=False(默认,12h 作业用):只回灌领星侧有更新的 SKU(增量,便宜);
    full=True:忽略水位,按当前领星值强制重刷全部行(首次上线补齐 / 手动全量对齐用);
    dry_run=True:只统计将影响多少 SKU + 抽样 old→new,不写库。
    返回 {matched, updated, elapsed_ms, mode, sample?}。
    """
    where = "" if full else f" WHERE {_WATERMARK_WHERE}"
    t0 = time.monotonic()
    if dry_run:
        return _dry_run(engine, where, t0, full)
    sql = text(f"UPDATE {_JOIN_SQL} SET\n  " + ",\n  ".join(_ALL_SETS) + where)
    with engine.begin() as conn:
        n = conn.execute(sql).rowcount or 0
    elapsed = int((time.monotonic() - t0) * 1000)
    print(f"[lingxing-master-sync] mode={'full' if full else 'incremental'} updated={n} rows in {elapsed}ms")
    return {"mode": "full" if full else "incremental", "updated": n, "elapsed_ms": elapsed}


def _dry_run(engine: Engine, where: str, t0: float, full: bool) -> Dict[str, Any]:
    with engine.connect() as conn:
        matched = conn.execute(text(f"SELECT COUNT(*) FROM {_JOIN_SQL}{where}")).scalar() or 0
        sample_rows: List[Dict[str, Any]] = []
        for r in conn.execute(text(f"""
            SELECT m.sku,
                   m.product_name AS old_name,
                   CONVERT(p.product_name USING utf8mb4) COLLATE utf8mb4_0900_ai_ci AS new_name,
                   m.cg_price AS old_price, p.cg_price AS new_price,
                   m.developer AS old_dev,
                   CONVERT(p.product_developer USING utf8mb4) COLLATE utf8mb4_0900_ai_ci AS new_dev,
                   m.is_combo AS old_combo, p.is_combo AS new_combo
            FROM {_JOIN_SQL}{where}
            ORDER BY p.update_time DESC
            LIMIT 15
        """)).mappings():
            sample_rows.append({k: (str(v) if v is not None else None) for k, v in dict(r).items()})
    elapsed = int((time.monotonic() - t0) * 1000)
    return {"mode": "full" if full else "incremental", "dryRun": True,
            "matched": int(matched), "elapsed_ms": elapsed, "sample": sample_rows}







_SUPPLIER_NAME_SET = _str_set("supplier_name", "p.supplier_name")
_PURCHASE_SETS = [
    "m.cg_price = COALESCE(NULLIF(p.cg_price, 0), m.cg_price)",
    "m.purchase_cost = COALESCE(NULLIF(p.cg_price, 0), m.purchase_cost)",
    _SUPPLIER_SET,
    _SUPPLIER_NAME_SET,
    "m.source_product_update_time = p.update_time",
    "m.source_synced_at = NOW()",
]

_PURCHASE_DIVERGE = (
    "((p.cg_price IS NOT NULL AND p.cg_price <> 0 AND ABS(COALESCE(m.cg_price, 0) - p.cg_price) > 0.001) "
    " OR (p.supplier_quote IS NOT NULL AND JSON_VALID(p.supplier_quote) AND JSON_LENGTH(p.supplier_quote) > 0 "
    "     AND (m.supplier_quote_json IS NULL OR CAST(m.supplier_quote_json AS CHAR) <> CAST(p.supplier_quote AS CHAR))))"
)


_NAME_DIVERGE = (
    "(TRIM(COALESCE(CONVERT(p.product_name USING utf8mb4) COLLATE utf8mb4_0900_ai_ci, '')) <> '' "
    " AND TRIM(COALESCE(m.product_name, '')) <> "
    "     TRIM(CONVERT(p.product_name USING utf8mb4) COLLATE utf8mb4_0900_ai_ci COLLATE utf8mb4_bin))"
)


_ALL_DIVERGE = f"({_PURCHASE_DIVERGE} OR {_NAME_DIVERGE})"


def resync_purchase_from_lingxing(engine: Engine, *, skus: List[str] = None,
                                  dry_run: bool = False) -> Dict[str, Any]:
    """以领星为准,把 master 采购字段对齐领星(只碰与领星不一致的行 + 只碰采购字段)。
    skus 给定 → 只对齐这几个;不给 → 对齐所有不一致的。dry_run=True 只统计不写。"""
    where = _PURCHASE_DIVERGE
    params: Dict[str, Any] = {}
    if skus:
        where += " AND m.sku IN :skus"
        params["skus"] = [str(s).strip() for s in skus if str(s).strip()]

    def _stmt(sql: str):
        s = text(sql)
        return s.bindparams(bindparam("skus", expanding=True)) if skus else s

    t0 = time.monotonic()
    if dry_run:
        with engine.connect() as conn:
            n = conn.execute(_stmt(f"SELECT COUNT(*) FROM {_JOIN_SQL} WHERE {where}"), params).scalar() or 0
            sample = [
                {k: (str(v) if v is not None else None) for k, v in dict(r).items()}
                for r in conn.execute(_stmt(
                    f"SELECT m.sku, m.cg_price AS sys_price, p.cg_price AS lingxing_price "
                    f"FROM {_JOIN_SQL} WHERE {where} ORDER BY p.update_time DESC LIMIT 30"), params).mappings()
            ]
        return {"dryRun": True, "count": int(n), "sample": sample,
                "elapsed_ms": int((time.monotonic() - t0) * 1000)}

    sql = f"UPDATE {_JOIN_SQL} SET\n  " + ",\n  ".join(_PURCHASE_SETS) + f"\nWHERE {where}"
    with engine.begin() as conn:
        rc = conn.execute(_stmt(sql), params).rowcount or 0
    elapsed = int((time.monotonic() - t0) * 1000)
    print(f"[resync-purchase] aligned {rc} rows to lingxing "
          f"(scope={'skus=' + str(len(params.get('skus', []))) if skus else 'ALL-divergent'}) in {elapsed}ms")
    return {"updated": int(rc), "elapsed_ms": elapsed}


def resync_all_from_lingxing(engine: Engine, *, skus: List[str] = None,
                             dry_run: bool = False) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    where = _ALL_DIVERGE
    params: Dict[str, Any] = {}
    if skus:
        where += " AND m.sku IN :skus"
        params["skus"] = [str(s).strip() for s in skus if str(s).strip()]

    def _stmt(sql: str):
        s = text(sql)
        return s.bindparams(bindparam("skus", expanding=True)) if skus else s

    t0 = time.monotonic()
    if dry_run:
        with engine.connect() as conn:
            n = conn.execute(_stmt(f"SELECT COUNT(*) FROM {_JOIN_SQL} WHERE {where}"), params).scalar() or 0
            sample = [
                {k: (str(v) if v is not None else None) for k, v in dict(r).items()}
                for r in conn.execute(_stmt(
                    f"SELECT m.sku, m.product_name AS sys_name, "
                    f"CONVERT(p.product_name USING utf8mb4) COLLATE utf8mb4_0900_ai_ci AS lingxing_name, "
                    f"m.cg_price AS sys_price, p.cg_price AS lingxing_price "
                    f"FROM {_JOIN_SQL} WHERE {where} ORDER BY p.update_time DESC LIMIT 30"), params).mappings()
            ]
        return {"dryRun": True, "count": int(n), "sample": sample,
                "elapsed_ms": int((time.monotonic() - t0) * 1000)}

    sql = f"UPDATE {_JOIN_SQL} SET\n  " + ",\n  ".join(_ALL_SETS) + f"\nWHERE {where}"
    with engine.begin() as conn:
        rc = conn.execute(_stmt(sql), params).rowcount or 0
    elapsed = int((time.monotonic() - t0) * 1000)
    print(f"[resync-all] aligned {rc} rows to lingxing (ALL fields, "
          f"scope={'skus=' + str(len(params.get('skus', []))) if skus else 'ALL-divergent'}) in {elapsed}ms")
    return {"updated": int(rc), "elapsed_ms": elapsed}


def register_scheduled_job(*, startup: bool = False, quiet: bool = False) -> None:
    """注册到 backend/scheduler.py 的 register_application_jobs——每 12h 增量回灌一次。
    仅在 scheduler 角色进程注册(web 进程被 should_register_scheduler_in_web_process 挡掉);
    listing.lingxing_master_sync.enabled=false 时不注册。"""
    from config import config as _cfg
    if not bool(((_cfg.get("listing") or {}).get("lingxing_master_sync") or {}).get("enabled", True)):
        if not quiet:
            print("[lingxing-master-sync] disabled by config, skip register")
        return
    try:
        from listing.db import get_db_engine
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_LINGXING_MASTER_SYNC, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[lingxing-master-sync] scheduler not started, skip registration")
            return

        def _managed_job():
            print("[lingxing-master-sync] scheduled run started")
            try:
                from listing.services.lingxing_reconcile import recheck_tracked

                verification_failed = False
                try:
                    verified = recheck_tracked(get_db_engine())
                    print(f"[lingxing-master-sync] verification: {verified}")
                except Exception as e:  # noqa: BLE001
                    
                    verification_failed = True
                    print(f"[lingxing-master-sync] verification failed; keeping prior identity guards: {e}")
                res = sync_productlist_to_master(get_db_engine())
                print(f"[lingxing-master-sync] done: {res}")
                return {**res, "status": "partial" if verification_failed else "success",
                        "verification_failed": verification_failed}
            except Exception as e:  # noqa: BLE001
                print(f"[lingxing-master-sync] failed: {e}")
                raise

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_LINGXING_MASTER_SYNC),
            _managed_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as e:  # noqa: BLE001
        print(f"[lingxing-master-sync] scheduler register failed (ignored): {e}")
    return
