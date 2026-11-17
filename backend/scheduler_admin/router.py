from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from auth.dependencies import require_admin
from auth.models import User
from database import get_db
from product_ops.models import ProductOpsAiImageSet
from prompt_gen import storage

from .service import (
    ManualRunBusy,
    apply_product_ops_queue_action,
    build_ai_generation_jobs,
    build_product_ops_auto_image_history,
    build_product_ops_bed_upload_queue,
    build_product_ops_generation_jobs,
    build_product_ops_queue,
    list_scheduler_run_logs,
    list_scheduler_jobs,
    load_product_ops_diagnostics,
    reconcile_product_ops_queue_to_baseline,
    resolve_product_ops_scan_options,
    save_job_setting,
    scheduler_summary,
    trigger_job_manually,
)
from .registry import JOB_ID_PRODUCT_OPS_ARTWORK_REQUEST_SCAN, get_job_definition


router = APIRouter(prefix="/api/admin/scheduler", tags=["scheduler-admin"])


class JobSettingUpdate(BaseModel):
    enabled: Optional[bool] = None
    trigger_type: Optional[str] = None
    interval_minutes: Optional[int] = None
    cron_day: Optional[str] = None
    cron_day_of_week: Optional[str] = None
    cron_hour: Optional[int] = None
    cron_minute: Optional[int] = None
    run_on_startup: Optional[bool] = None
    extra: Optional[Dict[str, Any]] = None


@router.get("/jobs")
def list_jobs(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    product_ops = None
    product_ops_error = None
    try:
        product_ops = load_product_ops_diagnostics(db)
    except Exception as exc:
        product_ops_error = str(exc)
    return {
        "scheduler": scheduler_summary(db),
        "jobs": list_scheduler_jobs(db),
        "product_ops": product_ops,
        "product_ops_error": product_ops_error,
    }


@router.put("/jobs/{job_id}")
def update_job(
    job_id: str,
    payload: JobSettingUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    
    prev_since = None
    if job_id == JOB_ID_PRODUCT_OPS_ARTWORK_REQUEST_SCAN:
        prev_since = resolve_product_ops_scan_options(db, job_id).get("request_trigger_since", "")
    try:
        row = save_job_setting(
            db,
            job_id,
            payload.dict(exclude_unset=True),
            updated_by_id=current_user.id,
            updated_by_name=current_user.full_name or current_user.username,
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="job not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    result = {"ok": True, "job_id": row.job_id}
    
    if job_id == JOB_ID_PRODUCT_OPS_ARTWORK_REQUEST_SCAN:
        new_since = resolve_product_ops_scan_options(db, job_id).get("request_trigger_since", "")
        if new_since and str(new_since) > str(prev_since or ""):
            try:
                result["movedOut"] = reconcile_product_ops_queue_to_baseline(db, new_since)
            except Exception as exc:
                result["movedOut"] = 0
                result["reconcileError"] = str(exc)[:200]
    return result


@router.post("/jobs/{job_id}/run")
def run_job_now(
    job_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_admin),
):
    """手动触发一次(admin):只放行 definition.manual_trigger 的任务。

    在 web 进程后台线程直接执行,立即返回 run_id;进度看 jobs/{job_id}/runs。
    正在执行中(含 scheduler 定时那次)返回 409。
    """
    try:
        return trigger_job_manually(
            db,
            job_id,
            triggered_by_name=current_user.full_name or current_user.username or "",
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="job not found")
    except ManualRunBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/jobs/{job_id}/runs")
def list_job_runs(
    job_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    limit: int = Query(20, ge=1, le=100),
):
    try:
        get_job_definition(job_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="job not found")
    return {"items": list_scheduler_run_logs(db, job_id, limit=limit)}


class QueueActionIn(BaseModel):
    skus: List[str]
    action: str  


@router.get("/product-ops/queue")
def product_ops_queue(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    status: str = Query("", max_length=32),
    search: str = Query("", max_length=100),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
):
    return build_product_ops_queue(db, status=status, search=search, page=page, size=size)


@router.post("/product-ops/queue/action")
def product_ops_queue_action(
    payload: QueueActionIn,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    if len(payload.skus) > 1000:
        raise HTTPException(400, "单次最多操作 1000 个 SKU")
    try:
        return apply_product_ops_queue_action(db, skus=payload.skus, action=payload.action)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/product-ops/generation-jobs")
def product_ops_generation_jobs(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    status: str = Query("", max_length=32),
    source: str = Query("", max_length=16),
    search: str = Query("", max_length=100),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
):
    return build_product_ops_generation_jobs(
        db,
        status=status,
        source=source,
        search=search,
        page=page,
        size=size,
    )


@router.get("/product-ops/bed-upload-queue")
def product_ops_bed_upload_queue(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    status: str = Query("", max_length=32),
    source: str = Query("", max_length=16),
    search: str = Query("", max_length=100),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
):
    return build_product_ops_bed_upload_queue(
        db,
        status=status,
        source=source,
        search=search,
        page=page,
        size=size,
    )


class GenerationJobCancelIn(BaseModel):
    jobId: int


class AiGenerationJobCancelIn(BaseModel):
    queueType: str
    jobId: int


@router.get("/ai-generation-jobs")
def ai_generation_jobs(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    status: str = Query("", max_length=32),
    source: str = Query("", max_length=16),
    queue_type: str = Query("", alias="queueType", max_length=32),
    search: str = Query("", max_length=100),
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
):
    return build_ai_generation_jobs(
        db,
        status=status,
        source=source,
        queue_type=queue_type,
        search=search,
        page=page,
        size=size,
    )


@router.post("/ai-generation-jobs/cancel")
def ai_generation_job_cancel(
    payload: AiGenerationJobCancelIn,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    try:
        if payload.queueType == "product_ops":
            from product_ops.generation_queue import cancel_generation_job

            row = cancel_generation_job(db, payload.jobId)
        elif payload.queueType == "prompt_gen":
            from prompt_gen.jobs import cancel_prompt_job

            row = cancel_prompt_job(db, payload.jobId)
        else:
            raise HTTPException(400, "未知的 AI 作图队列类型")
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {
        "ok": True,
        "queueType": payload.queueType,
        "id": int(row.id),
        "status": row.status,
    }


@router.post("/product-ops/generation-jobs/cancel")
def product_ops_generation_job_cancel(
    payload: GenerationJobCancelIn,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    """手工取消出图任务:只放行 queued / 租约已过期的孤儿 running(执行中的取不掉,拒绝)。"""
    from product_ops.generation_queue import cancel_generation_job

    try:
        row = cancel_generation_job(db, payload.jobId)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {"ok": True, "id": int(row.id), "status": row.status}


@router.get("/product-ops/diagnostics")
def product_ops_diagnostics(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    try:
        return load_product_ops_diagnostics(db)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.get("/product-ops/auto-image-history")
def product_ops_auto_image_history(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    return build_product_ops_auto_image_history(db, limit=limit, offset=offset)


@router.get("/product-ops/auto-image-history/{set_id}/images/{role}")
def product_ops_auto_image(
    set_id: int,
    role: str,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    image_set = (
        db.query(ProductOpsAiImageSet)
        .filter(
            ProductOpsAiImageSet.id == set_id,
            ProductOpsAiImageSet.source == "auto",
        )
        .first()
    )
    if not image_set:
        raise HTTPException(404, "AI 自动图版本不存在")
    try:
        images = json.loads(image_set.images_json or "[]")
    except Exception:
        images = []
    match = next(
        (
            im
            for im in images
            if isinstance(im, dict)
            and im.get("role") == role
            and im.get("ok")
            and im.get("path")
        ),
        None,
    )
    if not match:
        raise HTTPException(404, "该角色没有成功产出图")
    abs_path = storage.absolute_path(match["path"])
    if not abs_path.exists():
        raise HTTPException(404, "图片文件不存在或已被清理")
    return FileResponse(
        path=str(abs_path),
        media_type=storage.content_type_of(match["path"]),
        filename=match.get("filename") or f"{role}.png",
        headers={"Cache-Control": "private, max-age=86400"},
    )
