"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import logging
import os
from datetime import date
from typing import Annotated, Any, Dict, List, Optional
from uuid import uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from auth.dependencies import get_current_active_user
from auth.models import User
from fba_automation.errors import AutomationLocked
from fba_invoice import runs as invoice_store
from fba_invoice import storage as invoice_storage
from listing.db import get_db_engine

from . import addresses as addr
from . import catalog_check
from .invoice_vendor import resolve_invoice_vendor, resolve_approval_transport
from . import runs as store
from .access import AccessScope, owner_for, scope_for
from .approval import (
    ApprovalError,
    ApprovalNotOwned,
    fetch_approval,
    list_my_approvals,
    owner_key,
    resolve_approval,
    store_matches,
)
from .errors import (
    MISSING_PACKAGE_INFO_SENTENCE,
    human_fba_error,
    display_saved_fba_error,
    missing_package_info_sentence,
)
from . import events
from . import confirmation_trace as confirm_trace
from .feishu_comment import (
    FeishuCommentError,
    list_comments_for_run,
    post_label_comment,
    preview_label_comment,
)
from .label_archive import FbaLabelError, resolve_label_path, save_labels
from .plan_parser import FbaPlan, FbaPlanValidationError, FbaRunStatus, FbaTransportUnknown, TransportKind, parse_fba_plan
from .shop_auth import FbaShopAuthError, build_client, fetch_shop_auth
from .workflow import (
    FbaWorkflowError,
    FbaWorkflowRunner,
    proposal_from_json,
    proposal_to_json,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/fba-inbound", tags=["FBA 补货入库"])


_MAX_UPLOAD_BYTES = 10 * 1024 * 1024
_ALLOWED_SUFFIXES = (".xlsx", ".xls")


_MAX_RUNNING = 3


def _write_disabled() -> bool:
    return (os.environ.get("FBA_INBOUND_WRITE_DISABLED") or "").strip() not in ("", "0", "false", "False")


def _assert_can_write() -> None:
    if _write_disabled():
        raise HTTPException(
            403,
            "当前环境禁止对 Amazon 建货件(FBA_INBOUND_WRITE_DISABLED=1)。"
            "开发环境连的是生产店铺授权，点一次就会在 Amazon 上建出真的入仓计划。",
        )


def _uid(user: User) -> str:
    """当前登录用户的记录归属键 —— 记录归属就按它存/查。

    正常是飞书 user_id;`admin` 那个系统账号映射不到人时退回 `portal:<username>`
    (细节见 approval.owner_key)。
    """
    try:
        return owner_key(user)
    except ApprovalError as error:
        raise HTTPException(400, str(error)) from None


def _as_admin(user: User) -> bool:
    """See the collaboration README for environment and data scope."""
    from auth.utils import is_admin

    return is_admin(user)


def _scope(user: User) -> AccessScope:
    """当前用户能看、能操作哪些记录:管理员全部,其他人自己名下的(见 access.py)。"""
    return scope_for(_uid(user), admin=_as_admin(user))


def _read_upload(file: UploadFile) -> bytes:
    name = file.filename or ""
    if not name.lower().endswith(_ALLOWED_SUFFIXES):
        raise HTTPException(400, "请上传 Excel 发货计划表(.xlsx 或 .xls)")
    content = file.file.read()
    if not content:
        raise HTTPException(400, "上传的文件是空的")
    if len(content) > _MAX_UPLOAD_BYTES:
        raise HTTPException(400, "文件太大,发货计划表不应超过 10MB")
    return content


def _parse(content: bytes, filename: str, approval=None, *, saved_transport: Optional[TransportKind] = None) -> FbaPlan:
    try:
        
        
        try:
            return parse_fba_plan(content, filename, minimum_ship_date=date.today(), fallback_transport=saved_transport)
        except FbaTransportUnknown:
            if approval is None:
                raise
            return parse_fba_plan(
                content, filename, minimum_ship_date=date.today(),
                fallback_transport=resolve_approval_transport(approval),
            )
    except FbaPlanValidationError as error:
        raise HTTPException(400, str(error)) from None


def _plan_json(plan: FbaPlan) -> Dict[str, Any]:
    return {
        "shopName": plan.shop_name,
        "serviceOrder": plan.service_order,
        "shipDate": plan.ship_date.isoformat(),
        "sourceShipDate": plan.source_ship_date.isoformat() if plan.source_ship_date else None,
        "logisticsChannel": plan.logistics_channel,
        "transportKind": plan.transport_kind.value,
        "totalActualQuantity": plan.total_actual_quantity,
        "boxCount": plan.box_count,
        "totalWeightKg": round(plan.total_weight_kg, 3),
        "fingerprint": plan.fingerprint,
        "warnings": list(plan.warnings),
        "items": [
            {
                "sku": i.sku,
                "name": i.name,
                "msku": i.msku,
                "fnsku": i.fnsku,
                "plannedQuantity": i.planned_quantity,
                "actualQuantity": i.actual_quantity,
            }
            for i in plan.items
        ],
        "boxes": [
            {
                "number": b.number,
                "lengthCm": b.length_cm,
                "widthCm": b.width_cm,
                "heightCm": b.height_cm,
                "weightKg": b.weight_kg,
                "contents": [{"msku": c.msku, "quantity": c.quantity} for c in b.contents],
            }
            for b in plan.boxes
        ],
    }


def _run_json(row: Dict[str, Any]) -> Dict[str, Any]:
    labels = row.get("label_files") or []
    return {
        "id": row["id"],
        "shopName": row["shop_name"],
        "serviceOrder": row["service_order"],
        "status": row["status"],
        "step": row.get("step"),
        "isAbandoned": (row.get("error_message") or "") == store.ABANDONED_BY_OPERATOR,
        "errorMessage": display_saved_fba_error(row.get("error_message")),
        
        "createdByAdmin": row.get("created_by_admin"),
        "attemptCount": row.get("attempt_count"),
        "inboundPlanId": row.get("inbound_plan_id"),
        "supersededInboundPlanIds": row.get("superseded_inbound_plan_ids") or [],
        "shipmentConfirmationIds": row.get("shipment_confirmation_ids") or [],
        "destinationWarehouseIds": row.get("destination_warehouse_ids") or [],
        "expectedArrivalDate": (
            row["expected_arrival_date"].isoformat() if row.get("expected_arrival_date") else None
        ),
        "shipDate": row["ship_date"].isoformat() if row.get("ship_date") else None,
        "transportKind": row.get("transport_kind"),
        "totalActualQuantity": row.get("total_actual_quantity"),
        "boxCount": row.get("box_count"),
        "serialNumber": row.get("serial_number"),
        
        "invoiceWanted": bool(row.get("invoice_wanted")),
        "invoiceVendor": row.get("invoice_vendor"),
        "hasPlanFile": bool(row.get("plan_file")),
        
        "canReplan": bool(
            row.get("plan_file")
            and row.get("address_source")
            and row.get("address_id") is not None
            and row["status"] == FbaRunStatus.FAILED.value
        ),
        "invoice": None,
        "proposal": row.get("proposal"),
        "labelCount": len(labels),
        "createdAt": row["created_at"].isoformat(sep=" ", timespec="seconds") if row.get("created_at") else None,
        "updatedAt": row["updated_at"].isoformat(sep=" ", timespec="seconds") if row.get("updated_at") else None,
        "completedAt": row["completed_at"].isoformat(sep=" ", timespec="seconds") if row.get("completed_at") else None,
    }


def _attach_invoices(items: List[Dict[str, Any]], scope: AccessScope) -> List[Dict[str, Any]]:
    """给每条 FBA 记录挂上它最新的发票(联动生成的那一份)。查失败不影响记录本身。"""
    ids = [int(item["id"]) for item in items]
    try:
        latest = invoice_store.latest_for_runs(get_db_engine(), ids, scope) if ids else {}
    except Exception:  # noqa: BLE001
        log.warning("FBA 记录挂发票状态失败(不影响列表)", exc_info=True)
        latest = {}
    for item in items:
        row = latest.get(int(item["id"]))
        item["invoice"] = invoice_store.to_json(row) if row else None
    from fba_automation.guard import attach_summaries
    return attach_summaries(get_db_engine(), items)


def _reap_quietly() -> None:
    """顺手回收卡死的任务。照 `listing/copy_gen_router.py:109` 的做法,不挂 APScheduler ——
    web 进程(`PORTAL_PROCESS_ROLE=web`)本来就不注册定时任务。

    ★ 不接这一下,`reap_stale()` 就是一段永远不会被调用的死代码:一票货规划到一半后端重启,
      它会永远停在「规划中」,而防重复的闸看到「正在跑」就不让重来 —— 这票货从此谁也发不了。
    ★ 判据全用库端 `NOW(6)`,所以从哪个进程调都安全,不受本机时钟影响。
    ★ 回收失败绝不能把端点带崩:它只是顺手做的清理,不是本次请求的目的。
    """
    try:
        reaped = store.reap_stale(get_db_engine())
        if reaped:
            log.info("FBA 回收了 %s 条卡死的任务", reaped)
    except Exception:  # noqa: BLE001
        log.warning("FBA 僵尸回收失败(不影响本次请求)", exc_info=True)


def _load_visible(run_id: int, scope: AccessScope) -> Dict[str, Any]:
    row = store.get_visible(get_db_engine(), run_id, scope)
    if row is None:
        
        raise HTTPException(404, "找不到这条 FBA 补货入库记录")
    return row





@router.post("/preview")
async def preview(
    serialNumber: str = Form(""),
    file: UploadFile = File(..., description="发货计划表 Excel"),
    current_user: User = Depends(get_current_active_user),
):
    """解析发货计划表,并告诉运营这票货现在是什么处境。

    ★ **解析计划并在服务商缺失时只读审批评论，不碰 Amazon。** 发货地址由前端单独调 `GET /addresses` 取。
      两件事合在一起过(我第一版就是),解析结果(本地、毫秒级)会被 Amazon 的
      `listInboundPlans` 拖着一起等好几秒 —— 运营点完「读取并预览」要盯着空白页。
      原实现也是分开的:先 render 预览,再 `loadAddresses()`,地址区自己显示
      「正在读取发货地址…」。

    ★ 原实现这个端点是**无鉴权**的(fba.py:121 没挂依赖)。门户版必须登录 ——
      否则任何人都能往服务器上传文件并触发解析。
    """
    scope = _scope(current_user)
    content = _read_upload(file)
    approval = None
    if serialNumber.strip():
        try:
            approval = resolve_approval(
                get_db_engine(), serialNumber.strip(), current_user.username,
                as_admin=_as_admin(current_user),
            )
        except ApprovalNotOwned as error:
            raise HTTPException(403, str(error)) from None
        except ApprovalError as error:
            raise HTTPException(400, str(error)) from None
    plan = _parse(content, file.filename or "发货计划表.xlsx", approval)
    existing = store.find_visible_by_fingerprint(get_db_engine(), plan.fingerprint, scope)

    return {
        "plan": _plan_json(plan),
        "existingRun": _attach_invoices([_run_json(existing)], scope)[0] if existing else None,
        
        "guessedInvoiceVendor": resolve_invoice_vendor(content, file.filename or "", approval),
    }


@router.post("/catalog-check")
async def check_catalog(
    serialNumber: str = Form(""),
    file: UploadFile = File(..., description="发货计划表 Excel"),
    current_user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    _uid(current_user)
    approval = None
    if serialNumber.strip():
        try:
            approval = resolve_approval(get_db_engine(), serialNumber.strip(), current_user.username,
                                        as_admin=_as_admin(current_user))
        except ApprovalNotOwned as error:
            raise HTTPException(403, str(error)) from None
        except ApprovalError as error:
            raise HTTPException(400, str(error)) from None
    plan = _parse(_read_upload(file), file.filename or "发货计划表.xlsx", approval)
    try:
        auth = fetch_shop_auth(get_db_engine(), plan.shop_name)
    except FbaShopAuthError as error:
        raise HTTPException(400, str(error)) from None
    result = catalog_check.check_package_dimensions(
        refresh_token=auth["refresh_token"],
        marketplace_id=auth["marketplace_id"],
        seller_id=auth["seller_id"],
        region=auth.get("region"),
        items=plan.items,
    )
    return {"shopName": plan.shop_name, "skuCount": len(plan.items), **result}





def _short_what(issue: Dict[str, Any]) -> str:
    """「缺尺寸和重量」/「缺尺寸」/「缺重量」里的那个词。"""
    parts = [
        name
        for flag, name in ((issue.get("missingDimensions"), "尺寸"), (issue.get("missingWeight"), "重量"))
        if flag
    ]
    return "和".join(parts) or str(issue.get("what") or "")


def _name_missing_package_skus(plan: FbaPlan, message: str) -> str:
    """See the collaboration README for environment and data scope."""
    if not MISSING_PACKAGE_INFO_SENTENCE.search(message):
        return message
    try:
        auth = fetch_shop_auth(get_db_engine(), plan.shop_name)
        result = catalog_check.check_package_dimensions(
            refresh_token=auth["refresh_token"],
            marketplace_id=auth["marketplace_id"],
            seller_id=auth["seller_id"],
            region=auth.get("region"),
            items=plan.items,
        )
    except Exception:  # noqa: BLE001
        log.warning("查缺包装尺寸的 SKU 失败(不影响报错本身)", exc_info=True)
        return message
    issues = result.get("issues") or []
    if not result.get("checked") or not issues:
        return message
    
    kinds = {_short_what(i) for i in issues}
    same = len(kinds) == 1
    
    shown = issues[:10]
    named = "；".join(
        f"{i['msku']}（{i['asin']}）" if same else f"{i['msku']}（{i['asin']}，缺{_short_what(i)}）"
        for i in shown
    )
    if len(issues) > len(shown):
        named += f"，另有 {len(issues) - len(shown)} 个"
    sentence = missing_package_info_sentence(
        kinds.pop() if same else "尺寸 / 重量", count=len(issues), named=named
    )
    return MISSING_PACKAGE_INFO_SENTENCE.sub(lambda _m: sentence, message, count=1)


def _plan_in_background(run_id: int, attempt: int, plan: FbaPlan, source_address: Dict[str, Any]) -> None:
    """后台跑规划。**只到「待确认」为止,不确认任何收费项。**"""
    engine = get_db_engine()
    proposal = None
    try:
        client, _auth = build_client(engine, plan.shop_name)
        marketplace = _auth["marketplace_id"]
        runner = FbaWorkflowRunner(
            client,
            on_progress=lambda step: store.heartbeat(engine, run_id, step, attempt=attempt),
        )
        proposal = runner.plan(
            plan,
            marketplace_id=marketplace,
            source_address=source_address,
            created_on=date.today(),
        )
        saved = store.update(
            engine,
            run_id,
            attempt=attempt,
            status=FbaRunStatus.AWAITING_CONFIRMATION.value,
            inbound_plan_id=proposal.inbound_plan_id,
            placement_option_id=proposal.placement_option_id,
            expected_arrival_date=proposal.expected_arrival_date,
            destination_warehouse_ids=[
                s.destination_warehouse for s in proposal.shipments if s.destination_warehouse
            ],
            proposal=proposal_to_json(proposal),
            seller_id=_auth.get("seller_id"),
            marketplace_id=marketplace,
            error_message=None,
            step="等待人工确认",
        )
        if not saved:
            log.warning(
                "FBA 规划结果写入被 attempt 围栏拦下 run_id=%s plan_id=%s",
                run_id, proposal.inbound_plan_id,
            )
            return
        
        from sqlalchemy import text as _text
        with engine.connect() as conn:
            current_status = conn.execute(_text(
                f"SELECT status FROM {store.TABLE} WHERE id=:id AND attempt_count=:attempt"
            ), {"id": run_id, "attempt": attempt}).scalar_one_or_none()
        if current_status != FbaRunStatus.AWAITING_CONFIRMATION.value:
            log.info("FBA 迟到规划结果已保存，未进入待确认 run_id=%s status=%s", run_id, current_status)
            return
        events.record(engine, run_id, "规划完成,等待人工确认。到这里还没有产生任何费用。", "done")
    except Exception as error:  # noqa: BLE001
        log.exception(
            "FBA 规划失败 run_id=%s plan_id=%s",
            run_id, proposal.inbound_plan_id if proposal else getattr(error, "inbound_plan_id", None),
        )
        if proposal is not None:
            message = (
                f"Amazon 入仓计划 {proposal.inbound_plan_id} 已生成完整方案,"
                "但系统保存失败。请勿重新规划,联系技术人员恢复这条计划。"
            )
        else:
            message = _name_missing_package_skus(plan, human_fba_error(error))
        events.record(engine, run_id, message, "error")
        failure = {
            "status": FbaRunStatus.FAILED.value,
            "inbound_plan_id": proposal.inbound_plan_id if proposal else getattr(error, "inbound_plan_id", None),
            "error_message": message,
            "step": None,
        }
        if proposal is not None:
            failure["proposal"] = proposal_to_json(proposal)
        store.update(
            engine,
            run_id,
            attempt=attempt,
            **failure,
        )


class CreateRunResponse(BaseModel):
    runId: int
    status: str
    abandonedInboundPlanId: Optional[str] = None
    note: str


@router.post("/runs", response_model=CreateRunResponse)
async def create_run(
    background: BackgroundTasks,
    file: UploadFile = File(..., description="发货计划表 Excel"),
    addressSource: str = Form(..., description="发货地址来源:amazon / lingxing / manual"),
    addressId: int = Form(..., description="发货地址 id"),
    serialNumber: str = Form(..., description="飞书发货审批单号,必填;普通员工必须是自己发起的,管理员不限"),
    generateInvoice: bool = Form(True, description="同时生成服务商发票(箱标评论发出后自动排队)"),
    invoiceVendor: str = Form("", description="发票服务商 key;自动来源均无法识别时的人工兜底"),
    current_user: User = Depends(get_current_active_user),
):
    """占住这票货,后台开始规划。**这一步不花钱**。"""
    _assert_can_write()
    uid = _uid(current_user)
    content = _read_upload(file)
    engine = get_db_engine()

    
    _reap_quietly()

    
    
    
    
    serial = (serialNumber or "").strip()
    if not serial:
        raise HTTPException(
            400,
            "请填写飞书审批编号。每票货的箱标都要发到对应审批,所以这里必填;"
            "没有编号就先去飞书把它找出来,再往下走。",
        )
    try:
        approval = resolve_approval(
            engine, serial, current_user.username, as_admin=_as_admin(current_user)
        )
    except ApprovalNotOwned as error:
        raise HTTPException(403, str(error)) from None
    except ApprovalError as error:
        raise HTTPException(400, str(error)) from None
    plan = _parse(content, file.filename or "发货计划表.xlsx", approval)
    if not store_matches(approval, plan.shop_name):
        
        log.warning(
            "FBA 审批店铺与发货计划不一致 approval=%s(%s) plan=%s",
            approval.serial_number, approval.delivery_store, plan.shop_name,
        )

    
    
    
    
    invoice_vendor: Optional[str] = None
    plan_file: Optional[str] = None
    if generateInvoice:
        invoice_vendor = (
            resolve_invoice_vendor(content, file.filename or "", approval)
            or (invoiceVendor or "").strip()
            or None
        )
        if not invoice_vendor:
            raise HTTPException(400, "表格、文件名和审批均未能确定服务商，请手动选择服务商。")
    try:
        plan_file = invoice_storage.save_plan(content, file.filename or "发货计划表.xlsx", key=f"{serial}-fba")
    except Exception:  # noqa: BLE001
        log.warning("FBA:发货计划表原件落盘失败,发票与重新规划都得重传同一份表", exc_info=True)

    try:
        client, _auth = build_client(engine, plan.shop_name)
    except FbaShopAuthError as error:
        raise HTTPException(400, str(error)) from None

    try:
        address = addr.resolve(engine, plan.shop_name, addressSource, addressId, client=client)
    except addr.FbaAddressError as error:
        raise HTTPException(400, str(error)) from None

    
    
    owner_uid, owner_username, created_by_admin = owner_for(
        approval, uid, current_user.username, admin=_as_admin(current_user)
    )
    try:
        run_id, abandoned = store.claim(
            engine, plan,
            running_limit=_MAX_RUNNING,
            owner_feishu_uid=owner_uid,
            owner_username=owner_username,
            created_by_admin=created_by_admin,
            serial_number=serial,
            invoice_wanted=bool(generateInvoice),
            invoice_vendor=invoice_vendor,
            plan_file=plan_file,
            address_source=addressSource,
            address_id=addressId,
        )
    except store.FbaCapacityExceeded as error:
        raise HTTPException(429, str(error)) from None
    except store.FbaDuplicateShipment as error:
        raise HTTPException(409, str(error)) from None
    except store.FbaShipmentInProgress as error:
        raise HTTPException(409, str(error)) from None

    row = store.get_visible(engine, run_id, _scope(current_user))
    attempt = int(row["attempt_count"]) if row else 1
    events.record(engine, run_id, f"已提交,开始向 Amazon 规划货件(第 {attempt} 次)")
    background.add_task(_plan_in_background, run_id, attempt, plan, address.amazon_address)

    note = "已在后台开始规划,轮询 /api/fba-inbound/runs/{id} 看进度。规划不产生费用,可以放弃。"
    if abandoned:
        note += f" 上次尝试在 Amazon 上留下了入仓计划 {abandoned},它不占库存,一般不用处理。"
    return CreateRunResponse(
        runId=run_id, status=FbaRunStatus.PLANNING.value,
        abandonedInboundPlanId=abandoned, note=note,
    )





@router.get("/runs")
async def list_runs(
    limit: int = Query(20, ge=1, le=200),
    current_user: User = Depends(get_current_active_user),
):
    """FBA 补货入库记录:管理员看全部,其他人看自己名下的(含管理员代建的)。过滤写在 SQL 的 WHERE 里。"""
    scope = _scope(current_user)
    _reap_quietly()  
    rows = store.list_visible(get_db_engine(), scope, limit=limit)
    return {"items": _attach_invoices([_run_json(r) for r in rows], scope)}


@router.get("/history")
async def history(
    page: int = Query(1, ge=1),
    pageSize: int = Query(10, ge=1, le=100),
    keyword: str = Query("", max_length=100),
    current_user: User = Depends(get_current_active_user),
):
    from fba_inbound.history import list_history
    scope = _scope(current_user)
    result = list_history(get_db_engine(), scope, table=store.TABLE,
                          columns=store._SELECT_COLUMNS, page=page,
                          page_size=pageSize, keyword=keyword)
    result["items"] = _attach_invoices([_run_json(store._row_to_dict(r)) for r in result["items"]], scope)
    return result


@router.get("/runs/{run_id}")
async def get_run(run_id: int, current_user: User = Depends(get_current_active_user)):
    """单条详情 —— 前端就靠轮询它看进度。"""
    scope = _scope(current_user)
    row = _load_visible(run_id, scope)
    if row["status"] == FbaRunStatus.CONFIRMING.value and row.get("step") == store.CONFIRMATION_QUEUED:
        if await run_in_threadpool(
            store.restore_unstarted_confirmation, get_db_engine(), run_id, row["attempt_count"],
            older_than_minutes=store.CONFIRMATION_QUEUE_TIMEOUT_MINUTES,
        ):
            row = _load_visible(run_id, scope)
    data = _attach_invoices([_run_json(row)], scope)[0]
    
    data["events"] = events.list_events(get_db_engine(), run_id)
    return data





def _confirm_in_background(run_id: int, attempt: int, shop_name: str, proposal_json: Any,
                           request_id: Optional[str] = None) -> None:
    with confirm_trace.context(run_id, attempt, request_id):
        confirm_trace.record("worker_entered")
        _execute_confirmation(run_id, attempt, shop_name, proposal_json)


def _execute_confirmation(run_id: int, attempt: int, shop_name: str, proposal_json: Any) -> None:
    engine = get_db_engine()
    
    if not store.update(engine, run_id, attempt=attempt,
                        expected_status=FbaRunStatus.CONFIRMING.value,
                        expected_step=store.CONFIRMATION_QUEUED,
                        step=store.CONFIRMATION_STARTING):
        confirm_trace.record("worker_skipped")
        return
    confirm_trace.record("worker_claimed")
    events.record(engine, run_id, "确认任务已启动，正在准备 Amazon 请求。")
    proposal = proposal_from_json(proposal_json)
    if proposal is None:
        store.update(engine, run_id, attempt=attempt,
                     status=FbaRunStatus.FAILED.value,
                     error_message="保存的 Amazon 方案已损坏,无法确认。请放弃后重新规划。")
        events.record(engine, run_id, "保存的 Amazon 方案已损坏,无法确认。请放弃后重新规划。", "error")
        return
    result = None
    confirmation_started = False
    files = None
    try:
        confirm_trace.record("client_build_started", shop=shop_name, plan_id=proposal.inbound_plan_id)
        client, _auth = build_client(engine, shop_name)
        confirm_trace.record("client_ready")
        runner = FbaWorkflowRunner(
            client,
            on_progress=lambda step: store.heartbeat(engine, run_id, step, attempt=attempt),
        )
        confirmation_started = True
        result = runner.confirm(proposal)
        confirm_trace.record("amazon_completed", shipment_ids=list(result.shipment_confirmation_ids))
        
        if not store.update(
            engine, run_id, attempt=attempt,
            shipment_confirmation_ids=list(result.shipment_confirmation_ids),
            destination_warehouse_ids=list(result.destination_warehouse_ids),
            step="正在保存箱标",
        ):
            confirm_trace.record("result_fenced", shipment_ids=list(result.shipment_confirmation_ids))
            return
        events.record(engine, run_id, f"货件已创建:{'、'.join(result.shipment_confirmation_ids) or '—'}", "done")
        try:
            files = save_labels(result.label_downloads, run_id=run_id)
        except FbaLabelError as error:
            log.warning("FBA 箱标保存失败 run_id=%s: %s", run_id, error)
            files = []
            label_note = f"货件已创建成功,但箱标保存失败：{error}"
            events.record(engine, run_id, label_note, "warn")
        else:
            label_note = None
            events.record(engine, run_id, f"箱标已保存({len(files)} 个)")
        saved = store.update(
            engine, run_id, attempt=attempt,
            status=FbaRunStatus.COMPLETED.value,
            shipment_confirmation_ids=list(result.shipment_confirmation_ids),
            destination_warehouse_ids=list(result.destination_warehouse_ids),
            label_files=files,
            expected_arrival_date=result.expected_arrival_date,
            error_message=label_note,
            step=None,
            completed_at=None,
        )
        with engine.begin() as conn:
            from sqlalchemy import text as _t
            conn.execute(_t(f"UPDATE {store.TABLE} SET completed_at = NOW(6) WHERE id = :i AND attempt_count = :attempt"),
                         {"i": run_id, "attempt": attempt})
        confirm_trace.record("result_saved" if saved else "result_fenced",
                             shipment_ids=list(result.shipment_confirmation_ids))
    except Exception as error:  # noqa: BLE001
        confirm_trace.record("execution_failed", error=error, confirmation_entered=confirmation_started)
        log.exception("FBA 确认失败 run_id=%s", run_id)
        confirmed = (result.shipment_confirmation_ids if result is not None
                     else getattr(error, "shipment_confirmation_ids", ())) or ()
        message = human_fba_error(error)
        if confirmed:
            
            
            message = (
                "确认过程中出错,但 Amazon 上**已经创建了货件**："
                + "、".join(confirmed)
                + "。请先到 Seller Central 核对这些货件,不要直接重新规划。原因："
                + message
            )
        elif confirmation_started:
            message = f"Amazon 入仓计划 {proposal.inbound_plan_id} 确认结果待核实，请勿重新规划，联系技术人员恢复。原因：" + message
        recovery = dict(
            status=FbaRunStatus.COMPLETED.value if result is not None else FbaRunStatus.FAILED.value,
            inbound_plan_id=getattr(error, "inbound_plan_id", None) or proposal.inbound_plan_id,
            error_message=message,
            step=store.CONFIRMATION_REVIEW if confirmation_started else None,
        )
        if confirmed:
            recovery["shipment_confirmation_ids"] = list(confirmed)
        if result is not None:
            recovery["destination_warehouse_ids"] = list(result.destination_warehouse_ids)
            recovery["expected_arrival_date"] = result.expected_arrival_date
        if files is not None:
            recovery["label_files"] = files
        try:
            saved = store.update(engine, run_id, attempt=attempt, **recovery)
        except Exception:
            
            log.exception("FBA 确认结果保存失败 run_id=%s plan=%s shipments=%s",
                          run_id, proposal.inbound_plan_id, confirmed)
        else:
            confirm_trace.record("failure_saved" if saved else "failure_fenced",
                                 requires_review=confirmation_started)
        events.record(engine, run_id, message, "error")


@router.post("/runs/{run_id}/confirm")
async def confirm_run(
    run_id: int,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_active_user),
    expectedAttempt: Annotated[Optional[int], Query(ge=1)] = None,
):
    """确认提交 —— ⚠️ **这一步真的花钱,而且没有撤销键**。"""
    
    with confirm_trace.context(run_id, None, uuid4().hex):
        confirm_trace.record("request_received")
        return await run_in_threadpool(_submit_confirmation, run_id, background, current_user, expectedAttempt)


def _check_proposal_attempt(row, expected_attempt: Optional[int]):
    
    if row["attempt_count"] != (expected_attempt if expected_attempt is not None else 1):
        raise HTTPException(409, "这票货的方案已更新，请刷新原记录，核对最新目的仓和费用后再操作。")


def _submit_confirmation(run_id: int, background: BackgroundTasks, current_user: User, expected_attempt: Optional[int]):
    
    
    row = _load_visible(run_id, _scope(current_user))
    _assert_can_write()
    _check_proposal_attempt(row, expected_attempt)
    if row["status"] != FbaRunStatus.AWAITING_CONFIRMATION.value:
        raise HTTPException(
            409,
            f"这票货当前状态是 {row['status']},只有「待确认」的方案才能确认。",
        )
    engine = get_db_engine()
    confirm_trace.record("admission_started", run_attempt=row["attempt_count"],
                         plan_id=row.get("inbound_plan_id"), serial_number=row.get("serial_number"))
    
    try:
        changed = store.update(
            engine, run_id, attempt=row["attempt_count"], running_limit=_MAX_RUNNING,
            expected_status=FbaRunStatus.AWAITING_CONFIRMATION.value,
            status=FbaRunStatus.CONFIRMING.value, step=store.CONFIRMATION_QUEUED,
            error_message=None,
        )
    except store.FbaCapacityExceeded as error:
        confirm_trace.record("admission_busy", error=error)
        raise HTTPException(429, str(error)) from None
    except (store.FbaShipmentInProgress, AutomationLocked) as error:
        confirm_trace.record("admission_conflict", error=error)
        raise HTTPException(409, str(error)) from None
    except Exception as error:
        
        confirm_trace.record("admission_failed", error=error)
        raise HTTPException(503, "确认请求未正常完成，请刷新原记录查看状态。无需重新规划。") from None
    if not changed:
        raise HTTPException(409, "这票货刚刚被别的操作改变了状态,请刷新后重试。")
    confirm_trace.record("admission_committed")
    try:
        background.add_task(
            _confirm_in_background, run_id, int(row["attempt_count"]),
            row["shop_name"], row.get("proposal"), confirm_trace.request_id(),
        )
    except Exception as error:
        confirm_trace.record("dispatch_failed", error=error)
        store.restore_unstarted_confirmation(engine, run_id, row["attempt_count"])
        raise HTTPException(503, store.CONFIRMATION_NOT_STARTED) from None
    confirm_trace.record("dispatched")
    return {"ok": True, "runId": run_id, "status": FbaRunStatus.CONFIRMING.value,
            "note": "已提交确认任务，轮询详情看进度。确认会产生真实货件与费用。"}


@router.post("/runs/{run_id}/abandon")
async def abandon_run(run_id: int, current_user: User = Depends(get_current_active_user),
                      expectedAttempt: Annotated[Optional[int], Query(ge=1)] = None):
    """放弃这个方案,好让这份计划可以重新规划。"""
    scope = _scope(current_user)
    row = _load_visible(run_id, scope)
    _check_proposal_attempt(row, expectedAttempt)
    if not store.abandon(get_db_engine(), run_id, scope, attempt=row["attempt_count"]):
        raise HTTPException(409, "原方案已变化，请刷新原记录查看最新状态。")
    events.record(get_db_engine(), run_id, "操作人放弃了这个方案,可以重新上传发货计划。", "warn")
    return {"ok": True, "runId": run_id, "note": store.ABANDONED_BY_OPERATOR}


@router.post("/runs/{run_id}/replan")
async def replan_run(
    run_id: int,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    _assert_can_write()
    uid = _uid(current_user)
    row = _load_visible(run_id, _scope(current_user))
    engine = get_db_engine()

    if row["status"] != FbaRunStatus.FAILED.value:
        raise HTTPException(
            409,
            f"这票货当前状态是 {row['status']},只有失败或已放弃的才能重新规划。",
        )
    plan_file = row.get("plan_file")
    address_source = row.get("address_source")
    address_id = row.get("address_id")
    if not plan_file or not address_source or address_id is None:
        raise HTTPException(
            400,
            "这票货没留下发货计划表原件或发货地址,没法原样重来 —— 请重新上传发货计划。",
        )
    try:
        content = invoice_storage.resolve_plan(plan_file).read_bytes()
    except Exception as error:  # noqa: BLE001
        log.warning("FBA 重新规划:计划表原件读不到 run_id=%s: %s", run_id, error)
        raise HTTPException(400, "上次那份发货计划表原件已经不在了,请重新上传。") from None
    try:
        saved_transport = TransportKind(row.get("transport_kind"))
    except ValueError:
        saved_transport = None
    plan = _parse(content, str(plan_file).replace("\\", "/").rsplit("/", 1)[-1], saved_transport=saved_transport)
    if plan.fingerprint != row["plan_fingerprint"]:
        raise HTTPException(409, "保存的打包表与原货件计划不一致，请重新上传正确的原件并预览。")

    _reap_quietly()
    try:
        client, _auth = build_client(engine, plan.shop_name)
        address = addr.resolve(engine, plan.shop_name, address_source, int(address_id), client=client)
    except FbaShopAuthError as error:
        raise HTTPException(400, str(error)) from None
    except addr.FbaAddressError as error:
        
        raise HTTPException(400, f"上次那个发货地址现在取不到了（{error}）,请重新上传发货计划并选地址。") from None

    try:
        owner_uid = row.get("owner_feishu_uid") or uid
        new_run_id, abandoned = store.claim(
            engine, plan,
            running_limit=_MAX_RUNNING,
            
            owner_feishu_uid=owner_uid,
            owner_username=row.get("owner_username") if owner_uid != uid else current_user.username,
            created_by_admin=(
                current_user.username if _as_admin(current_user) and owner_uid != uid else None
            ),
            serial_number=row.get("serial_number"),
            invoice_wanted=bool(row.get("invoice_wanted")),
            invoice_vendor=row.get("invoice_vendor"),
            plan_file=plan_file,
            address_source=address_source,
            address_id=int(address_id),
        )
    except store.FbaCapacityExceeded as error:
        raise HTTPException(429, str(error)) from None
    except (store.FbaDuplicateShipment, store.FbaShipmentInProgress) as error:
        raise HTTPException(409, str(error)) from None

    fresh = store.get_visible(engine, new_run_id, _scope(current_user))
    attempt = int(fresh["attempt_count"]) if fresh else 1
    events.record(engine, new_run_id, f"重新规划(第 {attempt} 次):同一份计划表、同一个发货地址")
    background.add_task(_plan_in_background, new_run_id, attempt, plan, address.amazon_address)
    note = "已重新开始规划,这一步不产生费用。Amazon 可能给出和上次不同的收货仓。"
    if abandoned:
        note += f" 上次尝试在 Amazon 上留下了入仓计划 {abandoned},它不占库存,一般不用处理。"
    return {
        "ok": True,
        "runId": new_run_id,
        "status": FbaRunStatus.PLANNING.value,
        "abandonedInboundPlanId": abandoned,
        "note": note,
    }





@router.get("/runs/{run_id}/labels/{index}")
async def download_label(
    run_id: int, index: int, current_user: User = Depends(get_current_active_user)
):
    """下载箱标 PDF。

    ★ 走这个端点而不是 `/static`:那个挂载**不需要登录**,而箱标上有货件号、
      目的仓和发货地址。这里先验归属再吐文件。
    """
    row = _load_visible(run_id, _scope(current_user))
    files = row.get("label_files") or []
    if index < 0 or index >= len(files):
        raise HTTPException(404, "没有这个箱标文件")
    try:
        path = resolve_label_path(files[index])
    except FbaLabelError as error:
        raise HTTPException(404, str(error)) from None
    return FileResponse(path, media_type="application/pdf", filename=path.name)





@router.get("/approvals")
async def my_approvals(
    limit: int = Query(50, ge=1, le=200),
    onlyLive: bool = Query(False, description="只看进行中的审批"),
    keyword: Optional[str] = Query(None, description="按单号或店铺过滤"),
    current_user: User = Depends(get_current_active_user),
):
    """我发起的发货审批 —— 建单时选审批号用。别人的审批一条都不会返回。"""
    try:
        items = list_my_approvals(
            get_db_engine(), current_user.username,
            limit=limit, only_live=onlyLive, keyword=keyword,
        )
    except ApprovalError as error:
        raise HTTPException(400, str(error)) from None
    return {"items": items}


@router.get("/approvals/{serial_number}")
async def approval_detail(
    serial_number: str, current_user: User = Depends(get_current_active_user)
):
    """看一张审批 —— 必须是本人发起的。"""
    engine = get_db_engine()
    try:
        approval = resolve_approval(
            engine, serial_number, current_user.username, as_admin=_as_admin(current_user)
        )
    except ApprovalNotOwned as error:
        raise HTTPException(403, str(error)) from None
    except ApprovalError as error:
        raise HTTPException(404, str(error)) from None
    return {
        "serialNumber": approval.serial_number,
        "approvalName": approval.approval_name,
        "status": approval.status,
        "isLive": approval.is_live,
        "deliveryStore": approval.delivery_store,
        "deliveryCountry": approval.delivery_country,
        "deliveryDate": approval.delivery_date.isoformat() if approval.delivery_date else None,
        "transportMode": approval.transport_mode,
        "instanceCode": approval.instance_code,
    }





class FeishuCommentIn(BaseModel):
    serialNumber: str = Field(..., description="飞书发货审批单号,必须是你自己发起的")
    allowFinished: bool = Field(
        False, description="审批已结束时仍然发送(默认拒绝,防止贴到早就走完的单子上)"
    )
    invoiceOnly: bool = False
    expectedAttempt: Optional[int] = Field(None, ge=1)


def _comment_json(info: Dict[str, Any]) -> Dict[str, Any]:
    """把内部结构收窄成给前端的字段 —— Approval 对象不往外抛。"""
    approval = info["approval"]
    return {
        "serialNumber": approval.serial_number,
        "approvalStatus": approval.status,
        "approvalIsLive": info["approvalIsLive"],
        "deliveryStore": approval.delivery_store,
        "storeMatches": info["storeMatches"],
        "text": info["text"],
        "attachmentName": info["attachmentName"],
        "pdfBytes": info["pdfBytes"],
        "alreadyPosted": info["alreadyPosted"],
        "postedAt": (
            info["postedAt"].isoformat(sep=" ", timespec="seconds")
            if info.get("postedAt")
            else None
        ),
        "commentId": info.get("commentId"),
        "posted": info.get("posted", False),
        "note": info.get("note"),
    }


@router.post("/runs/{run_id}/feishu-comment/preview")
async def preview_feishu_comment(
    run_id: int,
    body: FeishuCommentIn,
    current_user: User = Depends(get_current_active_user),
):
    """看看会往审批里发什么 —— 不真发。归属、状态、附件都在这一步校验完。"""
    run = _load_visible(run_id, _scope(current_user))
    try:
        info = preview_label_comment(
            get_db_engine(), run, body.serialNumber, current_user.username,
            as_admin=_as_admin(current_user),
        )
    except ApprovalNotOwned as error:
        raise HTTPException(403, str(error)) from None
    except (ApprovalError, FeishuCommentError, FbaLabelError) as error:
        raise HTTPException(400, str(error)) from None
    return _comment_json(info)


@router.post("/runs/{run_id}/feishu-comment")
async def send_feishu_comment(
    run_id: int,
    body: FeishuCommentIn,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_active_user),
):
    """把箱标贴到飞书发货审批里。

    ★ 只能贴到**自己发起**的审批上 —— 每次都重查一遍发起人,不信任前端传的单号。
    ★ 同一份箱标不会贴两次:飞书评论 API 没有幂等键,防重靠
      `fba_feishu_comment` 的 `(instance_code, pdf_sha256)` 唯一约束。
    """
    run = _load_visible(run_id, _scope(current_user))
    if body.expectedAttempt is not None and run["attempt_count"] != body.expectedAttempt:
        raise HTTPException(409, "货件已重新规划，请刷新并核对最新货件号。")
    if body.invoiceOnly and (not run.get("invoice_wanted") or body.serialNumber != run.get("serial_number")):
        raise HTTPException(409, "请从已勾选服务商发票的原货件和审批补生成。")
    try:
        info = post_label_comment(
            get_db_engine(), run, body.serialNumber, current_user.username,
            allow_finished=body.allowFinished, as_admin=_as_admin(current_user),
            existing_only=body.invoiceOnly,
        )
    except AutomationLocked as error:
        raise HTTPException(409, str(error)) from None
    except ApprovalNotOwned as error:
        raise HTTPException(403, str(error)) from None
    except (ApprovalError, FeishuCommentError, FbaLabelError) as error:
        raise HTTPException(400, str(error)) from None

    
    
    from fba_invoice.linkage import InvoiceLinkageFeedback, enqueue_after_label_comment

    invoice_row = None
    feedback: InvoiceLinkageFeedback = {}
    if info.get("posted"):
        events.record(get_db_engine(), run_id, f"箱标已发到飞书审批 {info['approval'].serial_number}", "done")
    if info.get("posted") or info.get("alreadyPosted"):
        invoice_row = enqueue_after_label_comment(
            get_db_engine(), run, info["approval"], background, feedback=feedback,
            created_by_admin=(
                current_user.username
                if _as_admin(current_user) and run.get("owner_feishu_uid") != _uid(current_user)
                else None
            ),
        )
    result = _comment_json(info)
    if feedback.get("retryReason") == "PREVIOUS_SHIPMENT_INVOICE_BUSY":
        code = feedback.get("previousFbaCode") or ""
        result["invoiceNote"] = f"旧货件 {code} 的发票还在生成，完成后点击「补生成发票」。"
    result["invoice"] = invoice_store.to_json(invoice_row) if invoice_row else None
    if result["invoice"] and result["invoice"].get("status") in ("QUEUED", "RUNNING"):
        events.record(
            get_db_engine(), run_id,
            f"服务商发票已排队({result['invoice'].get('vendorDisplay') or ''}),做完会贴回同一张审批", "done",
        )
    return result


@router.get("/runs/{run_id}/feishu-comment")
async def run_feishu_comments(
    run_id: int, current_user: User = Depends(get_current_active_user), currentOnly: bool = False,
):
    """默认保留历史；门户判断「已发送」时只查当前审批和本轮箱标。"""
    run = _load_visible(run_id, _scope(current_user))
    return {"items": await run_in_threadpool(
        list_comments_for_run, get_db_engine(), run_id, current_run=run if currentOnly else None,
    )}





class ManualAddressIn(BaseModel):
    shopName: str = Field(..., max_length=255)
    aliasName: str = Field(..., max_length=100)
    senderName: str = Field(..., max_length=255)
    countryCode: str = Field(..., min_length=2, max_length=2)
    province: str = Field("", max_length=100)
    city: str = Field(..., max_length=100)
    region: str = Field("", max_length=100)
    streetDetail1: str = Field(..., max_length=500)
    streetDetail2: str = Field("", max_length=500)
    zipCode: str = Field(..., max_length=32)
    phone: str = Field(..., max_length=64)
    isDefault: bool = False


@router.get("/addresses")
async def list_addresses(
    shopName: str = Query(..., description="店铺名,例 DEMO-A3D7-UK"),
    refresh: bool = Query(False, description="跳过缓存,直接去 Amazon 重拉"),
    _: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    engine = get_db_engine()
    client = None
    seller_id = None
    warnings: List[str] = []
    try:
        client, auth = build_client(engine, shopName)
        seller_id = auth.get("seller_id")
    except FbaShopAuthError as error:
        warnings.append(str(error))
    found, warns, meta = addr.list_for_shop(
        engine, shopName, client=client, seller_id=seller_id, force_refresh=refresh
    )
    refreshed = meta.get("refreshedAt")
    return {
        "items": [a.to_json() for a in found],
        "warnings": warnings + list(warns),
        
        "source": meta.get("source"),
        "refreshedAt": refreshed.isoformat(sep=" ", timespec="minutes") if refreshed else None,
    }


@router.post("/addresses")
async def create_address(
    body: ManualAddressIn, _: User = Depends(get_current_active_user)
):
    """新增手工发货地址。

    ★ 手工地址簿是**按店铺共享**的,不按人隔离 —— 发货地址是公司的属性。
    """
    try:
        address = addr.create_manual_address(
            get_db_engine(),
            {
                "shop_name": body.shopName,
                "alias_name": body.aliasName,
                "sender_name": body.senderName,
                "country_code": body.countryCode,
                "province": body.province,
                "city": body.city,
                "region": body.region,
                "street_detail1": body.streetDetail1,
                "street_detail2": body.streetDetail2,
                "zip_code": body.zipCode,
                "phone": body.phone,
                "is_default": body.isDefault,
            },
        )
    except addr.FbaAddressError as error:
        raise HTTPException(400, str(error)) from None
    return address.to_json()
