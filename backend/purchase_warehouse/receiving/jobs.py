"""See the collaboration README for environment and data scope."""


def register_scheduled_job(*, startup: bool = True, quiet: bool = False) -> None:
    try:
        from scheduler import get_scheduler
        from scheduler_admin.registry import JOB_ID_PW_PENDING_MATCH_RETRY, get_job_definition
        from scheduler_admin.service import register_managed_job

        scheduler = get_scheduler()
        if scheduler is None:
            if not quiet:
                print("[pw-pending-match] scheduler not started, skip registration")
            return
        register_managed_job(
            scheduler,
            get_job_definition(JOB_ID_PW_PENDING_MATCH_RETRY),
            _job,
            startup=startup,
            quiet=quiet,
        )
    except Exception as e:
        print(f"[pw-pending-match] register failed (non-fatal): {e}")
    return


def _job() -> None:
    from database import SessionLocal

    if SessionLocal is None:
        print("[pw-pending-match] SessionLocal 为 None(init_db 还没跑),跳过本次")
        return
    db = SessionLocal()
    try:
        from purchase_warehouse.receiving.service import retry_pending_matches

        res = retry_pending_matches(db, limit=200)
        print(f"[pw-pending-match] done: {res}")
    except Exception as e:
        print(f"[pw-pending-match] job failed: {e}")
    finally:
        db.close()
