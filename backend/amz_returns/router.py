"""Authenticated report access; administrative actions only enqueue durable work."""
from datetime import date
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session
from auth.dependencies import get_current_active_user, require_admin
from auth.utils import is_admin
from database import get_db
from portal.menu_access import require_menu
from .models import ReturnsItem, ReturnsJob, ReturnsSetting
from . import routing
from .errors import TaskError
from .periods import ReturnsJobRequest
from .schemas import Confirmation, RunRequest, SendRequest, SettingRequest
from .service import db_now, enqueue, previous_delivery, scoped_jobs, serialize, visible_names
from .settings import Settings
from .storage import Storage

menu_access = require_menu("monthly_returns")
router = APIRouter(prefix="/api/amz-returns", tags=["月度退货分析"], dependencies=[Depends(menu_access)])


def shops_for(user, db):
    from .catalog import active_authorized_shops
    from .errors import TaskError
    try:
        return active_authorized_shops(db, visible_names(user, db))
    except TaskError as error:
        raise HTTPException(503, str(error)) from None


def find_job(job_id, user, db, *, lock=False):
    query = scoped_jobs(user, db).filter_by(id=job_id)
    if lock:
        query = query.with_for_update()
    job = query.first()
    if not job:
        raise HTTPException(404, "任务不存在或无店铺访问权限")
    return job


def read_report(job):
    if not job.checkpoint.get("report_sha256"):
        return None
    try:
        return Storage(Settings.load().data_directory).read(job.id, "report.json", job.checkpoint["report_sha256"])
    except (OSError, ValueError):
        raise HTTPException(503, "报告文件暂不可读或校验失败，请联系管理员检查共享存储") from None


@router.get("/meta")
def meta(user=Depends(get_current_active_user), db: Session=Depends(get_db)):
    return {"admin": is_admin(user), "shops": shops_for(user, db)}


@router.get("/settings")
def settings_get(user=Depends(require_admin), db: Session=Depends(get_db)):
    value = db.get(ReturnsSetting, 1)
    return {"shops": value.shops if value else [], "activation_month": value.activation_month if value else date.today().strftime("%Y-%m"), "send_enabled": bool(value and value.send_enabled), "digital_recipients": routing.configured_names(value)}


@router.get("/recipient-options")
def recipient_options(user=Depends(require_admin)):
    try:
        return {"names": sorted(routing.directory_accounts())}
    except TaskError as error:
        raise HTTPException(503, str(error)) from None


@router.put("/settings")
def settings_put(body: SettingRequest, user=Depends(require_admin), db: Session=Depends(get_db)):
    try:
        date.fromisoformat(body.activation_month + "-01")
    except ValueError:
        raise HTTPException(422, "启用月份不正确") from None
    value = db.get(ReturnsSetting, 1)
    existing_names = routing.configured_names(value)
    disabling_existing = bool(value and value.send_enabled and not body.send_enabled
                              and set(value.shops) == set(body.shops))
    db.commit()  
    if body.shops and not disabling_existing:
        if set(body.shops) - set(shops_for(user, db)):
            raise HTTPException(422, "只允许选择授权正常且站点一致的 UK、AU、DE 店铺")
        db.commit()
    if ("digital_recipients" in body.model_fields_set and body.digital_recipients
            and body.digital_recipients != existing_names):
        try:
            accounts = routing.directory_accounts(body.digital_recipients)
        except TaskError as error:
            raise HTTPException(503, str(error)) from None
        if set(body.digital_recipients) - accounts.keys():
            raise HTTPException(422, "数字化收件人须各自唯一匹配正常且不同的飞书账号")
    value = db.get(ReturnsSetting, 1, populate_existing=True)
    if value is None:
        value = ReturnsSetting(id=1)
        db.add(value)
    for key, val in body.model_dump().items():
        if key == "digital_recipients" and (key not in body.model_fields_set or val == existing_names):
            continue
        setattr(value, key, val)
    value.updated_by = user.id
    db.commit()
    return settings_get(user, db)


@router.get("/jobs")
def jobs(month: str | None=None, shop: str | None=None, page: int=Query(1, ge=1), size: int=Query(20, ge=1, le=100), user=Depends(get_current_active_user), db: Session=Depends(get_db)):
    query = scoped_jobs(user, db)
    if month:
        query = query.filter_by(month=month)
    if shop:
        query = query.filter_by(shop=shop)
    return {"total": query.count(), "items": [serialize(job) for job in query.order_by(ReturnsJob.created_at.desc()).offset((page-1)*size).limit(size)]}


@router.post("/jobs")
def create(body: RunRequest, user=Depends(require_admin), db: Session=Depends(get_db)):
    if body.shops and set(body.shops) - set(shops_for(user, db)):
        raise HTTPException(422, "包含未授权、授权异常或不支持的店铺，请刷新店铺列表后重试")
    
    try:
        for shop in body.shops:
            if ReturnsJobRequest(shop=shop, month=body.month).resolve()["through"]:
                raise ValueError("只支持已结束的完整月份")
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return {"items": [serialize(enqueue(db, shop, body.month, Settings.load().minimax_model, user.id)) for shop in body.shops]}


@router.get("/jobs/{job_id}")
def detail(job_id: str, user=Depends(get_current_active_user), db: Session=Depends(get_db)):
    from sqlalchemy import func
    job = find_job(job_id, user, db)
    counts = dict(db.query(ReturnsItem.status, func.count()).filter_by(job_id=job.id).group_by(ReturnsItem.status).all())
    result = serialize(job)
    result.update(progress=counts, recipient=routing.recipient_view(db, job), report=read_report(job), previous_delivery=bool(previous_delivery(db, job)))
    return result


@router.get("/jobs/{job_id}/download")
def download(job_id: str, user=Depends(get_current_active_user), db: Session=Depends(get_db)):
    from .analysis_rules import markdown_report
    job = find_job(job_id, user, db)
    report = read_report(job)
    if report is None:
        raise HTTPException(409, "报告尚未生成")
    context = f"{job.summary.get('review', 0)} 条待人工确认；数据完整，AI 分析仍需人工复核。"
    content = markdown_report(report, title=f"{job.shop} {job.month} 月度退货分析", context=context)
    return Response(content, media_type="text/markdown; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{job.shop}-{job.month}-returns.md"', "Cache-Control": "private, no-store"})


@router.post("/jobs/{job_id}/resume")
def resume(job_id: str, body: Confirmation, user=Depends(require_admin), db: Session=Depends(get_db)):
    job = find_job(job_id, user, db, lock=True)
    if job.status != "paused" or job.stage == "sending":
        raise HTTPException(409, "仅可继续已暂停的任务；发送结果未知时禁止重发")
    job.status, job.error_code, job.failures, job.failure_since = "queued", None, 0, None
    job.next_run_at, job.updated_at, job.message = db_now(db), db_now(db), "已排队继续，保留逐条尝试次数和已完成结果"
    db.commit()
    return serialize(job)


@router.post("/jobs/{job_id}/send")
def send(job_id: str, body: SendRequest, user=Depends(require_admin), db: Session=Depends(get_db)):
    job = find_job(job_id, user, db, lock=True)
    settings = db.get(ReturnsSetting, 1)
    if not settings or not settings.send_enabled:
        raise HTTPException(409, "请先在任务配置中开启发送总开关")
    if job.status not in ("ready", "partial") or not job.data_complete:
        raise HTTPException(409, "只有数据完整且已生成的报告可发送")
    if job.status == "partial" and not body.allow_partial:
        raise HTTPException(409, "需要单独确认发送包含待人工核对记录的部分分析")
    if previous_delivery(db, job):
        raise HTTPException(409, "历史期间已发送或结果未知，禁止重复发送")
    read_report(job)  
    job.checkpoint = {**job.checkpoint, "allow_partial_send": body.allow_partial, "send_requested_by": user.id}
    job.stage, job.status, job.next_run_at, job.message = "delivery", "queued", db_now(db), "已排队发送；发送前再次核对收件人和发送记录"
    db.commit()
    return serialize(job)
