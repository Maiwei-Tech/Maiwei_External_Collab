"""管理员核实只读远端；没有匹配也不能证明写请求未执行。"""
from __future__ import annotations

import uuid
import json
from datetime import timedelta

from sqlalchemy import select, update, text

from fba_inbound.shop_auth import build_client

from . import jobs, live_feishu, create_recovery
from .errors import AutomationError, LeaseLost
from .tables import deliveries, jobs as job_table, steps


def _lock_lease(conn, job_id, version, owner):
    row = conn.execute(select(job_table).where(job_table.c.id == job_id).with_for_update()).mappings().one()
    if (row["status"] != jobs.RUNNING or row["version"] != version
            or row["lease_owner"] != owner or row["lease_until"] <= jobs.db_now(conn)):
        raise LeaseLost()
    return row


def _resolve_create(engine, row, step, result, version, owner, actor, confirmed_absent, recovery_target):
    with jobs._approval_transaction(engine, row["shop_name"], row["serial_number"]) as conn:
        
        run = None
        if row["run_id"]:
            suffix = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
            run = conn.execute(text("SELECT * FROM fba_shipment_run WHERE id=:id" + suffix),
                               {"id": row["run_id"]}).mappings().one()
        current = _lock_lease(conn, row["id"], version, owner)
        pending = conn.execute(select(steps).where(steps.c.job_id == row["id"],
            steps.c.state.in_(["PREPARED", "SUBMITTED", "UNKNOWN"]))).mappings().all()
        if (len(pending) != 1 or pending[0]["id"] != step["id"] or pending[0]["operation_id"]
                or pending[0]["request_hash"] != step["request_hash"]
                or current["inputs"].get("confirmed") or current["inputs"].get("placementConfirmed")
                or current["artifacts"].get("shipments")):
            raise AutomationError("RECOVERY_BLOCKED", "原任务已有其他未核实操作或货件结果，不能恢复创建", unknown=True)
        if run:
            codes = run["shipment_confirmation_ids"] or []
            codes = json.loads(codes) if isinstance(codes, str) else codes
            if (run["automation_job_id"] != row["id"] or run["attempt_count"] != current["inputs"].get("runAttempt")
                    or run["status"] not in {"PLANNING", "FAILED"} or codes
                    or run["step"] == "确认结果待核实"):
                raise AutomationError("RECOVERY_BLOCKED", "门户货件记录已变化，请刷新后核实", unknown=True)
        inputs = {**current["inputs"], "createRecovery": result}
        if result["state"] == "MATCHED":
            plan_id = result["planId"]
            if any(value and value != plan_id for value in (
                    inputs.get("inboundPlanId"), (step["response"] or {}).get("inboundPlanId"),
                    run["inbound_plan_id"] if run else None)):
                raise AutomationError("RECOVERY_BLOCKED", "本地原计划与查询结果不一致", unknown=True)
            referenced = conn.execute(select(steps.c.id).where(steps.c.job_id != row["id"],
                steps.c.response["inboundPlanId"].as_string() == plan_id)).first()
            other_run = conn.execute(text("SELECT id FROM fba_shipment_run WHERE inbound_plan_id=:plan AND id<>:id"),
                                     {"plan": plan_id, "id": row["run_id"] or -1}).first()
            if referenced or other_run:
                raise AutomationError("RECOVERY_BLOCKED", "该 Amazon 计划已关联其他记录，不能重复接管", unknown=True)
            inputs["inboundPlanId"] = plan_id
            conn.execute(update(steps).where(steps.c.id == step["id"]).values(state="SUCCEEDED",
                response={**(step["response"] or {}), "inboundPlanId": plan_id, "reconciledCreate": result["checkId"]},
                updated_at=jobs.db_now(conn)))
            if run:
                conn.execute(text("UPDATE fba_shipment_run SET inbound_plan_id=:plan WHERE id=:id"),
                             {"plan": plan_id, "id": row["run_id"]})
        if confirmed_absent:
            if (result["state"] != "NOT_FOUND" or inputs.get("inboundPlanId")
                    or (step["response"] or {}).get("inboundPlanId") or (run and run["inbound_plan_id"])):
                raise AutomationError("RECOVERY_BLOCKED", "重新核实发现原计划或不确定结果，不能重新创建", unknown=True)
            conn.execute(update(steps).where(steps.c.id == step["id"]).values(state="FAILED",
                response={**(step["response"] or {}), "absenceConfirmedBy": actor, "absenceCheckId": result["checkId"]},
                updated_at=jobs.db_now(conn)))
            inputs["createRecovery"] = {**result, "state": "MANUAL_TAKEN_OVER" if recovery_target == "manual" else "RECOVERY_QUEUED"}
        conn.execute(update(job_table).where(job_table.c.id == row["id"]).values(inputs=inputs))
        jobs.event_in_transaction(conn, row["id"], "audit", result["message"], detail={
            "actor": actor, "action": "confirm_absent" if confirmed_absent else "reconcile_create",
            "recoveryTarget": recovery_target if confirmed_absent else None, **result})
        if confirmed_absent:
            if recovery_target == "manual":
                from .handoff import take
                jobs.check_retry_in_transaction(conn, current)
                if not current["owner_feishu_uid"]:
                    raise AutomationError("RECOVERY_BLOCKED", "缺少原审批发起人，不能安全转人工", unknown=True)
                conn.execute(update(job_table).where(job_table.c.id == row["id"]).values(
                    status=jobs.FAILED, lease_owner=None, lease_until=None))
                take(conn, {**current, "inputs": inputs, "status": jobs.FAILED, "lease_owner": None,
                            "lease_until": None}, "run", owner=current["owner_feishu_uid"],
                     serial=current["serial_number"], run=run)
            else:
                jobs.queue_retry_in_transaction(conn, {**current, "inputs": inputs}, actor)


def reconcile(engine, job_id, actor, *, absent_check_id=None, recovery_target="automatic"):
    row = jobs.get(engine, job_id)
    if not row:
        raise AutomationError("NOT_FOUND", "找不到任务")
    jobs.assert_not_voided(engine, row)
    if row["status"] not in {jobs.UNKNOWN, jobs.PARTIAL, jobs.FAILED}:
        raise AutomationError("RECONCILE_BLOCKED", "当前状态不能核实")
    if absent_check_id:
        prior = row["inputs"].get("createRecovery", {})
        if (row["status"] != jobs.UNKNOWN or prior.get("state") != "NOT_FOUND"
                or prior.get("checkId") != absent_check_id or prior.get("version") != row["version"]):
            raise AutomationError("STATE_CHANGED", "核实结果已变化，请重新只读核实后确认")
    owner = "reconcile:" + uuid.uuid4().hex
    version = row["version"] + 1
    with engine.begin() as conn:
        stamp = jobs.db_now(conn)
        changed = conn.execute(update(job_table).where(
            job_table.c.id == job_id, job_table.c.version == row["version"],
            job_table.c.status == row["status"],
        ).values(
            status=jobs.RUNNING, step="只读核实远端结果", version=version, lease_owner=owner,
            lease_until=stamp + timedelta(seconds=jobs.LEASE_SECONDS), updated_at=stamp,
        )).rowcount
    if not changed:
        raise AutomationError("STATE_CHANGED", "任务状态已变化，请刷新")
    notes = []
    try:
        unresolved = [s for s in jobs.all_steps(engine, job_id) if s["state"] in {"PREPARED", "SUBMITTED", "UNKNOWN"}]
        if unresolved:
            client, auth = build_client(engine, row["shop_name"])
            if row["inputs"].get("shopAuth") and row["inputs"]["shopAuth"] != {
                "sellerId": auth["seller_id"], "marketplaceId": auth["marketplace_id"],
            }:
                raise AutomationError("SHOP_AUTH_CHANGED", "原店铺卖家或站点授权尚未恢复", unknown=True)
            for step in unresolved:
                jobs.heartbeat(engine, job_id, version, owner)
                if not step["operation_id"]:
                    if step["step_key"].startswith("create_inbound_plan:") and row["inputs"].get("shopAuth"):
                        if absent_check_id and (prior.get("stepId") != step["id"] or prior.get("requestHash") != step["request_hash"]):
                            raise AutomationError("STATE_CHANGED", "原创建步骤已变化，请重新核实", unknown=True)
                        result = create_recovery.inspect(client, row, step,
                            lambda: jobs.heartbeat(engine, job_id, version, owner))
                        with engine.connect() as conn:
                            result.update(checkId=uuid.uuid4().hex, version=version,
                                          checkedAt=jobs.db_now(conn).isoformat())
                        _resolve_create(engine, row, step, result, version, owner, actor, bool(absent_check_id), recovery_target)
                        if absent_check_id:
                            return jobs.get(engine, job_id)
                        notes.append(result["message"])
                    else:
                        notes.append("该写请求未取得操作号，暂不能安全核实；保留原错误，请核对 Amazon 原操作，禁止重复发送")
                    continue
                result = client.get_operation_status(step["operation_id"])
                state = {"SUCCESS": "SUCCEEDED", "FAILED": "FAILED", "CANCELLED": "FAILED"}.get(result.get("operationStatus"))
                if state:
                    with engine.begin() as conn:
                        current = _lock_lease(conn, job_id, version, owner)
                        if state == "SUCCEEDED" and step["step_key"].startswith("confirm_placement_option:"):
                            conn.execute(update(job_table).where(job_table.c.id == job_id).values(
                                inputs={**current["inputs"], "placementConfirmed": True},
                                updated_at=jobs.db_now(conn)))
                        conn.execute(update(steps).where(steps.c.id == step["id"]).values(
                            state=state, updated_at=jobs.db_now(conn),
                        ))
                    if (step["response"] or {}).get("inboundPlanId"):
                        fresh = jobs.get(engine, job_id)
                        jobs.patch(engine, job_id, version=version, owner=owner,
                                   inputs={**fresh["inputs"], "inboundPlanId": step["response"]["inboundPlanId"]})
                    notes.append("原 Amazon 操作已核实：" + state)
                else:
                    notes.append("Amazon 原操作仍在执行或状态未知")
        with engine.connect() as conn:
            pending = list(conn.execute(select(deliveries).where(
                deliveries.c.job_id == job_id, deliveries.c.state.in_(["SENDING", "UNKNOWN"]),
            )).mappings())
        if pending:
            if not row["instance_code"]:
                raise AutomationError("INSTANCE_MISSING", "任务缺审批实例号，不能核实评论", unknown=True)
            remote = live_feishu.list_comments(row["instance_code"])
            for item in pending:
                marker = item["marker"]
                matches = [c for c in remote if marker and marker in str(c.get("content") or "")
                           and not c.get("is_delete") and c.get("id") is not None
                           and str(c.get("commentator") or "") == live_feishu.bot_open_id()]
                if len(matches) == 1:
                    jobs.assert_lease(engine, job_id, version, owner)
                    with engine.begin() as conn:
                        _lock_lease(conn, job_id, version, owner)
                        conn.execute(update(deliveries).where(
                            deliveries.c.id == item["id"], deliveries.c.state.in_(["SENDING", "UNKNOWN"]),
                        ).values(state="SENT", comment_id=str(matches[0]["id"]),
                                 error_message=None, updated_at=jobs.db_now(conn)))
                    notes.append("审批附件评论已核实：" + item["kind"])
                else:
                    notes.append("审批评论未找到唯一匹配，保留待核实：" + item["kind"])
        fresh = jobs.get(engine, job_id)
        unresolved = jobs.has_unknown(engine, job_id)
        status = jobs.UNKNOWN if unresolved else jobs.PARTIAL if fresh["inputs"].get("confirmed") or fresh["inputs"].get("placementConfirmed") or fresh["artifacts"].get("shipments") else jobs.FAILED
        message = "；".join(notes) or "没有不明写请求，可以从失败步骤恢复"
        jobs.patch(engine, job_id, version=version, owner=owner, status=status,
                   step="待核实" if unresolved else "核实结束，可恢复",
                   error_code="REMOTE_RESULT_UNKNOWN" if unresolved else "RECONCILED",
                   error_message=message, lease_owner=None, lease_until=None)
        jobs.event(engine, job_id, "audit", message, detail={"actor": actor, "action": "reconcile"})
    except LeaseLost:
        raise
    except Exception as error:
        from .diagnostics import diagnostic
        reason = error.message if isinstance(error, AutomationError) else "读取 Amazon 原计划或核对资料失败，请稍后重新只读核实"
        jobs.patch(engine, job_id, version=version, owner=owner, status=jobs.UNKNOWN,
                   step="待核实", error_code="RECONCILE_READ_FAILED",
                   error_message=reason + "；未重发任何写请求",
                   lease_owner=None, lease_until=None)
        jobs.event(engine, job_id, "error", reason, detail={"actor": actor, "action": "reconcile", "diagnostic": diagnostic(error)}, notify=True)
    return jobs.get(engine, job_id)
