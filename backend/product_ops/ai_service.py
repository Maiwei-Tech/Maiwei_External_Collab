"""product_ops AI 审图编排服务。

这里不实现图片生成算法，只编排 prompt_gen 的 draw-dev 两步流，并把结果关联到
product_ops 自己的 SKU/version 表。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, AsyncIterator, Callable, Dict, Iterable, List, Optional

from sqlalchemy import func

from ai_generation_queue import STATUS_RUNNING, STATUS_SUCCEEDED
from product_ops.ai_bed_upload import enqueue_bed_upload_for_image_set
from product_ops.drawdev_service import (
    _delete_created_paths_best_effort,
    prepare_drawdev_history_values,
)
from product_ops.generation_queue import ProductOpsExecutionContext
from product_ops.models import (
    ProductOpsAiGenerationJob,
    ProductOpsAiImageSet,
    ProductOpsAiSkuState,
)
from prompt_gen.models import PromptGenDrawDevHistory


logger = logging.getLogger(__name__)


STATE_SEEN = "seen"
STATE_QUEUED = "queued"
STATE_GENERATING = "generating"
STATE_WAITING_INPUT = "waiting_input"
STATE_PENDING_REVIEW = "pending_review"
STATE_ACCEPTED = "accepted"
STATE_SENT_TO_ARTWORK = "sent_to_artwork"
STATE_FAILED = "failed"
STATE_SKIPPED = "skipped"  

DECISION_PENDING = "pending_review"
DECISION_ACCEPTED = "accepted"
DECISION_SENT_TO_ARTWORK = "sent_to_artwork"




STALE_GENERATING_MINUTES = 30




MAX_AUTO_RETRY = 3


class ProductOpsGenerationFenceRejected(RuntimeError):
    """The worker no longer owns the live generation job and may not persist."""


def apply_ops_image_replace(
    db,
    image_set: ProductOpsAiImageSet,
    role: str,
    image_b64: str,
    prompt: Optional[str] = None,
) -> ProductOpsAiImageSet:
    """单张重绘:把编辑后的图按 role 覆盖回 ProductOpsAiImageSet.images_json(保留其余 role)。

    仿 prompt_gen.service.apply_drawdev_image_replace,但作用于 product_ops 自己的图源
    (审图台 /ai/images 端点读的就是 images_json[].path)。落盘复用 prompt_gen.storage,
    不重出整套、只换这一张;images_ok 重算;版本号不变(就地覆盖)。
    """
    import base64 as _b64
    from prompt_gen import storage

    raw = _b64.b64decode(image_b64, validate=True)
    new_rel, new_size = storage.save_raw_image(raw, "png")

    try:
        images = json.loads(image_set.images_json or "[]")
        if not isinstance(images, list):
            images = []
    except Exception:
        images = []

    old_path = None
    hit = False
    for im in images:
        if isinstance(im, dict) and im.get("role") == role:
            old_path = im.get("path")
            im["ok"] = True
            im["path"] = new_rel
            im["filename"] = f"{role}_0.png"
            im["size"] = new_size
            im["error"] = None
            im.pop("bed_url", None)  
            hit = True
            break
    if not hit:
        images.append({
            "role": role, "ok": True, "path": new_rel,
            "filename": f"{role}_0.png", "size": new_size, "error": None,
        })
    image_set.images_json = json.dumps(images, ensure_ascii=False)
    image_set.images_ok = sum(1 for im in images if isinstance(im, dict) and im.get("ok"))
    enqueue_bed_upload_for_image_set(db, image_set, commit=False)

    if prompt:
        try:
            prompts = json.loads(image_set.prompts_json or "[]")
            if isinstance(prompts, list):
                phit = False
                for p in prompts:
                    if isinstance(p, dict) and p.get("role") == role:
                        p["prompt_en"] = prompt
                        phit = True
                        break
                if not phit:
                    prompts.append({"role": role, "prompt_en": prompt})
                image_set.prompts_json = json.dumps(prompts, ensure_ascii=False)
        except Exception:
            pass

    db.commit()
    db.refresh(image_set)

    
    if old_path and old_path != new_rel:
        try:
            ap = storage.absolute_path(old_path)
            if ap.exists():
                ap.unlink()
        except Exception:
            pass

    return image_set


def resolve_stuck_to_non_failed(db, state) -> str:
    """把"本应失败/卡死"的 state 收敛到**非失败**态(本系统不保留 failed 死状态):
    有完成套图 → 采纳成待审(pending_review);否则 → 重排队(queued)等重试。返回去向。"""
    now = datetime.now()
    latest = (
        db.query(ProductOpsAiImageSet)
        .filter(ProductOpsAiImageSet.sku == state.sku)
        .order_by(ProductOpsAiImageSet.version.desc(), ProductOpsAiImageSet.id.desc())
        .first()
    )
    if latest and latest.status == STATE_PENDING_REVIEW and (latest.images_ok or 0) > 0:
        state.status = STATE_PENDING_REVIEW
        state.latest_set_id = latest.id
        state.auto_finished_at = now
        state.last_error = ""
        return "pending_review"
    state.status = STATE_QUEUED
    state.auto_queued_at = now
    if not state.last_error:
        state.last_error = "上次出图未完成,已重新排队重试"
    return "queued"


def reap_stale_generating(db, max_age_minutes: int = STALE_GENERATING_MINUTES) -> int:
    """回收卡死的 generating(auto_started_at 早于阈值,或无起始时间)。返回回收数。

    **不再产生 failed**(本系统取消"失败"死状态):有完成套图的采纳成待审、否则重排队重试。
    阈值内的(含正在跑的手动 / 自动出图)不动。幂等:回收后离开 generating,下次空命中。
    """
    cutoff = datetime.now() - timedelta(minutes=max_age_minutes)
    rows = (
        db.query(ProductOpsAiSkuState)
        .filter(ProductOpsAiSkuState.status == STATE_GENERATING)
        .filter(
            (ProductOpsAiSkuState.auto_started_at.is_(None))
            | (ProductOpsAiSkuState.auto_started_at < cutoff)
        )
        .all()
    )
    for state in rows:
        resolve_stuck_to_non_failed(db, state)
    if rows:
        db.commit()
    return len(rows)


@dataclass
class AutoGenerationInput:
    product_name: str = ""
    dimensions: str = ""
    main_image_url: str = ""
    competitor_url: Optional[str] = None
    missing: List[str] = None

    def __post_init__(self) -> None:
        if self.missing is None:
            self.missing = []


def _clean(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _first_text(row: Dict[str, Any], keys: Iterable[str]) -> str:
    for key in keys:
        value = _clean(row.get(key))
        if value:
            return value
    return ""


def build_auto_generation_input(row: Dict[str, Any]) -> AutoGenerationInput:
    """从产品源行构造自动出图输入。

    必填:主图、品名、包装长宽高。竞品链接/ASIN 只要有就带上。
    """
    product_name = _first_text(
        row,
        ("product_name", "productName", "mysql_product_name", "fs_product_name"),
    )
    main_image_url = _first_text(
        row,
        ("pic_url", "picUrl", "mysql_pic_url", "fs_image_link", "imageUrl"),
    )
    
    
    
    
    dimensions = ""

    competitor_url = _first_text(
        row,
        (
            "competitor_url",
            "competitorUrl",
            "fs_amazon_ref1",
            "amazonRef1",
            "amazon_ref1",
            "fs_competitor_asin",
            "competitor_asin",
            "competitorAsin",
            "fs_amazon_ref2",
            "fs_amazon_ref3",
            "amazonRef2",
            "amazonRef3",
            "amazon_ref2",
            "amazon_ref3",
        ),
    ) or None

    
    missing: List[str] = []
    if not product_name:
        missing.append("产品名")
    if not main_image_url:
        missing.append("主图")
    return AutoGenerationInput(
        product_name=product_name,
        dimensions=dimensions,
        main_image_url=main_image_url,
        competitor_url=competitor_url,
        missing=missing,
    )


MAX_COMBO_REFERENCE = 6  

def build_combo_reference_images(children, download_fn, max_refs: int = MAX_COMBO_REFERENCE, log=print):
    """把组合子件主图下成 reference_N 图 dict(整组出图用)。

    children: [{"sku":..., "picUrl":...}](顺序即参考图顺序)。download_fn(url)->图 dict
    (含 base64/filename/slot/hint),由调用方按各自路径的下载器注入。单张失败忽略、不阻塞。
    """
    out: List[Dict[str, Any]] = []
    for child in children or []:
        if len(out) >= max_refs:
            break
        url = (child.get("picUrl") or child.get("pic_url") or "").strip()
        child_sku = child.get("sku") or ""
        if not url:
            continue
        try:
            ref = download_fn(url)
            ref["slot"] = f"reference_{len(out) + 1}"
            ref["hint"] = f"组合子件 {child_sku}"
            out.append(ref)
        except Exception as exc:
            log(f"[product_ops] 组合子件主图下载失败 child={child_sku}: {exc}")
    return out


def resolve_combo_group_reference_images(
    listing_engine, mwkj_conn, sku: str, download_fn: Callable[[str], Dict[str, Any]]
) -> tuple[Optional[int], List[Dict[str, Any]]]:
    """组合组感知:sku 是活跃 combo 组代表成员时,取其余成员主图当参考图。

    返回 (group_id, reference_images);非代表成员/无活跃组返回 (None, [])。
    单张参考图下载失败被 build_combo_reference_images 内部吞掉,不阻塞整体。
    供 auto_ai_job 自动出图循环与 product_ops.router 手动重跑端点共用,
    避免两处各写一份「组合组优先于旧 is_combo」的装配逻辑。
    """
    from product_ops.combo_groups import resolve_combo_group_refs
    from product_ops import queries as _queries

    group_id, ref_skus = resolve_combo_group_refs(listing_engine, sku)
    if not group_id or not ref_skus:
        return None, []
    children = _queries.get_combo_children_detail(mwkj_conn, ref_skus)
    return group_id, build_combo_reference_images(children, download_fn)


def _state_for(db, sku: str) -> Optional[ProductOpsAiSkuState]:
    return db.query(ProductOpsAiSkuState).filter(ProductOpsAiSkuState.sku == sku).first()


def _log_stream_error(*, sku: str, source: str, phase: str, event: Dict[str, Any]) -> None:
    logger.warning(
        "product_ops_ai stream error sku=%s source=%s phase=%s error_type=%s message=%s",
        sku,
        source,
        phase,
        event.get("error_type") or "",
        event.get("message") or event.get("user_hint") or "",
    )


def record_seen_products(
    db,
    products: Iterable[Dict[str, Any]],
    combo_children: Optional[set] = None,
    queue_new: bool = True,
) -> Dict[str, int]:
    """扫描产品源并更新 AI SKU 状态。

    首次扫描只建立 baseline；之后新 SKU 会进入 queued 或 waiting_input。

    组合子件(combo_children,来自组合父声明的 sku_list)**一律不独立出图**(整组由组合
    父出图):无状态的直接排除不建;存量误建的**非终态**行清成 skipped(已决策/已出图/失败
    的不动,避免覆盖运营已处理结果)。combo_children 由调用方按全量产品行算好传入;为空时回
    退从本批 rows 现算(覆盖度取决于本批是否含相关组合父)。
    """
    rows = [dict(p) for p in products if _clean(p.get("sku"))]
    if combo_children is None:
        from product_ops.queries import collect_combo_children
        combo_children = collect_combo_children(rows)
    existing_count = db.query(ProductOpsAiSkuState).count()
    first_scan = existing_count == 0
    now = datetime.now()
    result = {"baselined": 0, "queued": 0, "waiting_input": 0, "seen": 0, "combo_child_excluded": 0}
    _child_cleanable = {STATE_SEEN, STATE_QUEUED, STATE_WAITING_INPUT, STATE_GENERATING}

    for row in rows:
        sku = _clean(row.get("sku"))

        
        if sku in combo_children:
            existing = _state_for(db, sku)
            if existing is None:
                result["combo_child_excluded"] += 1  
            elif existing.status in _child_cleanable:
                existing.status = STATE_SKIPPED
                existing.last_error = "组合子件,不独立出图(整组由组合父出图)"
                existing.last_error_at = now
                result["combo_child_excluded"] += 1
            else:
                result["seen"] += 1
            continue

        if _state_for(db, sku):
            result["seen"] += 1
            continue

        if first_scan:
            db.add(ProductOpsAiSkuState(sku=sku, status=STATE_SEEN, seen_at=now))
            result["baselined"] += 1
            continue

        if not queue_new:
            db.add(ProductOpsAiSkuState(sku=sku, status=STATE_SEEN, seen_at=now))
            result["seen"] += 1
            continue

        built = build_auto_generation_input(row)
        if built.missing:
            db.add(
                ProductOpsAiSkuState(
                    sku=sku,
                    status=STATE_WAITING_INPUT,
                    seen_at=now,
                    last_error=f"自动生成缺少: {', '.join(built.missing)}",
                    last_error_at=now,
                )
            )
            result["waiting_input"] += 1
        else:
            db.add(
                ProductOpsAiSkuState(
                    sku=sku,
                    status=STATE_QUEUED,
                    seen_at=now,
                    auto_queued_at=now,
                )
            )
            result["queued"] += 1

    db.commit()
    return result


async def _events_from_stream(stream: AsyncIterator[bytes]):
    buffer = ""
    async for chunk in stream:
        if isinstance(chunk, bytes):
            buffer += chunk.decode("utf-8", "replace")
        else:
            buffer += str(chunk)
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            line = line.strip()
            if not line:
                continue
            yield json.loads(line)
    tail = buffer.strip()
    if tail:
        yield json.loads(tail)


def _safe_json(value: Any, fallback: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False)
    except Exception:
        return json.dumps(fallback, ensure_ascii=False)


def _next_version(db, sku: str) -> int:
    current = (
        db.query(func.max(ProductOpsAiImageSet.version))
        .filter(ProductOpsAiImageSet.sku == sku)
        .scalar()
    )
    return int(current or 0) + 1


def _snapshot_from_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    images = []
    for idx, img in enumerate(payload.get("images") or []):
        if not isinstance(img, dict):
            continue
        images.append(
            {
                "slot": img.get("slot") or ("primary" if idx == 0 else f"reference_{idx}"),
                "filename": img.get("filename") or "",
                "hint": img.get("hint") or "",
            }
        )
    snap: Dict[str, Any] = {
        "product_name": payload.get("product_name") or "",
        "dimensions": payload.get("dimensions") or "",
        "competitor_url": payload.get("competitor_url"),
        "images": images,
    }
    if payload.get("listing_copy"):
        snap["listing_copy"] = payload.get("listing_copy")
    return snap


def _fence_is_live(
    job: Optional[ProductOpsAiGenerationJob],
    execution: ProductOpsExecutionContext,
    now: datetime,
) -> bool:
    return bool(
        job is not None
        and job.status == STATUS_RUNNING
        and job.lease_owner == execution.lease_owner
        and job.deadline_at is not None
        and job.deadline_at > now
        and execution.deadline_at > now
    )


def persist_product_ops_generation_result(
    db,
    *,
    sku: str,
    source: str,
    payload: Dict[str, Any],
    uploader_name: str,
    prompts: List[Dict[str, Any]],
    context: Dict[str, Any],
    result_sink: Dict[str, Any],
    execution: ProductOpsExecutionContext,
    uploader_id: int = 0,
    group_id: Optional[int] = None,
) -> ProductOpsAiImageSet:
    """Fence and atomically publish every DB row belonging to one generation."""
    job = (
        db.query(ProductOpsAiGenerationJob)
        .filter(ProductOpsAiGenerationJob.id == execution.job_id)
        .first()
    )
    if not _fence_is_live(job, execution, datetime.now()):
        db.rollback()
        logger.warning(
            "event=product_ops.persist.rejected job_id=%s sku=%s reason=stale_before_prepare",
            execution.job_id,
            sku,
        )
        raise ProductOpsGenerationFenceRejected("生成任务已过期，结果未保存，请重新发起。")
    db.rollback()

    acc = result_sink.get("acc") or {}
    if int(acc.get("ok_count") or 0) < 1:
        raise RuntimeError("出图未产生可保存的图片")

    created_paths: List[str] = []
    try:
        history_values, created_paths = prepare_drawdev_history_values(
            acc=acc,
            prompts=prompts,
            context=context,
            input_images=result_sink.get("input_images") or payload.get("images") or [],
            uploader_id=uploader_id,
            uploader_name=uploader_name,
            latency_ms=int(result_sink.get("latency_ms") or 0),
        )

        job_query = db.query(ProductOpsAiGenerationJob).filter(
            ProductOpsAiGenerationJob.id == execution.job_id
        )
        bind = db.get_bind()
        if bind is not None and bind.dialect.name != "sqlite":
            job_query = job_query.with_for_update()
        job = job_query.first()
        if not _fence_is_live(job, execution, datetime.now()):
            raise ProductOpsGenerationFenceRejected(
                "生成任务已过期，结果未保存，请重新发起。"
            )

        history = PromptGenDrawDevHistory(**history_values)
        db.add(history)
        db.flush()

        image_set = ProductOpsAiImageSet(
            generation_job_id=job.id,
            sku=sku,
            version=_next_version(db, sku),
            drawdev_history_id=history.id,
            group_id=group_id,
            source=source,
            status=STATE_PENDING_REVIEW,
            decision=DECISION_PENDING,
            input_snapshot_json=_safe_json(_snapshot_from_payload(payload), {}),
            prompts_json=history_values["prompts_json"],
            images_json=history_values["images_json"],
            images_ok=int(history_values.get("images_ok") or 0),
            images_total=int(history_values.get("images_total") or len(prompts)),
        )
        db.add(image_set)
        db.flush()
        enqueue_bed_upload_for_image_set(db, image_set, commit=False)

        state = _state_for(db, sku)
        if state is None:
            state = ProductOpsAiSkuState(sku=sku, status=STATE_PENDING_REVIEW)
            db.add(state)
        state.status = STATE_PENDING_REVIEW
        state.latest_set_id = image_set.id
        state.auto_finished_at = datetime.now()
        state.last_error = ""

        job.status = STATUS_SUCCEEDED
        job.finished_at = datetime.now()
        job.lease_owner = ""
        job.lease_expires_at = None
        job.error_message = ""

        db.commit()
        db.refresh(image_set)
        logger.info(
            "event=product_ops.persist.committed job_id=%s image_set_id=%s history_id=%s sku=%s images_ok=%s images_total=%s",
            execution.job_id,
            image_set.id,
            history.id,
            sku,
            image_set.images_ok,
            image_set.images_total,
        )
        return image_set
    except ProductOpsGenerationFenceRejected:
        db.rollback()
        _delete_created_paths_best_effort(created_paths)
        logger.warning(
            "event=product_ops.persist.rejected job_id=%s sku=%s reason=stale_after_prepare",
            execution.job_id,
            sku,
        )
        raise
    except Exception:
        db.rollback()
        _delete_created_paths_best_effort(created_paths)
        logger.exception(
            "event=product_ops.persist.failed job_id=%s sku=%s",
            execution.job_id,
            sku,
        )
        raise


def _fail_state(db, sku: str, message: str) -> None:
    """出图过程出错:**不留 failed 死状态**,改为重新排队(queued)等重试,
    保留 last_error 供运营看上次为何没出来(审图台 prepare 卡会显示)。"""
    now = datetime.now()
    state = _state_for(db, sku)
    if state is None:
        state = ProductOpsAiSkuState(sku=sku)
        db.add(state)
    state.status = STATE_QUEUED
    state.last_error = message[:2000]
    state.last_error_at = now
    state.auto_queued_at = now
    db.commit()


def mark_generation_failed(db, sku: str, message: str) -> None:
    _fail_state(db, sku, message)


def mark_waiting_input(db, sku: str, missing: List[str]) -> None:
    now = datetime.now()
    state = _state_for(db, sku)
    if state is None:
        state = ProductOpsAiSkuState(sku=sku, status=STATE_WAITING_INPUT, seen_at=now)
        db.add(state)
    state.status = STATE_WAITING_INPUT
    state.last_error = f"自动生成缺少: {', '.join(missing)}"
    state.last_error_at = now
    db.commit()


async def generate_image_set_from_drawdev(
    db,
    *,
    sku: str,
    source: str,
    payload: Dict[str, Any],
    uploader_id: int,
    uploader_name: str,
    prompts_stream: Optional[Callable[..., AsyncIterator[bytes]]] = None,
    images_stream: Optional[Callable[..., AsyncIterator[bytes]]] = None,
    on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    group_id: Optional[int] = None,
    execution: Optional[ProductOpsExecutionContext] = None,
) -> ProductOpsAiImageSet:
    """跑 draw-dev 两步流并创建 product_ops AI 图版本。

    prompts_stream / images_stream 可注入，便于测试不触达真实 Draw 服务。
    """
    if prompts_stream is None or images_stream is None:
        
        
        from product_ops.drawdev_service import stream_draw_dev_images, stream_draw_dev_prompts

        prompts_stream = prompts_stream or stream_draw_dev_prompts
        images_stream = images_stream or stream_draw_dev_images

    now = datetime.now()
    state = _state_for(db, sku)
    if state is None:
        state = ProductOpsAiSkuState(sku=sku, status=STATE_GENERATING, seen_at=now)
        db.add(state)
    state.status = STATE_GENERATING
    state.generation_attempts = int(state.generation_attempts or 0) + 1
    state.auto_started_at = now
    state.last_error = ""
    db.commit()

    product_name = _clean(payload.get("product_name"))
    dimensions = _clean(payload.get("dimensions"))
    input_images = list(payload.get("images") or [])
    competitor_url = payload.get("competitor_url") or None
    listing_copy = payload.get("listing_copy") or None
    
    if not product_name or not input_images:
        missing = []
        if not product_name:
            missing.append("产品名")
        if not input_images:
            missing.append("主图")
        message = f"生成缺少: {', '.join(missing)}"
        _fail_state(db, sku, message)
        raise ValueError(message)

    context: Dict[str, Any] = {
        "product_name": product_name,
        "dimensions": dimensions,
        "analysis_en": "",
        "analysis_cn": "",
        "metadata": {},
        "competitor_url": competitor_url,
        "competitor_insights": "",
        "competitor_insights_cn": "",
        "listing_copy": listing_copy,
    }
    prompts: List[Dict[str, Any]] = []

    if on_event:
        on_event({"type": "stage", "stage": "prompts"})
    async for ev in _events_from_stream(
        prompts_stream(
            product_name=product_name,
            dimensions=dimensions,
            input_images=input_images,
            competitor_url=competitor_url,
            listing_copy=listing_copy,
        )
    ):
        if on_event:
            on_event({"type": "progress", "phase": "prompts", "event": ev})
        ev_type = ev.get("type")
        if ev_type == "analysis_en":
            context["analysis_en"] = ev.get("text") or ""
        elif ev_type == "analysis_cn":
            context["analysis_cn"] = ev.get("text") or ""
        elif ev_type == "prompts":
            prompts = [
                {"role": p.get("role") or "", "prompt_en": p.get("prompt_en") or ""}
                for p in ev.get("prompts") or []
                if isinstance(p, dict) and p.get("role") and p.get("prompt_en")
            ]
            context["metadata"] = ev.get("metadata") or {}
            context["competitor_insights"] = ev.get("competitor_insights") or ""
        elif ev_type == "metadata_cn":
            context["competitor_insights_cn"] = ev.get("competitor_insights_cn") or ""
        elif ev_type == "error":
            _log_stream_error(sku=sku, source=source, phase="prompts", event=ev)
            message = ev.get("user_hint") or ev.get("message") or "prompt 生成失败"
            _fail_state(db, sku, message)
            raise RuntimeError(message)

    if not prompts:
        message = "未生成可用提示词"
        _fail_state(db, sku, message)
        raise RuntimeError(message)

    persisted_history: Optional[Dict[str, Any]] = None
    result_sink: Dict[str, Any] = {}
    if on_event:
        on_event({"type": "stage", "stage": "images"})
    image_stream_kwargs = {
        "input_images": input_images,
        "prompts": prompts,
        "context": context,
        "uploader_id": uploader_id,
        "uploader_name": uploader_name,
    }
    if execution is not None:
        image_stream_kwargs.update({
            "persist_result": False,
            "result_sink": result_sink,
        })
    async for ev in _events_from_stream(
        images_stream(**image_stream_kwargs)
    ):
        if on_event:
            on_event({"type": "progress", "phase": "images", "event": ev})
        ev_type = ev.get("type")
        if ev_type == "persisted":
            persisted_history = ev.get("history") or {}
        elif ev_type == "error":
            _log_stream_error(sku=sku, source=source, phase="images", event=ev)
            message = ev.get("user_hint") or ev.get("message") or "出图失败"
            _fail_state(db, sku, message)
            raise RuntimeError(message)

    if execution is not None:
        return persist_product_ops_generation_result(
            db,
            sku=sku,
            source=source,
            payload=payload,
            uploader_id=uploader_id,
            uploader_name=uploader_name,
            prompts=prompts,
            context=context,
            result_sink=result_sink,
            execution=execution,
            group_id=group_id,
        )

    if not persisted_history:
        message = "出图未落库"
        _fail_state(db, sku, message)
        raise RuntimeError(message)

    image_set = ProductOpsAiImageSet(
        sku=sku,
        version=_next_version(db, sku),
        drawdev_history_id=persisted_history.get("id"),
        group_id=group_id,
        source=source,
        status=STATE_PENDING_REVIEW,
        decision=DECISION_PENDING,
        input_snapshot_json=_safe_json(_snapshot_from_payload(payload), {}),
        prompts_json=_safe_json(persisted_history.get("prompts") or prompts, []),
        images_json=_safe_json(persisted_history.get("images") or [], []),
        images_ok=int(persisted_history.get("images_ok") or 0),
        images_total=int(persisted_history.get("images_total") or len(prompts)),
    )
    db.add(image_set)
    db.flush()
    enqueue_bed_upload_for_image_set(db, image_set, commit=False)

    state.status = STATE_PENDING_REVIEW
    state.latest_set_id = image_set.id
    state.auto_finished_at = datetime.now()
    state.last_error = ""
    db.commit()
    db.refresh(image_set)
    return image_set


async def regenerate_image_set_from_drawdev(
    db,
    *,
    sku: str,
    source: str,
    analysis_en: str,
    product_name: str,
    dimensions: str,
    metadata: Dict[str, Any],
    roles: List[str],
    hint: Optional[str],
    listing_copy: Optional[Dict[str, Any]],
    competitor_url: Optional[str],
    images: List[Dict[str, Any]],
    uploader_id: int,
    uploader_name: str,
    regenerate_fn: Optional[Callable[..., Any]] = None,
    images_stream: Optional[Callable[..., AsyncIterator[bytes]]] = None,
    on_event: Optional[Callable[[Dict[str, Any]], None]] = None,
    execution: Optional[ProductOpsExecutionContext] = None,
) -> ProductOpsAiImageSet:
    """风格重出:改 metadata + hint,复用上一轮 analysis_en/roles 只重跑 composer 出新 prompts,
    再接 /images 出新版套图、落新版本。regenerate_fn / images_stream 可注入便于测试。
    """
    if regenerate_fn is None or images_stream is None:
        from product_ops.drawdev_service import regenerate_draw_dev, stream_draw_dev_images

        regenerate_fn = regenerate_fn or regenerate_draw_dev
        images_stream = images_stream or stream_draw_dev_images

    if not product_name or not images:
        message = "重出缺少: " + ("产品名" if not product_name else "主图")
        _fail_state(db, sku, message)
        raise ValueError(message)
    if not analysis_en:
        message = "原始分析缺失,无法重出(请重新作图)"
        _fail_state(db, sku, message)
        raise ValueError(message)

    now = datetime.now()
    state = _state_for(db, sku)
    if state is None:
        state = ProductOpsAiSkuState(sku=sku, status=STATE_GENERATING, seen_at=now)
        db.add(state)
    state.status = STATE_GENERATING
    state.generation_attempts = int(state.generation_attempts or 0) + 1
    state.auto_started_at = now
    state.last_error = ""
    db.commit()

    
    if on_event:
        on_event({"type": "stage", "stage": "regenerate"})
    try:
        regen = await regenerate_fn(
            product_name=product_name,
            dimensions=dimensions,
            analysis_en=analysis_en,
            metadata=metadata,
            roles=roles,
            hint=hint,
            listing_copy=listing_copy,
        )
    except Exception as exc:
        message = str(exc)[:500] or "风格重出失败"
        _fail_state(db, sku, message)
        raise RuntimeError(message)

    prompts = regen.get("prompts") or []
    if not prompts:
        message = "风格重出未生成可用提示词"
        _fail_state(db, sku, message)
        raise RuntimeError(message)

    context: Dict[str, Any] = {
        "product_name": product_name,
        "dimensions": dimensions,
        "analysis_en": analysis_en,
        "analysis_cn": "",
        "metadata": regen.get("metadata") or metadata,
        "competitor_url": competitor_url,
        "competitor_insights": "",
        "competitor_insights_cn": "",
        "listing_copy": listing_copy,
    }

    
    persisted_history: Optional[Dict[str, Any]] = None
    result_sink: Dict[str, Any] = {}
    if on_event:
        on_event({"type": "stage", "stage": "images"})
    image_stream_kwargs = {
        "input_images": images,
        "prompts": prompts,
        "context": context,
        "uploader_id": uploader_id,
        "uploader_name": uploader_name,
    }
    if execution is not None:
        image_stream_kwargs.update({
            "persist_result": False,
            "result_sink": result_sink,
        })
    async for ev in _events_from_stream(
        images_stream(**image_stream_kwargs)
    ):
        if on_event:
            on_event({"type": "progress", "phase": "images", "event": ev})
        ev_type = ev.get("type")
        if ev_type == "persisted":
            persisted_history = ev.get("history") or {}
        elif ev_type == "error":
            _log_stream_error(sku=sku, source=source, phase="images", event=ev)
            message = ev.get("user_hint") or ev.get("message") or "出图失败"
            _fail_state(db, sku, message)
            raise RuntimeError(message)

    if execution is not None:
        return persist_product_ops_generation_result(
            db,
            sku=sku,
            source=source,
            payload={
                "product_name": product_name,
                "dimensions": dimensions,
                "competitor_url": competitor_url,
                "images": images,
                "listing_copy": listing_copy,
            },
            uploader_id=uploader_id,
            uploader_name=uploader_name,
            prompts=prompts,
            context=context,
            result_sink=result_sink,
            execution=execution,
        )

    if not persisted_history:
        message = "出图未落库"
        _fail_state(db, sku, message)
        raise RuntimeError(message)

    image_set = ProductOpsAiImageSet(
        sku=sku,
        version=_next_version(db, sku),
        drawdev_history_id=persisted_history.get("id"),
        source=source,
        status=STATE_PENDING_REVIEW,
        decision=DECISION_PENDING,
        input_snapshot_json=_safe_json(
            _snapshot_from_payload(
                {
                    "product_name": product_name,
                    "dimensions": dimensions,
                    "competitor_url": competitor_url,
                    "images": images,
                    "listing_copy": listing_copy,
                }
            ),
            {},
        ),
        prompts_json=_safe_json(persisted_history.get("prompts") or prompts, []),
        images_json=_safe_json(persisted_history.get("images") or [], []),
        images_ok=int(persisted_history.get("images_ok") or 0),
        images_total=int(persisted_history.get("images_total") or len(prompts)),
    )
    db.add(image_set)
    db.flush()
    enqueue_bed_upload_for_image_set(db, image_set, commit=False)

    state.status = STATE_PENDING_REVIEW
    state.latest_set_id = image_set.id
    state.auto_finished_at = datetime.now()
    state.last_error = ""
    db.commit()
    db.refresh(image_set)
    return image_set


def decide_image_set(
    db,
    *,
    sku: str,
    decision: str,
    user_id: int,
    user_name: str,
) -> ProductOpsAiImageSet:
    """See the collaboration README for environment and data scope."""
    if decision not in {DECISION_PENDING, DECISION_ACCEPTED, DECISION_SENT_TO_ARTWORK}:
        raise ValueError("decision 仅支持 pending_review / accepted / sent_to_artwork")

    state = _state_for(db, sku)
    if state is None:
        raise LookupError("SKU AI 状态不存在")
    image_set = None
    if state.latest_set_id:
        image_set = (
            db.query(ProductOpsAiImageSet)
            .filter(ProductOpsAiImageSet.id == state.latest_set_id)
            .first()
        )
    if image_set is None:
        image_set = (
            db.query(ProductOpsAiImageSet)
            .filter(ProductOpsAiImageSet.sku == sku)
            .order_by(ProductOpsAiImageSet.version.desc(), ProductOpsAiImageSet.id.desc())
            .first()
        )
    if image_set is None:
        raise LookupError("SKU 暂无 AI 图版本")

    now = datetime.now()
    if decision == DECISION_PENDING:
        
        image_set.decision = ""
        image_set.status = STATE_PENDING_REVIEW
        image_set.decision_by_id = None
        image_set.decision_by_name = ""
        image_set.decided_at = None
        state.status = STATE_PENDING_REVIEW
    else:
        image_set.decision = decision
        image_set.status = decision
        image_set.decision_by_id = user_id
        image_set.decision_by_name = user_name
        image_set.decided_at = now
        state.status = STATE_ACCEPTED if decision == DECISION_ACCEPTED else STATE_SENT_TO_ARTWORK
    db.commit()
    db.refresh(image_set)
    return image_set
