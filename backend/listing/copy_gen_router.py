"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth.models import User
from auth.utils import is_admin
from auth.developer_grant import product_developer_scope_names
from database import get_db
from portal.menu_access import require_menu
from listing.db import get_db_engine
from listing.services.legacy_product_scope import can_use_legacy_product
from listing.services.product_sku_scope import can_use_granted_product
from listing.services import copy_gen_job_store as store
from listing.services.copy_gen_manual import (
    CopyGenManualError,
    fetch_copy_source_record,
    generate_copy_for_sku_manual,
)

router = APIRouter(prefix="/api/listing", tags=["Listing 工作台"])
logger = logging.getLogger(__name__)

_menu_dep = require_menu("listing")


class CopyGenJobIn(BaseModel):
    sku: str = Field(..., min_length=1, max_length=64)
    competitorLinks: str = Field("", max_length=2000, description="竞品链接,空则回落产品资料里的")
    extraPrompt: str = Field("", max_length=2000, description="补充提示文字")
    dryRun: bool = Field(False, description="只生成不落库(联调用)")


def _assert_can_touch_sku(current_user: User, db: Session, sku: str) -> None:
    """ACL:该 SKU 的开发人必须在当前用户的产品数据范围内(与运营工作台同口径)。

    admin 放行。这里用 product_developer_scope_names(组长组员 ∪ 单点授权),
    并包含当前精铺团队的历史前缀范围。
    口径要跟「运营台能看到哪些产品」一致:在产品详情里点得开的品,就应该能给它生成文案,
    **不要**换成美工派单那种更窄的范围。
    """
    if is_admin(current_user):
        return
    from listing import queries as q
    row = q.fetch_product_detail(get_db_engine(), sku)
    if not row:
        raise HTTPException(404, f"没有找到 SKU {sku}")
    owners = set(q.product_developer_owner_names(row))
    allowed = {n for n in product_developer_scope_names(current_user, db) if n}
    if (not (allowed & owners) and not can_use_legacy_product(current_user, db, sku)
            and not can_use_granted_product(current_user, sku)):
        raise HTTPException(403, f"无权为 SKU {sku} 生成文案(不在你的产品范围内)")


def _run_job(job_id: int, payload: Dict[str, Any]) -> None:
    """后台执行体。**任何异常都必须落到作业行上**,否则运营只会看到永远转圈。"""
    if not store.claim_job(job_id):
        return                                                 
    try:
        result = generate_copy_for_sku_manual(
            sku=payload["sku"],
            competitor_links=payload.get("competitor_links") or "",
            extra_prompt=payload.get("extra_prompt") or "",
            dry_run=bool(payload.get("dry_run")),
            on_phase=lambda p, d="": store.update_phase(job_id, p, d),
        )
        store.finish_job(job_id, ok=True, result=result)
    except CopyGenManualError as e:
        store.finish_job(job_id, ok=False, error=str(e))
    except Exception as e:                                     # noqa: BLE001
        logger.exception("[copy-gen-manual] job=%s 未预期异常", job_id)
        store.finish_job(job_id, ok=False, error=f"{type(e).__name__}: {str(e)[:400]}")


@router.post("/copy-gen-jobs")
def create_copy_gen_job(
    body: CopyGenJobIn,
    background: BackgroundTasks,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """提交一个手动文案生成作业,立刻返回 jobId(不阻塞页面)。

    幂等:同一 SKU 已有 queued/running 的作业时,直接返回那个,不重复建。
    """
    sku = (body.sku or "").strip()
    _assert_can_touch_sku(current_user, db, sku)

    if not fetch_copy_source_record(sku):
        raise HTTPException(404, f"没有找到 SKU {sku} 的产品资料,无法生成文案")

    store.reap_stale_jobs()                                    

    existing = store.find_active_by_sku(sku)
    if existing:
        return {"ok": True, "jobId": existing["id"], "reused": True,
                "status": existing["status"], "note": "该 SKU 已有生成任务在跑,复用之"}

    if store.running_count() >= store.MAX_RUNNING:
        raise HTTPException(
            429, f"当前已有 {store.MAX_RUNNING} 个文案生成任务在跑(生成很吃资源),请稍后再试")

    uid = getattr(current_user, "id", None)
    job_id = store.create_job(
        sku=sku,
        requested_by=(str(uid) if uid is not None else None),
        requested_by_name=(current_user.full_name or current_user.username or "").strip() or None,
        competitor_links=body.competitorLinks,
        extra_prompt=body.extraPrompt,
        dry_run=body.dryRun,
    )
    background.add_task(_run_job, job_id, {
        "sku": sku,
        "competitor_links": body.competitorLinks,
        "extra_prompt": body.extraPrompt,
        "dry_run": body.dryRun,
    })
    return {"ok": True, "jobId": job_id, "reused": False, "status": "queued",
            "note": "已在后台开始生成,轮询 /api/listing/copy-gen-jobs/{id} 看进度"}


@router.get("/copy-gen-jobs/{job_id}")
def get_copy_gen_job(
    job_id: int,
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """查作业状态 / 进度 / 结果。"""
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(404, "作业不存在")
    _assert_can_touch_sku(current_user, db, job.get("sku") or "")
    return {
        "ok": True,
        "id": job["id"],
        "sku": job.get("sku"),
        "status": job.get("status"),
        "phase": job.get("phase"),
        "phaseDetail": job.get("phase_detail"),
        "error": job.get("error_message"),
        "result": job.get("result_json"),
        "dryRun": bool(job.get("dry_run")),
        "requestedByName": job.get("requested_by_name"),
        "startedAt": job.get("started_at"),
        "finishedAt": job.get("finished_at"),
        "createdAt": job.get("created_at"),
    }


@router.get("/copy-gen-jobs")
def list_copy_gen_jobs(
    sku: str = Query(..., min_length=1, max_length=64),
    limit: int = Query(5, ge=1, le=20),
    current_user: User = Depends(_menu_dep),
    db: Session = Depends(get_db),
):
    """某 SKU 的最近几次生成记录(给详情页展示历史用)。"""
    sku_norm = (sku or "").strip()
    _assert_can_touch_sku(current_user, db, sku_norm)
    return {"ok": True, "items": [
        {"id": j["id"], "status": j.get("status"), "phase": j.get("phase"),
         "phaseDetail": j.get("phase_detail"), "error": j.get("error_message"),
         "dryRun": bool(j.get("dry_run")), "requestedByName": j.get("requested_by_name"),
         "createdAt": j.get("created_at"), "finishedAt": j.get("finished_at")}
        for j in store.list_jobs_by_sku(sku_norm, limit)
    ]}
