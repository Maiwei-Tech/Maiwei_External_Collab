"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List

from sqlalchemy import text
from sqlalchemy.engine import Engine


ORPHAN_TABLES = [
    "listing_product_master",
    "fs_data",
    "listing_artwork_tasks",
    "listing_copy_versions",
    "listing_product_images",
    "listing_product_events",
]
ARCHIVE_TABLE = "listing_orphan_archive"


_NOT_IN_PRODUCTLIST = (
    "m.sku NOT IN (SELECT CONVERT(TRIM(sku) USING utf8mb4) COLLATE utf8mb4_0900_ai_ci "
    "FROM productList WHERE sku IS NOT NULL AND TRIM(sku) <> '')"
)


def _cfg() -> Dict[str, Any]:
    from config import config as _c
    node = ((_c.get("listing") or {}).get("orphan_reconcile") or {})
    return node if isinstance(node, dict) else {}


def _int(node: Dict[str, Any], key: str, default: int) -> int:
    try:
        return int(node.get(key))
    except (TypeError, ValueError):
        return default


def ensure_archive_table(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(
            f"""CREATE TABLE IF NOT EXISTS {ARCHIVE_TABLE} (
              id BIGINT AUTO_INCREMENT PRIMARY KEY,
              sku VARCHAR(191) NOT NULL,
              product_name VARCHAR(500) NULL,
              reason VARCHAR(255) NULL,
              row_counts VARCHAR(255) NULL,
              payload_json LONGTEXT NOT NULL,
              orphaned_at DATETIME NOT NULL,
              restored_at DATETIME NULL,
              KEY idx_sku (sku),
              KEY idx_orphaned_at (orphaned_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""
        ))


def find_candidates(conn, *, min_age_hours: int) -> List[Dict[str, Any]]:
    rows = conn.execute(text(
        f"""SELECT m.sku, m.product_name, m.artwork_status, m.listing_status,
                   m.developer, m.created_at, m.source_synced_at
            FROM listing_product_master m
            WHERE {_NOT_IN_PRODUCTLIST}
              AND JSON_EXTRACT(m.source_json, '$.lingxing_verification') IS NULL
              AND m.source_synced_at IS NOT NULL
              AND m.is_combo = 0
              AND m.artwork_status = 'unconfirmed'
              AND m.created_at < (NOW() - INTERVAL :age HOUR)
              AND NOT EXISTS (SELECT 1 FROM listing_copy_versions cv WHERE cv.sku = m.sku)
            ORDER BY m.created_at DESC"""
    ), {"age": min_age_hours}).mappings()
    return [{k: (str(v) if v is not None else None) for k, v in dict(r).items()} for r in rows]


def _snapshot_sku(conn, sku: str) -> Dict[str, List[Dict[str, Any]]]:
    payload: Dict[str, List[Dict[str, Any]]] = {}
    for t in ORPHAN_TABLES:
        rows = conn.execute(text(f"SELECT * FROM `{t}` WHERE sku = :s"), {"s": sku}).mappings()
        payload[t] = [{k: (str(v) if v is not None else None) for k, v in dict(r).items()} for r in rows]
    return payload


def reconcile_orphans(
    engine: Engine, *, dry_run: bool = True,
    floor: int = None, max_per_run: int = None, min_age_hours: int = None,
) -> Dict[str, Any]:
    """对账一轮。dry_run=True 只返回候选不动库;False 归档后删除。"""
    cfg = _cfg()
    floor = _int(cfg, "floor", 10000) if floor is None else floor
    max_per_run = _int(cfg, "max_per_run", 50) if max_per_run is None else max_per_run
    min_age_hours = _int(cfg, "min_age_hours", 24) if min_age_hours is None else min_age_hours
    t0 = time.monotonic()

    with engine.connect() as conn:
        pl_count = conn.execute(text("SELECT COUNT(*) FROM productList")).scalar() or 0
        
        if pl_count < floor:
            return {"aborted": "productlist_below_floor", "productListCount": int(pl_count),
                    "floor": floor, "elapsed_ms": int((time.monotonic() - t0) * 1000)}
        candidates = find_candidates(conn, min_age_hours=min_age_hours)

    
    if len(candidates) > max_per_run:
        return {"aborted": "too_many_candidates", "candidateCount": len(candidates),
                "maxPerRun": max_per_run, "productListCount": int(pl_count),
                "sample": candidates[:10], "elapsed_ms": int((time.monotonic() - t0) * 1000)}

    if dry_run:
        return {"dryRun": True, "productListCount": int(pl_count), "floor": floor,
                "candidateCount": len(candidates), "candidates": candidates,
                "elapsed_ms": int((time.monotonic() - t0) * 1000)}

    ensure_archive_table(engine)
    archived: List[Dict[str, Any]] = []
    with engine.begin() as conn:
        for cand in candidates:
            sku = cand["sku"]
            
            still_gone = conn.execute(text(
                "SELECT COUNT(*) FROM productList WHERE "
                "CONVERT(TRIM(sku) USING utf8mb4) COLLATE utf8mb4_0900_ai_ci = :s"), {"s": sku}).scalar()
            if still_gone:
                continue
            payload = _snapshot_sku(conn, sku)
            counts = {t: len(payload[t]) for t in ORPHAN_TABLES}
            conn.execute(text(
                f"INSERT INTO {ARCHIVE_TABLE} (sku, product_name, reason, row_counts, payload_json, orphaned_at) "
                "VALUES (:sku, :pn, :reason, :rc, :pj, NOW())"),
                {"sku": sku, "pn": cand.get("product_name"),
                 "reason": "领星已删除(productList 不存在)· 未开工未做文案",
                 "rc": json.dumps(counts), "pj": json.dumps(payload, ensure_ascii=False)})
            for t in ORPHAN_TABLES:
                conn.execute(text(f"DELETE FROM `{t}` WHERE sku = :s"), {"s": sku})
            archived.append({"sku": sku, "productName": cand.get("product_name"), "rowCounts": counts})

    elapsed = int((time.monotonic() - t0) * 1000)
    print(f"[orphan-reconcile] archived={len(archived)} of {len(candidates)} candidates "
          f"(productList={pl_count}) in {elapsed}ms")
    return {"dryRun": False, "productListCount": int(pl_count),
            "candidateCount": len(candidates), "archivedCount": len(archived),
            "archived": archived, "elapsed_ms": elapsed}


def list_archived(engine: Engine, *, limit: int = 100, include_restored: bool = False) -> List[Dict[str, Any]]:
    ensure_archive_table(engine)
    where = "" if include_restored else " WHERE restored_at IS NULL"
    with engine.connect() as conn:
        rows = conn.execute(text(
            f"SELECT id, sku, product_name, reason, row_counts, orphaned_at, restored_at "
            f"FROM {ARCHIVE_TABLE}{where} ORDER BY orphaned_at DESC LIMIT :lim"), {"lim": int(limit)}).mappings()
        return [dict(r) for r in rows]


def restore_orphan(engine: Engine, sku: str) -> Dict[str, Any]:
    """从归档回插一个 SKU 的所有行(可恢复)。已在库里的行跳过,避免重复。"""
    ensure_archive_table(engine)
    with engine.connect() as conn:
        row = conn.execute(text(
            f"SELECT id, payload_json FROM {ARCHIVE_TABLE} "
            "WHERE sku = :s AND restored_at IS NULL ORDER BY orphaned_at DESC LIMIT 1"), {"s": sku}).fetchone()
    if not row:
        return {"restored": False, "reason": "no_archive", "sku": sku}
    arc_id, payload = row[0], json.loads(row[1])
    inserted: Dict[str, int] = {}
    with engine.begin() as conn:
        for t in ORPHAN_TABLES:
            n = 0
            for r in payload.get(t, []):
                cols = list(r.keys())
                collist = ", ".join(f"`{c}`" for c in cols)
                vallist = ", ".join(f":{c}" for c in cols)
                conn.execute(text(
                    f"INSERT IGNORE INTO `{t}` ({collist}) VALUES ({vallist})"), r)
                n += 1
            inserted[t] = n
        conn.execute(text(f"UPDATE {ARCHIVE_TABLE} SET restored_at = NOW() WHERE id = :id"), {"id": arc_id})
    return {"restored": True, "sku": sku, "inserted": inserted}


def run_scheduled(engine: Engine) -> Dict[str, Any]:
    """定时入口:直接真跑(归档+删)。"""
    return reconcile_orphans(engine, dry_run=False)


def register_scheduled_job(*, startup: bool = False, quiet: bool = False) -> None:
    """注册到 scheduler.register_application_jobs——每日对账一次。
    listing.orphan_reconcile.enabled=false 时不注册。"""
    from config import config as _cfg2
    if not bool(((_cfg2.get("listing") or {}).get("orphan_reconcile") or {}).get("enabled", True)):
        if not quiet:
            print("[orphan-reconcile] disabled by config, skip register")
        return
    try:
        from listing.db import get_db_engine
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_LISTING_ORPHAN_RECONCILE, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[orphan-reconcile] scheduler not started, skip registration")
            return

        def _managed_job():
            print("[orphan-reconcile] scheduled run started")
            try:
                res = reconcile_orphans(get_db_engine(), dry_run=False)
                print(f"[orphan-reconcile] done: {res}")
            except Exception as e:  # noqa: BLE001
                print(f"[orphan-reconcile] failed: {e}")

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_LISTING_ORPHAN_RECONCILE),
            _managed_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as e:  # noqa: BLE001
        print(f"[orphan-reconcile] scheduler register failed (ignored): {e}")
    return
