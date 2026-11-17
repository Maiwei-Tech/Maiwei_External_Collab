"""第19/20项共用原加急权限；查询不发送，补发复用稳定请求回执。"""
from typing import Literal
from uuid import UUID, uuid4
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session
from auth.dependencies import get_current_active_user
from database import get_db
from portal.menu_access import require_any_menu
from . import assignment_service, progress_service
from .progress_models import WarehouseUrgencyProgressNotice as Notice

router = APIRouter(dependencies=[Depends(require_any_menu("warehouse_qc", "warehouse_admin"))])
logger = logging.getLogger(__name__)
Kind = Literal["package", "po"]


class RetryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    version: int = Field(ge=0)
    confirmed_not_received: bool = False


@router.get("/work/{kind}/{source_id}/progress")
def list_progress(kind: Kind, source_id: int, offset: int = Query(0, ge=0, le=10000),
                  db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    try:
        return progress_service.notices(db, kind, source_id, user, offset)
    except HTTPException:
        raise
    except Exception:
        logger.exception("urgency.progress.read_failed kind=%s source=%s", kind, source_id)
        raise HTTPException(503, "进度暂时读取失败，请重试；不代表没有进度记录")


@router.post("/work/{kind}/{source_id}/progress/{notice_id}/retry")
def retry(kind: Kind, source_id: int, notice_id: int, req: RetryRequest,
          db: Session = Depends(get_db), user=Depends(get_current_active_user)):
    payload = {"kind": kind, "source_id": source_id, "notice_id": notice_id,
               **req.model_dump(mode="json", exclude={"request_id"})}

    def perform(_event):
        flag = progress_service._flag(db, kind, source_id)
        if flag is None:
            raise HTTPException(404, "原加急不存在")
        if user.id != flag.marked_by and not assignment_service.can_manage(db, user):
            raise HTTPException(403, "只有原设置人或云仓管理人员可以补发进度提醒")
        if flag.cancelled_at:
            raise HTTPException(409, "原加急已取消，不能补发")
        row = db.get(Notice, notice_id, with_for_update=True, populate_existing=True)
        if row is None or row.source_kind != kind or row.source_id != source_id:
            raise HTTPException(404, "提醒不属于本条加急")
        if row.version != req.version:
            raise HTTPException(409, "通知结果已更新，请刷新核对")
        if row.state not in ("failed", "unbound", "unavailable", "unknown"):
            raise HTTPException(409, "本条正在发送、已发送或已失效，不重复发送")
        if row.state == "unknown" and not req.confirmed_not_received:
            raise HTTPException(409, "结果未知，请先核对原设置人确实未收到")
        row.state, row.result_hint = "queued", "补发请求已保存，等待后台投递。"
        row.version += 1
        row.delivery_uuid, row.claimed_at = str(uuid4()), None
        return {"progress_notice_id": row.id}

    try:
        result, replayed = assignment_service.run_request(db, req.request_id, payload, user, "progress_retry", perform)
        db.commit()
        return {**result, "replayed": replayed}
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(503, "补发保存结果未确认，请先核对原请求回执")
