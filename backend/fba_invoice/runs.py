"""`fba_invoice_run` 仓储层 —— 一行 = 给某张飞书审批出的一份发票。

★ **不要照抄 `fba_inbound/runs.py` 的状态机。** 那边每一步都在防「花过钱、不可逆」;发票没有这回事,
  重做一次只是多一个文件。所以这里只有 QUEUED → RUNNING → DONE / FAILED 四态,**DONE 和 FAILED 都能重跑**,
  没有终态闸、没有两阶段、没有「不要重新规划」那种警告文案(照抄会把运营吓去 Seller Central 白查)。
★ **幂等键是业务键** `(instance_code, vendor, plan_fingerprint)`,不是文件 sha256 ——
  openpyxl 每次 save 的字节都不同(见 `deterministic.py`)。同一张审批 + 同一个服务商 + 同一份计划表
  = 同一行,重做走 `attempt_count + 1`,不插新行。
★ 归属谓词写死在每条读取 SQL 里,查不到一律 404「找不到记录」,不区分「不存在」和「不是你的」。
★ 时间一律用库端 `NOW(6)`:多 worker 各有各的时钟,用应用时间会让超时回收误判。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine
from fba_inbound.db_retry import retry_deadlock

from fba_inbound.access import AccessScope

from .vendors import REGISTRY

TABLE = "fba_invoice_run"

QUEUED = "QUEUED"
RUNNING = "RUNNING"
DONE = "DONE"
FAILED = "FAILED"
WAITING_DATA = "WAITING_DATA"



STALE_AFTER_MINUTES = 10

_SELECT_COLUMNS = """
    id, run_id, owner_feishu_uid, owner_username, serial_number, instance_code,
    vendor, shop_name, fba_code, plan_fingerprint, plan_file, department, country,
    status, step, attempt_count, file_path, file_sha256, file_bytes,
    missing_images, missing_hs, error_message, triggered_by, created_by_admin,
    created_at, updated_at, completed_at
"""


def _row_to_dict(row: Any) -> Dict[str, Any]:
    return dict(row) if row is not None else {}


@retry_deadlock
def enqueue(
    engine: Engine,
    *,
    owner_feishu_uid: str,
    owner_username: Optional[str],
    serial_number: str,
    instance_code: str,
    vendor: str,
    shop_name: str,
    fba_code: Optional[str],
    plan_fingerprint: str,
    plan_file: str,
    department: str,
    country: str,
    triggered_by: str,
    run_id: Optional[int] = None,
    created_by_admin: Optional[str] = None,
) -> Dict[str, Any]:
    """排一份发票。业务键撞上已有行时**复用那一行**:

    - 正在跑(QUEUED / RUNNING)→ 原样返回,调用方不要重复起后台任务;
    - 已完成或失败 → 就地重置成 QUEUED 并 `attempt_count + 1`,新的一轮开始。

    ★ 归属 = 审批发起人(调用方用 `access.owner_for` 算好传进来,见 fba_inbound/access.py):撞上已有的行时
      也按这一次改 —— 同一张审批的发起人不会变,这样还能把以前挂在管理员名下的那些归回运营。
      `created_by_admin` 记这一次是不是管理员代做的(页面标「管理员代建」),同样按这一次写。
    ★ 用 `INSERT ... ON DUPLICATE KEY UPDATE` 一句话做完,不先查后插 —— 两个 worker 同时提交时
      先查后插会双双认为「没有」,插出两行(唯一键会挡住第二条,但那是抛异常而不是复用)。
    """
    from fba_automation.guard import assert_manual_allowed
    with engine.begin() as conn:
        from fba_automation.guard import protect_invoice, link_record, takeover_invoice
        fba_code, run_id = takeover_invoice(
            engine, conn, shop_name, plan_fingerprint, owner=owner_feishu_uid,
            serial=serial_number, fba_code=fba_code, run_id=run_id,
        )
        protect_invoice(engine, conn, instance_code, vendor, plan_fingerprint)
        assert_manual_allowed(engine, conn=conn, run_id=run_id, shop=shop_name, fingerprint=plan_fingerprint)
        from . import material_requests
        if material_requests.available(engine, conn=conn):
            existing = conn.execute(text(
                f"SELECT id, status FROM {TABLE} WHERE instance_code=:instance AND vendor=:vendor "
                "AND plan_fingerprint=:fingerprint FOR UPDATE"),
                {"instance": instance_code, "vendor": vendor, "fingerprint": plan_fingerprint}).mappings().first()
            if (existing and existing["status"] not in {QUEUED, RUNNING, WAITING_DATA}
                    and material_requests.pending(engine, existing["id"], conn=conn)):
                raise material_requests.MaterialsResumeRequired()
        conn.execute(
            text(
                f"""
                INSERT INTO {TABLE} (
                    run_id, owner_feishu_uid, owner_username, serial_number, instance_code,
                    vendor, shop_name, fba_code, plan_fingerprint, plan_file, department, country,
                    status, attempt_count, triggered_by, created_by_admin, created_at, updated_at
                ) VALUES (
                    :run_id, :uid, :username, :serial, :instance,
                    :vendor, :shop, :fba, :fingerprint, :plan_file, :dept, :country,
                    :queued, 1, :triggered, :created_by_admin, NOW(6), NOW(6)
                )
                ON DUPLICATE KEY UPDATE
                    -- 🔴 顺序不能动:MySQL 的 SET 赋值**从左往右求值,后面的看得到前面改完的值**
                    --    (官方文档的经典例子:SET col1 = col1 + 1, col2 = col1)。
                    --    `status = ...` 一旦排在前面,后面四句 IF(status IN ...) 读到的就是刚
                    --    改成 QUEUED 的新值,条件恒真 → attempt_count 不递增、上一轮的失败原因
                    --    和完成时间不清空。后果是 attempt 围栏形同虚设(僵尸任务活过来照样能把
                    --    新一轮的结果覆盖掉),运营点完重试还看着旧的报错。
                    --    所以判 status 的四句在前,`status` 自己放最后。
                    attempt_count = IF(status IN (:queued, :running, :waiting), attempt_count, attempt_count + 1),
                    step = IF(status IN (:queued, :running, :waiting), step, NULL),
                    error_message = IF(status IN (:queued, :running, :waiting), error_message, NULL),
                    completed_at = IF(status IN (:queued, :running, :waiting), completed_at, NULL),
                    -- 归属与代建标记按这一次写(见 docstring);在跑的那行不动
                    owner_feishu_uid = IF(status IN (:queued, :running, :waiting), owner_feishu_uid, :uid),
                    owner_username = IF(status IN (:queued, :running, :waiting), owner_username, :username),
                    created_by_admin = IF(status IN (:queued, :running, :waiting), created_by_admin, :created_by_admin),
                    run_id = IF(status IN (:queued, :running, :waiting), run_id, COALESCE(:run_id, run_id)),
                    plan_file = IF(status IN (:queued, :running, :waiting), plan_file, :plan_file),
                    file_path = IF(status IN (:queued, :running, :waiting) OR fba_code <=> :fba, file_path, NULL),
                    file_sha256 = IF(status IN (:queued, :running, :waiting) OR fba_code <=> :fba, file_sha256, NULL),
                    file_bytes = IF(status IN (:queued, :running, :waiting) OR fba_code <=> :fba, file_bytes, NULL),
                    fba_code = IF(status IN (:queued, :running, :waiting), fba_code, :fba),
                    department = IF(status IN (:queued, :running, :waiting), department, :dept),
                    country = IF(status IN (:queued, :running, :waiting), country, :country),
                    updated_at = NOW(6),
                    status = IF(status IN (:queued, :running, :waiting), status, :queued)
                """
            ),
            {
                "run_id": run_id, "uid": owner_feishu_uid, "username": owner_username,
                "serial": serial_number, "instance": instance_code, "vendor": vendor,
                "shop": shop_name, "fba": fba_code, "fingerprint": plan_fingerprint,
                "plan_file": plan_file, "dept": department, "country": country,
                "queued": QUEUED, "running": RUNNING, "waiting": WAITING_DATA, "triggered": triggered_by,
                "created_by_admin": created_by_admin,
            },
        )
        row = conn.execute(
            text(
                f"SELECT {_SELECT_COLUMNS} FROM {TABLE}"
                " WHERE instance_code = :instance AND vendor = :vendor AND plan_fingerprint = :fingerprint"
            ),
            {"instance": instance_code, "vendor": vendor, "fingerprint": plan_fingerprint},
        ).mappings().first()
        link_record(engine, conn, int(row["id"]), "invoice", int(row["attempt_count"]))
    return _row_to_dict(row)


def start(engine: Engine, invoice_id: int, attempt: int) -> bool:
    """QUEUED → RUNNING。守卫式:状态和 attempt 都对得上才动,否则说明这个任务已经被别人接走或作废。"""
    from fba_automation.guard import assert_manual_allowed
    assert_manual_allowed(engine, invoice_id=invoice_id)
    with engine.begin() as conn:
        result = conn.execute(
            text(
                f"UPDATE {TABLE} SET status = :running, step = :step, updated_at = NOW(6)"
                " WHERE id = :id AND status = :queued AND attempt_count = :attempt"
            ),
            {"id": invoice_id, "running": RUNNING, "queued": QUEUED, "attempt": attempt, "step": "开始生成"},
        )
    return bool(result.rowcount)


def update(engine: Engine, invoice_id: int, *, attempt: Optional[int] = None, **values: Any) -> bool:
    """后台任务写回 —— 所有写都从这里走。

    ★ `attempt` 是写入围栏:被判僵尸后又活过来的任务 attempt 已经过期,带上围栏它就写不进去,
      不会把新一轮的结果覆盖掉。rowcount=0 返回 False 让调用方记 warning,不抛错。
    """
    from fba_automation.guard import assert_manual_allowed
    assert_manual_allowed(engine, invoice_id=invoice_id)
    if not values:
        return False
    assignments = []
    params: Dict[str, Any] = {"id": invoice_id}
    for key, value in values.items():
        assignments.append(f"{key} = :{key}")
        
        
        params[key] = value[:2000] if key == "error_message" and isinstance(value, str) else value

    where = " WHERE id = :id"
    if attempt is not None:
        where += " AND attempt_count = :attempt"
        params["attempt"] = attempt

    with engine.begin() as conn:
        result = conn.execute(
            text(f"UPDATE {TABLE} SET {', '.join(assignments)}, updated_at = NOW(6){where}"),
            params,
        )
    return bool(result.rowcount)


def heartbeat(engine: Engine, invoice_id: int, step: str, *, attempt: Optional[int] = None) -> None:
    """刷 updated_at + 进度文案,让超时回收不误杀在跑的任务。"""
    update(engine, invoice_id, attempt=attempt, step=step[:100])


def finish(
    engine: Engine,
    invoice_id: int,
    attempt: int,
    *,
    file_path: str,
    file_sha256: str,
    file_bytes: int,
    missing_images: int,
    missing_hs: int,
) -> bool:
    from fba_automation.guard import assert_manual_allowed
    assert_manual_allowed(engine, invoice_id=invoice_id)
    with engine.begin() as conn:
        result = conn.execute(
            text(
                f"UPDATE {TABLE} SET status = :done, step = NULL, error_message = NULL,"
                "  file_path = :path, file_sha256 = :sha, file_bytes = :bytes,"
                "  missing_images = :imgs, missing_hs = :hs,"
                "  updated_at = NOW(6), completed_at = NOW(6)"
                " WHERE id = :id AND attempt_count = :attempt"
            ),
            {
                "id": invoice_id, "attempt": attempt, "done": DONE, "path": file_path,
                "sha": file_sha256, "bytes": file_bytes, "imgs": missing_images, "hs": missing_hs,
            },
        )
    return bool(result.rowcount)


def fail(engine: Engine, invoice_id: int, attempt: int, message: str) -> bool:
    from fba_automation.guard import assert_manual_allowed
    assert_manual_allowed(engine, invoice_id=invoice_id)
    with engine.begin() as conn:
        result = conn.execute(
            text(
                f"UPDATE {TABLE} SET status = :failed, step = NULL, error_message = :msg,"
                "  updated_at = NOW(6), completed_at = NOW(6)"
                " WHERE id = :id AND attempt_count = :attempt"
            ),
            {"id": invoice_id, "attempt": attempt, "failed": FAILED, "msg": (message or "")[:2000]},
        )
    return bool(result.rowcount)


def get_visible(engine: Engine, invoice_id: int, scope: AccessScope) -> Optional[Dict[str, Any]]:
    """★ 范围条件不可省(管理员看全部,其他人只看自己名下的):看不到就是 404,不区分「不存在」和「看不到」。"""
    with engine.begin() as conn:
        row = conn.execute(
            text(f"SELECT {_SELECT_COLUMNS} FROM {TABLE} WHERE id = :id AND {scope.where()}"),
            {"id": invoice_id, **scope.params()},
        ).mappings().first()
    return _row_to_dict(row) or None


def list_visible(engine: Engine, scope: AccessScope, limit: int = 20) -> List[Dict[str, Any]]:
    with engine.begin() as conn:
        rows = conn.execute(
            text(
                f"SELECT {_SELECT_COLUMNS} FROM {TABLE}"
                f" WHERE {scope.where()} ORDER BY updated_at DESC LIMIT :limit"
            ),
            {**scope.params(), "limit": int(limit)},
        ).mappings().all()
    return [dict(row) for row in rows]


def latest_for_runs(engine: Engine, run_ids: List[int], scope: AccessScope, *,
                    include_previous_shipment=False) -> Dict[int, Dict[str, Any]]:
    """给 FBA 补货入库的记录挂发票状态用:一个 run 取最新的一条。`scope` 和那边看货件用的是同一个。"""
    if not run_ids:
        return {}
    shipment_match = "" if include_previous_shipment else (
        " AND JSON_CONTAINS(shipment.shipment_confirmation_ids, JSON_QUOTE(fba_invoice_run.fba_code))"
    )
    with engine.begin() as conn:
        rows = conn.execute(
            
            text(
                f"SELECT {_SELECT_COLUMNS} FROM {TABLE}"
                f" WHERE run_id IN :ids AND {scope.where()}"
                " AND EXISTS (SELECT 1 FROM fba_shipment_run shipment"
                " WHERE shipment.id=fba_invoice_run.run_id"
                " AND (shipment.serial_number IS NULL OR shipment.serial_number=fba_invoice_run.serial_number)"
                f"{shipment_match}"
                " AND (shipment.invoice_vendor IS NULL OR shipment.invoice_vendor='' OR shipment.invoice_vendor=fba_invoice_run.vendor))"
                " ORDER BY run_id, updated_at DESC, id DESC"
            ).bindparams(bindparam("ids", expanding=True)),
            {"ids": list(run_ids), **scope.params()},
        ).mappings().all()
    latest: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        latest.setdefault(row["run_id"], dict(row))
    return latest


def running_count(engine: Engine, owner_feishu_uid: str) -> int:
    with engine.begin() as conn:
        return int(
            conn.execute(
                text(
                    f"SELECT COUNT(*) FROM {TABLE}"
                    " WHERE owner_feishu_uid = :uid AND status IN (:queued, :running)"
                ),
                {"uid": owner_feishu_uid, "queued": QUEUED, "running": RUNNING},
            ).scalar()
            or 0
        )


def reap_stale(engine: Engine, *, older_than_minutes: int = STALE_AFTER_MINUTES) -> int:
    """把超时没动静的发票释放成 FAILED —— 只释放,不自动重试(重试由运营点)。

    ★ 与 FBA 那边不同的是:这里可以放心让运营直接重来,发票没有「Amazon 可能已经收下了」这种风险。
    ★ 不 bump attempt_count:让僵尸最后一次写还能落地(它写不进去也无妨,状态已经是 FAILED)。
    """
    from fba_automation.guard import schema_available
    automatic = (
        f" AND NOT EXISTS (SELECT 1 FROM fba_automation_job j WHERE j.lock_active = 1"
        f" AND (j.invoice_id = {TABLE}.id OR j.run_id = {TABLE}.run_id))"
        if schema_available(engine) else ""
    )
    from .online_settings import enabled, require_schema
    if enabled():
        require_schema(engine)
    from .material_requests import available
    if available(engine):
        
        automatic += (" AND NOT EXISTS (SELECT 1 FROM fba_invoice_material_request mr "
                      "WHERE mr.invoice_id=fba_invoice_run.id AND mr.auto_job_id IS NULL "
                      "AND mr.resume_attempt=fba_invoice_run.attempt_count "
                      "AND mr.status IN ('QUEUED','DISPATCHED'))")
    with engine.begin() as conn:
        result = conn.execute(
            text(
                f"UPDATE {TABLE} SET status = :failed, step = NULL,"
                "  error_message = :msg, updated_at = NOW(6), completed_at = NOW(6)"
                " WHERE status IN (:queued, :running)"
                "   AND updated_at < NOW(6) - INTERVAL :mins MINUTE" + automatic
            ),
            {
                "failed": FAILED, "queued": QUEUED, "running": RUNNING,
                "mins": int(older_than_minutes),
                "msg": "生成超时,没有产出发票。可以直接点重试。",
            },
        )
    return int(result.rowcount or 0)





def _iso(value: Any) -> Optional[str]:
    return value.isoformat(sep=" ", timespec="seconds") if hasattr(value, "isoformat") else None


def to_json(row: Dict[str, Any]) -> Dict[str, Any]:
    vendor = REGISTRY.get(row.get("vendor") or "")
    return {
        "id": row.get("id"),
        "runId": row.get("run_id"),
        "serialNumber": row.get("serial_number") or None,
        
        "hasApproval": bool((row.get("serial_number") or "").strip()),
        "vendor": row.get("vendor"),
        "vendorDisplay": vendor.display if vendor else row.get("vendor"),
        "shopName": row.get("shop_name"),
        "fbaCode": row.get("fba_code"),
        "department": row.get("department"),
        "country": row.get("country"),
        "status": row.get("status"),
        "step": row.get("step"),
        "attemptCount": row.get("attempt_count"),
        "fileName": (row.get("file_path") or "").rsplit("/", 1)[-1] or None,
        "fileBytes": row.get("file_bytes"),
        "missingImages": row.get("missing_images"),
        "missingHs": row.get("missing_hs"),
        "errorMessage": row.get("error_message"),
        
        
        "commentFailed": row.get("status") == DONE and bool(row.get("error_message")),
        "triggeredBy": row.get("triggered_by"),
        
        "createdByAdmin": row.get("created_by_admin"),
        "createdAt": _iso(row.get("created_at")),
        "updatedAt": _iso(row.get("updated_at")),
        "completedAt": _iso(row.get("completed_at")),
    }
