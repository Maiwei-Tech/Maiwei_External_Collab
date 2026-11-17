"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine
from listing.services.product_identity import identity_sql, KEY


def backfill_missing_master_rows(engine: Engine) -> int:
    """把 productList 有、master 没有的 SKU 插进 listing_product_master。

    幂等:NOT EXISTS 预判 + INSERT IGNORE 兜底并发竞态(影刀可能同时在传)。
    artwork_status='unconfirmed':这批没走影刀、无 LINGXING_UPLOAD 事件,
    不会被 autoqueue 入队;运营在产品列表设「要作图」时由 set_artwork_required
    的 UPSERT 现场建任务行,与确认闸门语义一致。
    返回本次插入行数。
    """
    with engine.begin() as conn:
        n = conn.execute(text("""
            INSERT IGNORE INTO listing_product_master (
              sku, spu, lingxing_product_id, sku_identifier, category_id, category_name,
              brand_id, brand_name, product_name, main_image_url, developer, developer_uid,
              purchaser, purchaser_uid, supplier_name, supplier_quote_json,
              purchase_cost, cg_price, package_length, package_width, package_height, gross_weight,
              open_status, product_status, product_status_text, is_combo, listing_status,
              artwork_status, source_json, source_product_update_time, source_synced_at, created_at
            )
            SELECT
              CONVERT(TRIM(p.sku) USING utf8mb4) COLLATE utf8mb4_0900_ai_ci,
              p.spu, p.id, p.sku_identifier, p.cid, p.category_name,
              p.bid, p.brand_name, p.product_name, p.pic_url,
              p.product_developer, p.product_developer_uid,
              p.cg_opt_username, p.cg_opt_uid, p.supplier_name, p.supplier_quote,
              p.cg_price, p.cg_price,
              p.cg_package_length, p.cg_package_width, p.cg_package_height, p.cg_product_gross_weight,
              p.open_status, p.status, p.status_text, p.is_combo, 'draft',
              'unconfirmed',
              JSON_OBJECT('source', 'master_backfill', 'productList_id', p.id),
              p.update_time, NOW(),
              COALESCE(FROM_UNIXTIME(p.create_time), NOW())
            FROM productList p
            JOIN (
              SELECT sku, MAX(id) AS max_id FROM productList
              WHERE sku IS NOT NULL AND TRIM(sku) <> ''
              GROUP BY sku
              HAVING COUNT(*) = 1
            ) pick ON pick.max_id = p.id
            WHERE NOT EXISTS (
              SELECT 1 FROM listing_product_master m
              WHERE m.sku = CONVERT(TRIM(p.sku) USING utf8mb4) COLLATE utf8mb4_0900_ai_ci
            )
        """)).rowcount or 0
    if n:
        print(f"[master-backfill] inserted {n} productList-only SKU(s) into listing_product_master")
    return n


def refresh_stale_master_names(engine: Engine) -> int:
    """See the collaboration README for environment and data scope."""
    with engine.begin() as conn:
        n = conn.execute(text(f"""
            UPDATE listing_product_master m
            JOIN (
              SELECT sku, MAX(id) AS max_id FROM productList
              WHERE sku IS NOT NULL AND TRIM(sku) <> ''
              GROUP BY sku
            ) pick ON m.sku = CONVERT(TRIM(pick.sku) USING utf8mb4) COLLATE utf8mb4_0900_ai_ci
            JOIN productList p ON p.id = COALESCE(
              CAST(JSON_UNQUOTE(JSON_EXTRACT(m.source_json, '$.{KEY}.product_id')) AS UNSIGNED), pick.max_id)
              AND {identity_sql()}
            LEFT JOIN fs_data f
              ON CONVERT(TRIM(f.sku) USING utf8mb4) COLLATE utf8mb4_0900_ai_ci = m.sku
            SET m.product_name = COALESCE(
                  NULLIF(CONVERT(p.product_name USING utf8mb4) COLLATE utf8mb4_0900_ai_ci, ''),
                  CONVERT(f.product_name USING utf8mb4) COLLATE utf8mb4_0900_ai_ci
                )
            WHERE TRIM(COALESCE(CONVERT(p.product_name USING utf8mb4) COLLATE utf8mb4_0900_ai_ci, '')) <> ''
              AND TRIM(COALESCE(m.product_name, '')) <> TRIM(CONVERT(p.product_name USING utf8mb4) COLLATE utf8mb4_0900_ai_ci)
              AND TRIM(COALESCE(m.product_name, '')) <> TRIM(COALESCE(CONVERT(f.product_name USING utf8mb4) COLLATE utf8mb4_0900_ai_ci, ''))
        """)).rowcount or 0
    if n:
        print(f"[master-refresh] fixed {n} stale master product_name(s)")
    return n


def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    """See the collaboration README for environment and data scope."""
    from config import config as _cfg
    if not bool(((_cfg.get("listing") or {}).get("master_backfill") or {})
                .get("enabled", True)):
        if not quiet:
            print("[master-backfill] disabled by config, skip register")
        return
    try:
        from listing.db import get_db_engine
        from scheduler import get_scheduler
        from scheduler_admin.registry import (
            JOB_ID_LISTING_MASTER_BACKFILL, get_job_definition,
        )
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[master-backfill] scheduler not started, skip registration")
            return

        def _managed_job():
            eng = get_db_engine()
            inserted = backfill_missing_master_rows(eng)
            refreshed = refresh_stale_master_names(eng)
            
            return {"inserted": int(inserted), "refreshed": int(refreshed)}

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_LISTING_MASTER_BACKFILL),
            _managed_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as e:  # noqa: BLE001
        print(f"[master-backfill] scheduler register failed (ignored): {e}")
    return
