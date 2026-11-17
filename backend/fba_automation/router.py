"""两参数接单、调用方隔离查询；管理员操作另用门户管理员鉴权。"""
from __future__ import annotations

import hashlib
import logging
import re
import uuid
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import APIKeyHeader

from auth.dependencies import require_admin
from fba_inbound.access import AccessScope
from fba_inbound.label_archive import resolve_label_path
from fba_inbound.plan_parser import FbaDuplicateMskuError, FbaPlanValidationError, FbaShipDateUnknown, TransportKind, parse_fba_plan
from fba_inbound.approval import ApprovalError, fetch_approval
from fba_inbound import runs
from fba_invoice import runs as invoices, storage
from fba_invoice.download import invoice_response, MISSING_INVOICE_HINT, MISSING_INVOICE_MESSAGE
from listing.db import get_db_engine

from . import submission_files, submissions, jobs, logistics, preflight, reconcile as recovery, settings, storage as artifact_storage
from .diagnostics import diagnostic
from .errors import AutomationError
from .schemas import JobState, ConfirmAbsent

class AutomationRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def wrapped(request):
            try:
                return await handler(request)
            except RequestValidationError:
                if request.method == "POST":
                    try:
                        principal = settings.authenticate(request.headers.get("X-FBA-Service-Key", ""))
                        _enabled()
                        _request_error(_engine(), str(uuid.uuid4()), "",
                                       AutomationError("INPUT_REQUIRED", "提交缺少审批编号或原件"), principal)
                    except Exception:
                        pass
                raise HTTPException(400, detail={"code": "INPUT_REQUIRED", "message": "请求参数不完整或格式不正确"}) from None
        return wrapped


router = APIRouter(prefix="/api/fba-automation", tags=["FBA 自动服务"], route_class=AutomationRoute)
key_header = APIKeyHeader(name="X-FBA-Service-Key", auto_error=False)
log = logging.getLogger(__name__)
MAX_UPLOAD = submission_files.MAX_UPLOAD
_HTTP_CODES = {
    "UNAUTHORIZED": 401, "SHOP_FORBIDDEN": 403, "NOT_FOUND": 404,
    "UPLOAD_INVALID": 400, "PLAN_INVALID": 400, "SERIAL_INVALID": 400,
    "QUEUE_FULL": 429, "QUEUE_BUSY": 429, "SERVICE_DISABLED": 503,
    "CLIENT_CONFIG_INVALID": 503, "SCHEMA_NOT_READY": 503, "ATTACHMENT_UNAVAILABLE": 503,
}


def _raise(error):
    raise HTTPException(_HTTP_CODES.get(error.code, 409),
                        detail={"code": error.code, "message": error.message}) from None


def client(key: str | None = Depends(key_header)):
    try:
        return settings.authenticate(key or "")
    except AutomationError as error:
        _raise(error)


def _enabled():
    if not settings.flag("FBA_AUTOMATION_ENABLED") or settings.flag("FBA_INBOUND_WRITE_DISABLED"):
        raise AutomationError("SERVICE_DISABLED", "自动服务暂未接单")


def _engine():
    engine = get_db_engine()
    jobs.require_schema(engine)
    return engine


def _upload(file):
    filename = re.split(r"[\\/]", file.filename or "")[-1].strip()
    if not filename or len(filename) > 255 or not filename.lower().endswith((".xls", ".xlsx")):
        raise AutomationError("UPLOAD_INVALID", "请上传 .xls/.xlsx 原件，文件名最长 255 字")
    content = file.file.read(MAX_UPLOAD + 1)
    if not content or len(content) > MAX_UPLOAD:
        raise AutomationError("UPLOAD_INVALID", "原件必须非空且不超过 10 MiB")
    return filename, content


def _submission_identity(principal, content, filename):
    """仅保留已授权的原件基本信息；独立于数量校验，不访问审批。"""
    from fba_inbound.plan_parser import _read_rows, _cell, _text
    from fba_inbound.invoice_vendor import resolve_invoice_vendor
    context = {}
    try:
        shop = _text(_cell(_read_rows(content, filename), 2, 0))
        if not re.fullmatch(r"[A-Za-z]{1,4}\d+-[A-Z]{2}", shop) or not principal.permits(shop):
            return context
        context["shopName"] = shop
        context["vendor"] = resolve_invoice_vendor(content, filename, strict=True)
    except Exception:
        
        pass
    return context


def _plan(engine, principal, serial, content, filename, *, error_context=None):
    try:
        
        approval, fallback_ship_date = None, None
        try:
            plan = parse_fba_plan(content, filename, minimum_ship_date=settings.today(),
                                  fallback_transport=TransportKind.AIR)
        except FbaShipDateUnknown as error:
            if not principal.permits(error.shop_name):
                raise AutomationError("SHOP_FORBIDDEN", "调用方无该店铺权限") from None
            if error_context is not None:
                error_context["shopName"] = error.shop_name
            approval = fetch_approval(engine, serial)
            fallback_ship_date = approval.delivery_date
            if not fallback_ship_date:
                raise FbaPlanValidationError(
                    f"{error} 审批中的发货日期也未填写，请补齐审批日期或修正表格 G3。"
                ) from None
            plan = parse_fba_plan(content, filename, minimum_ship_date=settings.today(),
                                  fallback_transport=TransportKind.AIR, fallback_ship_date=fallback_ship_date)
            preflight.validate_approval(approval, plan)
        if not principal.permits(plan.shop_name):
            raise AutomationError("SHOP_FORBIDDEN", "调用方无该店铺权限")
        if error_context is not None:
            error_context["shopName"] = plan.shop_name
        def approval_loader():
            nonlocal approval
            if approval is None:
                approval = fetch_approval(engine, serial)
            preflight.validate_approval(approval, plan)
            return approval
        channel = logistics.resolve(content, filename, approval_loader)
        plan = parse_fba_plan(content, filename, minimum_ship_date=settings.today(),
                              fallback_transport=TransportKind(channel["transportKind"]),
                              fallback_ship_date=fallback_ship_date)
        return plan, channel
    except AutomationError:
        if error_context and error_context.get("shopName"):
            
            from fba_inbound.invoice_vendor import resolve_invoice_vendor
            try:
                error_context["vendor"] = resolve_invoice_vendor(content, filename, strict=True)
            except Exception:
                pass
        raise
    except (FbaPlanValidationError, ApprovalError) as error:
        from .notifications import safe_message
        context = {"duplicateMskus": error.duplicates} if isinstance(error, FbaDuplicateMskuError) else None
        raise AutomationError("PLAN_INVALID", safe_message(str(error)), context=context) from None


def _load(engine, job_id, principal=None):
    row = jobs.get(engine, job_id, client_id=principal.id if principal else None)
    if not row:
        raise AutomationError("NOT_FOUND", "找不到任务")
    return row


def _request_error(engine, request_id, serial, error, principal, context=None):
    if error.code in {"SERVICE_DISABLED", "UNAUTHORIZED", "NOT_FOUND"}:
        return
    try:
        jobs.event(engine, None, "error", error.message, detail={
            "requestId": request_id, "serialNumber": serial if re.fullmatch(r"\d{12,20}", serial or "") else "",
            "clientId": principal.id, "code": error.code,
            "shopName": (context or {}).get("shopName"), "vendor": (context or {}).get("vendor"),
            "manualRunId": error.context.get("manualRunId"),
            "duplicateMskus": error.context.get("duplicateMskus", []),
            "filename": (context or {}).get("filename"),
            **({k: context[k] for k in ("fileSha256", "planFile") if k in context}
               if context and error.code == "INFRASTRUCTURE_UNAVAILABLE" else {}),
        }, notify=True)
    except Exception:
        log.error("FBA submission error could not be persisted request=%s code=%s", request_id, error.code)


def _admit(engine, principal, serial, filename, content, request_id, context, *, expected_shop=None, audit=None):
    digest = context["fileSha256"] = hashlib.sha256(content).hexdigest()
    old = jobs.find_file(engine, digest)
    if old:
        if not principal.permits(old["shop_name"]):
            raise AutomationError("SHOP_FORBIDDEN", "调用方无该店铺权限")
        shop = old["shop_name"]
    else:
        plan, channel = _plan(engine, principal, serial, content, filename, error_context=context)
        shop = plan.shop_name
        old = jobs.find_plan(engine, shop, plan.fingerprint)
    if expected_shop and shop != expected_shop:
        raise AutomationError("UPLOAD_INVALID", "所选文件的店铺与原提交不一致，请选择当时的原 Excel。")
    if old:
        row, reused = jobs._same(old, principal.id, serial, digest, filename)
    else:
        if not context.get("planFile"):
            context["saveAttempted"] = True
            context["planFile"] = storage.save_plan(content, filename, key=request_id, today=settings.today())
        row, reused = jobs.register(
            engine, client_id=principal.id, serial=serial, plan=plan, filename=filename,
            content=content, plan_file=context["planFile"], job_id=request_id, limit=settings.queue_limit(),
            logistics=channel, resubmission=audit,
        )
    return JSONResponse(status_code=200 if reused else 202, content=jsonable_encoder({
        "jobId": row["id"], "status": row["status"], "step": row["step"], "reused": reused,
        "statusUrl": "/api/fba-automation/jobs/" + row["id"],
    }))


@router.post("/jobs")
def create_job(file: UploadFile = File(...), serialNumber: str = Form(...), principal=Depends(client)):
    request_id, engine, serial = str(uuid.uuid4()), None, serialNumber.strip()
    error_context = {}
    try:
        _enabled()
        engine = _engine()
        if not re.fullmatch(r"\d{12,20}", serial):
            raise AutomationError("SERIAL_INVALID", "审批编号须为 12 至 20 位数字")
        error_context["filename"] = re.split(r"[\\/]", file.filename or "")[-1][:255]
        filename, content = _upload(file)
        error_context["filename"] = filename
        error_context.update(_submission_identity(principal, content, filename))
        return _admit(engine, principal, serial, filename, content, request_id, error_context)
    except AutomationError as error:
        if error_context.get("shopName") and not error_context.get("vendor"):
            from fba_inbound.invoice_vendor import resolve_invoice_vendor
            try:
                error_context["vendor"] = resolve_invoice_vendor(content, filename, strict=True)
            except Exception:
                pass
        _request_error(engine, request_id, serial, error, principal, error_context)
        _raise(error)
    except Exception as exc:
        log.error("FBA submission unavailable request=%s diagnostic=%s", request_id, diagnostic(exc))
        if error_context.get("fileSha256") and error_context.get("shopName") and not error_context.get("saveAttempted"):
            try:
                error_context["planFile"] = storage.save_plan(content, filename, key=request_id, today=settings.today())
            except (OSError, storage.InvoiceStorageError):
                pass  
        error = AutomationError("INFRASTRUCTURE_UNAVAILABLE", "系统未能确认是否接单，请打开提交详情继续。")
        _request_error(engine, request_id, serial, error, principal, error_context)
        raise HTTPException(503, detail={"code": error.code, "message": error.message}) from None


@router.get("/jobs/{job_id}", response_model=JobState)
def get_job(job_id: str, principal=Depends(client)):
    try:
        engine = _engine()
        return jobs.read_states(engine, [_load(engine, job_id, principal)])[0]
    except AutomationError as error:
        _raise(error)


@router.post("/jobs/{job_id}/retry", response_model=JobState)
def retry_job(job_id: str, principal=Depends(client)):
    try:
        _enabled()
        return jobs.to_json(jobs.retry(_engine(), job_id, client_id=principal.id, actor=principal.id))
    except AutomationError as error:
        _raise(error)


@router.post("/jobs/{job_id}/replace-input", response_model=JobState)
def replace_input(job_id: str, file: UploadFile = File(...), principal=Depends(client)):
    try:
        _enabled()
        engine = _engine()
        row = _load(engine, job_id, principal)
        if "replaceInput" not in jobs.allowed(row) or jobs.all_steps(engine, job_id):
            raise AutomationError("REPLACE_INPUT_BLOCKED", "该任务不允许替换原件")
        filename, content = _upload(file)
        plan, channel = _plan(engine, principal, row["serial_number"], content, filename)
        if row["plan_fingerprint"] != plan.fingerprint or row["shop_name"] != plan.shop_name:
            raise AutomationError("INPUT_IDENTITY_CHANGED", "替换原件必须仍为同票货")
        relative = storage.save_plan(content, filename, key=job_id + "-" + uuid.uuid4().hex[:12], today=settings.today())
        return jobs.to_json(jobs.replace_input(engine, job_id, client_id=principal.id, plan=plan,
                            filename=filename, content=content, plan_file=relative, actor=principal.id, logistics=channel))
    except AutomationError as error:
        _raise(error)


def _file(engine, row, kind):
    scope = AccessScope(row["owner_feishu_uid"] or "", admin=True)
    if kind == "plan":
        path = storage.resolve_plan(row["plan_file"])
        return FileResponse(path, filename=row["filename"])
    if kind in {"label", "invoice"} and row["inputs"].get("artifactFiles", {}).get(kind):
        try:
            path = artifact_storage.resolve(row["inputs"]["artifactFiles"][kind])
        except storage.InvoiceStorageError as error:
            if kind != "invoice":
                raise
            raise HTTPException(404, f"{error}。{MISSING_INVOICE_HINT}") from None
        artifact = row["artifacts"].get(kind)
        if not artifact:
            raise AutomationError("ARTIFACT_CHANGED", "产物摘要与发布时不符")
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except FileNotFoundError:
            if kind != "invoice":
                raise
            raise HTTPException(404, MISSING_INVOICE_MESSAGE) from None
        if digest != artifact["sha256"]:
            raise AutomationError("ARTIFACT_CHANGED", "产物摘要与发布时不符")
        if kind == "invoice":
            return invoice_response(path, filename=artifact["filename"])
        media = "application/pdf" if kind == "label" else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return FileResponse(path, filename=artifact["filename"], media_type=media)
    if kind == "label" and row["run_id"]:
        run = runs.get_visible(engine, row["run_id"], scope)
        files = run.get("label_files") if run else []
        if files:
            path = resolve_label_path(files[0])
            return FileResponse(path, filename=path.name, media_type="application/pdf")
    if kind == "invoice" and row["invoice_id"]:
        invoice = invoices.get_visible(engine, row["invoice_id"], scope)
        if invoice and invoice.get("file_path"):
            try:
                path = storage.resolve_invoice(invoice["file_path"])
            except storage.InvoiceStorageError as error:
                raise HTTPException(404, f"{error}。{MISSING_INVOICE_HINT}") from None
            return invoice_response(path)
    raise AutomationError("NOT_FOUND", "该文件尚未生成")


@router.get("/jobs/{job_id}/files/{kind}")
def get_file(job_id: str, kind: str, principal=Depends(client)):
    try:
        engine = _engine()
        return _file(engine, _load(engine, job_id, principal), kind)
    except AutomationError as error:
        _raise(error)


def _admin_data(engine, row, detail=False):
    result = jobs.detail(engine, row) if detail else jobs.read_states(engine, [row])[0]
    from .errors import recovery_message
    if result.get("error"):
        result["error"]["message"] = recovery_message(result["error"]["message"])
    
    for kind in ("label", "invoice"):
        if kind in result["artifacts"]:
            result["artifacts"][kind]["url"] = "/api/fba-automation/admin/jobs/" + row["id"] + "/files/" + kind
    if detail:
        result["inputs"] = {k: v for k, v in result["inputs"].items() if k not in {"replaced", "artifactFiles"}}
        result["planUrl"] = "/api/fba-automation/admin/jobs/" + row["id"] + "/files/plan"
        if row["status"] != jobs.MANUAL:
            result["allowedActions"].append("forceManual")
        check = row["inputs"].get("createRecovery", {})
        if (row["status"] == jobs.UNKNOWN and check.get("state") == "NOT_FOUND"
                and check.get("version") == row["version"] and "reconcile" in result["allowedActions"]):
            result["allowedActions"].append("confirmAbsent")
    return result


@router.get("/admin/jobs")
def list_jobs(
    status: str | None = Query(None), serial: str | None = Query(None, max_length=50),
    shop: str | None = Query(None, max_length=64), start: date | None = None, end: date | None = None,
    page: int = Query(1, ge=1), pageSize: int = Query(20, ge=1, le=100),
    _=Depends(require_admin),
):
    if status and status not in jobs.STATUSES | {"REJECTED"}:
        raise HTTPException(400, "状态不支持")
    try:
        return submissions.list_records(_engine(), status=status, serial=serial, shop=shop,
                              start=start, end=end, page=page, page_size=pageSize)
    except AutomationError as error:
        _raise(error)


@router.get("/admin/requests/{event_id}")
def admin_request(event_id: str, _=Depends(require_admin)):
    try:
        return submissions.get_request(_engine(), event_id)
    except AutomationError as error:
        _raise(error)


@router.post("/admin/requests/{event_id}/resubmit")
def resubmit_request(event_id: str, file: UploadFile | None = File(None), user=Depends(require_admin)):
    try:
        engine = _engine()
        event = submissions.request_event(engine, event_id)
        item = submissions.request_detail(engine, event)
        if item.get("relatedJobId"):
            return {"jobId": item["relatedJobId"], "reused": True}
        if "resubmit" not in item["allowedActions"]:
            raise AutomationError("RESUBMIT_BLOCKED", item["nextStep"])
        _enabled()
        detail = event["detail"]
        principal = settings.submission_client(detail["clientId"])
        shop = detail.get("shopName")
        if shop and not principal.permits(shop):
            raise AutomationError("SHOP_FORBIDDEN", "原调用方已无该店铺权限")
        filename = detail["filename"]
        context = {}
        if file is not None:
            uploaded, content = _upload(file)
            if (uploaded != filename or not (shop or detail.get("fileSha256"))
                    or not submission_files.matches(content, detail)):
                raise AutomationError("UPLOAD_INVALID", "所选文件与原提交不一致，请选择当时的原 Excel。")
        if file is None or not detail.get("fileSha256"):
            try:
                original, context["planFile"] = submission_files.recover(engine, event)
            except AutomationError as error:
                if file is None or error.code != "ORIGINAL_REQUIRED":
                    raise
            else:
                if file is not None and original != content:
                    raise AutomationError("UPLOAD_INVALID", "所选文件与审批中保存的原 Excel 不一致。")
                content = original
        return _admit(engine, principal, detail["serialNumber"], filename, content, detail["requestId"],
                      context, expected_shop=shop, audit={"actor": user.username, "requestEventId": event_id})
    except AutomationError as error:
        _raise(error)
    except Exception as exc:
        log.error("FBA resubmission unavailable event=%s diagnostic=%s", event_id, diagnostic(exc))
        raise HTTPException(503, detail={"code": "INFRASTRUCTURE_UNAVAILABLE",
            "message": "暂时无法完成提交。请稍后再点「重新提交自动发货」，系统会先查已有任务。"}) from None


@router.get("/admin/jobs/{job_id}")
def admin_job(job_id: str, _=Depends(require_admin)):
    try:
        engine = _engine()
        return _admin_data(engine, _load(engine, job_id), detail=True)
    except AutomationError as error:
        _raise(error)


@router.post("/admin/jobs/{job_id}/retry")
def admin_retry(job_id: str, user=Depends(require_admin)):
    try:
        _enabled()
        engine = _engine()
        return _admin_data(engine, jobs.retry(engine, job_id, actor=user.username), detail=True)
    except AutomationError as error:
        _raise(error)


@router.get("/admin/jobs/{job_id}/product-problems")
def admin_product_problems(job_id: str, _=Depends(require_admin)):
    from . import product_problems
    try:
        engine = _engine()
        return product_problems.read(engine, _load(engine, job_id))
    except AutomationError as error:
        _raise(error)


@router.post("/admin/jobs/{job_id}/reconcile")
def admin_reconcile(job_id: str, user=Depends(require_admin)):
    try:
        engine = _engine()
        return _admin_data(engine, recovery.reconcile(engine, job_id, user.username), detail=True)
    except AutomationError as error:
        _raise(error)


@router.get("/admin/jobs/{job_id}/files/{kind}")
def admin_file(job_id: str, kind: str, _=Depends(require_admin)):
    try:
        engine = _engine()
        return _file(engine, _load(engine, job_id), kind)
    except AutomationError as error:
        _raise(error)


@router.post("/admin/jobs/{job_id}/confirm-absent")
def admin_confirm_absent(job_id: str, body: ConfirmAbsent, user=Depends(require_admin)):
    try:
        _enabled()
        engine = _engine()
        row = recovery.reconcile(engine, job_id, user.username, absent_check_id=body.checkId, recovery_target=body.target)
        if row["status"] != (jobs.MANUAL if body.target == "manual" else jobs.QUEUED):
            raise AutomationError("RECOVERY_BLOCKED", row["error_message"] or "无法确认未创建，请重新核实")
        return _admin_data(engine, row, detail=True)
    except AutomationError as error:
        _raise(error)


@router.post("/admin/jobs/{job_id}/force-manual")
def admin_force_manual(job_id: str, user=Depends(require_admin)):
    from .handoff import force_manual
    try:
        engine = _engine()
        return _admin_data(engine, force_manual(engine, job_id, user.username), detail=True)
    except AutomationError as error:
        _raise(error)
