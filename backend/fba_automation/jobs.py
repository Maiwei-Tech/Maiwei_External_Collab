"""自动任务持久状态；事务只处理本库，不跨网络持有锁。"""
from __future__ import annotations

import hashlib
import logging
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta

from sqlalchemy import and_, func, insert, select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from fba_inbound import approval_guard
from fba_inbound.approval import ApprovalNotFound, fetch_approval
from fba_inbound.db_retry import retry_deadlock
from fba_inbound.errors import display_saved_fba_error

from .catalog_report import catalog_report
from .errors import AutomationError, LeaseLost
from .tables import deliveries, events, jobs, metadata, steps

QUEUED, RUNNING, FAILED = "QUEUED", "RUNNING", "FAILED"
PARTIAL, UNKNOWN, COMPLETED = "PARTIAL_SUCCESS", "NEEDS_RECONCILIATION", "COMPLETED"
MANUAL = "MANUAL_TAKEN_OVER"
WAITING_DATA = "WAITING_DATA"
STATUSES = {QUEUED, RUNNING, FAILED, PARTIAL, UNKNOWN, COMPLETED, MANUAL, WAITING_DATA}
LEASE_SECONDS = 120
logger = logging.getLogger(__name__)


def db_now(conn):
    value = conn.execute(text("SELECT CURRENT_TIMESTAMP")).scalar_one()
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))


def require_schema(engine):
    from sqlalchemy import inspect

    inspector = inspect(engine)
    missing = [t.name for t in metadata.sorted_tables if not inspector.has_table(t.name)]
    for name in ("fba_shipment_run", "fba_invoice_run"):
        if not inspector.has_table(name):
            missing.append(name)
        elif "automation_job_id" not in {c["name"] for c in inspector.get_columns(name)}:
            missing.append(name + ".automation_job_id")
    if missing:
        raise AutomationError("SCHEMA_NOT_READY", "自动服务业务库迁移尚未完成")


def get(engine, job_id, *, client_id=None):
    where = jobs.c.id == job_id
    if client_id is not None:
        where = and_(where, jobs.c.client_id == client_id)
    with engine.connect() as conn:
        row = conn.execute(select(jobs).where(where)).mappings().first()
    if row and client_id is not None and row["client_id"] != client_id:
        
        return None
    return dict(row) if row else None


def assert_not_voided(engine, row):
    """停止已作废货件的旧任务；也兼容仅在货件行留了作废证据的旧版本。"""
    from fba_inbound.amazon_void import marker

    voided = row["inputs"].get("amazonVoided")
    if not voided and row["run_id"]:
        with engine.connect() as conn:
            run = conn.execute(text(
                "SELECT inbound_plan_id, proposal FROM fba_shipment_run WHERE id=:id"
            ), {"id": row["run_id"]}).mappings().first()
        voided = run is not None and marker(run)
    if voided:
        raise AutomationError("JOB_VOIDED", "原货件已在 Amazon 作废，此自动任务已停止，不能恢复或继续发布旧附件。")


def _same(row, client_id, serial, digest, filename):
    if (row["client_id"], row["serial_number"], row["file_sha256"], row["filename"]) != (
        client_id, serial, digest, filename,
    ):
        raise AutomationError("PLAN_CONFLICT", "同票货已存在其他审批、调用方或不同原件的任务")
    return row, True


def register(engine, *, client_id, serial, plan, filename, content, plan_file, job_id, limit=20, logistics=None,
             resubmission=None):
    """See the collaboration README for environment and data scope."""
    digest = hashlib.sha256(content).hexdigest()

    @retry_deadlock
    def attempt(evidence=None):
        with _approval_transaction(engine, plan.shop_name, serial, extra_lock="fba_automation.register") as conn:
            result = _register_locked(
                conn, plan=plan, serial=serial, client_id=client_id, filename=filename,
                digest=digest, plan_file=plan_file, job_id=job_id, limit=limit, logistics=logistics,
            )
            if not result[1] and evidence is None:
                
                from fba_inbound.amazon_void import marker
                previous = conn.execute(text(
                    "SELECT inbound_plan_id, proposal FROM fba_shipment_run "
                    "WHERE shop_name=:shop AND serial_number=:serial"
                ), {"shop": plan.shop_name, "serial": serial}).mappings().all()
                proofs = {r["inbound_plan_id"]: proof for r in previous if (proof := marker(r))}
                if proofs:
                    evidence = {"voidedPlans": proofs}
            if evidence and not result[1]:
                plans = "、".join((evidence.get("voidedPlans") or {}).keys())
                event_in_transaction(conn, result[0]["id"], "audit",
                    f"原货件在 Amazon 已作废（入仓计划 {plans}），已按修正表重新接单；旧货件号仅作历史。",
                    detail={"voidedPlans": evidence.get("voidedPlans"), "action": "amazon-voided"})
            if resubmission and not result[1]:
                event_in_transaction(conn, result[0]["id"], "audit", "管理员使用原审批和打包表重新提交自动发货",
                                     detail=resubmission)
            return result

    identity = and_(jobs.c.shop_name == plan.shop_name, jobs.c.plan_fingerprint == plan.fingerprint)
    try:
        try:
            return attempt()
        except AutomationError as error:
            if error.code != "APPROVAL_RUN_CONFLICT":
                raise
            from fba_inbound.amazon_void import release

            evidence = release(engine, plan.shop_name, serial, plan.fingerprint)
            if not evidence:
                raise
            return attempt(evidence)
    except IntegrityError:
        with engine.connect() as conn:
            row = conn.execute(select(jobs).where(identity)).mappings().first()
        if not row:
            raise
        return _same(dict(row), client_id, serial, digest, filename)


def _register_locked(conn, *, plan, serial, client_id, filename, digest, plan_file, job_id, limit, logistics):
    
    same_file = conn.execute(select(jobs).where(jobs.c.file_sha256 == digest)).mappings().first()
    if same_file:
        return _same(dict(same_file), client_id, serial, digest, filename)
    
    suffix = " FOR UPDATE" if conn.engine.dialect.name == "mysql" else ""
    manual = conn.execute(text(
        "SELECT id FROM fba_shipment_run WHERE shop_name = :shop AND plan_fingerprint = :fp" + suffix
    ), {"shop": plan.shop_name, "fp": plan.fingerprint}).first()
    identity = and_(jobs.c.shop_name == plan.shop_name, jobs.c.plan_fingerprint == plan.fingerprint)
    row = conn.execute(select(jobs).where(identity).with_for_update()).mappings().first()
    if row:
        return _same(dict(row), client_id, serial, digest, filename)
    if conn.execute(select(func.count()).select_from(jobs).where(jobs.c.status == QUEUED)).scalar_one() >= limit:
        raise AutomationError("QUEUE_FULL", "自动服务队列已满，请稍后提交")
    if manual:
        raise AutomationError("MANUAL_RUN_CONFLICT", f"同票货已存在人工记录 {manual[0]}，请从 FBA 补货入库页面处理",
                              context={"manualRunId": int(manual[0])})
    _reject_manual_invoice(conn, plan.shop_name, plan.fingerprint)
    approval_guard.check(conn, plan.shop_name, serial, plan.fingerprint)
    stamp = db_now(conn)
    data = dict(
        id=job_id, client_id=client_id, serial_number=serial,
        shop_name=plan.shop_name, plan_fingerprint=plan.fingerprint,
        file_sha256=digest, filename=filename, plan_file=plan_file,
        inputs={"shipDate": plan.ship_date.isoformat(), **({"logistics": logistics} if logistics else {})},
        status=QUEUED, step="等待执行",
        artifacts={}, lock_active=True, version=0, attempt=1,
        created_at=stamp, updated_at=stamp,
    )
    conn.execute(insert(jobs).values(**data))
    return data, False


def _reject_manual_invoice(conn, shop, fingerprint, own_id=None):
    row = conn.execute(text(
        "SELECT id FROM fba_invoice_run WHERE shop_name = :shop AND plan_fingerprint = :fp "
        "AND (:own_id IS NULL OR id <> :own_id) LIMIT 1"
    ), {"shop": shop, "fp": fingerprint, "own_id": own_id}).first()
    if row:
        raise AutomationError("MANUAL_INVOICE_CONFLICT", "同票货已有人工发票，自动服务不占用原记录，请从原页面处理")


@contextmanager
def _approval_transaction(engine, shop, serial, *, extra_lock=None):
    try:
        with approval_guard.transaction(engine, shop, serial, extra_lock=extra_lock) as conn:
            yield conn
    except approval_guard.ApprovalBusy as error:
        raise AutomationError("QUEUE_BUSY", str(error)) from None
    except approval_guard.ApprovalConflict as error:
        raise AutomationError("APPROVAL_RUN_CONFLICT", str(error)) from None


def replace_input(engine, job_id, *, client_id, plan, filename, content, plan_file, actor, logistics=None):
    row = get(engine, job_id, client_id=client_id)
    if not row:
        raise AutomationError("NOT_FOUND", "找不到任务")
    assert_not_voided(engine, row)
    if row["status"] != FAILED or row["inputs"].get("amazonStarted") or all_steps(engine, job_id):
        raise AutomationError("REPLACE_INPUT_BLOCKED", "已经发出过 Amazon 写请求或尚待核实，不能替换原件")
    if (row["shop_name"], row["plan_fingerprint"]) != (plan.shop_name, plan.fingerprint):
        raise AutomationError("INPUT_IDENTITY_CHANGED", "替换原件必须仍是同票货；实物指纹改变请新提交")
    previous = {key: row[key] for key in ("filename", "file_sha256", "plan_file")}
    with _approval_transaction(engine, row["shop_name"], row["serial_number"]) as conn:
        reject_related_manual_run(conn, row, "REPLACE_INPUT_BLOCKED")
        approval_guard.check(conn, row["shop_name"], row["serial_number"], row["plan_fingerprint"],
                             own_job_id=row["id"], own_run_id=row["run_id"])
        inputs = {"shipDate": plan.ship_date.isoformat(), **({"logistics": logistics} if logistics else {}),
                  "replaced": row["inputs"].get("replaced", []) + [previous]}
        if row["run_id"]:
            attempt = row["inputs"].get("runAttempt")
            if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 1:
                raise AutomationError("REPLACE_INPUT_BLOCKED", "原货件恢复信息不完整，请先核实，不能替换原件")
            inputs["runAttempt"] = attempt
        count = conn.execute(update(jobs).where(
            jobs.c.id == job_id, jobs.c.client_id == client_id,
            jobs.c.status == FAILED, jobs.c.version == row["version"],
        ).values(
            filename=filename, file_sha256=hashlib.sha256(content).hexdigest(), plan_file=plan_file,
            inputs=inputs, version=row["version"] + 1, updated_at=db_now(conn),
        )).rowcount
    if not count:
        raise AutomationError("STATE_CHANGED", "任务状态已变化，请刷新")
    event(engine, job_id, "audit", "已显式替换原件，仍需请求安全重试",
          detail={"actor": actor, "oldFilename": row["filename"], "newFilename": filename})
    return get(engine, job_id, client_id=client_id)


def find_file(engine, digest):
    with engine.connect() as conn:
        row = conn.execute(select(jobs).where(jobs.c.file_sha256 == digest)).mappings().first()
    return dict(row) if row else None


def find_plan(engine, shop, fingerprint):
    with engine.connect() as conn:
        row = conn.execute(select(jobs).where(
            jobs.c.shop_name == shop, jobs.c.plan_fingerprint == fingerprint,
        )).mappings().first()
    return dict(row) if row else None


@retry_deadlock
def patch(engine, job_id, *, version=None, owner=None, **values):
    with engine.begin() as conn:
        filters = [jobs.c.id == job_id]
        if version is not None:
            filters.append(jobs.c.version == version)
        if owner is not None:
            filters.extend((jobs.c.lease_owner == owner, jobs.c.lease_until > db_now(conn)))
        values["updated_at"] = db_now(conn)
        count = conn.execute(update(jobs).where(*filters).values(**values)).rowcount
    if not count:
        raise LeaseLost()


def claim_next(engine, owner):
    with engine.begin() as conn:
        row = conn.execute(
            select(jobs).where(jobs.c.status == QUEUED)
            .order_by(jobs.c.created_at, jobs.c.id).limit(1).with_for_update(skip_locked=True)
        ).mappings().first()
        if not row:
            return None
        stamp = db_now(conn)
        changed = conn.execute(update(jobs).where(
            jobs.c.id == row["id"], jobs.c.status == QUEUED, jobs.c.version == row["version"],
        ).values(
            status=RUNNING, version=row["version"] + 1, lease_owner=owner,
            lease_until=stamp + timedelta(seconds=LEASE_SECONDS), heartbeat_at=stamp, updated_at=stamp,
        )).rowcount
        if not changed:
            return None
        job_id = row["id"]
    return get(engine, job_id)


def heartbeat(engine, job_id, version, owner):
    with engine.begin() as conn:
        stamp = db_now(conn)
        count = conn.execute(update(jobs).where(
            jobs.c.id == job_id, jobs.c.version == version, jobs.c.lease_owner == owner,
            jobs.c.status == RUNNING, jobs.c.lease_until > stamp,
        ).values(heartbeat_at=stamp, lease_until=stamp + timedelta(seconds=LEASE_SECONDS))).rowcount
    if not count:
        raise LeaseLost()


def assert_lease(engine, job_id, version, owner, *, conn=None):
    from contextlib import nullcontext
    
    with (nullcontext(conn) if conn is not None else engine.connect()) as reader:
        query = select(jobs.c.inputs).where(
            jobs.c.id == job_id, jobs.c.version == version, jobs.c.lease_owner == owner,
            jobs.c.status == RUNNING, jobs.c.lease_until > db_now(reader),
        )
        row = reader.execute(query.with_for_update() if conn is not None else query).first()
    if not row or row[0].get("amazonVoided"):
        raise LeaseLost()


def latest_step(engine, job_id, key):
    with engine.connect() as conn:
        row = conn.execute(select(steps).where(
            steps.c.job_id == job_id, steps.c.step_key == key,
        ).order_by(steps.c.attempt.desc()).limit(1)).mappings().first()
    return dict(row) if row else None


def all_steps(engine, job_id):
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(
            select(steps).where(steps.c.job_id == job_id).order_by(steps.c.created_at, steps.c.id)
        ).mappings()]


def begin_step(engine, job, owner, key, request_hash, *, transport_start=None, previous_transport_hash=None,
               create_evidence=None):
    assert_lease(engine, job["id"], job["version"], owner)
    old = latest_step(engine, job["id"], key)
    refresh_transport = (
        key.startswith("generate_transportation_options:") and transport_start
        and old and old["state"] == "FAILED" and old["request_hash"] == previous_transport_hash
    )
    if old and old["request_hash"] != request_hash and not refresh_transport:
        raise AutomationError("STEP_INPUT_CHANGED", "恢复输入与原操作不一致，停止执行", unknown=True)
    if old and old["state"] == "SUCCEEDED":
        return old, True
    if old and old["state"] in {"PREPARED", "SUBMITTED", "UNKNOWN"}:
        raise AutomationError("STEP_UNKNOWN", "原操作结果尚未确定，先核实再恢复", unknown=True)
    step_id = str(uuid.uuid4())
    with engine.begin() as conn:
        assert_lease(engine, job["id"], job["version"], owner, conn=conn)
        stamp = db_now(conn)
        if transport_start:
            
            inputs = conn.execute(select(jobs.c.inputs).where(jobs.c.id == job["id"])).scalar_one()
            inputs = {**inputs, "transportStarts": {**inputs.get("transportStarts", {}), key: transport_start}}
            conn.execute(update(jobs).where(jobs.c.id == job["id"]).values(inputs=inputs, updated_at=stamp))
        conn.execute(insert(steps).values(
            id=step_id, job_id=job["id"], step_key=key,
            attempt=(old["attempt"] + 1 if old else 1), state="PREPARED",
            request_hash=request_hash, created_at=stamp, updated_at=stamp,
            response={"createEvidence": create_evidence} if create_evidence else None,
        ))
    return {"id": step_id}, False


def finish_step(engine, job, owner, step_id, state, response=None, operation_id=None):
    with engine.begin() as conn:
        assert_lease(engine, job["id"], job["version"], owner, conn=conn)
        saved = conn.execute(select(steps.c.response).where(steps.c.id == step_id)).scalar_one()
        if saved and saved.get("createEvidence"):
            response = {**(response or {}), "createEvidence": saved["createEvidence"]}
        conn.execute(update(steps).where(steps.c.id == step_id, steps.c.job_id == job["id"]).values(
            state=state, response=response, operation_id=operation_id, updated_at=db_now(conn),
        ))


@retry_deadlock
def event(engine, job_id, kind, message, *, detail=None, notify=False):
    with engine.begin() as conn:
        return event_in_transaction(conn, job_id, kind, message, detail=detail, notify=notify)


def event_in_transaction(conn, job_id, kind, message, *, detail=None, notify=False):
    """See the collaboration README for environment and data scope."""
    event_id = str(uuid.uuid4())
    conn.execute(insert(events).values(
        id=event_id, job_id=job_id, kind=kind, message=message[:2000],
        detail=detail or {}, notify_state="PENDING" if notify else "NONE",
        notify_attempts=0, created_at=db_now(conn),
    ))
    return event_id


def fail(engine, job, owner, error):
    fresh = get(engine, job["id"])
    unresolved = error.unknown or has_unknown(engine, job["id"])
    status = UNKNOWN if unresolved else PARTIAL if fresh["inputs"].get("confirmed") or fresh["inputs"].get("placementConfirmed") or fresh["artifacts"].get("shipments") else FAILED
    patch(
        engine, job["id"], version=job["version"], owner=owner,
        status=status, error_code=error.code, error_message=error.message[:2000],
        inputs={**fresh["inputs"], "originalError": {
            "code": error.code, "message": error.message[:2000], "step": fresh["step"],
            "at": fresh["updated_at"].isoformat(),
        }},
        lease_owner=None, lease_until=None,
        lock_active=bool(fresh["run_id"] or any(s["state"] != "FAILED" for s in all_steps(engine, job["id"]))),
    )
    detail = {"code": error.code}
    if "catalogItems" in error.context:
        detail["catalogItems"] = error.context["catalogItems"]
    if error.context.get("diagnostic"):
        detail["diagnostic"] = error.context["diagnostic"]
    event(engine, job["id"], "error", error.message, detail=detail, notify=True)


def has_unknown(engine, job_id):
    if any(s["state"] in {"PREPARED", "SUBMITTED", "UNKNOWN"} for s in all_steps(engine, job_id)):
        return True
    with engine.connect() as conn:
        return conn.execute(select(deliveries.c.id).where(
            deliveries.c.job_id == job_id, deliveries.c.state.in_(["SENDING", "UNKNOWN"]),
        )).first() is not None


def retry(engine, job_id, *, client_id=None, actor="service"):
    row = get(engine, job_id, client_id=client_id)
    if not row:
        raise AutomationError("NOT_FOUND", "找不到任务")
    assert_not_voided(engine, row)
    request_id = row["inputs"].get("materialRequestId")
    material_retry = row["status"] == WAITING_DATA
    if request_id and row["status"] in {FAILED, PARTIAL}:
        from fba_invoice.material_requests import get as material_request
        request = material_request(engine, request_id)
        material_retry = bool(request and request["status"] == "SOURCE_FAILED")
    if material_retry:
        from fba_invoice.material_requests import resume
        if not request_id:
            raise AutomationError("RETRY_BLOCKED", "缺少补资料请求，请联系管理员核对")
        resume(engine, request_id, admin=True, actor_uid=actor)
        return get(engine, job_id, client_id=client_id)
    if row["status"] not in {FAILED, PARTIAL} or has_unknown(engine, job_id):
        raise AutomationError("RETRY_BLOCKED", "该任务只能先核实，不能重试")
    with _approval_transaction(engine, row["shop_name"], row["serial_number"]) as conn:
        queue_retry_in_transaction(conn, row, actor)
    return get(engine, job_id, client_id=client_id)


def queue_retry_in_transaction(conn, row, actor):
    """普通 retry 与管理员核实后的恢复共用同一套防重及原子入队。"""
    check_retry_in_transaction(conn, row)
    job_id = row["id"]
    count = conn.execute(update(jobs).where(
        jobs.c.id == job_id, jobs.c.status == row["status"], jobs.c.version == row["version"],
    ).values(
        status=QUEUED, step="等待恢复", attempt=row["attempt"] + 1, version=row["version"] + 1,
        error_code=None, error_message=None, lease_owner=None, lease_until=None,
        lock_active=True, updated_at=db_now(conn),
    )).rowcount
    if not count:
        raise AutomationError("STATE_CHANGED", "任务已被其他操作改变，请刷新")
    event_in_transaction(conn, job_id, "audit", "请求恢复失败步骤", detail={"actor": actor})


def check_retry_in_transaction(conn, row):
    """恢复或明确转人工前保留所有审批、人工结果与未知写保护。"""
    job_id = row["id"]
    reject_related_manual_run(conn, row, "RETRY_BLOCKED")
    if not (row["status"] == PARTIAL or row["inputs"].get("confirmed")
            or row["inputs"].get("placementConfirmed") or row["artifacts"].get("shipments")):
        approval_guard.check(conn, row["shop_name"], row["serial_number"], row["plan_fingerprint"],
                             own_job_id=row["id"], own_run_id=row["run_id"])
    _reject_manual_invoice(conn, row["shop_name"], row["plan_fingerprint"], row["invoice_id"])
    if conn.execute(select(steps.c.id).where(
        steps.c.job_id == job_id, steps.c.state.in_(["PREPARED", "SUBMITTED", "UNKNOWN"]),
    )).first() or conn.execute(select(deliveries.c.id).where(
        deliveries.c.job_id == job_id, deliveries.c.state.in_(["SENDING", "UNKNOWN"]),
    )).first():
        raise AutomationError("RETRY_BLOCKED", "Amazon 或评论结果不明，请先核实")


def reap(engine):
    with engine.connect() as conn:
        expired = list(conn.execute(select(jobs).where(
            jobs.c.status == RUNNING, jobs.c.lease_until <= db_now(conn),
        )).mappings())
    for row in expired:
        checking = (row["lease_owner"] or "").startswith("reconcile:")
        unresolved = checking or has_unknown(engine, row["id"])
        new_status = UNKNOWN if unresolved else QUEUED
        message = ("只读核实中断，请重新核实" if checking else
                   "执行进程中断，远端写操作可能已执行" if unresolved else None)
        with engine.begin() as conn:
            changed = conn.execute(update(jobs).where(
                jobs.c.id == row["id"], jobs.c.status == RUNNING,
                jobs.c.version == row["version"], jobs.c.lease_until <= db_now(conn),
            ).values(
                status=new_status, version=row["version"] + 1, lease_owner=None, lease_until=None,
                step="执行进程中断，等待核实" if unresolved else "等待恢复",
                error_code="WORKER_INTERRUPTED" if unresolved else None,
                error_message=message,
                updated_at=db_now(conn),
            )).rowcount
        if changed:
            event(engine, row["id"], "error" if unresolved else "info",
                  message or "从已保存步骤恢复", notify=unresolved)
    return len(expired)


def list_jobs(engine, *, status=None, serial=None, shop=None, start=None, end=None, page=1, page_size=20):
    conditions = []
    if status:
        conditions.append(jobs.c.status == status)
    if serial:
        conditions.append(jobs.c.serial_number == serial)
    if shop:
        conditions.append(jobs.c.shop_name == shop)
    if start:
        conditions.append(jobs.c.created_at >= datetime.combine(start, datetime.min.time()))
    if end:
        conditions.append(jobs.c.created_at < datetime.combine(end + timedelta(days=1), datetime.min.time()))
    with engine.connect() as conn:
        total = conn.execute(select(func.count()).select_from(jobs).where(*conditions)).scalar_one()
        items = list(conn.execute(select(jobs).where(*conditions)
            .order_by(jobs.c.updated_at.desc(), jobs.c.id.desc())
            .offset((page - 1) * page_size).limit(page_size)).mappings())
    return {"items": read_states(engine, items), "total": total}


def allowed(row):
    if row["inputs"].get("amazonVoided") or row.get("error_code") == "JOB_VOIDED":
        return []
    if row["status"] in {UNKNOWN, PARTIAL}:
        return ["reconcile"] if row["status"] == UNKNOWN else ["retry", "reconcile"]
    if row["status"] == FAILED:
        return ["retry", "replaceInput"] if not row["inputs"].get("amazonStarted") else ["retry"]
    if row["status"] == WAITING_DATA:
        return ["retry"]
    return []


def to_json(row):
    inputs, artifacts = row["inputs"], row["artifacts"]
    warnings = list(inputs.get("warnings", []))
    if inputs.get("amazonVoided"):
        warnings.append("原货件已在 Amazon 作废，此任务已停止；原货件号和附件仅作历史记录。")
    return dict(
        jobId=row["id"], clientId=row["client_id"], serialNumber=row["serial_number"],
        shopName=row["shop_name"], vendor=inputs.get("vendor"),
        status=row["status"], step=row["step"], runId=row["run_id"], invoiceId=row["invoice_id"],
        attempt=row["attempt"], shipmentCodes=artifacts.get("shipments", []),
        artifacts=artifacts, comments=artifacts.get("comments", {}), error=(
            {"code": row["error_code"], "message": display_saved_fba_error(row["error_message"])} if row["error_code"] else None
        ), originalError=inputs.get("originalError"), warnings=warnings, allowedActions=allowed(row),
        materialRequestId=inputs.get("materialRequestId"), materialIssues=inputs.get("materialIssues", []),
        createdAt=row["created_at"], updatedAt=row["updated_at"], heartbeatAt=row.get("heartbeat_at"),
    )


def _later(value, stamp):
    return bool(value and (value if isinstance(value, datetime) else datetime.fromisoformat(str(value))) > stamp)


def _safe_codes(value):
    return value if isinstance(value, list) and all(isinstance(code, str) and code.strip() for code in value) else []


def _manual_result_candidates(runs):
    """仅展示时排除明确失败且未产生货件的尝试；防重检查仍使用全部记录。"""
    from fba_inbound.approval_guard import _has_codes
    from fba_inbound.runs import CONFIRMATION_REVIEW

    candidates = [run for run in runs if not (
        run["status"] == FAILED and run.get("step") != CONFIRMATION_REVIEW
        and not run.get("completed_at") and not run.get("_shipmentCodesUncertain")
        and not _has_codes(run.get("shipment_confirmation_ids"))
    )]
    return candidates or runs


def _decode_manual_run(raw):
    from fba_inbound.runs import _row_to_dict

    run = _row_to_dict(raw)
    codes = _safe_codes(run["shipment_confirmation_ids"])
    run["_shipmentCodesUncertain"] = not codes and raw["shipment_confirmation_ids"] not in (None, "", "null", "[]", [])
    run["shipment_confirmation_ids"] = codes
    run["destination_warehouse_ids"] = _safe_codes(run["destination_warehouse_ids"])
    return run


def _portal_result_after(run, stamp):
    from fba_inbound.runs import CONFIRMATION_REVIEW

    if _later(run["created_at"], stamp) or _later(run["completed_at"], stamp):
        return True
    
    active = run["status"] in {"PLANNING", "AWAITING_CONFIRMATION", "CONFIRMING"} or run.get("step") == CONFIRMATION_REVIEW
    return active and not run["shipment_confirmation_ids"] and _later(run["updated_at"], stamp)


def _related_manual_candidates(conn, rows):
    """只读读取同审批、店铺与归属人的后续门户证据；不依赖自动任务展示条件。"""
    eligible = [row for row in rows if row["owner_feishu_uid"] and row["serial_number"]
                and row["shop_name"] and row["created_at"]]
    if not eligible:
        return {}
    conditions, params = [], {}
    for index, row in enumerate(eligible):
        conditions.append(
            f"(serial_number=:serial{index} AND shop_name=:shop{index} "
            f"AND owner_feishu_uid=:owner{index} AND (created_at>:created{index} "
            f"OR updated_at>:created{index} OR completed_at>:created{index}))"
        )
        params.update({f"serial{index}": row["serial_number"], f"shop{index}": row["shop_name"],
                       f"owner{index}": row["owner_feishu_uid"], f"created{index}": row["created_at"]})
    runs = conn.execute(text(
        "SELECT id, serial_number, shop_name, owner_feishu_uid, status, step, created_at, updated_at, completed_at, "
        "inbound_plan_id, shipment_confirmation_ids, destination_warehouse_ids "
        "FROM fba_shipment_run WHERE automation_job_id IS NULL AND (" + " OR ".join(conditions) + ")"
    ), params).mappings().all()
    decoded = [_decode_manual_run(raw) for raw in runs]
    result = {}
    for row in eligible:
        
        result[row["id"]] = [run for run in decoded if (
            (run["serial_number"], run["shop_name"], run["owner_feishu_uid"]) ==
            (row["serial_number"], row["shop_name"], row["owner_feishu_uid"])
            and any(_later(run[key], row["created_at"]) for key in ("created_at", "updated_at", "completed_at"))
        )]
    return result


def _manual_recovery_problem(runs):
    from fba_inbound.runs import CONFIRMATION_REVIEW

    problem = None
    for run in runs:
        if run.get("shipment_confirmation_ids"):
            problem = "该审批已在门户创建货件"
            break
        if run.get("_shipmentCodesUncertain"):
            problem = "该审批的门户货件编号信息不完整"
        elif run.get("step") == CONFIRMATION_REVIEW:
            problem = "该审批的门户货件确认结果待核实"
        elif run["status"] == COMPLETED:
            problem = "该审批在门户已标记完成"
        elif run["status"] in {"PLANNING", "AWAITING_CONFIRMATION", "CONFIRMING"}:
            problem = problem or "该审批正在门户处理"
    if problem:
        hint = "关联记录不唯一，请到门户核实" if len(runs) != 1 else "请到门户查看处理结果"
        return f"{problem}，{hint}，不能恢复原自动任务"
    return None


def reject_related_manual_run(conn, row, code="RETRY_BLOCKED"):
    """恢复及执行前共用保护；复用事务连接，不因无法安全展示而放行已有门户操作。"""
    if row["status"] == PARTIAL or row["inputs"].get("confirmed") or row["inputs"].get("placementConfirmed") or row["artifacts"].get("shipments"):
        return  
    problem = _manual_recovery_problem(_related_manual_candidates(conn, [row]).get(row["id"], []))
    if problem:
        raise AutomationError(code, problem)


def _related_manual_runs(conn, rows):
    """显示关联比恢复阻断更严格；不代替原指纹与正式接管关系。"""
    recoverable = [row for row in rows if row["status"] == FAILED
                   and not row["inputs"].get("confirmed") and not row["inputs"].get("placementConfirmed")
                   and not row["artifacts"].get("shipments")]
    candidates = _related_manual_candidates(conn, recoverable)
    problems = {job_id: message for job_id, runs in candidates.items()
                if (message := _manual_recovery_problem(runs))}
    eligible = [row for row in recoverable if (
        row["status"] == FAILED and row["id"] in problems
        and not row.get("lease_owner") and not row.get("lease_until")
        and not row["inputs"].get("confirmed") and not row["inputs"].get("placementConfirmed")
        and not row["artifacts"].get("shipments")
    )]
    if not eligible:
        return {}, problems
    ids = [row["id"] for row in eligible]
    history = conn.execute(select(steps.c.job_id, steps.c.state, steps.c.step_key).where(
        steps.c.job_id.in_(ids),
    )).mappings().all()
    recorded = {step["job_id"] for step in history}
    blocked = {step["job_id"] for step in history if (
        step["state"] not in {"SUCCEEDED", "FAILED"}
        or (step["state"] == "SUCCEEDED" and step["step_key"].startswith((
            "confirm_placement_option:", "confirm_transportation_options:",
        )))
    )}
    blocked.update(conn.execute(select(deliveries.c.job_id).where(
        deliveries.c.job_id.in_(ids), deliveries.c.state.in_(["SENDING", "UNKNOWN"]),
    )).scalars())
    from fba_inbound.runs import CONFIRMATION_REVIEW

    result = {}
    for row in eligible:
        matches = _manual_result_candidates(candidates.get(row["id"], []))
        if (row["id"] in blocked or len(matches) != 1
                or (row["inputs"].get("amazonStarted") and row["id"] not in recorded)):
            continue
        run = matches[0]
        if run["_shipmentCodesUncertain"] or (run["status"] == COMPLETED and not run["shipment_confirmation_ids"]):
            continue
        if not _portal_result_after(run, row["created_at"]):
            continue
        result[row["id"]] = dict(runId=run["id"], status=run["status"],
            inboundPlanId=run["inbound_plan_id"], shipmentCodes=run["shipment_confirmation_ids"] or [],
            warehouses=run["destination_warehouse_ids"] or [], confirmationNeedsReview=run.get("step") == CONFIRMATION_REVIEW)
    return result, problems


def read_states(engine, rows):
    """只读组合门户后续结果；保留自动任务状态、快照与历史。"""
    data = [to_json(row) for row in rows]
    with engine.connect() as conn:
        related, problems = _related_manual_runs(conn, rows)
    for row, item in zip(rows, data):
        if row["status"] == FAILED and not row["owner_feishu_uid"]:
            item["warnings"] = [*item["warnings"], "该次执行未保存审批归属信息，无法安全关联门户后续结果；若已在门户处理，请到门户核实"]
        if row["id"] in related:
            item["relatedManualRun"] = related[row["id"]]
        if row["id"] in problems:
            item["allowedActions"] = []
            if row["id"] not in related:
                item["warnings"] = [*item["warnings"], problems[row["id"]]]
    manual = [(row, item) for row, item in zip(rows, data) if row["status"] == MANUAL]
    if not manual:
        return data

    
    conditions, params, takeover_times = [], {}, {}
    for index, (row, _) in enumerate(manual):
        conditions.append(f"(shop_name=:shop{index} AND plan_fingerprint=:fp{index})")
        params.update({f"shop{index}": row["shop_name"], f"fp{index}": row["plan_fingerprint"]})
        takeover = row["inputs"].get("manualTakeover") or {}
        owner = row["owner_feishu_uid"] or takeover.get("owner")
        if takeover.get("kind") == "run" and owner and row["serial_number"] and takeover.get("at"):
            try:
                stamp = datetime.fromisoformat(takeover["at"])
            except (TypeError, ValueError):
                continue
            takeover_times[row["id"]] = stamp
            conditions.append(f"(automation_job_id IS NULL AND shop_name=:shop{index} AND serial_number=:serial{index} "
                              f"AND owner_feishu_uid=:owner{index} AND (created_at>:at{index} OR completed_at>:at{index} "
                              f"OR updated_at>:at{index}))")
            params.update({f"serial{index}": row["serial_number"], f"owner{index}": owner, f"at{index}": stamp})
    with engine.connect() as conn:
        runs = conn.execute(text(
            "SELECT id, shop_name, plan_fingerprint, serial_number, owner_feishu_uid, status, step, attempt_count, "
            "created_at, updated_at, completed_at, automation_job_id, "
            "inbound_plan_id, shipment_confirmation_ids, destination_warehouse_ids "
            "FROM fba_shipment_run WHERE " + " OR ".join(conditions)
        ), params).mappings().all()

    from .handoff import forced_run
    from fba_inbound.runs import CONFIRMATION_REVIEW

    runs = [_decode_manual_run(raw) for raw in runs]
    for row, item in manual:
        owner = row["owner_feishu_uid"] or row["inputs"].get("manualTakeover", {}).get("owner")
        stamp = takeover_times.get(row["id"])
        matches = []
        for run in runs:
            if ((run["shop_name"], run["serial_number"]) != (row["shop_name"], row["serial_number"])
                    or (owner and run["owner_feishu_uid"] != owner) or forced_run(row, run)):
                continue
            if (run["plan_fingerprint"] == row["plan_fingerprint"]
                    and run["automation_job_id"] in (None, row["id"])
                    and (not row["run_id"] or run["id"] == row["run_id"])):
                matches.append(run)
            elif stamp and run["automation_job_id"] is None and _portal_result_after(run, stamp):
                matches.append(run)
        matches = _manual_result_candidates(matches)
        if len(matches) != 1:
            if len(matches) > 1:
                item["warnings"].append("该审批的门户货件记录不唯一，请到 FBA 补货入库按审批号查看")
            continue
        run = matches[0]
        codes, warehouses = run["shipment_confirmation_ids"], run["destination_warehouse_ids"]
        portal_result = dict(runId=run["id"], status=run["status"], inboundPlanId=run["inbound_plan_id"],
                             shipmentCodes=codes, warehouses=warehouses,
                             confirmationNeedsReview=run.get("step") == CONFIRMATION_REVIEW)
        marker = row["inputs"].get("manualTakeover") or {}
        if (run["plan_fingerprint"] != row["plan_fingerprint"] or
                (marker.get("forced") and marker.get("runId") == run["id"]
                 and run["attempt_count"] != marker.get("runAttempt"))):
            
            if not run["_shipmentCodesUncertain"] and (run["status"] != COMPLETED or codes):
                item["relatedManualRun"] = portal_result
            continue
        item["runId"] = run["id"]
        item["shipmentCodes"] = codes
        item["artifacts"] = {**item["artifacts"], "shipments": codes, "warehouses": warehouses}
        item["manualRun"] = portal_result
    _manual_invoice_results(engine, manual)
    return data


def _manual_invoice_results(engine, manual):
    """外部建单后仅在门户补发票：编号作为手填来源单独展示，不冒充建单结果。"""
    eligible, conditions, params = [], [], {}
    for row, item in manual:
        takeover = row["inputs"].get("manualTakeover", {})
        run = item.get("manualRun")
        owner = row["owner_feishu_uid"] or takeover.get("owner")
        if (takeover.get("kind") != "invoice" or not owner or not run
                or run["status"] != FAILED or run["confirmationNeedsReview"]
                or item["shipmentCodes"] or row["artifacts"].get("shipments")):
            continue
        try:
            stamp = datetime.fromisoformat(takeover["at"])
        except (KeyError, TypeError, ValueError):
            continue
        index = len(eligible)
        conditions.append(f"(run_id=:run{index} AND completed_at>=:stamp{index})")
        params.update({f"run{index}": run["runId"], f"stamp{index}": stamp})
        eligible.append((row, item, owner, stamp))
    if not eligible:
        return
    with engine.connect() as conn:
        invoices = conn.execute(text(
            "SELECT id, run_id, serial_number, shop_name, plan_fingerprint, owner_feishu_uid, "
            "instance_code, fba_code, completed_at FROM fba_invoice_run "
            "WHERE automation_job_id IS NULL AND triggered_by='manual' AND status='DONE' AND ("
            + " OR ".join(conditions) + ")"
        ), params).mappings().all()
    for row, item, owner, stamp in eligible:
        matches = [invoice for invoice in invoices if (
            (invoice["run_id"], invoice["serial_number"], invoice["shop_name"],
             invoice["plan_fingerprint"], invoice["owner_feishu_uid"]) ==
            (item["manualRun"]["runId"], row["serial_number"], row["shop_name"], row["plan_fingerprint"], owner)
            and (not row["instance_code"] or invoice["instance_code"] == row["instance_code"])
            and datetime.fromisoformat(str(invoice["completed_at"])) >= stamp
            and isinstance(invoice["fba_code"], str) and invoice["fba_code"].strip()
        )]
        codes = {invoice["fba_code"].strip() for invoice in matches}
        if len(codes) == 1:
            latest = max(matches, key=lambda invoice: (str(invoice["completed_at"]), invoice["id"]))
            item["manualInvoice"] = dict(invoiceId=latest["id"], fbaCode=latest["fba_code"].strip())
        elif len(codes) > 1:
            item["warnings"] = [*item["warnings"], "手工发票记录包含多个货件号，请到服务商发票核对"]


def _approval_initiator(engine, row):
    """详情只读审批发起人姓名，兼容未保存姓名的历史任务。"""
    try:
        approval = fetch_approval(engine, row["serial_number"])
    except ApprovalNotFound:
        return None
    except SQLAlchemyError as error:
        logger.warning("FBA 审批发起人读取失败 job=%s error=%s", row["id"], type(error).__name__)
        return None
    if approval.serial_number != row["serial_number"]:
        return None
    if row.get("instance_code") and row["instance_code"] != approval.instance_code:
        return None
    if row.get("owner_feishu_uid") and row["owner_feishu_uid"] != approval.initiator_uid:
        return None
    return (approval.initiator or "").strip() or None


def detail(engine, row):
    data = read_states(engine, [row])[0]
    with engine.connect() as conn:
        data["events"] = [dict(r) for r in conn.execute(select(events).where(
            events.c.job_id == row["id"],
        ).order_by(events.c.created_at, events.c.id)).mappings()]
    data["catalogReport"] = None
    for item in data["events"]:
        if item["kind"] == "error":
            code = item["detail"].get("code")
            report = catalog_report(code, item["message"], item["detail"].pop("catalogItems", None))
            if report:
                item["catalogSummary"] = report["summary"]
                if code == row["error_code"] and item["message"] == row["error_message"]:
                    data["catalogReport"] = report
            item["message"] = display_saved_fba_error(item["message"])
    if not data["catalogReport"]:
        data["catalogReport"] = catalog_report(row["error_code"], row["error_message"])
    if not data.get("originalError"):
        original = next((e for e in reversed(data["events"]) if e["kind"] == "error"
                         and e["detail"].get("code") and e["detail"].get("action") != "reconcile"), None)
        if original:
            message = original["message"]
            if original["detail"].get("diagnostic", {}).get("exceptionType") == "FbaNetworkError":
                message = "向 Amazon 发送请求时发生网络异常，未取得确定结果；原记录未保存具体超时或断连类型。"
            data["originalError"] = {"code": original["detail"]["code"], "message": message,
                                     "at": original["created_at"].isoformat()}
    data["steps"] = all_steps(engine, row["id"])
    data["inputs"] = row["inputs"]
    data["filename"] = row["filename"]
    data["approvalInitiator"] = _approval_initiator(engine, row)
    return data
