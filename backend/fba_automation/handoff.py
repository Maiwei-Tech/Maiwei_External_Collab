"""门户提交时原子接管已确定失败的自动任务；不发远端请求。"""
from __future__ import annotations

import json
import uuid

from sqlalchemy import insert, select, text, update
from fba_inbound.runs import CONFIRMATION_REVIEW

from . import jobs
from .errors import AutomationLocked, AutomationError
from .tables import deliveries, events, jobs as table, steps


def forced_run(row, run):
    """管理员只放行已记录的原尝试；后续人工尝试继续使用正常认领保护。"""
    marker = (row or {}).get("inputs", {}).get("manualTakeover", {})
    return bool(row and run and row["status"] == jobs.MANUAL and marker.get("forced")
                and marker.get("runId") == run["id"]
                and marker.get("runAttempt") == run["attempt_count"])


def force_manual(engine, job_id, actor):
    """管理员明确转人工，不查询远端，也不把未知写请求伪记为失败。"""
    original = jobs.get(engine, job_id)
    if not original:
        raise AutomationError("NOT_FOUND", "找不到任务")
    with jobs._approval_transaction(engine, original["shop_name"], original["serial_number"]) as conn:
        run = lock_run(conn, original["shop_name"], original["plan_fingerprint"]) if original["run_id"] else None
        row = conn.execute(select(table).where(table.c.id == job_id).with_for_update()).mappings().one()
        if row["status"] == jobs.MANUAL:
            return dict(row)
        if row["run_id"] and (not run or run["id"] != row["run_id"]):
            raise AutomationError("STATE_CHANGED", "关联记录已变化，请刷新当前任务")
        stamp = jobs.db_now(conn)
        marker = {"kind": "run", "forced": True, "actor": actor,
                  "owner": row["owner_feishu_uid"], "at": stamp.isoformat(),
                  "runId": run["id"] if run else None,
                  "runAttempt": run["attempt_count"] if run else None}
        conn.execute(update(table).where(table.c.id == job_id).values(
            status=jobs.MANUAL, step="管理员已强制转人工创建", lock_active=False,
            version=row["version"] + 1, lease_owner=None, lease_until=None, updated_at=stamp,
            inputs={**row["inputs"], "manualTakeover": marker},
        ))
        if run:
            conn.execute(text("UPDATE fba_shipment_run SET status='FAILED', step=NULL WHERE id=:id"), {"id": run["id"]})
        jobs.event_in_transaction(conn, job_id, "audit",
            "管理员强制转人工创建，原自动任务已停止；是否重复由操作人判断，未查询或作废 Amazon 计划。",
            detail={"action": "force_manual", **marker, "previousStatus": row["status"],
                    "previousRun": json.loads(json.dumps(dict(run), default=str)) if run else None})
    return jobs.get(engine, job_id)


def reason(conn, row, kind):
    """返回阻断原因；None 表示可以在同一事务内转人工。"""
    if row["inputs"].get("amazonVoided"):
        return "原货件已作废，旧任务已停止，不能接管旧货件继续生成附件"
    if row["status"] not in {jobs.FAILED, jobs.PARTIAL} or row["lease_owner"]:
        return "自动任务仍在执行、排队或待核实，暂不能转人工"
    history = list(conn.execute(select(steps).where(steps.c.job_id == row["id"])).mappings())
    if any(s["state"] not in {"SUCCEEDED", "FAILED"} for s in history):
        return "Amazon 操作结果尚未确定，请先核实原自动任务"
    if conn.execute(select(deliveries.c.id).where(
        deliveries.c.job_id == row["id"], deliveries.c.state.in_(["SENDING", "UNKNOWN"]),
    )).first():
        return "审批评论发送结果尚未确定，请先核实原自动任务"
    inputs, artifacts = row["inputs"], row["artifacts"]
    confirmed = (inputs.get("confirmed") or inputs.get("placementConfirmed") or artifacts.get("shipments")
                 or any(s["state"] == "SUCCEEDED" and s["step_key"].startswith((
                     "confirm_placement_option:", "confirm_transportation_options:",
                 )) for s in history))
    if inputs.get("amazonStarted") and not history:
        return "缺少原 Amazon 操作记录，不能确认是否已建货件，请先核实"
    if kind == "run" and confirmed:
        return "这票已确认货件，不能重复建单；发票失败可到服务商发票页补做"
    if confirmed or row["status"] == jobs.PARTIAL:
        if (kind != "invoice" or not inputs.get("confirmed")
                or len(artifacts.get("shipments", [])) != 1
                or not artifacts.get("label") or not artifacts.get("comments", {}).get("label")):
            return "货件或箱标尚未完整核实，请先从原自动任务恢复，不能重新建单"
    return None


def lock_run(conn, shop, fingerprint):
    suffix = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
    return conn.execute(text(
        "SELECT * FROM fba_shipment_run WHERE shop_name = :shop AND plan_fingerprint = :fp" + suffix
    ), {"shop": shop, "fp": fingerprint}).mappings().first()


def _codes(run):
    value = (run or {}).get("shipment_confirmation_ids") or []
    return json.loads(value) if isinstance(value, str) else value


def take(conn, row, kind, *, owner, serial, run=None, fba_code=None):
    """调用者已按货件→任务的顺序持锁；后续排队失败会回滚接管。"""
    if serial != row["serial_number"] or (row["owner_feishu_uid"] and owner != row["owner_feishu_uid"]):
        raise AutomationLocked("请使用原审批及其发起人身份接管这票货")
    problem = reason(conn, row, kind)
    if problem:
        raise AutomationLocked(problem)
    if row["run_id"] and (not run or run["id"] != row["run_id"]):
        raise AutomationLocked("关联货件记录不一致，请先核实原自动任务")
    codes = row["artifacts"].get("shipments") or _codes(run)
    if codes and _codes(run) and codes != _codes(run):
        raise AutomationLocked("自动任务与货件记录的编号不一致，请先核实")
    if run and run["status"] == "CONFIRMING":
        confirmation = conn.execute(select(steps.c.id).where(
            steps.c.job_id == row["id"], steps.c.step_key.like("confirm_placement_option:%"),
        )).first()
        if not confirmation:
            raise AutomationLocked("缺少原货件确认操作记录，请先核实")
    if kind == "run" and (codes or (run and (
        run["status"] == "COMPLETED" or run.get("step") == CONFIRMATION_REVIEW
    ))):
        raise AutomationLocked("这票已创建货件或确认结果待核实，不能重新规划")
    if kind == "invoice" and codes:
        if len(codes) != 1 or (fba_code and fba_code != codes[0]):
            raise AutomationLocked("请沿用原自动任务的 FBA 货件号生成发票，不要另建货件")
        fba_code = codes[0]
    
    if run and not codes and not row["inputs"].get("confirmed"):
        if run.get("step") == CONFIRMATION_REVIEW or run["status"] == "COMPLETED":
            raise AutomationLocked("原货件确认结果待核实，暂不能转人工")
        conn.execute(text("UPDATE fba_shipment_run SET status = 'FAILED', step = NULL WHERE id = :id"),
                     {"id": run["id"]})
    stamp = jobs.db_now(conn)
    conn.execute(update(table).where(table.c.id == row["id"], table.c.version == row["version"]).values(
        status=jobs.MANUAL, step="已转门户人工处理", lock_active=False,
        version=row["version"] + 1, lease_owner=None, lease_until=None, updated_at=stamp,
        inputs={**row["inputs"], "manualTakeover": {"kind": kind, "owner": owner, "at": stamp.isoformat()}},
    ))
    conn.execute(insert(events).values(
        id=str(uuid.uuid4()), job_id=row["id"], kind="audit", message="门户已接管，自动任务不再重试",
        detail={"kind": kind, "owner": owner}, notify_state="NONE", notify_attempts=0, created_at=stamp,
    ))
    return fba_code
