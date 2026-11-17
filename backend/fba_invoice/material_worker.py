"""补资料后的人工发票恢复队列。自动货件仍由原 fba_automation worker 恢复。"""
from datetime import timedelta
import logging
import os

from sqlalchemy import or_, select, text, update

from fba_automation import guard, jobs
from fba_inbound.db_retry import retry_deadlock
from . import material_requests as service
from .online_tables import requests

log = logging.getLogger(__name__)


@retry_deadlock
def claim(engine):
    with engine.connect() as conn:
        candidates = list(conn.execute(select(requests.c.id, requests.c.invoice_id).where(
            requests.c.auto_job_id.is_(None), or_(requests.c.status == "QUEUED",
            (requests.c.status == "DISPATCHED") & (requests.c.dispatch_until < jobs.db_now(conn))))
            .order_by(requests.c.updated_at).limit(10)).all())
    for request_id, invoice_id in candidates:
        with engine.begin() as conn:
            guard.assert_manual_allowed(engine, conn=conn, invoice_id=invoice_id)
            invoice = service._invoice(conn, invoice_id)
            row = conn.execute(select(requests).where(requests.c.id == request_id)
                               .with_for_update()).mappings().one()
            stamp = jobs.db_now(conn)
            if row["status"] not in {"QUEUED", "DISPATCHED"}:
                continue
            if row["status"] == "DISPATCHED" and row["dispatch_until"] >= stamp:
                continue
            if invoice["attempt_count"] != row["resume_attempt"]:
                conn.execute(update(requests).where(requests.c.id == request_id).values(
                    status="SUPERSEDED", notification_state="NONE", updated_at=stamp))
                continue
            if invoice["status"] == "RUNNING":
                if invoice["updated_at"] > stamp - timedelta(minutes=10):
                    conn.execute(update(requests).where(requests.c.id == request_id).values(
                        status="DISPATCHED", dispatch_until=stamp + timedelta(minutes=10)))
                    continue
                
                conn.execute(text("UPDATE fba_invoice_run SET status='FAILED',attempt_count=attempt_count+1,"
                                  "step=NULL,error_message='补资料恢复进程中断，请重新检查',updated_at=NOW(6) "
                                  "WHERE id=:id AND attempt_count=:attempt"),
                             {"id": invoice_id, "attempt": invoice["attempt_count"]})
                invoice["status"] = "FAILED"
                invoice["attempt_count"] += 1
            if invoice["status"] == "FAILED":
                conn.execute(update(requests).where(requests.c.id == request_id).values(
                    status="SOURCE_FAILED", payload={**row["payload"], "sourceError": invoice.get("error_message") or "恢复任务中断，请重新检查"},
                    resume_attempt=invoice["attempt_count"], updated_at=stamp, **service.notification_change(row)))
                continue
            if invoice["status"] == "DONE":
                
                continue
            if invoice["status"] != "QUEUED":
                continue
            conn.execute(update(requests).where(requests.c.id == request_id).values(
                status="DISPATCHED", dispatch_until=stamp + timedelta(minutes=10), updated_at=stamp))
            return invoice_id, row["resume_attempt"]
    return None


@retry_deadlock
def claim_comment(engine):
    """只认领在线资料审计中已完成文件、尚未完成回传的人工任务。"""
    with engine.connect() as conn:
        stamp = jobs.db_now(conn)
        candidates = list(conn.execute(text(
            "SELECT mr.id, mr.invoice_id, mr.invoice_attempt FROM fba_invoice_material_request mr "
            "JOIN fba_invoice_run inv ON inv.id=mr.invoice_id AND inv.attempt_count=mr.invoice_attempt "
            "WHERE mr.auto_job_id IS NULL AND mr.status='GENERATED' AND inv.status='DONE' "
            "AND inv.updated_at<:cutoff AND (mr.dispatch_until IS NULL OR mr.dispatch_until<:stamp) "
            "ORDER BY mr.updated_at LIMIT 10"), {"cutoff": stamp - timedelta(minutes=10), "stamp": stamp}).mappings())
    for candidate in candidates:
        with engine.begin() as conn:
            invoice_id, attempt = candidate["invoice_id"], candidate["invoice_attempt"]
            guard.assert_manual_allowed(engine, conn=conn, invoice_id=invoice_id)
            invoice = service._invoice(conn, invoice_id)
            row = conn.execute(select(requests).where(requests.c.id == candidate["id"])
                               .with_for_update()).mappings().one()
            stamp = jobs.db_now(conn)
            if (invoice["status"] != "DONE" or invoice["attempt_count"] != attempt
                    or invoice["updated_at"] >= stamp - timedelta(minutes=10)
                    or row["status"] != "GENERATED" or row["auto_job_id"] is not None
                    or row["dispatch_until"] and row["dispatch_until"] >= stamp):
                continue
            conn.execute(update(requests).where(requests.c.id == row["id"]).values(
                dispatch_until=stamp + timedelta(minutes=10), updated_at=stamp))
            return invoice_id, attempt
    return None


def tick():
    from .online_settings import enabled, require_schema
    if os.environ.get("PORTAL_PROCESS_ROLE", "").strip() != "scheduler" or not enabled():
        return
    from listing.db import get_db_engine
    engine = get_db_engine()
    try:
        require_schema(engine)
        
        item = claim(engine)
        if item:
            from .service import run_invoice
            run_invoice(engine, *item, require_online=True)
        else:
            item = claim_comment(engine)
            if item:
                from .service import resume_comment
                resume_comment(engine, *item)
    except Exception as error:
        log.error("event=fba_invoice.material_tick.failed error_type=%s", type(error).__name__)
