"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import logging
import os
import time
import hashlib
from contextlib import contextmanager
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.engine import Engine
from fba_inbound.db_retry import retry_deadlock

from .access import AccessScope
from .plan_parser import FbaPlan, FbaRunStatus

TABLE = "fba_shipment_run"




ABANDONED_BY_OPERATOR = (
    "操作人员放弃了这个方案。这个方案没有生成正式货件，"
    "Amazon 上留下的入仓计划不占库存，一般不需要处理。"
)




STALE_AFTER_MINUTES = 30


class FbaDuplicateShipment(RuntimeError):
    """这份发货计划已经建过货件了。"""


class FbaShipmentInProgress(RuntimeError):
    """这份发货计划正被别的任务占着。"""


class FbaCapacityExceeded(RuntimeError):
    """用户的执行名额已满或接单锁繁忙。"""


CONFIRMATION_REVIEW = "确认结果待核实"
CONFIRMATION_QUEUED = "等待确认任务启动"
CONFIRMATION_STARTING = "确认任务已启动，正在准备 Amazon 请求"
CONFIRMATION_QUEUE_TIMEOUT_MINUTES = 2
CONFIRMATION_NOT_STARTED = "确认任务未能启动，尚未向 Amazon 提交确认。已恢复原方案，请重新确认，无需重新规划。"


def _running_count(conn, owner):
    """确定停止的自动任务不再占人工名额，原货件历史保持不变。"""
    from fba_automation import guard
    from fba_automation.handoff import reason
    from fba_automation.tables import jobs
    from sqlalchemy import select
    from .approval_guard import _has_codes

    active = conn.execute(text(
        f"SELECT id, status, shop_name, plan_fingerprint, serial_number, step, shipment_confirmation_ids "
        f"FROM {TABLE} WHERE owner_feishu_uid = :owner AND status IN ('PLANNING', 'CONFIRMING')"
    ), {"owner": owner}).mappings().all()
    planning = {run["id"]: run for run in active if run["status"] == FbaRunStatus.PLANNING.value}
    if not planning or not guard.schema_available(conn.engine, conn=conn):
        return len(active)
    stopped = conn.execute(select(jobs).where(
        jobs.c.run_id.in_(planning), jobs.c.owner_feishu_uid == owner, jobs.c.status == "FAILED",
        jobs.c.lease_owner.is_(None), jobs.c.lease_until.is_(None),
    )).mappings().all()
    inactive = set()
    for task in stopped:
        run = planning[task["run_id"]]
        if (task["owner_feishu_uid"] != owner or any(task[key] != run[key] for key in (
            "shop_name", "plan_fingerprint", "serial_number",
        )) or _has_codes(run["shipment_confirmation_ids"]) or run["step"] == CONFIRMATION_REVIEW):
            continue
        if reason(conn, task, "run") is None:
            inactive.add(run["id"])
    return len(active) - len(inactive)


@contextmanager
def _admission_transaction(engine, owner, limit, *, shop=None, serial=None):
    """先占审批，再占归属人名额；本地认领提交后才释放连接级锁。"""
    if limit is None and not (shop and serial):
        with engine.begin() as conn:
            yield conn
        return
    from . import approval_guard

    capacity_key = "fba.manual:" + hashlib.sha256(owner.encode()).hexdigest()[:48] if limit is not None else None
    try:
        with approval_guard.transaction(engine, shop, serial, extra_lock=capacity_key) as conn:
            yield conn
            
            
            if limit is not None:
                count = _running_count(conn, owner)
                if count > limit:
                    raise FbaCapacityExceeded(f"你名下已有 {count} 票货在创建中，请等它们跑完再提交。")
    except approval_guard.ApprovalBusy as error:
        raise FbaCapacityExceeded(str(error)) from None
    except approval_guard.ApprovalConflict as error:
        raise FbaShipmentInProgress(str(error)) from None


_JSON_COLUMNS = (
    "shipment_confirmation_ids",
    "destination_warehouse_ids",
    "superseded_inbound_plan_ids",
    "label_files",
    "proposal",
)

_SELECT_COLUMNS = """
    id, shop_name, service_order, plan_fingerprint, status,
    seller_id, marketplace_id, inbound_plan_id, placement_option_id,
    shipment_confirmation_ids, superseded_inbound_plan_ids,
    destination_warehouse_ids, label_files, proposal,
    expected_arrival_date, ship_date, total_actual_quantity, box_count,
    transport_kind, error_message, attempt_count,
    owner_feishu_uid, owner_username, serial_number, step,
    address_source, address_id, created_by_admin,
    invoice_wanted, invoice_vendor, plan_file,
    created_at, updated_at, completed_at
"""


def _row_to_dict(row: Any) -> Dict[str, Any]:
    """把一行转成 dict,JSON 列解析好。

    MySQL 的 JSON 列经 pymysql 回来可能已经是 Python 对象,也可能是字符串,
    两种都要能吃。
    """
    data = dict(row)
    for key in _JSON_COLUMNS:
        value = data.get(key)
        if isinstance(value, (str, bytes)):
            try:
                data[key] = json.loads(value)
            except (ValueError, TypeError):
                data[key] = None
    return data


def _local_text(value: Any) -> str:
    if value is None:
        return "未知时间"
    return value.isoformat(sep=" ", timespec="minutes")


def interrupted_message(status: str, inbound_plan_id: Optional[str]) -> str:
    """按「这次中断到底有没有可能已经花钱建了货」来告诉运营该查什么。

    ★ 两段文案的差别就是风险等级,弄反或者合并成一段,运营就会在**最危险**的那种
      中断上直接重跑,于是同一批货入库两次。
    """
    plan = inbound_plan_id or "未知"
    if status == FbaRunStatus.CONFIRMING.value:
        return (
            "服务在“确认方案”过程中中断，本次创建没有完成。"
            f"Amazon 可能已经接受了这次确认，入仓计划 {plan} 也许已经生成正式货件。"
            "请勿重新规划，请联系技术人员到 Seller Central 核实并恢复原计划。"
        )
    return (
        "服务在“规划货件”过程中中断，本次创建没有完成，也没有确认任何收费项。"
        f"Amazon 上可能留下了入仓计划 {plan}，但它不会生成货件、不占库存，"
        "一般不用处理，可以直接重新规划。"
    )





@retry_deadlock
def claim(
    engine: Engine,
    plan: FbaPlan,
    *,
    owner_feishu_uid: str,
    owner_username: Optional[str] = None,
    serial_number: Optional[str] = None,
    invoice_wanted: Optional[bool] = None,
    invoice_vendor: Optional[str] = None,
    plan_file: Optional[str] = None,
    address_source: Optional[str] = None,
    address_id: Optional[int] = None,
    created_by_admin: Optional[str] = None,
    running_limit: Optional[int] = None,
) -> Tuple[int, Optional[str]]:
    """See the collaboration README for environment and data scope."""
    try:
        return _claim_once(
            engine, plan, owner_feishu_uid=owner_feishu_uid, owner_username=owner_username,
            serial_number=serial_number, invoice_wanted=invoice_wanted,
            invoice_vendor=invoice_vendor, plan_file=plan_file, address_source=address_source,
            address_id=address_id, created_by_admin=created_by_admin, running_limit=running_limit,
        )
    except FbaShipmentInProgress:
        from . import events
        from .amazon_void import release
        from fba_automation.guard import current_job

        evidence = release(engine, plan.shop_name, serial_number, plan.fingerprint,
                           allow_forced_manual=not current_job())
        if not evidence:
            raise
        run_id, abandoned = _claim_once(
            engine, plan, owner_feishu_uid=owner_feishu_uid, owner_username=owner_username,
            serial_number=serial_number, invoice_wanted=invoice_wanted,
            invoice_vendor=invoice_vendor, plan_file=plan_file, address_source=address_source,
            address_id=address_id, created_by_admin=created_by_admin, running_limit=running_limit,
        )
        plans = "、".join((evidence.get("voidedPlans") or {}).keys())
        events.record(
            engine, run_id,
            f"原货件在 Amazon 已作废（入仓计划 {plans}），已按本次修正表重新创建；"
            "旧货件号仅作历史，请在 Seller Central 确认原货件已关闭。",
            "warn",
        )
        return run_id, abandoned
    return _claim_once(
        engine, plan, owner_feishu_uid=owner_feishu_uid, owner_username=owner_username,
        serial_number=serial_number, invoice_wanted=invoice_wanted,
        invoice_vendor=invoice_vendor, plan_file=plan_file, address_source=address_source,
        address_id=address_id, created_by_admin=created_by_admin, running_limit=running_limit,
    )


def _claim_once(
    engine: Engine,
    plan: FbaPlan,
    *,
    owner_feishu_uid: str,
    owner_username: Optional[str] = None,
    serial_number: Optional[str] = None,
    invoice_wanted: Optional[bool] = None,
    invoice_vendor: Optional[str] = None,
    plan_file: Optional[str] = None,
    address_source: Optional[str] = None,
    address_id: Optional[int] = None,
    created_by_admin: Optional[str] = None,
    running_limit: Optional[int] = None,
) -> Tuple[int, Optional[str]]:
    """See the collaboration README for environment and data scope."""
    from fba_automation.errors import AutomationLocked
    fingerprint = plan.fingerprint
    params = {
        "shop": plan.shop_name,
        "fp": fingerprint,
        "so": plan.service_order,
        "ship_date": plan.ship_date,
        "qty": plan.total_actual_quantity,
        "boxes": plan.box_count,
        "kind": plan.transport_kind.value,
        "uid": owner_feishu_uid,
        "uname": owner_username,
        "sn": serial_number,
        "inv_wanted": None if invoice_wanted is None else (1 if invoice_wanted else 0),
        "inv_vendor": invoice_vendor,
        "plan_file": plan_file,
        "addr_source": address_source,
        "addr_id": address_id,
        
        "created_by_admin": created_by_admin,
    }

    with _admission_transaction(engine, owner_feishu_uid, running_limit,
                                shop=plan.shop_name, serial=serial_number) as conn:
        from . import approval_guard
        from fba_automation.guard import current_job

        approval_guard.check(conn, plan.shop_name, serial_number, fingerprint, own_job_id=current_job(),
                             allow_forced_manual=not current_job())
        row = (
            conn.execute(
                text(
                    f"SELECT {_SELECT_COLUMNS} FROM {TABLE}"
                    " WHERE shop_name = :shop AND plan_fingerprint = :fp"
                    " FOR UPDATE"
                ),
                {"shop": plan.shop_name, "fp": fingerprint},
            )
            .mappings()
            .first()
        )

        from fba_automation.guard import protect_claim
        try:
            transferred = protect_claim(
                engine, conn, plan.shop_name, fingerprint, row["id"] if row else None,
                owner=owner_feishu_uid, serial=serial_number, run=row,
            )
        except AutomationLocked as error:
            raise FbaShipmentInProgress(str(error)) from None

        if row is not None:
            existing = _row_to_dict(row)
            from fba_automation.guard import linked_job
            from fba_automation.handoff import forced_run
            forced = not current_job() and forced_run(
                linked_job(engine, conn=conn, shop=plan.shop_name, fingerprint=fingerprint), row)
            if transferred:
                existing["status"] = FbaRunStatus.FAILED.value
            status = existing["status"]

            if not forced and (existing.get("shipment_confirmation_ids") or existing.get("step") == CONFIRMATION_REVIEW):
                raise FbaDuplicateShipment("这票货已创建货件或确认结果待核实，不能重新规划，请联系技术人员恢复原计划。")

            
            if status == FbaRunStatus.COMPLETED.value:
                raise FbaDuplicateShipment(
                    f"这份发货计划已经创建过 FBA 货件"
                    f"（入仓计划 {existing['inbound_plan_id'] or '未知'}，"
                    f"完成于 {_local_text(existing['completed_at'])}）。"
                    "如果是另一批货，请使用新的审批编号和对应的新发货计划；不要修改单号绕过防重复保护。"
                )
            
            if status in (FbaRunStatus.PLANNING.value, FbaRunStatus.CONFIRMING.value):
                raise FbaShipmentInProgress(
                    "这份发货计划正在创建中，请等待当前任务结束后再试。"
                )
            
            if status == FbaRunStatus.AWAITING_CONFIRMATION.value:
                raise FbaShipmentInProgress(
                    f"这份发货计划已经有一个待确认的 Amazon 方案"
                    f"（入仓计划 {existing['inbound_plan_id'] or '未知'}）。"
                    "请继续确认它，或先放弃该方案再重新规划，"
                    "否则会在 Amazon 上留下重复的入仓计划。"
                )

            
            abandoned = existing["inbound_plan_id"]
            superseded = list(existing["superseded_inbound_plan_ids"] or [])
            
            
            if abandoned and abandoned not in superseded:
                superseded.append(abandoned)

            conn.execute(
                text(
                    f"UPDATE {TABLE} SET"
                    "  status = :planning,"
                    "  attempt_count = attempt_count + 1,"
                    "  service_order = :so,"
                    "  ship_date = :ship_date,"
                    "  transport_kind = :kind,"
                    "  total_actual_quantity = :qty,"
                    "  box_count = :boxes,"
                    "  inbound_plan_id = NULL,"
                    "  placement_option_id = NULL,"
                    "  shipment_confirmation_ids = CAST('[]' AS JSON),"
                    "  destination_warehouse_ids = CAST('[]' AS JSON),"
                    "  superseded_inbound_plan_ids = CAST(:superseded AS JSON),"
                    "  label_files = CAST('[]' AS JSON),"
                    "  proposal = NULL,"
                    "  expected_arrival_date = NULL,"
                    "  error_message = NULL,"
                    "  completed_at = NULL,"
                    "  step = NULL,"
                    "  owner_feishu_uid = :uid,"
                    "  owner_username = :uname,"
                    "  serial_number = COALESCE(:sn, serial_number),"
                    
                    "  invoice_wanted = :inv_wanted,"
                    "  invoice_vendor = :inv_vendor,"
                    "  plan_file = COALESCE(:plan_file, plan_file),"
                    
                    "  address_source = COALESCE(:addr_source, address_source),"
                    "  address_id = COALESCE(:addr_id, address_id),"
                    "  created_by_admin = :created_by_admin,"
                    "  updated_at = NOW(6)"
                    " WHERE id = :id AND status = :expected"
                ),
                {
                    **params,
                    "planning": FbaRunStatus.PLANNING.value,
                    "superseded": json.dumps(superseded, ensure_ascii=False),
                    "id": existing["id"],
                    "expected": status,
                },
            )
            return int(existing["id"]), abandoned

        
        try:
            result = conn.execute(
                text(
                    f"INSERT INTO {TABLE} ("
                    "  shop_name, service_order, plan_fingerprint, status,"
                    "  shipment_confirmation_ids, destination_warehouse_ids,"
                    "  superseded_inbound_plan_ids, label_files, proposal,"
                    "  ship_date, transport_kind, total_actual_quantity, box_count,"
                    "  attempt_count, owner_feishu_uid, owner_username, serial_number,"
                    "  invoice_wanted, invoice_vendor, plan_file,"
                    "  address_source, address_id, created_by_admin,"
                    "  created_at, updated_at"
                    ") VALUES ("
                    "  :shop, :so, :fp, :planning,"
                    "  CAST('[]' AS JSON), CAST('[]' AS JSON),"
                    "  CAST('[]' AS JSON), CAST('[]' AS JSON), NULL,"
                    "  :ship_date, :kind, :qty, :boxes,"
                    "  1, :uid, :uname, :sn,"
                    "  :inv_wanted, :inv_vendor, :plan_file,"
                    "  :addr_source, :addr_id, :created_by_admin,"
                    "  NOW(6), NOW(6)"
                    ")"
                ),
                {**params, "planning": FbaRunStatus.PLANNING.value},
            )
        except IntegrityError:
            
            raise FbaShipmentInProgress(
                "这份发货计划正在创建中，请等待当前任务结束后再试。"
            ) from None
        from fba_automation.guard import link_record
        link_record(engine, conn, int(result.lastrowid), "run", 1)
        return int(result.lastrowid), None





def get_visible(engine: Engine, run_id: int, scope: AccessScope) -> Optional[Dict[str, Any]]:
    """按 id 取当前用户看得到的那一行。看不到一律返回 None(不区分「不存在」和「看不到」)。"""
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    f"SELECT {_SELECT_COLUMNS} FROM {TABLE}"
                    f" WHERE id = :id AND {scope.where()}"
                ),
                {"id": run_id, **scope.params()},
            )
            .mappings()
            .first()
        )
    return _row_to_dict(row) if row else None


def find_visible_by_fingerprint(
    engine: Engine, plan_fingerprint: str, scope: AccessScope
) -> Optional[Dict[str, Any]]:
    """按指纹取当前用户看得到的那一行。

    ★ 范围条件不可省:指纹能被任何拿到同一份 Excel 的人重算出来,只凭指纹就允许
      操作等于把确认/放弃的权限交给了任何人。
    """
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    f"SELECT {_SELECT_COLUMNS} FROM {TABLE}"
                    f" WHERE plan_fingerprint = :fp AND {scope.where()}"
                ),
                {"fp": plan_fingerprint, **scope.params()},
            )
            .mappings()
            .first()
        )
    return _row_to_dict(row) if row else None


def list_mine(
    engine: Engine, owner_feishu_uid: str, *, limit: int = 20
) -> List[Dict[str, Any]]:
    """列出自己的记录。历史无主数据(owner 为 NULL)天然被排除。"""
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    f"SELECT {_SELECT_COLUMNS} FROM {TABLE}"
                    " WHERE owner_feishu_uid = :uid"
                    " ORDER BY updated_at DESC, id DESC LIMIT :lim"
                ),
                {"uid": owner_feishu_uid, "lim": max(1, min(int(limit), 200))},
            )
            .mappings()
            .all()
        )
    return [_row_to_dict(r) for r in rows]


def list_visible(engine: Engine, scope: AccessScope, *, limit: int = 20) -> List[Dict[str, Any]]:
    """列出当前用户看得到的记录,新的在前。`list_mine` 只剩建单时的「每人同时在跑几票」限流在用。"""
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    f"SELECT {_SELECT_COLUMNS} FROM {TABLE}"
                    f" WHERE {scope.where()}"
                    " ORDER BY updated_at DESC, id DESC LIMIT :lim"
                ),
                {**scope.params(), "lim": max(1, min(int(limit), 200))},
            )
            .mappings()
            .all()
        )
    return [_row_to_dict(r) for r in rows]





def abandon(engine: Engine, run_id: int, scope: AccessScope, *, attempt: Optional[int] = None) -> bool:
    """放弃一个已复核的方案,好让这份计划可以重新规划。

    ★ 守卫式 UPDATE 让它是原子的:两个人同时点「放弃」只有一个能命中,
      另一个 rowcount=0。否则两个人都以为自己抢到,各自去重新规划,
      Amazon 上就多出一个入仓计划。
    """
    from fba_automation.guard import assert_manual_allowed
    assert_manual_allowed(engine, run_id=run_id)
    with engine.begin() as conn:
        result = conn.execute(
            text(
                f"UPDATE {TABLE} SET"
                "  status = :failed, proposal = NULL,"
                "  error_message = :msg, step = NULL, updated_at = NOW(6)"
                f" WHERE id = :id AND status = :awaiting AND {scope.where()}"
                + (" AND attempt_count = :attempt" if attempt is not None else "")
            ),
            {
                **scope.params(),
                "id": run_id,
                "failed": FbaRunStatus.FAILED.value,
                "awaiting": FbaRunStatus.AWAITING_CONFIRMATION.value,
                "msg": ABANDONED_BY_OPERATOR,
                "attempt": attempt,
            },
        )
    return bool(result.rowcount)


def update(engine: Engine, run_id: int, *, attempt: Optional[int] = None,
           expected_status: Optional[str] = None, running_limit: Optional[int] = None,
           expected_step: Optional[str] = None,
           **values: Any) -> bool:
    """后台任务写回 —— 所有写都从这里走。

    ★ `attempt` 是写入围栏:一个已经被判成僵尸、后来又活过来的任务,它的 attempt
      已经过期,带上围栏它就写不进去,不会把新一轮的 inbound_plan_id 覆盖掉。
      rowcount=0 时返回 False 让调用方记 warning,不抛错 —— 那本来就是它该被丢弃。
    """
    from fba_automation.guard import assert_manual_allowed
    assert_manual_allowed(engine, run_id=run_id)
    if not values:
        return False
    codes = values.get("shipment_confirmation_ids")
    confirmed_result = isinstance(codes, (list, tuple)) and bool(codes) and all(
        isinstance(code, str) and bool(code.strip()) for code in codes
    )
    planning_result = values.get("status") == FbaRunStatus.AWAITING_CONFIRMATION.value
    assignments = []
    params: Dict[str, Any] = {"id": run_id}
    for key, value in values.items():
        if key in _JSON_COLUMNS:
            assignments.append(f"{key} = CAST(:{key} AS JSON)")
            params[key] = json.dumps(value, ensure_ascii=False, default=str)
        else:
            if planning_result and key in {"status", "step", "error_message"}:
                
                
                assignments.append(f"{key} = CASE WHEN status = :stopped_status THEN {key} ELSE :{key} END")
                params["stopped_status"] = FbaRunStatus.FAILED.value
            else:
                assignments.append(f"{key} = :{key}")
            
            
            
            params[key] = value[:1000] if key == "error_message" and isinstance(value, str) else value

    where = " WHERE id = :id"
    if attempt is not None:
        where += " AND attempt_count = :attempt"
        params["attempt"] = attempt
    if expected_status is not None:
        where += " AND status = :expected_status"
        params["expected_status"] = expected_status
    if expected_step is not None:
        where += " AND step = :expected_step"
        params["expected_step"] = expected_step
    
    
    if not confirmed_result and values.get("step") != CONFIRMATION_REVIEW:
        where += " AND (step IS NULL OR step <> :confirmation_review)"
        params["confirmation_review"] = CONFIRMATION_REVIEW
    elif confirmed_result and "step" not in values:
        assignments.append("step = CASE WHEN step = :confirmation_review THEN NULL ELSE step END")
        params["confirmation_review"] = CONFIRMATION_REVIEW

    statement = text(f"UPDATE {TABLE} SET {', '.join(assignments)}, updated_at = NOW(6){where}")
    owner = ""
    confirming = values.get("status") == FbaRunStatus.CONFIRMING.value
    identity = None
    if running_limit is not None or confirming:
        with engine.connect() as conn:
            identity = conn.execute(text(
                f"SELECT owner_feishu_uid, shop_name, serial_number, plan_fingerprint FROM {TABLE} WHERE id = :id"
            ), {"id": run_id}).mappings().first()
        if not identity:
            return False
        owner = identity["owner_feishu_uid"] or ""
    for retry in range(3):
        try:
            with _admission_transaction(
                engine, owner, running_limit,
                shop=identity["shop_name"] if confirming else None,
                serial=identity["serial_number"] if confirming else None,
            ) as conn:
                if confirming:
                    from . import approval_guard
                    from fba_automation.guard import current_job

                    suffix = " FOR UPDATE" if conn.dialect.name == "mysql" else ""
                    fresh = conn.execute(text(
                        f"SELECT shop_name, serial_number, plan_fingerprint, status, attempt_count FROM {TABLE} "
                        "WHERE id = :id" + suffix
                    ), {"id": run_id}).mappings().first()
                    if (not fresh or any(fresh[key] != identity[key] for key in (
                        "shop_name", "serial_number", "plan_fingerprint",
                    )) or (attempt is not None and fresh["attempt_count"] != attempt)
                            or (expected_status is not None and fresh["status"] != expected_status)):
                        return False
                    assert_manual_allowed(engine, run_id=run_id, conn=conn)
                    job_id = current_job()
                    approval_guard.check(
                        conn, fresh["shop_name"], fresh["serial_number"], fresh["plan_fingerprint"],
                        own_job_id=job_id, own_run_id=run_id, allow_forced_manual=not job_id,
                    )
                result = conn.execute(statement, params)
            return bool(result.rowcount)
        except OperationalError as error:
            if error.orig.args[0] != 1213 or retry == 2:
                raise
            
            time.sleep(0.05 * (retry + 1))
    return False  


def heartbeat(engine: Engine, run_id: int, step: str, *, attempt: Optional[int] = None) -> None:
    """刷 updated_at + 当前进度文案,让僵尸回收不会误杀在跑的任务。

    ★ 光靠状态迁移刷 updated_at 不够:一次规划中间可能十几分钟不写库。
    ★ 写进去了才记持久日志(围栏拦下的僵尸不记,免得日志里冒出上一轮的步骤)。
    """
    if update(engine, run_id, attempt=attempt, step=step[:100]):
        from . import events  

        events.record(engine, run_id, step)


@retry_deadlock
def restore_unstarted_confirmation(engine: Engine, run_id: int, attempt: int, *,
                                   older_than_minutes: Optional[int] = None) -> bool:
    """仅收回尚未被执行线程领取的确认；递增围栏，迟到线程不能调用 Amazon。"""
    from fba_automation.guard import assert_manual_allowed
    assert_manual_allowed(engine, run_id=run_id)
    stale = " AND updated_at < NOW(6) - INTERVAL :mins MINUTE" if older_than_minutes is not None else ""
    with engine.begin() as conn:
        result = conn.execute(text(
            f"UPDATE {TABLE} SET status=:awaiting, step=NULL, error_message=:message, "
            "attempt_count=attempt_count+1, updated_at=NOW(6) "
            "WHERE id=:id AND attempt_count=:attempt AND status=:confirming AND step=:queued" + stale
        ), {"id": run_id, "attempt": attempt, "awaiting": FbaRunStatus.AWAITING_CONFIRMATION.value,
            "confirming": FbaRunStatus.CONFIRMING.value, "queued": CONFIRMATION_QUEUED,
            "message": CONFIRMATION_NOT_STARTED, "mins": older_than_minutes})
    if result.rowcount:
        logging.getLogger(__name__).warning(
            "event=fba.confirm.unstarted_restored run_id=%s attempt=%s pid=%s", run_id, attempt, os.getpid()
        )
        from . import events
        events.record(engine, run_id, CONFIRMATION_NOT_STARTED, "warn")
    return bool(result.rowcount)


def reap_stale(engine: Engine, *, older_than_minutes: int = STALE_AFTER_MINUTES) -> int:
    """把超时没动静的任务释放掉 —— **只释放,永不重试**。

    ★ 为什么绝不自动重试:一次在「确认方案」中途被切断的任务,Amazon 可能**已经接受**
      了那次确认,重跑一遍就是第二票货。重不重试是运营看过 Seller Central 之后的决定,
      不是程序的决定。

    ★ 为什么按超时判定,而不是「服务一启动就把 PLANNING 全释放」:原实现能那么做,是因为
      它单进程独占这张表,启动那一刻不可能有任务在跑。门户是多 worker,一个 worker 重启时
      另一个可能正跑到一半,无条件释放会把活着的任务当场判死。

    ★ 已启动/旧任务不 bump attempt_count，保留迟到的真实结果。
      只有明确未领取的确认恢复时递增 attempt，阻断旧线程启动。
    """
    reaped = 0
    with engine.connect() as conn:
        rows = (
            conn.execute(
                text(
                    f"SELECT id, status, step, inbound_plan_id, attempt_count FROM {TABLE}"
                    " WHERE status IN (:planning, :confirming)"
                    "   AND (updated_at < NOW(6) - INTERVAL :mins MINUTE"
                    "        OR (status=:confirming AND step=:queued"
                    "            AND updated_at < NOW(6) - INTERVAL :queue_mins MINUTE))"
                    " ORDER BY id"
                ),
                {
                    "planning": FbaRunStatus.PLANNING.value,
                    "confirming": FbaRunStatus.CONFIRMING.value,
                    "mins": int(older_than_minutes),
                    "queued": CONFIRMATION_QUEUED,
                    "queue_mins": CONFIRMATION_QUEUE_TIMEOUT_MINUTES,
                },
            )
            .mappings()
            .all()
        )
    for row in rows:
        from fba_automation.guard import is_locked
        if is_locked(engine, run_id=row["id"]):
            continue
        if row["status"] == FbaRunStatus.CONFIRMING.value and row.get("step") == CONFIRMATION_QUEUED:
            reaped += restore_unstarted_confirmation(
                engine, row["id"], row["attempt_count"],
                older_than_minutes=CONFIRMATION_QUEUE_TIMEOUT_MINUTES,
            )
            continue
        with engine.begin() as conn:
            result = conn.execute(
                text(
                    f"UPDATE {TABLE} SET"
                    "  status = :failed,"
                    "  error_message = :msg, step = :step, updated_at = NOW(6)"
                    " WHERE id = :id AND status = :expected"
                    "   AND attempt_count = :attempt"
                    "   AND updated_at < NOW(6) - INTERVAL :mins MINUTE"
                ),
                {
                    "id": row["id"],
                    "attempt": row["attempt_count"],
                    "mins": int(older_than_minutes),
                    "failed": FbaRunStatus.FAILED.value,
                    "step": CONFIRMATION_REVIEW if row["status"] == FbaRunStatus.CONFIRMING.value else None,
                    "expected": row["status"],
                    "msg": interrupted_message(row["status"], row["inbound_plan_id"])[:1000],
                },
            )
        reaped += bool(result.rowcount)
        if result.rowcount:
            logging.getLogger(__name__).warning(
                "event=fba.run.stale_reaped run_id=%s attempt=%s previous_status=%s previous_step=%s pid=%s",
                row["id"], row["attempt_count"], row["status"], row.get("step"), os.getpid(),
            )
    return reaped
