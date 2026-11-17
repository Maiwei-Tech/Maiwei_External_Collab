"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import time
from typing import Any, Dict, List

from sqlalchemy import text
from sqlalchemy.engine import Engine


DEFAULT_MARKETPLACES = ("A39IBJ37TRP1C6", "A1F83G8C2ARO7P", "A1PA6795UKMFR9")
MAX_PER_MARKETPLACE = 400      
SLEEP_BETWEEN = 0.4            


def _common_pts(engine: Engine, marketplace_id: str) -> List[str]:
    """该站点已缓存过的 PT 全集(= 我们用过的类目)。近期提交过的排前面(优先保鲜)。"""
    with engine.connect() as conn:
        rows = conn.execute(text(
            """
            SELECT product_type, MAX(recent) AS recent FROM (
                SELECT product_type, 1 AS recent FROM amazon_listing_submission_events
                  WHERE marketplace_id=:mp AND product_type IS NOT NULL AND product_type<>''
                    AND created_at >= DATE_SUB(NOW(), INTERVAL 60 DAY)
                UNION ALL
                SELECT DISTINCT product_type, 0 AS recent FROM amazon_pt_schema
                  WHERE marketplace_id=:mp AND product_type IS NOT NULL AND product_type<>''
            ) t
            GROUP BY product_type
            ORDER BY recent DESC, product_type ASC
            """
        ), {"mp": marketplace_id}).all()
    return [str(r[0]) for r in rows if r[0]]


def refresh_common_schemas(
    engine: Engine,
    *,
    marketplaces=DEFAULT_MARKETPLACES,
    max_per_marketplace: int = MAX_PER_MARKETPLACE,
    sleep_between: float = SLEEP_BETWEEN,
) -> Dict[str, Any]:
    """逐个 force_refresh 常用 PT 的 schema。返回各站点刷新计数。"""
    from listing.services import schema_cache as sc

    summary: Dict[str, Any] = {}
    for mp in marketplaces:
        pts = _common_pts(engine, mp)[: max(0, int(max_per_marketplace))]
        ok = fail = changed = 0
        for pt in pts:
            try:
                res = sc.get_schema(
                    engine, product_type=pt, marketplace_id=mp,
                    locale=sc.language_tag_for_marketplace(mp), force_refresh=True,
                )
                ok += 1
                
                if str((res or {}).get("source") or "").startswith("live"):
                    changed += 1
            except Exception as exc:  # noqa: BLE001
                fail += 1
                print(f"[schema-refresh] {pt}/{mp} failed: {str(exc)[:100]}")
            if sleep_between:
                time.sleep(sleep_between)
        summary[mp] = {"pts": len(pts), "ok": ok, "fail": fail, "changed": changed}
        print(f"[schema-refresh] {mp}: refreshed {ok}/{len(pts)} (changed={changed}, failed={fail})")
    return summary


def run_schema_refresh_job(engine: Engine) -> Dict[str, Any]:
    """定时任务入口。"""
    return refresh_common_schemas(engine)


def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    """注册「Listing schema 保鲜」任务。"""
    try:
        from listing.db import get_db_engine
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_LISTING_SCHEMA_REFRESH, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[schema-refresh] scheduler not started, skip registration")
            return

        def _managed_job():
            try:
                summary = run_schema_refresh_job(get_db_engine())
                print(f"[schema-refresh] completed {summary}")
            except Exception as exc:
                print(f"[schema-refresh] failed: {exc}")
                raise

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_LISTING_SCHEMA_REFRESH),
            _managed_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as exc:
        print(f"[schema-refresh] register failed (non-fatal): {exc}")
