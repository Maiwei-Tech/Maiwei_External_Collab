"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import or_, select, text, update
from sqlalchemy.engine import Engine

from . import approval_guard
from .db_retry import retry_deadlock
from .runs import CONFIRMATION_REVIEW

log = logging.getLogger(__name__)

MARKER = "amazonVoided"
_VOID_PLAN_STATUSES = frozenset({"VOIDED", "CANCELLED"})
_VOID_SHIPMENT_STATUSES = frozenset({"CANCELLED", "VOIDED", "DELETED"})

_ACTIVE_RUN_STATUSES = frozenset({"PLANNING", "CONFIRMING"})


def _loads(value: Any) -> Any:
    if isinstance(value, (str, bytes)):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return None
    return value


def marker(run: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """已核实的作废证据；没有标记返回 None。"""
    proposal = _loads(run.get("proposal"))
    if not isinstance(proposal, dict):
        return None
    evidence = proposal.get(MARKER)
    if (not isinstance(evidence, dict) or evidence.get("source") != "amazon"
            or not run.get("inbound_plan_id") or evidence.get("planId") != run["inbound_plan_id"]
            or evidence.get("planStatus") not in _VOID_PLAN_STATUSES
            or not isinstance(evidence.get("shipments"), dict)
            or (not evidence["shipments"] and approval_guard._has_codes(run.get("shipment_confirmation_ids")))
            or any(status not in _VOID_SHIPMENT_STATUSES for status in evidence["shipments"].values())):
        return None
    return evidence


def _candidate(run: Dict[str, Any]) -> bool:
    """这条旧记录是否「占着审批」且允许核实后释放。"""
    if (run.get("status") or "").upper() in _ACTIVE_RUN_STATUSES:
        return False
    return bool(
        approval_guard._has_codes(run.get("shipment_confirmation_ids"))
        or (run.get("status") or "").upper() == "COMPLETED"
        or run.get("step") == CONFIRMATION_REVIEW
    )


def _amazon_voided(client, plan_id: str) -> Optional[Dict[str, Any]]:
    """计划已作废且其下货件全部取消时返回证据；否则 None。"""
    plan = client.get_inbound_plan(plan_id)
    if not isinstance(plan, dict):
        return None
    status = str(plan.get("status") or "").upper()
    if status not in _VOID_PLAN_STATUSES:
        return None
    shipments = plan.get("shipments")
    if not isinstance(shipments, list):
        return None
    evidence: Dict[str, str] = {}
    for item in shipments:
        if not isinstance(item, dict) or not item.get("shipmentId"):
            return None
        shipment_id = str(item["shipmentId"])
        shipment_status = str(item.get("status") or "").upper()
        if shipment_status not in _VOID_SHIPMENT_STATUSES:
            
            try:
                detail = client.get_shipment(plan_id, shipment_id)
            except Exception:  # noqa: BLE001 —— 读不到就不放行
                return None
            shipment_status = str((detail or {}).get("status") or "").upper()
            if shipment_status not in _VOID_SHIPMENT_STATUSES:
                return None
        evidence[shipment_id] = shipment_status
    return {
        "planId": plan_id,
        "planStatus": status,
        "shipments": evidence,
        "source": "amazon",
        "checkedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _candidates(engine: Engine, shop: str, serial: str, allow_forced_manual: bool) -> List[Dict[str, Any]]:
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT id, status, step, inbound_plan_id, shipment_confirmation_ids, proposal, attempt_count"
            " FROM fba_shipment_run WHERE shop_name = :shop AND serial_number = :serial"
        ), {"shop": shop, "serial": serial}).mappings().all()
        candidates = [dict(row) for row in rows if _candidate(row)]
        if candidates and allow_forced_manual:
            from fba_automation.guard import schema_available
            from fba_automation.handoff import forced_run
            from fba_automation.tables import jobs
            if schema_available(engine, conn=conn):
                manual = conn.execute(select(jobs).where(
                    jobs.c.shop_name == shop, jobs.c.serial_number == serial,
                    jobs.c.status == "MANUAL_TAKEN_OVER", jobs.c.run_id.in_([r["id"] for r in candidates]),
                )).mappings()
                by_run = {job["run_id"]: job for job in manual}
                candidates = [r for r in candidates if not forced_run(by_run.get(r["id"]), r)]
        return candidates


def _mark(conn, run, evidence):
    proposal = _loads(run.get("proposal"))
    proposal = dict(proposal) if isinstance(proposal, dict) else {}
    proposal[MARKER] = evidence
    payload = json.dumps(proposal, ensure_ascii=False, default=str)
    cast = "CAST(:proposal AS JSON)" if conn.dialect.name == "mysql" else ":proposal"
    conn.execute(text(
        f"UPDATE fba_shipment_run SET proposal = {cast} WHERE id = :id"
    ), {"id": run["id"], "proposal": payload})


def _stop_jobs(conn, runs, evidence_by_run):
    from fba_automation import guard, jobs
    from fba_automation.tables import deliveries, jobs as table, steps

    linked_ids = [r["automation_job_id"] for r in runs if r.get("automation_job_id")]
    if not guard.schema_available(conn.engine, conn=conn):
        if linked_ids:
            raise approval_guard.ApprovalConflict("自动任务记录不可用，不能解除占用")
        return
    rows = conn.execute(select(table).where(or_(
        table.c.run_id.in_(evidence_by_run), table.c.id.in_(linked_ids),
    )).order_by(table.c.id).with_for_update()).mappings().all()
    if set(linked_ids) - {row["id"] for row in rows}:
        raise approval_guard.ApprovalConflict("缺少原自动任务记录，不能解除占用")
    runs_by_id = {run["id"]: run for run in runs}
    for row in rows:
        run = runs_by_id.get(row["run_id"])
        if (not run or (row["shop_name"], row["serial_number"]) != (run["shop_name"], run["serial_number"])
                or row["status"] not in {jobs.FAILED, jobs.PARTIAL, jobs.COMPLETED, jobs.MANUAL}
                or row["lease_owner"] or row["lease_until"]):
            raise approval_guard.ApprovalConflict("原自动任务仍在处理或关联不一致，不能解除占用")
        if (conn.execute(select(steps.c.id).where(
            steps.c.job_id == row["id"], steps.c.state.not_in(["SUCCEEDED", "FAILED"]),
        )).first() or conn.execute(select(deliveries.c.id).where(
            deliveries.c.job_id == row["id"], deliveries.c.state.in_(["SENDING", "UNKNOWN"]),
        )).first()):
            raise approval_guard.ApprovalConflict("原自动任务的远端结果尚未核实，不能解除占用")
        evidence = evidence_by_run[row["run_id"]]
        if row["inputs"].get(MARKER) == evidence:
            continue
        conn.execute(update(table).where(table.c.id == row["id"]).values(
            inputs={**row["inputs"], MARKER: evidence}, version=row["version"] + 1,
            step="原货件已作废，自动任务已停止", lock_active=False,
            lease_owner=None, lease_until=None, updated_at=jobs.db_now(conn),
        ))
        jobs.event_in_transaction(conn, row["id"], "audit", "Amazon 已确认原货件作废，旧自动任务已停止，不能恢复执行",
                                  detail={"action": "amazon-voided", "evidence": evidence})


@retry_deadlock
def _release_verified(engine, shop, serial, fingerprint, candidates, verified, allow_forced_manual):
    
    with approval_guard.transaction(engine, shop, serial) as conn:
        suffix = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
        current, evidence_by_run = [], {}
        for original in sorted(candidates, key=lambda r: r["id"]):
            row = conn.execute(text("SELECT * FROM fba_shipment_run WHERE id=:id" + suffix),
                               {"id": original["id"]}).mappings().first()
            if (not row or not _candidate(row)
                    or (row["shop_name"], row["serial_number"]) != (shop, serial)
                    or row["inbound_plan_id"] != original["inbound_plan_id"]
                    or row["attempt_count"] != original["attempt_count"]):
                raise approval_guard.ApprovalConflict("原货件状态已变化，请刷新后重试")
            current.append(row)
            evidence_by_run[row["id"]] = marker(row) or verified[row["inbound_plan_id"]]
        _stop_jobs(conn, current, evidence_by_run)
        for row in current:
            _mark(conn, row, evidence_by_run[row["id"]])
        
        approval_guard.check(conn, shop, serial, fingerprint, allow_forced_manual=allow_forced_manual)
    return {"voidedPlans": {row["inbound_plan_id"]: evidence_by_run[row["id"]] for row in current}}


def release(engine: Engine, shop: str, serial: str, fingerprint: str, *, client_factory=None, allow_forced_manual=False):
    """Amazon 已作废原计划时释放该审批。

    返回作废证据（`{"voidedPlans": {计划号: 证据}}`）表示可以重新规划；None 表示
    保持原拦截。调用方可以拿返回值在新建记录的运行日志里说明「为什么这次放行」。
    """
    shop = (shop or "").strip()
    serial = (serial or "").strip()
    if not shop or not serial:
        return None
    try:
        candidates = _candidates(engine, shop, serial, allow_forced_manual)
    except Exception:  # noqa: BLE001 —— 读不到旧记录就保持原拦截
        log.warning("FBA 作废核实：读取旧记录失败 shop=%s serial=%s", shop, serial, exc_info=True)
        return None
    if not candidates:
        return None
    try:
        client, _auth = (client_factory or _client)(engine, shop)
    except Exception:  # noqa: BLE001 —— 没有授权就保持原拦截
        log.info("FBA 作废核实：取店铺授权失败 shop=%s serial=%s", shop, serial, exc_info=True)
        return None
    verified = {}
    for run in candidates:
        plan_id = (run.get("inbound_plan_id") or "").strip()
        if not plan_id:
            return None
        if plan_id not in verified:
            try:
                verified[plan_id] = _amazon_voided(client, plan_id)
            except Exception:  # noqa: BLE001 —— Amazon 读取失败保持原拦截
                log.info("FBA 作废核实：读取计划失败 plan=%s", plan_id, exc_info=True)
                return None
        evidence = verified[plan_id]
        if not evidence or (not evidence["shipments"] and approval_guard._has_codes(run.get("shipment_confirmation_ids"))):
            return None
    try:
        return _release_verified(engine, shop, serial, fingerprint, candidates, verified, allow_forced_manual)
    except approval_guard.ApprovalConflict:
        return None


def _client(engine: Engine, shop: str):
    from .shop_auth import build_client
    return build_client(engine, shop)
