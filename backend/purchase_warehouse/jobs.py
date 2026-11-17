"""See the collaboration README for environment and data scope."""

import os


def _is_scheduler_process() -> bool:
    """See the collaboration README for environment and data scope."""
    return os.environ.get("PORTAL_PROCESS_ROLE") == "scheduler"


def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    """注册到主站 backend/scheduler.py 单例。幂等:重发用领星 set_product_storage(设同值无副作用)、
    自动重试次数上限防死循环。失败不阻塞 lifespan(整体 try/except)。
    只在 scheduler 进程注册(见 _is_scheduler_process)。"""
    if not _is_scheduler_process():
        return
    try:
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_PW_LINGXING_RETRY, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[pw-lingxing-retry] scheduler not started, skip registration")
            return
        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_PW_LINGXING_RETRY),
            _job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as e:
        print(f"[pw-lingxing-retry] register failed (non-fatal): {e}")
    return


def _job() -> dict:
    """See the collaboration README for environment and data scope."""
    if not _is_scheduler_process():
        return {"skipped": "not_scheduler_process"}
    from database import SessionLocal

    if SessionLocal is None:
        return {"skipped": "no_session"}
    from purchase_warehouse.qc.service import retry_failed_lingxing_units

    db = SessionLocal()
    try:
        return retry_failed_lingxing_units(db, limit=20)
    finally:
        db.close()





def resync_failed_inbound(
    db,
    limit: int = 50,
    max_attempts: int = 5,
    client=None,
) -> dict:
    """See the collaboration README for environment and data scope."""
    from purchase_warehouse.inbound.models import WarehouseInboundRecord
    from purchase_warehouse.inbound.service import retry_inbound_push

    lx = client
    if lx is None:
        from purchase_warehouse import lingxing_openapi as _lx

        lx = _lx
    if not lx.is_configured():
        return {"skipped": True, "reason": "not_configured"}
    rows = (
        db.query(WarehouseInboundRecord)
        .filter(
            WarehouseInboundRecord.lingxing_order_sn.is_(None),
            WarehouseInboundRecord.good_num > 0,
            WarehouseInboundRecord.lingxing_json["offline_completed"]["at"].as_string().is_(None),
        )
        .order_by(WarehouseInboundRecord.id.desc())
        .limit(2000)
        .all()
    )
    stat = {"scanned": 0, "retried": 0, "ok": 0, "failed": 0, "gave_up": 0}
    for rec in rows:
        lxs = rec.lingxing_json if isinstance(rec.lingxing_json, dict) else {}
        if lxs.get("ok") is True or lxs.get("offline_completed"):
            continue
        stat["scanned"] += 1
        if lxs.get("retry_blocked"):
            stat["blocked"] = stat.get("blocked", 0) + 1
            continue
        attempts = int(lxs.get("attempts") or 0)
        if attempts >= max_attempts:
            stat["gave_up"] += 1
            continue
        if stat["retried"] >= limit:
            break
        res = retry_inbound_push(db, rec.id, client=client)
        stat["retried"] += 1
        stat["ok" if (res.get("lingxing") or {}).get("ok") else "failed"] += 1
    return stat


def register_inbound_retry_job(*, startup: bool = True, quiet: bool = False) -> None:
    """注册入库补推到主站 backend/scheduler.py 单例(与上面的质检补推是两个独立 job)。

    幂等:重发复用原幂等码交领星判重、attempts 上限防死循环。
    失败不阻塞 lifespan(整体 try/except)。
    """
    try:
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_PW_INBOUND_RETRY, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[pw-inbound-retry] scheduler not started, skip registration")
            return
        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_PW_INBOUND_RETRY),
            _inbound_job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as e:
        print(f"[pw-inbound-retry] register failed (non-fatal): {e}")
    return


def _inbound_job() -> dict | None:
    """See the collaboration README for environment and data scope."""
    from database import SessionLocal
    from config import config

    if SessionLocal is None:
        print("[pw-inbound-retry] SessionLocal 为 None(init_db 还没跑),跳过本次")
        return
    cfg = (config.get("purchase_warehouse") or {}).get("inbound_retry") or {}
    try:
        max_attempts = int(cfg.get("max_attempts") or 5)
    except (TypeError, ValueError):
        max_attempts = 5
    db = SessionLocal()
    try:
        res = resync_failed_inbound(db, limit=50, max_attempts=max_attempts)
        print(f"[pw-inbound-retry] done: {res}")
        return res
    except Exception as e:
        print(f"[pw-inbound-retry] job failed: {e}")
    finally:
        db.close()
