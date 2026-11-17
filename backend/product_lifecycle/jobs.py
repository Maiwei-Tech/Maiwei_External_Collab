
"""产品生命全周期的定时任务注册。

`backend/scheduler.py` 的 lifespan 里调 `register_scheduled_job()`。
★ 光写 register_scheduled_job 而不在 scheduler.py 接线 = 任务永远不跑
  (这个仓库有专门的测试盯这条,别只写一半)。

★ 默认**关闭**(default_enabled=False):跑批要扫多张大表(fba_in 已改按天增量),
  得由人在调度台上确认开启,不能一部署就自己跑起来。
"""
from __future__ import annotations


def run_rebuild() -> dict:
    """采集锚点 → 标注数据边界 → 物化时间轴。返回摘要给调度台看。"""
    from listing.db import get_db_engine
    from product_lifecycle.services import lifecycle_collect as lc
    from product_lifecycle.services import lifecycle_materialize as lm

    engine = get_db_engine()
    res = lc.collect(engine)
    boundaries = lc.mark_boundaries(engine)
    mat = lm.materialize(engine)
    s = lm.summary(engine)
    return {
        "collectors": len(res["stats"]),
        "collectorErrors": res["errors"],          
        "failed": len(res["errors"]),              
        "boundaryMarked": boundaries,
        "materialized": mat["rows"],
        "seconds": mat["seconds"],
        "total": s["coverage"].get("total", 0),
        "negativeDurations": s["negative_durations"],
    }


def _managed_job() -> dict:
    try:
        out = run_rebuild()
        print(f"[lifecycle] rebuilt {out['total']:,} SKU, "
              f"{out['materialized']:,} rows, {out['seconds']}s, "
              f"errors={len(out['collectorErrors'])}")
        for e in out["collectorErrors"]:
            print(f"[lifecycle]   ✗ {e.get('collector')}: {e.get('error')}")
        
        return out
    except Exception as exc:                                    # noqa: BLE001
        print(f"[lifecycle] failed: {exc}")
        raise


def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    try:
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_LIFECYCLE_REBUILD, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[lifecycle] scheduler not started, skip registration")
            return

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_LIFECYCLE_REBUILD),
            _managed_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as exc:                                    # noqa: BLE001
        print(f"[lifecycle] register failed (non-fatal): {exc}")
