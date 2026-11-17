"""服务商发票 —— HTTP 端点。

★ 三层门禁,和 FBA 补货入库同一套:登录态 → 记录归属(`owner_feishu_uid` 写死在 SQL 里)→
  审批归属(每次操作都重查「这张审批是不是当前登录用户发起的」)。工具 ACL 只管卡片可见性,不是门禁。
★ 生成走 BackgroundTasks:读 568MB 的海关表 + 抠图要几分钟,占住请求线程会把 worker 拖死。
  任务丢了(进程重启)有 `reap_stale` 兜底,运营能看到失败并点重试。
★ `FBA_INVOICE_COMMENT_DISABLED` 挡的是**发评论**,不挡生成 —— 开发机默认开着,免得本地测试往真审批贴东西。
"""
from __future__ import annotations

import logging
from datetime import date
from typing import Any, Dict, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile, Query
from pydantic import BaseModel

from auth.dependencies import get_current_active_user, require_admin
from auth.models import User
from listing.db import get_db_engine

from . import params, runs as store, storage
from .comment import post_invoice_comment
from .download import invoice_response, MISSING_INVOICE_HINT, MISSING_INVOICE_MESSAGE
from .images import floating_image_index
from .service import comment_disabled, fba_codes_for_approval, run_invoice, source_root
from .engine import read_channel_raw
from .vendors import REGISTRY, bawen
from fba_inbound.invoice_vendor import resolve_approval_transport, resolve_invoice_vendor
from fba_inbound.approval import (
    ApprovalError,
    ApprovalIdentityUnknown,
    ApprovalNotOwned,
    owner_key,
    resolve_approval,
)
from fba_inbound.access import AccessScope, owner_for, scope_for
from fba_inbound.feishu_comment import FeishuCommentError
from fba_inbound.plan_parser import FbaPlan, FbaPlanValidationError, FbaTransportUnknown, parse_fba_plan

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/fba-invoice", tags=["服务商发票"])
from .material_sync.router import router as material_sync_router
router.include_router(material_sync_router)

_MAX_UPLOAD_BYTES = 10 * 1024 * 1024

_MAX_RUNNING = 3


def _uid(user: User) -> str:
    """门户账号 → 记录归属键。映射不到就别往下走 —— 归属判定全靠它。

    (`admin` 系统账号在飞书里映射不到人,`owner_key` 会退回 `portal:<username>`。)
    """
    try:
        return owner_key(user)
    except ApprovalIdentityUnknown as error:
        raise HTTPException(400, str(error)) from None
    except ApprovalError as error:
        raise HTTPException(400, str(error)) from None


def _as_admin(user: User) -> bool:
    """See the collaboration README for environment and data scope."""
    from auth.utils import is_admin

    return is_admin(user)


def _scope(user: User) -> AccessScope:
    """当前用户能看、能操作哪些发票记录:管理员全部,其他人自己名下的。"""
    return scope_for(_uid(user), admin=_as_admin(user))


def _read_upload(file: UploadFile) -> bytes:
    content = file.file.read()
    if not content:
        raise HTTPException(400, "上传的文件是空的")
    if len(content) > _MAX_UPLOAD_BYTES:
        raise HTTPException(400, "发货计划表超过 10MB,请确认选对了文件")
    name = (file.filename or "").lower()
    if not name.endswith((".xls", ".xlsx")):
        raise HTTPException(400, "只接受 .xls / .xlsx 的发货计划表")
    return content


def _parse(content: bytes, filename: str, approval=None) -> FbaPlan:
    try:
        try:
            return parse_fba_plan(content, filename, minimum_ship_date=date.today())
        except FbaTransportUnknown:
            if approval is None:
                raise
            return parse_fba_plan(
                content, filename, minimum_ship_date=date.today(),
                fallback_transport=resolve_approval_transport(approval),
            )
    except FbaPlanValidationError as error:
        raise HTTPException(400, str(error)) from None


def _approval(serial_number: str, user: User):
    try:
        return resolve_approval(
            get_db_engine(), serial_number, user.username, as_admin=_as_admin(user)
        )
    except ApprovalNotOwned as error:
        raise HTTPException(403, str(error)) from None
    except ApprovalError as error:
        raise HTTPException(404, str(error)) from None


def _department_of(approval) -> Optional[str]:
    return params.department_of_approval(approval)


def _resolve_department(approval, typed: str):
    """部门:页面上手填的优先,其次审批那一列。返回 `(部门, 认不出时的提示)`。"""
    dept = params.normalize_department(typed) or (_department_of(approval) if approval else None)
    if dept:
        return dept, None
    if approval:
        return None, "从审批里认不出发货部门,做发票时要手动指定"
    return None, "没填审批号,要手动指定发货部门(它决定用哪张海关编码汇总表)"


def _resolve_country(approval, typed: str, shop_name: str):
    """目的国:手填 > 审批的 delivery_country > 店铺名后缀。三条都没有就 None。

    ★ 没有审批时店铺名是唯一线索(DEMO-E795-UK → 英国)。推不出来不瞎猜,交给页面上选。
    """
    if (typed or "").strip():
        return params.normalize_country(typed)
    if approval and (approval.delivery_country or "").strip():
        return params.normalize_country(approval.delivery_country)
    return params.country_from_shop(shop_name)


def _skus_with_image(rows: Dict[str, Any], root, department: str, country: str) -> set:
    """See the collaboration README for environment and data scope."""
    found = {sku for sku, r in rows.items() if r.image_formula}
    without = {sku: r for sku, r in rows.items() if not r.image_formula and r.row_number}
    if not without:
        return found
    index = floating_image_index(params.customs_table_path(root, department), country)
    return found | {sku for sku, r in without.items() if r.row_number in index}


def _reap_quietly() -> None:
    """顺手回收卡死的发票任务(照 fba_inbound 的做法,不挂 APScheduler)。回收失败不能带崩端点。"""
    try:
        reaped = store.reap_stale(get_db_engine())
        if reaped:
            log.info("发票回收了 %s 条卡死的任务", reaped)
    except Exception:  # noqa: BLE001
        log.warning("发票僵尸回收失败(不影响本次请求)", exc_info=True)


def _load_visible(invoice_id: int, scope: AccessScope) -> Dict[str, Any]:
    row = store.get_visible(get_db_engine(), invoice_id, scope)
    if row is None:
        
        raise HTTPException(404, "找不到这条发票记录")
    return row


def _invoice_json(row: Dict[str, Any]) -> Dict[str, Any]:
    """给前端的字段。实现搬到了 runs.to_json —— FBA 补货入库的记录也要挂同一份。"""
    from fba_automation.guard import attach_summaries
    return attach_summaries(get_db_engine(), [store.to_json(row)], kind="invoice")[0]


def _iso(value: Any) -> Optional[str]:
    return value.isoformat(sep=" ", timespec="seconds") if hasattr(value, "isoformat") else None





@router.get("/vendors")
async def list_vendors(current_user: User = Depends(get_current_active_user)):
    """九家服务商 + 模板在不在。模板读不到的先在页面上置灰,别让运营点完才发现。"""
    root = source_root()
    items = []
    for key, vendor in REGISTRY.items():
        try:
            params.find_template(root, vendor.template_file)
            ok, note = True, None
        except params.ParamsError as error:
            ok, note = False, str(error)
        items.append({
            "key": key, "display": vendor.display, "hasImages": vendor.has_images,
            "templateOk": ok, "note": note,
        })
    return {"items": items}





@router.get("/approvals/{serial_number}/fba-codes")
async def approval_fba_codes(
    serial_number: str, current_user: User = Depends(get_current_active_user)
):
    """See the collaboration README for environment and data scope."""
    approval = _approval(serial_number, current_user)
    return {
        "serialNumber": approval.serial_number,
        "fbaCodes": fba_codes_for_approval(get_db_engine(), approval.serial_number, approval.instance_code),
    }





@router.post("/preview")
async def preview(
    file: UploadFile = File(...),
    serialNumber: str = Form("", description="飞书审批单号;不填就只出文件、不贴评论"),
    department: str = Form("", description="不填审批号时用它指定部门"),
    country: str = Form("", description="不填审批号时用它指定目的国;留空按店铺名后缀推"),
    current_user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    serial = (serialNumber or "").strip()
    approval = _approval(serial, current_user) if serial else None

    content = _read_upload(file)
    plan = _parse(content, file.filename or "plan.xls", approval)

    dept, hint = _resolve_department(approval, department)
    ctry = _resolve_country(approval, country, plan.shop_name)

    
    
    
    hit: Dict[str, Any] = {
        "checked": False, "total": len(plan.items), "withHs": 0, "withImage": 0,
        "missingHs": [], "missingImage": [],
    }
    
    channel_raw = read_channel_raw(content, file.filename or "plan.xls")
    channel: Dict[str, Any] = {
        "raw": channel_raw,
        "bawen": {"value": str(bawen.clean_str(channel_raw) or ""), "listed": None},
    }
    try:
        channel["bawen"]["listed"] = bawen.channel_listed(source_root(), channel["bawen"]["value"])
    except Exception:  # noqa: BLE001 —— 模板读不到时 /vendors 已经在报,这里别再炸检查
        pass
    note = hint
    if dept and ctry:
        try:
            skus = [i.sku for i in plan.items]
            from . import online_settings
            from .online_source import AthenaReader, OnlineSource, OnlineSourceError, SheetBinding
            entry = None
            if online_settings.enabled():
                entry = online_settings.load(get_db_engine())["data"]["departments"].get(dept)
            if entry and entry["source"] == "feishu":
                binding = entry["countries"].get(ctry)
                if not binding:
                    raise OnlineSourceError(f"{dept}尚未绑定{ctry}的在线资料")
                reader = AthenaReader()
                try:
                    source = OnlineSource(reader, storage.image_cache_root() / "online")
                    materials = source.customs(SheetBinding(**binding), skus, include_images=True)
                    rows = materials.customs
                    with_image = {sku for sku, row in rows.items() if materials.resolve_image(row)}
                    hit["source"] = "feishu"
                finally:
                    reader.close()
            else:
                rows = params.load_customs_rows(source_root(), dept, ctry, skus)
                with_image = _skus_with_image(rows, source_root(), dept, ctry)
            hit["checked"] = True
            hit["withHs"] = len(rows)
            hit["withImage"] = len(with_image)
            hit["missingHs"] = [sku for sku in skus if sku not in rows]
            hit["missingImage"] = [sku for sku in skus if sku in rows and sku not in with_image]
        except (params.ParamsError, OnlineSourceError) as error:
            note = str(error)
    elif not ctry:
        note = note or f"从店铺名「{plan.shop_name}」认不出目的国,做发票时要手动指定"

    return {
        "plan": {
            "shopName": plan.shop_name,
            "serviceOrder": plan.service_order,
            "logisticsChannel": plan.logistics_channel,
            "boxCount": plan.box_count,
            "totalActualQuantity": plan.total_actual_quantity,
            "skuCount": len(plan.items),
            "fingerprint": plan.fingerprint,
            "warnings": list(plan.warnings),
        },
        
        "approval": {
            "serialNumber": approval.serial_number,
            "instanceCode": approval.instance_code,
            "isLive": approval.is_live,
            "deliveryCountry": approval.delivery_country,
        } if approval else None,
        "department": dept,
        "country": ctry,
        "customs": hit,
        "guessedVendor": resolve_invoice_vendor(content, file.filename or "", approval),
        "channel": channel,
        
        "fbaCodes": (
            fba_codes_for_approval(get_db_engine(), approval.serial_number, approval.instance_code)
            if approval else []
        ),
        "note": note,
    }





@router.post("/runs")
async def create_invoice(
    background: BackgroundTasks,
    file: UploadFile = File(...),
    serialNumber: str = Form("", description="飞书审批单号;不填就只出文件、不贴评论"),
    vendor: str = Form(...),
    fbaCode: str = Form(""),
    department: str = Form(""),
    country: str = Form(""),
    current_user: User = Depends(get_current_active_user),
):
    """排一份发票并在后台生成。同一张审批 + 同一服务商 + 同一份计划表 = 同一条记录,重做走 attempt+1。

    ★ **审批号选填**。填了就贴回那张审批;不填就只出文件,做完在页面上下载。
    ★ 管理员可以填别人发起的审批(见 `_as_admin`)。
    """
    if vendor not in REGISTRY:
        raise HTTPException(400, f"未知的服务商:{vendor}")
    uid = _uid(current_user)
    serial = (serialNumber or "").strip()
    approval = _approval(serial, current_user) if serial else None
    if approval is not None and not approval.instance_code:
        raise HTTPException(400, "这张审批没有实例号,无法把发票贴回去")

    engine = get_db_engine()
    _reap_quietly()
    if store.running_count(engine, uid) >= _MAX_RUNNING:
        raise HTTPException(429, f"你同时最多排 {_MAX_RUNNING} 份发票,等前面的跑完再来")

    content = _read_upload(file)
    plan = _parse(content, file.filename or "plan.xls", approval)

    dept, _ = _resolve_department(approval, department)
    if not dept:
        raise HTTPException(
            400,
            "认不出发货部门,没法确定用哪张海关编码汇总表。"
            f"部门必须是这几个之一:{'、'.join(params.DEPARTMENTS)}",
        )
    ctry = _resolve_country(approval, country, plan.shop_name)
    if not ctry:
        raise HTTPException(
            400,
            f"认不出目的国(店铺名「{plan.shop_name}」的后缀不认识,也没填审批号)。请手动指定。",
        )

    try:
        plan_file = storage.save_plan(
            content, file.filename or "plan.xls", key=f"{serial or uid}-{vendor}"
        )
    except storage.InvoiceStorageError as error:
        raise HTTPException(503, str(error)) from None

    
    owner_uid, owner_username, created_by_admin = owner_for(
        approval, uid, current_user.username, admin=_as_admin(current_user)
    )
    row = _enqueue_invoice(
        engine,
        owner_feishu_uid=owner_uid,
        owner_username=owner_username,
        created_by_admin=created_by_admin,
        
        
        
        serial_number=serial or "",
        instance_code=approval.instance_code if approval else f"local:{uid}",
        vendor=vendor,
        shop_name=plan.shop_name,
        fba_code=fbaCode.strip() or None,
        plan_fingerprint=plan.fingerprint,
        plan_file=plan_file,
        department=dept,
        country=ctry,
        triggered_by="manual",
    )
    if row.get("status") == store.RUNNING:
        return {"invoice": _invoice_json(row), "note": "这份发票正在生成中,没有重复排队。"}
    if row.get("status") == store.WAITING_DATA:
        return {"invoice": _invoice_json(row), "note": "这份发票正在等待补资料，请在原记录补齐后重新检查。"}
    from .material_requests import pending
    if pending(engine, int(row["id"])):
        return {"invoice": _invoice_json(row), "note": "这份发票已有在线补资料任务，请在原记录重新检查资料。"}
    background.add_task(run_invoice, engine, int(row["id"]), int(row["attempt_count"]))
    note = (
        "已开始生成,完成后会自动贴到这张审批。" if approval
        else "已开始生成。没填审批号,做完不会贴飞书,在下面的记录里下载。"
    )
    return {"invoice": _invoice_json(row), "note": note}





@router.get("/runs")
async def list_invoices(limit: int = 20, current_user: User = Depends(get_current_active_user)):
    _reap_quietly()
    rows = store.list_visible(get_db_engine(), _scope(current_user), limit=limit)
    from fba_automation.guard import attach_summaries
    return {"items": attach_summaries(get_db_engine(), [store.to_json(row) for row in rows], kind="invoice")}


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
    from fba_automation.guard import attach_summaries
    result["items"] = attach_summaries(get_db_engine(), [store.to_json(r) for r in result["items"]], kind="invoice")
    return result


@router.get("/runs/{invoice_id}")
async def get_invoice(invoice_id: int, current_user: User = Depends(get_current_active_user)):
    return _invoice_json(_load_visible(invoice_id, _scope(current_user)))


@router.post("/runs/{invoice_id}/retry")
async def retry_invoice(
    invoice_id: int,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_active_user),
):
    """重做。DONE 和 FAILED 都能重做 —— 发票没有「花过钱不可逆」这回事。"""
    engine = get_db_engine()
    uid = _uid(current_user)
    row = _load_visible(invoice_id, _scope(current_user))
    if row["status"] in (store.QUEUED, store.RUNNING):
        raise HTTPException(409, "这份发票正在生成中,不用重复点")
    from .material_requests import pending
    request = pending(engine, invoice_id)
    if request:
        return _resume_materials(engine, request["id"], current_user, invoice_id)
    if row["status"] == store.WAITING_DATA:
        raise HTTPException(409, "原在线补资料任务不可用，请联系管理员核查；不能改用 NAS 重做")
    fresh = _enqueue_invoice(
        engine,
        owner_feishu_uid=row["owner_feishu_uid"],
        owner_username=row.get("owner_username"),
        serial_number=row["serial_number"],
        instance_code=row["instance_code"],
        vendor=row["vendor"],
        shop_name=row["shop_name"],
        fba_code=row.get("fba_code"),
        plan_fingerprint=row["plan_fingerprint"],
        plan_file=row["plan_file"],
        department=row["department"],
        country=row["country"],
        triggered_by=row.get("triggered_by") or "manual",
        run_id=row.get("run_id"),
        
        created_by_admin=(
            current_user.username if _as_admin(current_user) and row["owner_feishu_uid"] != uid else None
        ),
    )
    background.add_task(run_invoice, engine, int(fresh["id"]), int(fresh["attempt_count"]))
    return {"invoice": _invoice_json(fresh), "note": "已重新开始生成。"}


def _enqueue_invoice(engine, **values):
    from .material_requests import MaterialsResumeRequired
    try:
        return store.enqueue(engine, **values)
    except MaterialsResumeRequired as error:
        raise HTTPException(409, str(error)) from None


def _resume_materials(engine, request_id, user, invoice_id):
    from fba_automation.errors import AutomationError
    from .material_requests import resume
    try:
        changed = resume(engine, request_id, actor_uid=_uid(user), admin=_as_admin(user))
    except AutomationError as error:
        raise HTTPException(409, str(error)) from None
    return {"invoice": _invoice_json(_load_visible(invoice_id, _scope(user))),
            "note": "已提交重新检查资料。" if changed else "已在队列中，请勿重复提交。"}


@router.get("/runs/{invoice_id}/materials")
def invoice_materials(invoice_id: int, current_user: User = Depends(get_current_active_user)):
    _load_visible(invoice_id, _scope(current_user))
    from . import online_settings, material_requests
    from .online_source import OnlineSourceError
    try:
        online_settings.require_schema(get_db_engine())
    except OnlineSourceError:
        return {"request": None}
    return {"request": material_requests.public(material_requests.latest(get_db_engine(), invoice_id))}


@router.post("/runs/{invoice_id}/materials/resume")
def resume_materials(invoice_id: int, current_user: User = Depends(get_current_active_user)):
    _load_visible(invoice_id, _scope(current_user))
    from .material_requests import latest
    request = latest(get_db_engine(), invoice_id)
    if not request:
        raise HTTPException(404, "找不到本票补资料请求")
    return _resume_materials(get_db_engine(), request["id"], current_user, invoice_id)


class SourceSettingsRequest(BaseModel):
    version: int
    data: dict


class DiscoverSourcesRequest(BaseModel):
    folderUrl: str


@router.get("/sources")
def source_settings(current_user: User = Depends(require_admin)):
    from .online_settings import load
    from .online_source import OnlineSourceError
    try:
        return load(get_db_engine())
    except OnlineSourceError as error:
        raise HTTPException(503, str(error)) from None


@router.put("/sources")
def save_source_settings(payload: SourceSettingsRequest, current_user: User = Depends(require_admin)):
    from .online_settings import save
    from .online_source import OnlineSourceError
    try:
        return save(get_db_engine(), payload.data, payload.version, current_user.username)
    except OnlineSourceError as error:
        raise HTTPException(409, str(error)) from None


@router.post("/sources/discover")
def discover_sources(payload: DiscoverSourcesRequest, current_user: User = Depends(require_admin)):
    from .online_settings import discover
    from .online_source import OnlineSourceError
    try:
        return {"data": discover(payload.folderUrl)}
    except OnlineSourceError as error:
        raise HTTPException(400, str(error)) from None





@router.get("/runs/{invoice_id}/file")
async def download_invoice(invoice_id: int, current_user: User = Depends(get_current_active_user)):
    """下载发票。走这个端点而不是 `/static` —— 那个挂载不需要登录,而发票上有收货地址和货值。"""
    row = _load_visible(invoice_id, _scope(current_user))
    if not row.get("file_path"):
        raise HTTPException(404, "这份发票还没有生成好")
    try:
        path = storage.resolve_invoice(row["file_path"])
    except storage.InvoiceStorageError as error:
        raise HTTPException(404, f"{error}。{MISSING_INVOICE_HINT}") from None
    return invoice_response(path)





class CommentRequest(BaseModel):
    allowFinished: bool = False


@router.post("/runs/{invoice_id}/comment")
async def send_comment(
    invoice_id: int,
    payload: CommentRequest = CommentRequest(),
    current_user: User = Depends(get_current_active_user),
):
    """把已经做好的发票贴到审批。同一份内容贴过就不重复发。"""
    if comment_disabled():
        raise HTTPException(403, "当前环境禁止发送飞书评论(FBA_INVOICE_COMMENT_DISABLED)")
    engine = get_db_engine()
    row = _load_visible(invoice_id, _scope(current_user))
    if row["status"] != store.DONE or not row.get("file_path"):
        raise HTTPException(400, "这份发票还没有生成好,不能发送")

    if not (row.get("serial_number") or "").strip():
        raise HTTPException(400, "这份发票生成时没填审批编号,没有可贴的审批。直接下载文件即可。")
    approval = _approval(row["serial_number"], current_user)
    if not approval.is_live and not payload.allowFinished:
        raise HTTPException(400, "这张审批已经结束了。确认仍要贴的话,勾上「审批已结束也发」。")

    try:
        content = storage.resolve_invoice(row["file_path"]).read_bytes()
        vendor = REGISTRY.get(row["vendor"])
        result = post_invoice_comment(
            engine, row,
            vendor_display=vendor.display if vendor else row["vendor"],
            filename=(row["file_path"] or "").rsplit("/", 1)[-1],
            content=content,
        )
    except storage.InvoiceStorageError as error:
        raise HTTPException(404, f"{error}。{MISSING_INVOICE_HINT}") from None
    except FileNotFoundError:
        raise HTTPException(404, MISSING_INVOICE_MESSAGE) from None
    except FeishuCommentError as error:
        raise HTTPException(400, str(error)) from None
    
    if row.get("error_message"):
        store.update(engine, int(row["id"]), error_message=None)
    
    return {"posted": result["posted"], "commentId": result.get("comment_id"), "note": result["note"]}
