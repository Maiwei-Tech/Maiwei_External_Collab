"""定时任务注册:每周一回算上一周的实际采购。

范式抄 listing/services/lingxing_master_sync.py:258 —— 只在 scheduler 角色进程注册,
config.weekly_forecast.recalc.enabled=false 时不注册(默认 false,先手动触发验证过再开)。
"""
from __future__ import annotations

from typing import Any, Dict


def run_once(*, dry_run: bool = False) -> Dict[str, Any]:
    """跑一轮回算 —— 定时任务和手动触发端点共用这一条路径,避免两边口径漂移。"""
    from weekly_forecast import recalc
    from weekly_forecast.db import get_engine

    engine = get_engine()
    return recalc.run_weekly_job(engine, dry_run=dry_run)


def register_scheduled_job(*, startup: bool = False, quiet: bool = False) -> None:
    from config import config as _cfg
    section = ((_cfg.get("weekly_forecast") or {}).get("recalc") or {})
    if not bool(section.get("enabled", False)):
        if not quiet:
            print("[weekly-forecast-recalc] disabled by config, skip register")
        return
    try:
        from scheduler import get_scheduler
        from scheduler_admin.registry import (
            JOB_ID_WEEKLY_FORECAST_RECALC,
            get_job_definition,
        )
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[weekly-forecast-recalc] scheduler not started, skip registration")
            return

        def _managed_job():
            print("[weekly-forecast-recalc] scheduled run started")
            try:
                res = run_once(dry_run=False)
                rc = res.get("reconcile") or {}
                
                
                if abs(float(rc.get("closureResidual") or 0)) >= 0.05:
                    print(f"[weekly-forecast-recalc] ★对账未闭合 residual="
                          f"{rc.get('closureResidual')} —— 归因口径有洞,看板数据不可信")
                print(f"[weekly-forecast-recalc] done: week={res.get('weekLabel')} "
                      f"written={res.get('written')} sum={rc.get('sumOfUnits')} "
                      f"real={rc.get('weekTotalAmount')} dup={rc.get('duplicatedAmount')} "
                      f"miss={rc.get('unattributedAmount')} "
                      f"overlaps={len(rc.get('overlaps') or [])}")
            except Exception as e:  # noqa: BLE001
                print(f"[weekly-forecast-recalc] failed: {e}")

        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_WEEKLY_FORECAST_RECALC),
            _managed_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as e:  # noqa: BLE001
        print(f"[weekly-forecast-recalc] scheduler register failed (ignored): {e}")
    return
