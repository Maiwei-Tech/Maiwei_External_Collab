"""同审批、同店铺跨打包表认领保护：短事务锁串行检查，job/run 状态持久占用。"""
from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager

from sqlalchemy import select, text
from . import confirmation_trace


class ApprovalConflict(RuntimeError):
    """已有其他版本在处理、已建货件或需要核实。"""


class ApprovalBusy(ApprovalConflict):
    """当前认领事务未结束；没有取得锁时不能继续检查或写入。"""


def _lock_key(shop, serial):
    
    identity = str(shop).strip().upper() + "\0" + str(serial).strip()
    return "fba.approval:" + hashlib.sha256(identity.encode()).hexdigest()[:48]


@contextmanager
def transaction(engine, shop, serial, extra_lock=None):
    """审批锁→原入口容量锁；同连接检查和占用，提交/回滚之后才释放。"""
    with engine.connect() as conn:
        held = []
        try:
            with conn.begin():
                if conn.dialect.name == "mysql":
                    keys = ([_lock_key(shop, serial)] if shop and serial else [])
                    if extra_lock:
                        keys.append(extra_lock)
                    for key in keys:
                        confirmation_trace.record("db_lock_wait_started", lock_kind=key.split(":", 1)[0])
                        if conn.execute(text("SELECT GET_LOCK(:key, 3)"), {"key": key}).scalar() != 1:
                            confirmation_trace.record("db_lock_busy", lock_kind=key.split(":", 1)[0])
                            raise ApprovalBusy("该审批正在接单处理，请稍后刷新查看，勿重复创建。")
                        held.append(key)
                        confirmation_trace.record("db_lock_acquired", lock_kind=key.split(":", 1)[0])
                yield conn
                confirmation_trace.record("db_commit_started")
            confirmation_trace.record("db_committed")
        finally:
            if held:
                try:
                    for key in reversed(held):
                        confirmation_trace.record("db_unlock_started", lock_kind=key.split(":", 1)[0])
                        conn.execute(text("SELECT RELEASE_LOCK(:key)"), {"key": key})
                        confirmation_trace.record("db_unlocked", lock_kind=key.split(":", 1)[0])
                except Exception:
                    
                    conn.invalidate()
                    raise


def _has_codes(value):
    if value in (None, "", "null"):
        return False
    if isinstance(value, (str, bytes)):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return True  
    return value is not None and (not isinstance(value, list) or bool(value))


def _voided_run(run):
    """See the collaboration README for environment and data scope."""
    from .amazon_void import marker

    return run["status"] not in {"PLANNING", "CONFIRMING"} and marker(run) is not None


def _linked_voided(task, runs_by_id):
    """自动任务关联的旧货件若已在 Amazon 作废，任务也不再占审批。"""
    from .amazon_void import marker

    run = runs_by_id.get(task["run_id"]) if task["run_id"] else None
    return bool(run is not None and _voided_run(run)
                and not task["lease_owner"] and not task["lease_until"]
                and task["status"] in {"FAILED", "PARTIAL_SUCCESS", "COMPLETED", "MANUAL_TAKEN_OVER"}
                and (task["inputs"].get("amazonVoided") == marker(run)
                     or task["status"] == "MANUAL_TAKEN_OVER"))


def _run_problem(run):
    from .runs import CONFIRMATION_REVIEW

    if _has_codes(run["shipment_confirmation_ids"]) or run["status"] == "COMPLETED":
        if _voided_run(run):
            return None
        return "该审批已创建货件，请使用原货件处理后续步骤；新一批货请使用新的审批号。"
    if run["step"] == CONFIRMATION_REVIEW:
        if _voided_run(run):
            return None
        return "该审批的货件确认结果待核实，请核实原计划，不能换打包表重新创建。"
    if run["status"] != "FAILED":
        return "该审批已有货件计划正在处理或等待确认，请先处理原记录，不能换打包表重复创建。"
    return None


def check(conn, shop, serial, fingerprint, own_job_id=None, own_run_id=None, allow_forced_manual=False):
    """在 transaction 内检查其他指纹；同指纹仍由原唯一键/接管状态机保护。

    不按归属人过滤：管理员代建或换调用方不能绕过防重。普通读取不加范围
    FOR UPDATE（业务表未按审批建唯一键），避免锁住无关审批；所有从空闲进入
    排队/规划/确认的入口均先取得同一审批命名锁，再读状态并提交占用。
    """
    if not shop or not serial:
        return  
    from fba_automation import guard
    from fba_automation.handoff import reason
    from fba_automation.tables import jobs

    params = {"shop": shop, "serial": serial}
    runs = conn.execute(text(
        "SELECT id, plan_fingerprint, status, step, shipment_confirmation_ids, inbound_plan_id, proposal "
        "FROM fba_shipment_run WHERE shop_name=:shop AND serial_number=:serial"
    ), params).mappings().all()
    runs_by_id = {run["id"]: run for run in runs}
    tasks = []
    if guard.schema_available(conn.engine, conn=conn):
        tasks = conn.execute(select(jobs).where(
            jobs.c.shop_name == shop, jobs.c.serial_number == serial,
        )).mappings().all()

    safe_failed_runs = set()
    forced_runs = set()
    for task in tasks:
        if task["id"] == own_job_id:
            if task["run_id"]:
                own_run_id = task["run_id"]
            continue
        if task["status"] == "MANUAL_TAKEN_OVER" and task["inputs"].get("manualTakeover", {}).get("forced"):
            if not allow_forced_manual:
                raise ApprovalConflict("该审批已由管理员强制转人工，请从 FBA 补货入库处理。")
            from fba_automation.handoff import forced_run
            run = runs_by_id.get(task["run_id"])
            if run:
                run = {**run, "attempt_count": conn.execute(text(
                    "SELECT attempt_count FROM fba_shipment_run WHERE id=:id"), {"id": run["id"]}).scalar_one()}
            if forced_run(task, run):
                forced_runs.add(run["id"])
            continue
        if _linked_voided(task, runs_by_id):
            continue
        if task["plan_fingerprint"] == fingerprint:
            continue
        
        if task["status"] == "MANUAL_TAKEN_OVER":
            if (task["inputs"].get("confirmed") or task["inputs"].get("placementConfirmed")
                    or task["artifacts"].get("shipments")):
                raise ApprovalConflict("该审批已创建货件并转人工处理，不能换打包表重新创建。")
            continue
        if task["status"] == "FAILED" and not task["lease_until"] and reason(conn, task, "run") is None:
            if task["run_id"]:
                safe_failed_runs.add(task["run_id"])
            continue
        raise ApprovalConflict("该审批已有自动任务在处理、已建货件或结果待核实，请查看原任务，不能换打包表重复创建。")

    for run in runs:
        if run["id"] in forced_runs or run["id"] == own_run_id or run["plan_fingerprint"] == fingerprint:
            continue
        problem = _run_problem(run)
        
        
        from .runs import CONFIRMATION_REVIEW
        if (run["id"] in safe_failed_runs and not _has_codes(run["shipment_confirmation_ids"])
                and run["status"] in {"PLANNING", "AWAITING_CONFIRMATION", "FAILED"}
                and run["step"] != CONFIRMATION_REVIEW):
            continue
        if problem:
            raise ApprovalConflict(problem)
