"""共享业务入口占用保护；未部署新表时原人工功能继续运行。"""
from __future__ import annotations

import threading
import time
import weakref
from contextlib import contextmanager
from contextvars import ContextVar

_actor = ContextVar("fba_automation_actor", default=None)


def current_job():
    actor = _actor.get()
    return actor[0] if actor else None


def assert_actor(engine, *, conn=None):
    actor = _actor.get()
    if actor and actor[1] is not None:
        from .jobs import assert_lease
        assert_lease(engine, actor[0], actor[1], actor[2], conn=conn)


@contextmanager
def worker_access(job_id, version=None, owner=None):
    token = _actor.set((job_id, version, owner))
    try:
        yield
    finally:
        _actor.reset(token)

from sqlalchemy import and_, inspect, or_, select, text, update
from sqlalchemy.exc import NoInspectionAvailable

from .errors import AutomationLocked, recovery_message
from .tables import jobs

_cache = weakref.WeakKeyDictionary()
_cache_lock = threading.Lock()


def schema_available(engine, *, conn=None) -> bool:
    with _cache_lock:
        try:
            cached = _cache.get(engine)
        except TypeError:
            cached = None
        if cached and time.monotonic() - cached[0] < 5:
            return cached[1]
    try:
        available = inspect(conn if conn is not None else engine).has_table(jobs.name)
    except NoInspectionAvailable:
        
        return False
    with _cache_lock:
        try:
            _cache[engine] = (time.monotonic(), available)
        except TypeError:
            pass
    return available


def linked_job(engine, *, run_id=None, invoice_id=None, shop=None, fingerprint=None, conn=None):
    if not schema_available(engine, conn=conn):
        return None
    filters = []
    if run_id is not None:
        filters.append(jobs.c.run_id == run_id)
    if invoice_id is not None:
        filters.append(jobs.c.invoice_id == invoice_id)
    if shop is not None and fingerprint is not None:
        filters.append(and_(jobs.c.shop_name == shop, jobs.c.plan_fingerprint == fingerprint))
    if not filters:
        return None
    query = select(jobs).where(or_(*filters))
    if conn is not None:
        row = conn.execute(query.with_for_update()).mappings().first()
    else:
        with engine.connect() as reader:
            row = reader.execute(query).mappings().first()
    return dict(row) if row else None


def assert_manual_allowed(engine, **identity) -> None:
    assert_actor(engine, conn=identity.get("conn"))
    row = linked_job(engine, **identity)
    if row and row["lock_active"] and current_job() != row["id"]:
        raise AutomationLocked("这票货由 FBA 自动服务处理，请到「FBA 自动服务任务」核实或恢复")


def is_locked(engine, **identity) -> bool:
    row = linked_job(engine, **identity)
    return bool(row and row["lock_active"])


def attach_summaries(engine, items, kind="run"):
    if not items:
        return items
    from fba_inbound.runs import CONFIRMATION_REVIEW
    from .handoff import forced_run
    
    
    guarded_replans = {
        item["id"]: item for item in items if kind == "run" and item.get("canReplan")
        and (item.get("shipmentConfirmationIds") or item.get("step") == CONFIRMATION_REVIEW)
    }
    for item in guarded_replans.values():
        item["canReplan"] = False
    if not schema_available(engine):
        return items
    column = jobs.c.run_id if kind == "run" else jobs.c.invoice_id
    with engine.connect() as conn:
        rows = list(conn.execute(select(jobs)
                            .where(column.in_([int(i["id"]) for i in items]))).mappings())
        from .handoff import reason
        linked = {}
        for row in rows:
            guarded = guarded_replans.get(row[column.name])
            if guarded:
                guarded["canReplan"] = forced_run(row, {"id": guarded["id"], "attempt_count": guarded["attemptCount"]})
            can_takeover = reason(conn, row, kind) is None
            linked[row[column.name]] = {
                "jobId": row["id"], "status": row["status"], "locked": bool(row["lock_active"]),
                "canTakeover": can_takeover,
                "step": row["step"],
                "errorMessage": recovery_message(row["error_message"], can_takeover=can_takeover) or None,
            }
    for item in items:
        if int(item["id"]) in linked:
            item["automationJob"] = linked[int(item["id"])]
    return items


def protect_claim(engine, conn, shop, fingerprint, existing_id, *, owner=None, serial=None, run=None):
    """在旧货件唯一键事务内重查占用，自动任务不接管任何人工历史行。"""
    row = linked_job(engine, conn=conn, shop=shop, fingerprint=fingerprint)
    if row and not current_job() and row["status"] in {"FAILED", "PARTIAL_SUCCESS"}:
        from .handoff import take
        take(conn, row, "run", owner=owner, serial=serial, run=run)
        return True
    if row and row["lock_active"] and current_job() != row["id"]:
        raise AutomationLocked("这票货已交给 FBA 自动服务处理")
    if current_job() and existing_id is not None:
        raise AutomationLocked("同票货已有人工记录，自动服务不能接管或清空原计划")
    return False


def takeover_invoice(engine, conn, shop, fingerprint, *, owner, serial, fba_code, run_id):
    if current_job() or not schema_available(engine, conn=conn):
        return fba_code, run_id
    from .handoff import lock_run, take
    
    run = lock_run(conn, shop, fingerprint)
    row = linked_job(engine, conn=conn, shop=shop, fingerprint=fingerprint)
    if row and row["status"] in {"FAILED", "PARTIAL_SUCCESS"}:
        fba_code = take(conn, row, "invoice", owner=owner, serial=serial, run=run, fba_code=fba_code)
        run_id = row["run_id"] or run_id
        if row["invoice_id"]:
            conn.execute(text("UPDATE fba_invoice_run SET status = 'FAILED', step = NULL "
                              "WHERE id = :id AND status IN ('QUEUED', 'RUNNING')"), {"id": row["invoice_id"]})
    elif row and row["status"] == "MANUAL_TAKEN_OVER":
        if serial != row["serial_number"]:
            if run_id is not None:
                raise AutomationLocked("当前发票的审批与关联货件不一致，请核对审批编号")
            
            return fba_code, None
        shipment_owner = (row["owner_feishu_uid"] or row["inputs"].get("manualTakeover", {}).get("owner")
                          or (run or {}).get("owner_feishu_uid"))
        if not shipment_owner and run_id is None:
            return fba_code, None
        if owner != shipment_owner:
            raise AutomationLocked("请使用原审批及其发起人身份处理这票发票")
        from .handoff import _codes
        forced = row["inputs"].get("manualTakeover", {}).get("forced")
        codes = [] if forced else row["artifacts"].get("shipments", [])
        if run and run["serial_number"] == serial and run.get("owner_feishu_uid") == owner:
            if run["status"] == "COMPLETED" and _codes(run):
                codes = _codes(run)
                run_id = run["id"]
            elif forced:
                codes = _codes(run)
        if codes:
            if len(codes) != 1 or (fba_code and fba_code != codes[0]):
                raise AutomationLocked("请沿用原货件号生成这票发票")
            fba_code = codes[0]
        if row["invoice_id"] and row["inputs"].get("invoiceAttempt"):
            
            conn.execute(text(
                "UPDATE fba_invoice_run SET status='FAILED', step=NULL "
                "WHERE id=:id AND attempt_count=:attempt AND status IN ('QUEUED', 'RUNNING')"
            ), {"id": row["invoice_id"], "attempt": row["inputs"]["invoiceAttempt"]})
        run_id = run_id or row["run_id"]
    return fba_code, run_id


def link_record(engine, conn, record_id, kind, attempt):
    if not current_job():
        return
    from .jobs import db_now
    from .errors import LeaseLost

    actor = _actor.get()
    row = conn.execute(select(jobs).where(jobs.c.id == actor[0]).with_for_update()).mappings().one()
    if row["version"] != actor[1] or row["lease_owner"] != actor[2] or row["lease_until"] <= db_now(conn):
        raise LeaseLost()
    table, column, key = (
        ("fba_shipment_run", "run_id", "runAttempt") if kind == "run"
        else ("fba_invoice_run", "invoice_id", "invoiceAttempt")
    )
    conn.execute(text("UPDATE " + table + " SET automation_job_id = :job WHERE id = :id"),
                 {"job": actor[0], "id": record_id})
    conn.execute(update(jobs).where(jobs.c.id == actor[0]).values(**{
        column: record_id, "inputs": {**row["inputs"], key: attempt}, "updated_at": db_now(conn),
    }))


def protect_invoice(engine, conn, instance, vendor, fingerprint):
    if not current_job():
        return
    
    row = conn.execute(text(
        "SELECT id FROM fba_invoice_run WHERE instance_code = :ic AND vendor = :v "
        "AND plan_fingerprint = :fp FOR UPDATE"
    ), {"ic": instance, "v": vendor, "fp": fingerprint}).first()
    if row:
        raise AutomationLocked("该审批已有人工发票记录，自动服务不能覆盖")
