from datetime import date, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session
from auth.dependencies import get_current_active_user
from database import get_db
from .acl import get_profile, has_capability
from .expense_models import now
from .expenses import commit, settings, utc
from .job_models import RefreshJob
from .monitor_membership import is_monitored

router = APIRouter()


class RefreshInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: Literal["sales", "sp_ads", "sb_ads", "sd_ads", "summary", "events", "details", "operating_expenses", "listing_catalog", "inventory_history", "listing_history"]
    first: date | None = None
    last: date | None = None


def output(job, user=None):
    result = job.result
    if user is not None and isinstance(result, dict) and "domains" in result:
        excluded = set()
        if not has_capability(user, "ads"):
            excluded.update({"ads", "ads_amazon", "ads_erp", "sp_ads", "sb_ads", "sd_ads"})
        if not has_capability(user, "finance"):
            excluded.update({"balance", "operating_expenses"})
        result = {**result, "domains": {key: value for key, value in result["domains"].items() if key not in excluded}}
    return {"id": job.id, "job_id": job.id, "shop_id": job.profile_id, "source": job.source,
            "first": job.first, "last": job.last,
            "status": job.status, "result": result, "created_at": job.created_at,
            "started_at": job.started_at, "finished_at": job.finished_at}


@router.post("/shops/{shop_id}/refresh", status_code=202)
def refresh(shop_id: str, body: RefreshInput, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    profile = get_profile(db, user, shop_id, lock=True)
    if body.source in {"sp_ads", "sb_ads", "sd_ads"} and not has_capability(user, "ads"):
        raise HTTPException(403, "未获广告数据职责")
    if body.source == "operating_expenses" and not has_capability(user, "finance"):
        raise HTTPException(403, "未获财务数据职责")
    if not is_monitored(db, profile.id):
        raise HTTPException(409, "该店铺已移出监控，恢复监控后才能同步经营数据")
    if not settings().get("source_sync_enabled"):
        raise HTTPException(409, "来源同步尚未启用，当前显示已保存数据")
    if not profile.sid:
        raise HTTPException(409, "请先核验店铺业务身份SID")
    today = now().astimezone(ZoneInfo(profile.timezone or "Asia/Shanghai")).date()
    maximum = today if body.source in {"events", "inventory_history", "listing_history"} else today - timedelta(days=1)
    last = body.last or maximum
    first = body.first or (last - timedelta(days=29))
    if first > last or (last - first).days >= 366 or last > maximum:
        raise HTTPException(422, "刷新范围为1至366天，后台分段读取；事件及库存观察可含今天，销售和广告日报只支持已结束日期")
    previous = db.query(RefreshJob).filter_by(profile_id=shop_id, source=body.source).order_by(RefreshJob.created_at.desc()).first()
    if previous and previous.status in {"QUEUED", "RUNNING"}:
        if first < previous.first or last > previous.last:
            raise HTTPException(409, f"该来源正在同步{previous.first}至{previous.last}，完成后可同步所选范围")
        return output(previous, user)
    if previous and now() - utc(previous.created_at) < timedelta(seconds=60):
        raise HTTPException(429, "该店铺来源刚刷新，请稍后再试")
    job = RefreshJob(profile_id=shop_id, source=body.source, first=first, last=last, requested_by=user.id)
    db.add(job)
    commit(db)
    return output(job, user)


@router.get("/refresh-jobs/{job_id}")
def get_job(job_id: str, user=Depends(get_current_active_user), db: Session = Depends(get_db)):
    job = db.get(RefreshJob, job_id)
    if job is None:
        raise HTTPException(404, "刷新任务不存在")
    get_profile(db, user, job.profile_id)
    if job.source in {"sp_ads", "sb_ads", "sd_ads"} and not has_capability(user, "ads"):
        raise HTTPException(404, "刷新任务不存在")
    if job.source == "operating_expenses" and not has_capability(user, "finance"):
        raise HTTPException(404, "刷新任务不存在")
    return output(job, user)
