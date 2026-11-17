"""See the collaboration README for environment and data scope."""
import asyncio
import json
import logging
import re
from contextlib import contextmanager
from typing import Literal, Optional, List

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse, Response
from sqlalchemy.orm import Session

import database as _db
from database import get_db
from auth.models import User
from auth.dependencies import (
    get_current_active_user,
    oauth2_scheme,
    authenticate_eager,
)
from auth.utils import is_admin

from listing.db import get_db_engine as get_listing_engine
from purchase_warehouse.qc import lingxing_images

from prompt_gen import storage, sku_picker
from prompt_gen.job_assets import cleanup_asset_paths, safe_asset_path
from prompt_gen.models import PromptGenHistory, PromptGenMegaHistory, PromptGenDrawDevHistory, PromptGenJob
from prompt_gen.schemas import (
    AnalyzeRequest, HistoryRow, HistoryListResponse,
    RegenerateRequest, RegenerateResponse,
    AnalyzeDevRequest, MegaHistoryRow, MegaHistoryListResponse,
    MegaRegenerateRequest, MegaRegenerateResponse,
    DrawDevPromptsRequest, DrawDevImagesRequest, DrawDevFullJobRequest,
    DrawDevHistoryRow, DrawDevHistoryListResponse,
    DrawDevEditRequest, DrawDevEditResponse,
    DrawDevInsightsCnUpdate,
    VNextHistoryFeedbackRequest, VNextHistoryReviewRequest,
    DrawDevRegenerateRequest,
    PromptGenJobEnqueued, PromptGenJobOut, PromptGenFullJobEnqueued,
    PromptGenJobListResponse,
    LingxingSkuSearchResponse, LingxingSkuInput, LingxingQcImages,
)
from prompt_gen.jobs import (
    JOB_DRAWDEV_FULL,
    JOB_DRAWDEV_IMAGES,
    JOB_DRAWDEV_PROMPTS,
    cancel_user_drawdev_job,
    dismiss_user_drawdev_job,
    drawdev_engine_clause,
    drawdev_job_to_detail,
    drawdev_job_to_summary,
    enqueue_drawdev_full_job,
    enqueue_prompt_job,
    list_user_drawdev_jobs,
    mark_drawdev_job_notification_read,
    prompt_job_position,
    prompt_job_to_payload,
    schedule_prompt_gen_worker,
)
from prompt_gen.service import (
    stream_analyze,
    row_to_payload,
    regenerate_prompt,
    stream_analyze_dev,
    row_to_mega_payload,
    regenerate_mega_prompt,
    apply_mega_regen,
    stream_draw_dev_prompts,
    stream_draw_dev_images,
    row_to_drawdev_payload,
    fetch_draw_dev_file,
    edit_draw_dev_image,
    apply_drawdev_image_replace,
    regenerate_draw_dev_prompts,
    UpstreamError,
)
from prompt_gen.vnext_bridge import VNextBridgeError, VNextClient, vnext_bridge_enabled
from prompt_gen.vnext_workstation import (
    current_version,
    history_images,
    history_project_id,
    history_synced_version_map,
    is_vnext_history,
    prepare_delivery_images,
    project_state,
    reconcile_history,
)


router = APIRouter(prefix="/api/prompt-gen", tags=["Prompt 生成"])
logger = logging.getLogger("prompt_gen.drawdev_queue")


def _readable_prompt_job(db: Session, job_id: int, user: User) -> PromptGenJob:
    row = db.query(PromptGenJob).filter(PromptGenJob.id == int(job_id)).first()
    if row is None:
        raise HTTPException(404, "任务不存在")
    if int(row.requested_by_id) != int(user.id) and not is_admin(user):
        raise HTTPException(403, "只能查看自己的任务")
    return row


def _readable_drawdev_job(db: Session, job_id: int, user: User) -> PromptGenJob:
    row = _readable_prompt_job(db, job_id, user)
    if row.job_type != JOB_DRAWDEV_FULL:
        raise HTTPException(404, "任务不存在")
    return row


def _drawdev_job_asset_response(rel_path: object, *, mutable: bool = False) -> FileResponse:
    try:
        target = safe_asset_path(str(rel_path or ""))
    except (OSError, RuntimeError, storage.StorageError) as exc:
        raise HTTPException(404, "任务图片不存在") from exc
    if not target.is_file():
        raise HTTPException(404, "任务图片不存在")
    return FileResponse(
        path=str(target),
        media_type=storage.content_type_of(str(rel_path or "")),
        headers={"Cache-Control": "private, no-store" if mutable else "private, max-age=86400"},
    )


@contextmanager
def _short_session():
    """短 session — 验权 / 落库用,用完即关。

    给 mega-regenerate / draw-dev/edit 这类「同步等上游 40-90s」的端点用:
    绝不在上游长调用期间持有 DB 连接(否则并发占满主库连接池,见 6.5.1 流式端点同款修复)。
    """
    s = _db.SessionLocal()
    try:
        yield s
    finally:
        s.close()


def _visible_drawdev_history_query(db: Session):
    
    
    return db.query(PromptGenDrawDevHistory).filter(PromptGenDrawDevHistory.uploader_id > 0)


def _get_visible_drawdev_history(db: Session, row_id: int):
    return (
        _visible_drawdev_history_query(db)
        .filter(PromptGenDrawDevHistory.id == row_id)
        .first()
    )


def _vnext_history_context(row_id: int, user_id: int, *, mutate: bool = False):
    """Return trusted row data, then release the DB connection before vNext I/O."""
    with _short_session() as db:
        row = _get_visible_drawdev_history(db, row_id)
        if row is None:
            raise HTTPException(404, "记录不存在")
        if mutate:
            user = db.get(User, user_id)
            if row.uploader_id != user_id and not is_admin(user):
                raise HTTPException(403, "只能修改自己的记录")
        try:
            project_id = history_project_id(row)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return project_id, history_images(row), history_synced_version_map(row)


def _vnext_http_error(exc: VNextBridgeError) -> HTTPException:
    return HTTPException(exc.status_code, str(exc))


def _err(
    status: int,
    error_type: str,
    message: str,
    errors: Optional[List[str]] = None,
    user_hint: Optional[str] = None,
) -> JSONResponse:
    body = {"ok": False, "error_type": error_type, "message": message}
    if errors:
        body["errors"] = errors
    if user_hint:
        body["user_hint"] = user_hint
    return JSONResponse(status_code=status, content=body)


@router.post("/analyze")
async def analyze(
    payload: AnalyzeRequest,
    token: str = Depends(oauth2_scheme),
):
    """
    NDJSON 流式分析端点 — 透传上游事件给前端渐进渲染。

    事件序列(典型):
      analysis_cn → analysis_en → angle_plan → 5×image_prompt → (warning?) →
      persisted(后端落库后补的) → done

    前端用 fetch().body.getReader() 按行读取。校验错误(图片格式 / size)
    走流内 error 事件,不再走 HTTP 4xx — 因为已经切到流式 200。

    ── 6.5.1 修复 ──
    不再用 yield-based Depends(get_db) + get_current_active_user — 它们会让
    db session 持续整个流(10-50s),并发 >15 撑爆连接池(pool 5 + overflow 10)。
    改为:函数体内 authenticate_eager 短 session 验 user 立即关;落库时由
    stream_analyze 内部再开短 session,只占毫秒级。
    """
    uploader_id, uploader_name = authenticate_eager(token)
    return StreamingResponse(
        stream_analyze(
            product_name=payload.product_name,
            image_b64=payload.image.base64,
            image_filename=payload.image.filename,
            uploader_id=uploader_id,
            uploader_name=uploader_name,
        ),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  
        },
    )


@router.post("/regenerate", response_model=RegenerateResponse)
async def regenerate(
    payload: RegenerateRequest,
    _: User = Depends(get_current_active_user),  
):
    """单角度刷新 — 不持久化, 只转发上游再返回前端。

    上游 ~3-5s 同步返回新版 {prompt, prompt_cn}。
    用 temperature=0.7,所以每次哪怕同样输入也会出不同结果。
    """
    try:
        return await regenerate_prompt(payload.model_dump())
    except UpstreamError as e:
        
        return _err(e.status, e.error_type, e.message)


@router.post("/analyze-dev")
async def analyze_dev_endpoint(
    payload: AnalyzeDevRequest,
    token: str = Depends(oauth2_scheme),
):
    """整图 mega prompt — NDJSON 流式透传上游 /api/v1/analyze-dev + 成功自动收录。

    上传产品图 + 名 + 尺寸(+ 可选竞品 URL)→ 一段可直接粘进 ChatGPT Image 2 的
    英文 mega prompt(一次出 6 张色调统一图)+ 中文审阅镜像 + composer metadata。

    事件序列(透传上游, 见 draw analyze-dev-api 文档 §3):
      analysis_en → analysis_cn → competitor?(仅传 url 时)→ megaprompt →
      megaprompt_cn → persisted(成功落库后补)→ done;失败走流内 error(HTTP 仍 200)。

    收录:成功(有 megaprompt_en)自动落 prompt_gen_mega_history + 存图(独立于
    「分析」历史表);PROMPT_ERROR 等失败不收录。鉴权用 authenticate_eager 短 session
    验完即关 —— 不能用 yield-based Depends,会让 db session 持续整个流(参考 /analyze 6.5.1)。
    """
    uploader_id, uploader_name = authenticate_eager(token)
    return StreamingResponse(
        stream_analyze_dev(
            product_name=payload.product_name,
            dimensions=payload.dimensions,
            image_b64=payload.image.base64,
            image_filename=payload.image.filename,
            uploader_id=uploader_id,
            uploader_name=uploader_name,
            competitor_url=payload.competitor_url,
        ),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  
        },
    )


@router.post("/mega-regenerate", response_model=MegaRegenerateResponse)
async def mega_regenerate(
    payload: MegaRegenerateRequest,
    token: str = Depends(oauth2_scheme),
):
    """整图 mega prompt 重生成 — 编辑 5 个风格旋钮 + hint, 只重跑上游 composer。

    同步代理上游 /api/v1/analyze-dev/regenerate(~40-60s):不重跑 vision、不重传图、
    不抓竞品。成功后**覆盖式更新** history_id 对应的 mega-history 行(megaprompt_en/cn
    + metadata_json),competitor_insights* / analysis_* / 图片不动 → 自动保留。
    落库限本人或 admin(同 DELETE 的 owner-only),且 ACL 先于上游调用 —— 无权用户
    不必白等 40-60s。

    6.5.1 同款:authenticate_eager + _short_session,验权/落库各开毫秒级短 session,
    上游 40-60s 期间不持有任何 DB 连接(避免并发占满主库连接池)。
    """
    uid, _name = authenticate_eager(token)
    
    with _short_session() as s:
        row = s.query(PromptGenMegaHistory).filter(
            PromptGenMegaHistory.id == payload.history_id
        ).first()
        if not row:
            raise HTTPException(404, "记录不存在")
        user = s.get(User, uid)
        if row.uploader_id != uid and not is_admin(user):
            raise HTTPException(403, "只能重生成并保存自己的记录")

    upstream_body = {
        "product_name": payload.product_name,
        "dimensions": payload.dimensions,
        "analysis_en": payload.analysis_en,
        "metadata": payload.metadata.model_dump(),
    }
    if payload.hint:
        upstream_body["hint"] = payload.hint

    try:
        res = await regenerate_mega_prompt(upstream_body)
    except UpstreamError as e:
        return _err(e.status, e.error_type, e.message)

    new_en = res.get("megaprompt_en") or ""
    new_cn = res.get("megaprompt_cn") or ""
    new_md = res.get("metadata") or payload.metadata.model_dump()
    out = {
        "ok": bool(res.get("ok", True)),
        "megaprompt_en": new_en,
        "megaprompt_cn": new_cn,
        "metadata": new_md,
        "metadata_cn": res.get("metadata_cn") or {},
        "warnings": res.get("warnings") or [],
    }
    
    if new_en:
        with _short_session() as s2:
            row2 = s2.query(PromptGenMegaHistory).filter(
                PromptGenMegaHistory.id == payload.history_id
            ).first()
            if row2:
                out["history"] = apply_mega_regen(
                    s2, row2,
                    megaprompt_en=new_en,
                    megaprompt_cn=new_cn,
                    metadata=new_md,
                )
    return out


@router.get("/history", response_model=HistoryListResponse)
def list_history(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    q: Optional[str] = Query(None, description="模糊搜索 product_name"),
    mine: int = Query(0, description="=1 只看自己上传"),
):
    qry = db.query(PromptGenHistory)
    if mine == 1:
        qry = qry.filter(PromptGenHistory.uploader_id == user.id)
    if q:
        qry = qry.filter(PromptGenHistory.product_name.like(f"%{q}%"))

    total = qry.count()
    rows = (
        qry.order_by(PromptGenHistory.created_at.desc(), PromptGenHistory.id.desc())
           .offset(offset)
           .limit(limit)
           .all()
    )
    return {
        "items": [row_to_payload(r) for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/history/{row_id}", response_model=HistoryRow)
def get_history(
    row_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    row = db.query(PromptGenHistory).filter(PromptGenHistory.id == row_id).first()
    if not row:
        raise HTTPException(404, "记录不存在")
    return row_to_payload(row)


def _history_image_response(path, relative_path, filename, size, *, cache_control="private, max-age=86400"):
    mime = storage.content_type_of(relative_path)
    if size == "thumb":
        from local_image_store import thumbnail
        try:
            path = thumbnail(path)
            mime = "image/jpeg"
            filename = "preview.jpg"
        except (OSError, ValueError):
            
            pass
    return FileResponse(path=str(path), media_type=mime, filename=filename,
                        headers={"Cache-Control": cache_control, "Vary": "Authorization, Cookie",
                                 "X-Content-Type-Options": "nosniff"})


@router.get("/history/{row_id}/image")
def get_history_image(
    row_id: int,
    size: str = Query("full", pattern="^(full|thumb)$"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),  
):
    row = db.query(PromptGenHistory).filter(PromptGenHistory.id == row_id).first()
    if not row:
        raise HTTPException(404, "记录不存在")
    abs_path = storage.absolute_path(row.image_path)
    if not abs_path.exists():
        raise HTTPException(404, "图片文件不存在(可能已被清理)")
    return _history_image_response(abs_path, row.image_path, row.image_filename, size)


@router.delete("/history/{row_id}")
def delete_history(
    row_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    row = db.query(PromptGenHistory).filter(PromptGenHistory.id == row_id).first()
    if not row:
        raise HTTPException(404, "记录不存在")
    if row.uploader_id != user.id and not is_admin(user):
        raise HTTPException(403, "只能删除自己的记录")

    
    try:
        abs_path = storage.absolute_path(row.image_path)
        if abs_path.exists():
            abs_path.unlink()
    except Exception as e:
        print(f"[prompt_gen] 删图失败(忽略): {e}")

    db.delete(row)
    db.commit()
    return {"success": True}







@router.get("/mega-history", response_model=MegaHistoryListResponse)
def list_mega_history(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    q: Optional[str] = Query(None, description="模糊搜索 product_name"),
    mine: int = Query(0, description="=1 只看自己上传"),
):
    qry = db.query(PromptGenMegaHistory)
    if mine == 1:
        qry = qry.filter(PromptGenMegaHistory.uploader_id == user.id)
    if q:
        qry = qry.filter(PromptGenMegaHistory.product_name.like(f"%{q}%"))

    total = qry.count()
    rows = (
        qry.order_by(PromptGenMegaHistory.created_at.desc(), PromptGenMegaHistory.id.desc())
           .offset(offset)
           .limit(limit)
           .all()
    )
    return {
        "items": [row_to_mega_payload(r) for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/mega-history/{row_id}", response_model=MegaHistoryRow)
def get_mega_history(
    row_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    row = db.query(PromptGenMegaHistory).filter(PromptGenMegaHistory.id == row_id).first()
    if not row:
        raise HTTPException(404, "记录不存在")
    return row_to_mega_payload(row)


@router.get("/mega-history/{row_id}/image")
def get_mega_history_image(
    row_id: int,
    size: str = Query("full", pattern="^(full|thumb)$"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),  
):
    row = db.query(PromptGenMegaHistory).filter(PromptGenMegaHistory.id == row_id).first()
    if not row:
        raise HTTPException(404, "记录不存在")
    abs_path = storage.absolute_path(row.image_path)
    if not abs_path.exists():
        raise HTTPException(404, "图片文件不存在(可能已被清理)")
    return _history_image_response(abs_path, row.image_path, row.image_filename, size)


@router.delete("/mega-history/{row_id}")
def delete_mega_history(
    row_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    row = db.query(PromptGenMegaHistory).filter(PromptGenMegaHistory.id == row_id).first()
    if not row:
        raise HTTPException(404, "记录不存在")
    if row.uploader_id != user.id and not is_admin(user):
        raise HTTPException(403, "只能删除自己的记录")

    
    try:
        abs_path = storage.absolute_path(row.image_path)
        if abs_path.exists():
            abs_path.unlink()
    except Exception as e:
        print(f"[prompt_gen] mega 删图失败(忽略): {e}")

    db.delete(row)
    db.commit()
    return {"success": True}









_DD_BATCH_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
_DD_FILE_RE = re.compile(r"[A-Za-z0-9._-]{1,128}\.(?:png|jpg|jpeg|webp)")


@router.get("/jobs/draw-dev/capabilities")
async def draw_dev_capabilities(
    _user: User = Depends(get_current_active_user),
):
    return {"vnext_available": vnext_bridge_enabled()}


@router.post("/jobs/draw-dev/full", response_model=PromptGenFullJobEnqueued)
async def enqueue_draw_dev_full_job(
    payload: DrawDevFullJobRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    if payload.engine == "vnext" and not vnext_bridge_enabled():
        raise HTTPException(status_code=503, detail="测试版暂未开放，请先用「套图直出」")
    
    
    body = payload.model_dump(exclude={"request_key", "image"})
    row, created = enqueue_drawdev_full_job(
        db,
        payload=body,
        request_key=payload.request_key,
        requested_by_id=user.id,
        requested_by_name=user.full_name or user.username or "",
    )
    schedule_prompt_gen_worker()
    return {**drawdev_job_to_summary(db, row), "created": created}


@router.post("/jobs/draw-dev/prompts", response_model=PromptGenJobEnqueued)
async def enqueue_draw_dev_prompts_job(
    payload: DrawDevPromptsRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    row = enqueue_prompt_job(
        db,
        job_type=JOB_DRAWDEV_PROMPTS,
        payload=payload.model_dump(),
        requested_by_id=user.id,
        requested_by_name=user.full_name or user.username or "",
    )
    position = prompt_job_position(db, int(row.id))
    schedule_prompt_gen_worker()
    return {
        "id": row.id,
        "job_type": row.job_type,
        "status": row.status,
        "position": position,
    }


@router.post("/jobs/draw-dev/images", response_model=PromptGenJobEnqueued)
async def enqueue_draw_dev_images_job(
    payload: DrawDevImagesRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    row = enqueue_prompt_job(
        db,
        job_type=JOB_DRAWDEV_IMAGES,
        payload=payload.model_dump(),
        requested_by_id=user.id,
        requested_by_name=user.full_name or user.username or "",
    )
    position = prompt_job_position(db, int(row.id))
    schedule_prompt_gen_worker()
    return {
        "id": row.id,
        "job_type": row.job_type,
        "status": row.status,
        "position": position,
    }


@router.get("/jobs/mine", response_model=PromptGenJobListResponse)
def list_my_prompt_gen_jobs(
    view: Literal["recent", "all"] = Query("recent"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    engine: Optional[Literal["legacy", "vnext"]] = Query(
        None, description="legacy=「套图直出」/ vnext=「套图直出 测试版」;不传=全部"
    ),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    rows, total, active_count = list_user_drawdev_jobs(
        db,
        user.id,
        view=view,
        limit=limit,
        offset=offset,
        engine=engine,
    )
    return {
        "items": [drawdev_job_to_summary(db, row) for row in rows],
        "total": total,
        "active_count": active_count,
        "limit": limit,
        "offset": offset,
    }


@router.post("/jobs/{job_id}/notification-read")
def read_prompt_gen_job_notification(
    job_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    try:
        mark_drawdev_job_notification_read(
            db,
            job_id,
            requested_by_id=user.id,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"success": True}


@router.post("/jobs/{job_id}/cancel")
def cancel_prompt_gen_job_for_owner(
    job_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    try:
        row = cancel_user_drawdev_job(
            db,
            job_id,
            requested_by_id=user.id,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"success": True, "job": drawdev_job_to_summary(db, row)}


@router.post("/jobs/{job_id}/dismiss")
def dismiss_prompt_gen_job_for_owner(
    job_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    try:
        _row, cleanup = dismiss_user_drawdev_job(
            db,
            job_id,
            requested_by_id=user.id,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"success": True, "cleanup_pending": bool(cleanup.get("failed"))}


@router.get("/jobs/{job_id}/input-image/{slot:path}")
def get_prompt_gen_job_input_image(
    job_id: int,
    slot: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    row = _readable_drawdev_job(db, job_id, user)
    try:
        snapshot = json.loads(row.input_snapshot_json or "{}")
    except (TypeError, ValueError):
        snapshot = {}
    images = snapshot.get("images") if isinstance(snapshot, dict) else None
    if not isinstance(images, list):
        images = []
    match = None
    for index, image in enumerate(images):
        if not isinstance(image, dict):
            continue
        image_slot = str(
            image.get("slot")
            or ("primary" if index == 0 else f"reference_{index}")
        )[:64]
        if image_slot == slot:
            match = image
            break
    if not match or not match.get("path"):
        raise HTTPException(404, "任务输入图不存在")
    return _drawdev_job_asset_response(match["path"])


@router.get("/jobs/{job_id}/progress-image/{role:path}")
def get_prompt_gen_job_progress_image(
    job_id: int,
    role: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    row = _readable_drawdev_job(db, job_id, user)
    try:
        events = json.loads(row.events_json or "[]")
    except (TypeError, ValueError):
        events = []
    if not isinstance(events, list):
        events = []
    match = next(
        (
            event
            for event in reversed(events)
            if isinstance(event, dict)
            and event.get("type") == "image"
            and str(event.get("role") or "") == role
        ),
        None,
    )
    if not match or not match.get("ok") or not match.get("path"):
        raise HTTPException(404, "任务进度图不存在")
    return _drawdev_job_asset_response(match["path"], mutable=True)


@router.get("/jobs/{job_id}", response_model=PromptGenJobOut)
def get_prompt_gen_job(
    job_id: int,
    restore: bool = Query(False),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    row = _readable_prompt_job(db, job_id, user)
    position = prompt_job_position(db, job_id)
    if row.job_type != JOB_DRAWDEV_FULL:
        return prompt_job_to_payload(row, position=position)
    detail = drawdev_job_to_detail(row, position=position)
    if restore:
        logger.info(
            "event=job.restore.read job_id=%s user_id=%s phase=%s event_count=%s",
            row.id,
            user.id,
            row.phase,
            len(detail["events"]),
        )
    return detail


@router.post("/draw-dev/prompts")
async def draw_dev_prompts_endpoint(
    payload: DrawDevPromptsRequest,
    token: str = Depends(oauth2_scheme),
):
    """套图直出 第一步 — NDJSON 流式透传上游 /api/v1/draw-dev/prompts(不落库)。

    图+名+尺寸(+可选竞品 URL)→ 6 段独立角色 prompt + metadata + 竞品洞察。
    鉴权用 authenticate_eager(短 session 验完即关,不持流;参考 /analyze 6.5.1)。
    第一步不落库 —— 收录发生在第二步出图成功之后。
    """
    authenticate_eager(token)  
    return StreamingResponse(
        stream_draw_dev_prompts(
            product_name=payload.product_name,
            dimensions=payload.dimensions,
            input_images=[img.model_dump() for img in payload.input_images],
            competitor_url=payload.competitor_url,
        ),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/draw-dev/images")
async def draw_dev_images_endpoint(
    payload: DrawDevImagesRequest,
    token: str = Depends(oauth2_scheme),
):
    """套图直出 第二步 — NDJSON 流式透传上游 /api/v1/draw-dev/images + 出图成功落库。

    6 段(可编辑过的)prompt + 产品图 → 6 张图;逐张 image 事件的 url 改写成本服务
    即时代理路径(/draw-dev/file/...)。出≥1 张图自动落 prompt_gen_drawdev_history。
    context 字段仅用于落库,不转发上游。鉴权同上(authenticate_eager 短 session)。
    """
    uploader_id, uploader_name = authenticate_eager(token)
    return StreamingResponse(
        stream_draw_dev_images(
            input_images=[img.model_dump() for img in payload.input_images],
            prompts=[p.model_dump() for p in payload.prompts],
            context=payload.context.model_dump(),
            uploader_id=uploader_id,
            uploader_name=uploader_name,
        ),
        media_type="application/x-ndjson",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/draw-dev/regenerate")
async def draw_dev_regenerate_endpoint(
    payload: DrawDevRegenerateRequest,
    token: str = Depends(oauth2_scheme),
):
    """套图直出 重出 — 改 5 风格锚点 + hint,复用同一套图重写 prompt(仅 composer,~1.5-2.5min)。

    同步代理上游 /api/v1/draw-dev/regenerate:不重跑视觉/竞品。**不落库**(prompt 还没出图,
    落库发生在随后第二步出图)。鉴权同 /prompts(authenticate_eager,任一登录用户)。回传 prompts
    后前端用它接力第二步出图。
    """
    authenticate_eager(token)  
    upstream_body = {
        "product_name": payload.product_name,
        "dimensions": payload.dimensions,
        "analysis_en": payload.analysis_en,
        "metadata": payload.metadata.model_dump(),
    }
    if payload.hint:
        upstream_body["hint"] = payload.hint
    if payload.roles:
        upstream_body["roles"] = payload.roles

    try:
        res = await regenerate_draw_dev_prompts(upstream_body)
    except UpstreamError as e:
        return _err(e.status, e.error_type, e.message)

    return {
        "ok": bool(res.get("ok", True)),
        "prompts": [
            {"role": p.get("role") or "", "prompt_en": p.get("prompt_en") or ""}
            for p in (res.get("prompts") or [])
            if isinstance(p, dict)
        ],
        "metadata": res.get("metadata") or payload.metadata.model_dump(),
        "metadata_cn": res.get("metadata_cn") or {},
        "warnings": res.get("warnings") or [],
    }


@router.get("/draw-dev/file/{batch}/{filename}")
async def draw_dev_file(
    batch: str,
    filename: str,
    user: User = Depends(get_current_active_user),
):
    """出图过程中即时代理 draw 后端产出图(/dl-file/<batch>/<role>_0.png)。

    浏览器够不着 draw 内网、也带不了 bearer,经此鉴权代理回源 → 前端渐进显示。
    仅临时用;落库后历史走 /drawdev-history/{id}/image/{role} 读本地存的图。
    batch/filename 严格白名单防路径穿越。
    """
    if not _DD_BATCH_RE.fullmatch(batch) or not _DD_FILE_RE.fullmatch(filename):
        raise HTTPException(400, "非法路径")
    try:
        status, content = await fetch_draw_dev_file(batch, filename)
    except Exception as e:
        raise HTTPException(502, f"回源失败: {e}")
    if status != 200 or not content:
        raise HTTPException(404, "图片不存在或已过期")
    return Response(content=content, media_type=storage.content_type_of(filename))


@router.get("/drawdev-history", response_model=DrawDevHistoryListResponse)
def list_drawdev_history(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    q: Optional[str] = Query(None, description="模糊搜索 product_name"),
    mine: int = Query(0, description="=1 只看自己上传"),
    engine: Optional[Literal["legacy", "vnext"]] = Query(
        None, description="legacy=「套图直出」/ vnext=「套图直出 测试版」;不传=全部"
    ),
):
    qry = _visible_drawdev_history_query(db)
    if mine == 1:
        qry = qry.filter(PromptGenDrawDevHistory.uploader_id == user.id)
    if q:
        qry = qry.filter(PromptGenDrawDevHistory.product_name.like(f"%{q}%"))
    if engine:
        qry = qry.filter(
            drawdev_engine_clause(PromptGenDrawDevHistory.input_snapshot_json, engine)
        )

    total = qry.count()
    rows = (
        qry.order_by(PromptGenDrawDevHistory.created_at.desc(), PromptGenDrawDevHistory.id.desc())
           .offset(offset)
           .limit(limit)
           .all()
    )
    return {
        "items": [row_to_drawdev_payload(r) for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/drawdev-history/{row_id}", response_model=DrawDevHistoryRow)
def get_drawdev_history(
    row_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    row = _get_visible_drawdev_history(db, row_id)
    if not row:
        raise HTTPException(404, "记录不存在")
    return row_to_drawdev_payload(row)


@router.get("/drawdev-history/{row_id}/image")
def get_drawdev_history_image(
    row_id: int,
    slot: Optional[str] = Query(None, description="输入图 slot;缺省取 primary/旧主图"),
    size: str = Query("full", pattern="^(full|thumb)$"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),  
):
    """输入产品图(原图 / 参考图)。"""
    row = _get_visible_drawdev_history(db, row_id)
    if not row:
        raise HTTPException(404, "记录不存在")

    rel_path = row.image_path
    filename = row.image_filename
    try:
        input_images = json.loads(getattr(row, "input_images_json", "[]") or "[]")
        if isinstance(input_images, list) and input_images:
            target = None
            if slot:
                target = next(
                    (im for im in input_images if isinstance(im, dict) and im.get("slot") == slot),
                    None,
                )
                if target is None:
                    raise HTTPException(404, "输入图不存在")
            else:
                target = next(
                    (im for im in input_images if isinstance(im, dict) and im.get("slot") == "primary"),
                    None,
                ) or next((im for im in input_images if isinstance(im, dict)), None)
            if target:
                rel_path = target.get("path") or rel_path
                filename = target.get("filename") or filename
    except HTTPException:
        raise
    except Exception:
        pass

    abs_path = storage.absolute_path(rel_path)
    if not abs_path.exists():
        raise HTTPException(404, "图片文件不存在(可能已被清理)")
    return _history_image_response(abs_path, rel_path, filename, size, cache_control="private, no-store")


@router.get("/drawdev-history/{row_id}/image/{role}")
def get_drawdev_history_output(
    row_id: int,
    role: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),  
):
    """某角色的产出图(本地存的)。只服务我们落库时存的 path,不接受外部输入路径。"""
    row = _get_visible_drawdev_history(db, row_id)
    if not row:
        raise HTTPException(404, "记录不存在")
    try:
        images = json.loads(row.images_json or "[]")
    except Exception:
        images = []
    match = next(
        (im for im in images
         if isinstance(im, dict) and im.get("role") == role and im.get("ok") and im.get("path")),
        None,
    )
    if not match:
        raise HTTPException(404, "该角色没有成功产出图")
    
    abs_path = storage.absolute_path(match["path"])
    if abs_path.exists():
        return FileResponse(
            path=str(abs_path),
            media_type=storage.content_type_of(match["path"]),
            filename=match.get("filename") or f"{role}.png",
            headers={"Cache-Control": "private, no-store"},
        )
    bed_url = match.get("bed_url")
    if bed_url:
        from fastapi.responses import RedirectResponse
        return RedirectResponse(bed_url)
    raise HTTPException(404, "图片文件不存在(可能已被清理)")


@router.get("/drawdev-history/{row_id}/vnext")
async def get_drawdev_vnext_state(
    row_id: int,
    token: str = Depends(oauth2_scheme),
):
    """Read only the current review cards of this history's vNext project."""
    user_id, _ = authenticate_eager(token)
    project_id, _images, synced_map = _vnext_history_context(row_id, user_id)
    try:
        async with VNextClient() as client:
            snapshot = await client.snapshot(project_id)
        return project_state(snapshot, synced_version_map=synced_map)
    except VNextBridgeError as exc:
        raise _vnext_http_error(exc) from exc


@router.get("/drawdev-history/{row_id}/vnext/image/{asset_id}/{version_id}")
async def get_drawdev_vnext_current_image(
    row_id: int,
    asset_id: str,
    version_id: str,
    token: str = Depends(oauth2_scheme),
):
    """Authenticated current-version preview; stale version URLs fail closed."""
    user_id, _ = authenticate_eager(token)
    project_id, _images, _synced = _vnext_history_context(row_id, user_id)
    try:
        async with VNextClient() as client:
            snapshot = await client.snapshot(project_id)
            version = current_version(snapshot, asset_id)
            if version is None or version.get("version_id") != version_id:
                raise HTTPException(409, "图片版本已更新，请刷新审核区")
            raw = await client.version_image(project_id, asset_id, version_id)
        return Response(
            content=raw,
            media_type="image/png",
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )
    except VNextBridgeError as exc:
        raise _vnext_http_error(exc) from exc


@router.post("/drawdev-history/{row_id}/vnext/feedback", status_code=202)
async def submit_drawdev_vnext_feedback(
    row_id: int,
    payload: VNextHistoryFeedbackRequest,
    token: str = Depends(oauth2_scheme),
):
    user_id, _ = authenticate_eager(token)
    project_id, _images, _synced = _vnext_history_context(row_id, user_id, mutate=True)
    try:
        async with VNextClient() as client:
            snapshot = await client.snapshot(project_id)
            if not any(asset.get("asset_id") == payload.asset_id for asset in snapshot.get("assets", [])):
                raise HTTPException(404, "图片角色不存在")
            return await client.submit_feedback(
                project_id,
                asset_id=payload.asset_id,
                message=payload.message.strip(),
                request_key=f"portal-history-{row_id}-{payload.request_key}",
            )
    except VNextBridgeError as exc:
        raise _vnext_http_error(exc) from exc


@router.post("/drawdev-history/{row_id}/vnext/review")
async def decide_drawdev_vnext_review(
    row_id: int,
    payload: VNextHistoryReviewRequest,
    token: str = Depends(oauth2_scheme),
):
    user_id, _ = authenticate_eager(token)
    project_id, _images, _synced = _vnext_history_context(row_id, user_id, mutate=True)
    try:
        async with VNextClient() as client:
            snapshot = await client.snapshot(project_id)
            version = current_version(snapshot, payload.asset_id)
            if version is None or version.get("version_id") != payload.version_id:
                raise HTTPException(409, "图片版本已更新，请刷新审核区")
            return await client.decide_review(
                project_id,
                asset_id=payload.asset_id,
                version_id=payload.version_id,
                decision=payload.decision,
                reason=payload.reason.strip(),
                request_key=f"portal-history-{row_id}-{payload.request_key}",
            )
    except VNextBridgeError as exc:
        raise _vnext_http_error(exc) from exc


@router.post("/drawdev-history/{row_id}/vnext/delivery", response_model=DrawDevHistoryRow)
async def deliver_drawdev_vnext_history(
    row_id: int,
    token: str = Depends(oauth2_scheme),
):
    """Package vNext, verify every current PNG, and reconcile history/job together."""
    user_id, _ = authenticate_eager(token)
    project_id, existing_images, _synced = _vnext_history_context(row_id, user_id, mutate=True)
    new_paths: list[str] = []
    committed = False
    try:
        async with VNextClient(timeout_seconds=60) as client:
            snapshot = await client.snapshot(project_id)
            status = str((snapshot.get("project") or {}).get("status") or "")
            if status == "READY_FOR_REVIEW" and not project_state(snapshot)["active"]:
                await client.package_delivery(project_id)
                snapshot = await client.snapshot(project_id)
            images, new_paths = await prepare_delivery_images(
                client, project_id, snapshot, existing_images
            )
        replaced_paths = await asyncio.to_thread(
            reconcile_history,
            _db.SessionLocal,
            row_id=row_id,
            project_id=project_id,
            snapshot=snapshot,
            images=images,
        )
        committed = True
    except VNextBridgeError as exc:
        raise _vnext_http_error(exc) from exc
    finally:
        
        
        if new_paths and not committed:
            await asyncio.to_thread(cleanup_asset_paths, new_paths)
    
    if replaced_paths:
        cleanup = await asyncio.to_thread(cleanup_asset_paths, replaced_paths)
        if cleanup.get("failed"):
            logger.warning(
                "event=vnext.delivery.replaced_cleanup history_id=%s failed=%s",
                row_id,
                len(cleanup["failed"]),
            )
    with _short_session() as db:
        row = _get_visible_drawdev_history(db, row_id)
        if row is None:
            raise HTTPException(404, "记录不存在")
        return row_to_drawdev_payload(row)


@router.get("/drawdev-history/{row_id}/vnext/delivery/zip")
async def get_drawdev_vnext_delivery_zip(
    row_id: int,
    token: str = Depends(oauth2_scheme),
):
    user_id, _ = authenticate_eager(token)
    project_id, _images, _synced = _vnext_history_context(row_id, user_id)
    try:
        async with VNextClient(timeout_seconds=60) as client:
            snapshot = await client.snapshot(project_id)
            if str((snapshot.get("project") or {}).get("status") or "") != "DELIVERED":
                raise HTTPException(409, "项目尚未正式交付")
            raw = await client.delivery_zip(project_id)
        return Response(
            content=raw,
            media_type="application/zip",
            headers={
                "Cache-Control": "private, no-store",
                "Content-Disposition": f'attachment; filename="draw-vnext-{row_id}.zip"',
                "X-Content-Type-Options": "nosniff",
            },
        )
    except VNextBridgeError as exc:
        raise _vnext_http_error(exc) from exc


@router.delete("/drawdev-history/{row_id}")
def delete_drawdev_history(
    row_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    row = _get_visible_drawdev_history(db, row_id)
    if not row:
        raise HTTPException(404, "记录不存在")
    if row.uploader_id != user.id and not is_admin(user):
        raise HTTPException(403, "只能删除自己的记录")

    
    paths = [row.image_path]
    try:
        for im in json.loads(getattr(row, "input_images_json", "[]") or "[]"):
            if isinstance(im, dict) and im.get("path"):
                paths.append(im["path"])
    except Exception:
        pass
    try:
        for im in json.loads(row.images_json or "[]"):
            if isinstance(im, dict) and im.get("path"):
                paths.append(im["path"])
    except Exception:
        pass
    for p in dict.fromkeys(paths):
        try:
            ap = storage.absolute_path(p)
            if ap.exists():
                ap.unlink()
        except Exception as e:
            print(f"[prompt_gen] drawdev 删图失败(忽略) {p}: {e}")

    db.delete(row)
    db.commit()
    return {"success": True}


@router.post("/drawdev-history/{row_id}/competitor-insights-cn")
def update_drawdev_competitor_insights_cn(
    row_id: int,
    payload: DrawDevInsightsCnUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_active_user),
):
    """补写滞后到的中文竞品洞察(前端提前出图后回填)。ACL 同删除:本人或 admin。"""
    row = _get_visible_drawdev_history(db, row_id)
    if not row:
        raise HTTPException(404, "记录不存在")
    if row.uploader_id != user.id and not is_admin(user):
        raise HTTPException(403, "只能修改自己的记录")
    row.competitor_insights_cn = payload.competitor_insights_cn
    db.commit()
    return {"success": True}


@router.post("/draw-dev/edit", response_model=DrawDevEditResponse)
async def draw_dev_edit(
    payload: DrawDevEditRequest,
    token: str = Depends(oauth2_scheme),
):
    """套图直出 单图重绘 — 代理上游 /api/v1/image/edit(蒙版 inpainting,~30-90s)。

    传当前图 + 提示词(+ 可选蒙版)→ 同步返回编辑后的图(内联 base64)。给了 history_id + role
    就把结果覆盖存回该历史行(本人/admin)— 覆盖该角色产出图文件 + images_json,并同步该角色
    prompt;否则只回图不落库。跟 mega-regenerate 同范式:同步等上游(客户端 timeout ≥90s)。

    6.5.1 同款:authenticate_eager + _short_session,上游 30-90s 期间不持有 DB 连接。
    """
    uid, _name = authenticate_eager(token)
    
    if payload.history_id:
        with _short_session() as s:
            row = _get_visible_drawdev_history(s, payload.history_id)
            if not row:
                raise HTTPException(404, "记录不存在")
            user = s.get(User, uid)
            if row.uploader_id != uid and not is_admin(user):
                raise HTTPException(403, "只能修改自己的记录")
            if is_vnext_history(row):
                raise HTTPException(409, "vNext 历史请在审核区反馈并同步交付")

    try:
        res = await edit_draw_dev_image(
            image_b64=payload.image.base64,
            image_filename=payload.image.filename,
            prompt=payload.prompt,
            mask_b64=payload.mask.base64 if payload.mask else None,
            mask_filename=payload.mask.filename if payload.mask else None,
            size=payload.size,
            quality=payload.quality,
        )
    except UpstreamError as e:
        return _err(e.status, e.error_type, e.message, user_hint=e.user_hint)

    image_b64 = res.get("image_b64") or ""
    if not image_b64:
        return _err(502, "PROMPT_ERROR", "上游未返回图片")

    
    if payload.history_id and payload.role:
        with _short_session() as s2:
            row2 = _get_visible_drawdev_history(s2, payload.history_id)
            if row2:
                if is_vnext_history(row2):
                    raise HTTPException(409, "vNext 历史请在审核区反馈并同步交付")
                apply_drawdev_image_replace(s2, row2, payload.role, image_b64, prompt=payload.prompt)

    return {"ok": True, "image_b64": image_b64, "role": payload.role}











@router.get("/sku-search", response_model=LingxingSkuSearchResponse)
def search_lingxing_skus(
    q: str = Query("", description="SKU 关键词(只匹配 SKU,不匹配品名)"),
    limit: int = Query(sku_picker.DEFAULT_LIMIT, ge=1, le=sku_picker.MAX_LIMIT),
    user: User = Depends(get_current_active_user),
):
    keyword = (q or "").strip()
    if len(keyword) < sku_picker.MIN_KEYWORD_LEN:
        raise HTTPException(422, f"至少输入 {sku_picker.MIN_KEYWORD_LEN} 个字符")
    return {"items": sku_picker.search_skus(get_listing_engine(), keyword, limit)}


@router.get("/sku-input/{sku}", response_model=LingxingSkuInput)
def get_lingxing_sku_input(
    sku: str,
    user: User = Depends(get_current_active_user),
):
    """按 SKU 取预填输入(领星主图 + 品名)与采购资料。

    主图下不来只是 mainImage 为 null,不是错误 —— 用户还能手动传图。
    """
    payload = sku_picker.fetch_sku_input(get_listing_engine(), sku)
    if payload is None:
        raise HTTPException(404, f"SKU '{(sku or '').strip()}' 不在领星商品表")
    return payload


@router.get("/sku-qc-images/{sku}", response_model=LingxingQcImages)
def get_lingxing_sku_qc_images(
    sku: str,
    user: User = Depends(get_current_active_user),
):
    """See the collaboration README for environment and data scope."""
    return sku_picker.fetch_qc_image_ids(sku)


@router.get("/qc-image/{file_id}")
def get_lingxing_qc_image(
    file_id: int,
    user: User = Depends(get_current_active_user),
):
    """按 file_id 取质检图字节。

    ## 为什么这里又开一道门,而不是复用云仓质检台那个

    质检台的 `/api/purchase-warehouse/qc/lingxing-image/{file_id}` 挂在主 router 上,
    带 `require_menu("warehouse_qc")` —— 美工没有云仓质检菜单,调过去就是 403。
    所以各开各的门,但**缓存和降采样共用 qc/lingxing_images**:领星附件下载令牌桶=1、
    两边抢同一个桶,各缓存各的等于把外部配额吃两遍。

    ## 🔴 前端必须 fetch + blob,不能直接塞 `<img src>`

    本端点挂登录态依赖,而 `<img src>` 是浏览器自己发的请求、**不带 Authorization 头**
    (token 在 localStorage 靠 JS 拼),直接塞就是 401。
    """
    hit = lingxing_images.load_qc_image(file_id)
    if hit is None:
        raise HTTPException(404, "领星里取不到这张图")
    blob, mime = hit
    return Response(content=blob, media_type=mime,
                    
                    headers={"Cache-Control": "private, max-age=86400"})
