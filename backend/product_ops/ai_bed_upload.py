"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import json
import socket
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import or_, text
from sqlalchemy.orm import Session

import database as _db
from config import config
from product_ops.models import ProductOpsAiImageSet
from prompt_gen import storage
from prompt_gen.image_bed import is_bed_url
from prompt_gen.models import PromptGenDrawDevHistory


BED_STATUS_PENDING = "pending"
BED_STATUS_RUNNING = "running"
BED_STATUS_SUCCEEDED = "succeeded"
BED_STATUS_PARTIAL_FAILED = "partial_failed"
BED_STATUS_FAILED = "failed"

RETRYABLE_STATUSES = {BED_STATUS_PENDING, BED_STATUS_PARTIAL_FAILED, BED_STATUS_FAILED}
DEFAULT_LEASE_SECONDS = 20 * 60
DEFAULT_MAX_ATTEMPTS = 5
DEFAULT_MAX_SETS_PER_RUN = 5
ADVISORY_LOCK_KEY = 2026070801





DEFAULT_DRAWDEV_SWEEP_MAX_UPLOADS = 50







DEFAULT_INPUT_SWEEP_MAX_UPLOADS = 30


def _drawdev_sweep_enabled() -> bool:
    """独立开关(config.yaml product_ops.drawdev_sweep_enabled,默认开):关掉只停
    drawdev 全表镜像 sweep,不影响本 job 的套图上传队列处理,运维不必回滚代码。

    用 scheduler_admin.service._bool 而不是裸 bool(...):YAML 里如果手滑写成带引号的
    字符串 "false",Python 的 bool("false") 是 True —— 关不掉且不报错,是最坏的失效
    方式。同一个 product_ops 段的 auto_ai_generate_enabled 就是用 _bool 读的,这里跟
    它保持一致。函数体内延迟 import 是为了避开循环导入:scheduler_admin.service 经
    product_ops.ai_service 反向依赖本模块(ai_service 顶部 import 了本文件的
    enqueue_bed_upload_for_image_set)。
    """
    from scheduler_admin.service import _bool

    section = config.get("product_ops", {}) if isinstance(config, dict) else {}
    section = section if isinstance(section, dict) else {}
    return _bool(section.get("drawdev_sweep_enabled"), True)


def _input_sweep_enabled() -> bool:
    """独立开关(config.yaml product_ops.input_sweep_enabled,默认开):关掉只停
    输入图镜像 sweep,不影响 drawdev 出图 sweep 或本 job 的套图上传队列,运维不必
    回滚代码。读法/理由同 _drawdev_sweep_enabled(同一个 _bool,不是裸 bool(...))。
    """
    from scheduler_admin.service import _bool

    section = config.get("product_ops", {}) if isinstance(config, dict) else {}
    section = section if isinstance(section, dict) else {}
    return _bool(section.get("input_sweep_enabled"), True)


BatchUploader = Callable[[List[Dict[str, Any]]], Dict[int, str]]
SingleUploader = Callable[[str, bytes, str], Optional[str]]
AbsolutePath = Callable[[str], Path]


def make_lease_owner(prefix: str = "product-ops-ai-bed") -> str:
    host = socket.gethostname() or "host"
    return f"{prefix}:{host}:{uuid.uuid4().hex[:12]}"


def _json_list(value: Any) -> List[Dict[str, Any]]:
    try:
        parsed = json.loads(value or "[]")
    except Exception:
        return []
    if not isinstance(parsed, list):
        return []
    return [item for item in parsed if isinstance(item, dict)]


def _dump_json(value: List[Dict[str, Any]]) -> str:
    return json.dumps(value, ensure_ascii=False)


def _ok_images(images: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [im for im in images if im.get("ok") and im.get("path")]


def _counts(images: List[Dict[str, Any]]) -> tuple[int, int]:
    ok = _ok_images(images)
    uploaded = sum(1 for im in ok if is_bed_url(str(im.get("bed_url") or "")))
    return uploaded, len(ok)


def _history_for_set(db: Session, image_set: ProductOpsAiImageSet) -> Optional[PromptGenDrawDevHistory]:
    if not image_set.drawdev_history_id:
        return None
    return (
        db.query(PromptGenDrawDevHistory)
        .filter(PromptGenDrawDevHistory.id == image_set.drawdev_history_id)
        .first()
    )


def _entry_by_role(images: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for image in images:
        role = str(image.get("role") or "").strip()
        if role:
            out[role] = image
    return out


def enqueue_bed_upload_for_image_set(
    db: Session,
    image_set: ProductOpsAiImageSet,
    *,
    now: Optional[datetime] = None,
    commit: bool = True,
) -> ProductOpsAiImageSet:
    """Mark an image set for image-bed upload without running network IO."""
    now = now or datetime.now()
    images = _json_list(image_set.images_json)
    uploaded, total = _counts(images)

    image_set.bed_total_count = total
    image_set.bed_uploaded_count = uploaded
    image_set.bed_attempts = 0
    image_set.bed_lease_owner = ""
    image_set.bed_lease_expires_at = None
    image_set.bed_started_at = None
    image_set.bed_finished_at = None
    image_set.bed_error = ""
    if total == 0 or uploaded >= total:
        image_set.bed_status = BED_STATUS_SUCCEEDED
    else:
        image_set.bed_status = BED_STATUS_PENDING
        image_set.bed_queued_at = now
    if commit:
        db.commit()
        db.refresh(image_set)
    return image_set


def _try_claim_mutex(db: Session) -> bool:
    bind = db.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return True
    return bool(
        db.execute(
            text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
            {"lock_key": ADVISORY_LOCK_KEY},
        ).scalar()
    )


def claim_next_bed_upload_set(
    db: Session,
    *,
    lease_owner: str,
    lease_seconds: int = DEFAULT_LEASE_SECONDS,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    now: Optional[datetime] = None,
) -> Optional[ProductOpsAiImageSet]:
    now = now or datetime.now()
    if not _try_claim_mutex(db):
        db.rollback()
        return None

    query = db.query(ProductOpsAiImageSet).filter(
        or_(
            ProductOpsAiImageSet.bed_status.in_(list(RETRYABLE_STATUSES)),
            ProductOpsAiImageSet.bed_status == BED_STATUS_RUNNING,
        )
    )
    bind = db.get_bind()
    if bind is not None and bind.dialect.name not in {"sqlite"}:
        query = query.with_for_update(skip_locked=True)

    rows = (
        query.order_by(
            ProductOpsAiImageSet.bed_queued_at.asc(),
            ProductOpsAiImageSet.id.asc(),
        )
        .limit(20)
        .all()
    )
    candidate = None
    for row in rows:
        if row.bed_status == BED_STATUS_RUNNING:
            if row.bed_lease_expires_at is None or row.bed_lease_expires_at <= now:
                candidate = row
                break
            continue
        if int(row.bed_attempts or 0) < max_attempts:
            candidate = row
            break
    if candidate is None:
        return None

    candidate.bed_status = BED_STATUS_RUNNING
    candidate.bed_attempts = int(candidate.bed_attempts or 0) + 1
    candidate.bed_started_at = now
    candidate.bed_finished_at = None
    candidate.bed_lease_owner = lease_owner
    candidate.bed_lease_expires_at = now + timedelta(seconds=lease_seconds)
    candidate.bed_error = ""
    db.commit()
    db.refresh(candidate)
    return candidate


def _default_batch_uploader(file_items: List[Dict[str, Any]]) -> Dict[int, str]:
    from listing.services.artwork_upload import _upload_batch_to_superbed

    return _upload_batch_to_superbed(file_items)


def _default_single_uploader(filename: str, data: bytes, mime: str) -> Optional[str]:
    from listing.services.artwork_upload import _upload_to_superbed

    return _upload_to_superbed(filename, data, mime)


def _mark_entry_success(
    entry: Dict[str, Any],
    history_entry: Optional[Dict[str, Any]],
    url: str,
) -> None:
    entry["bed_url"] = url
    entry.pop("bed_error", None)
    if history_entry is not None:
        history_entry["bed_url"] = url
        history_entry.pop("bed_error", None)


def _mark_entry_failure(
    entry: Dict[str, Any],
    history_entry: Optional[Dict[str, Any]],
    message: str,
) -> None:
    attempts = int(entry.get("bed_attempts", 0) or 0) + 1
    entry["bed_attempts"] = attempts
    entry["bed_error"] = message
    if history_entry is not None:
        history_entry["bed_attempts"] = int(history_entry.get("bed_attempts", 0) or 0) + 1
        history_entry["bed_error"] = message


def _finish_status(uploaded_count: int, total_count: int) -> str:
    if total_count <= 0 or uploaded_count >= total_count:
        return BED_STATUS_SUCCEEDED
    if uploaded_count > 0:
        return BED_STATUS_PARTIAL_FAILED
    return BED_STATUS_FAILED


def process_image_set_bed_upload(
    db: Session,
    image_set_id: int,
    *,
    absolute_path: AbsolutePath = storage.absolute_path,
    batch_uploader: BatchUploader = _default_batch_uploader,
    single_uploader: SingleUploader = _default_single_uploader,
    now: Optional[datetime] = None,
) -> Dict[str, int]:
    """Upload one image set to Superbed and write bed_url back into both JSON copies."""
    now = now or datetime.now()
    image_set = db.query(ProductOpsAiImageSet).filter(ProductOpsAiImageSet.id == image_set_id).first()
    if image_set is None:
        raise LookupError("AI image set not found")

    set_images = _json_list(image_set.images_json)
    history = _history_for_set(db, image_set)
    history_images = _json_list(history.images_json) if history is not None else []
    history_by_role = _entry_by_role(history_images)

    targets: List[Dict[str, Any]] = []
    failed = 0
    for entry in _ok_images(set_images):
        if is_bed_url(str(entry.get("bed_url") or "")):
            continue
        role = str(entry.get("role") or "").strip()
        history_entry = history_by_role.get(role)
        rel_path = str(entry.get("path") or "")
        try:
            abs_path = absolute_path(rel_path)
        except Exception:
            abs_path = Path("")
        if not abs_path.exists():
            _mark_entry_failure(entry, history_entry, "本地文件不存在,无法上传图床")
            failed += 1
            continue
        try:
            data = abs_path.read_bytes()
        except Exception as exc:
            _mark_entry_failure(entry, history_entry, f"读取本地文件失败: {exc}")
            failed += 1
            continue
        filename = str(entry.get("filename") or f"{role or 'image'}.png")
        mime = storage.content_type_of(rel_path)
        targets.append(
            {
                "entry": entry,
                "history_entry": history_entry,
                "filename": filename,
                "buf": data,
                "mime_type": mime,
            }
        )

    uploaded = 0
    batch_items = [
        {"filename": t["filename"], "buf": t["buf"], "mime_type": t["mime_type"]}
        for t in targets
    ]
    batch_urls = batch_uploader(batch_items) if batch_items else {}
    for idx, target in enumerate(targets):
        url = str(batch_urls.get(idx) or "")
        if url and is_bed_url(url):
            _mark_entry_success(target["entry"], target["history_entry"], url)
            uploaded += 1
            continue

        fallback = single_uploader(target["filename"], target["buf"], target["mime_type"])
        fallback = str(fallback or "")
        if fallback and is_bed_url(fallback):
            _mark_entry_success(target["entry"], target["history_entry"], fallback)
            uploaded += 1
        else:
            _mark_entry_failure(target["entry"], target["history_entry"], "图床上传失败或未返回有效 URL")
            failed += 1

    uploaded_count, total_count = _counts(set_images)
    image_set.images_json = _dump_json(set_images)
    image_set.bed_uploaded_count = uploaded_count
    image_set.bed_total_count = total_count
    image_set.bed_status = _finish_status(uploaded_count, total_count)
    image_set.bed_error = "" if image_set.bed_status == BED_STATUS_SUCCEEDED else f"{failed} 张图床上传失败"
    image_set.bed_finished_at = now
    image_set.bed_lease_owner = ""
    image_set.bed_lease_expires_at = None
    if history is not None:
        history.images_json = _dump_json(history_images)

    db.commit()
    db.refresh(image_set)
    return {
        "uploaded": uploaded,
        "failed": failed,
        "total": total_count,
        "uploaded_count": uploaded_count,
    }


def process_pending_bed_upload_sets(
    db: Session,
    *,
    max_sets: int = DEFAULT_MAX_SETS_PER_RUN,
    lease_owner: Optional[str] = None,
) -> Dict[str, int]:
    owner = lease_owner or make_lease_owner()
    processed = 0
    uploaded = 0
    failed = 0
    for _ in range(max(0, int(max_sets))):
        image_set = claim_next_bed_upload_set(db, lease_owner=owner)
        if image_set is None:
            break
        result = process_image_set_bed_upload(db, int(image_set.id))
        processed += 1
        uploaded += int(result.get("uploaded", 0) or 0)
        failed += int(result.get("failed", 0) or 0)
    return {"processed": processed, "uploaded": uploaded, "failed": failed}


def run_product_ops_ai_bed_upload_job() -> Dict[str, Any]:
    """Scheduler entrypoint for Product Ops AI image-bed post-processing.

    末尾顺带兜住两个全量 sweep,drawdev 出图在前、输入图在后(见文件顶部 docstring
    的优先级说明)。该 job 是唯一还在正常跑的图床上传 worker(每分钟一次,自带
    lease/重试/mutex),让它顺带覆盖两条镜像链路,比各自再建一个 job 更省维护。
    两个 sweep 各自独立 try/except:任一个失败/异常都不得影响本函数已完成的套图
    上传结果、也不得互相拖累对方 —— 语义与旧调用点(auto_ai_job.py 原 378-387 行)
    的"吞掉不阻断"一致。
    """
    if _db.SessionLocal is None:
        print("[product_ops_ai_bed] database not initialized, skip")
        return {"processed": 0, "uploaded": 0, "failed": 0, "skipped": 1}
    db = _db.SessionLocal()
    try:
        result = process_pending_bed_upload_sets(db)

        if _drawdev_sweep_enabled():
            try:
                from prompt_gen.image_bed import sweep_drawdev_images_to_bed

                sweep_result = sweep_drawdev_images_to_bed(
                    db, max_uploads=DEFAULT_DRAWDEV_SWEEP_MAX_UPLOADS
                )
                result["sweep"] = sweep_result
                print(
                    "[product_ops_ai_bed] drawdev sweep: "
                    f"uploaded={sweep_result['uploaded']} failed={sweep_result['failed']} "
                    f"backlog={sweep_result['backlog']} burned_out={sweep_result['burned_out']} "
                    f"stopped_early={sweep_result['stopped_early']}"
                )
            except Exception as exc:
                print(f"[product_ops_ai_bed] drawdev sweep failed(忽略,不影响套图上传结果): {exc}")
        else:
            print("[product_ops_ai_bed] drawdev sweep 已被 config 开关关闭,跳过")

        if _input_sweep_enabled():
            try:
                from prompt_gen.image_bed import sweep_input_images_to_bed

                input_sweep_result = sweep_input_images_to_bed(
                    db, max_uploads=DEFAULT_INPUT_SWEEP_MAX_UPLOADS
                )
                result["input_sweep"] = input_sweep_result
                print(
                    "[product_ops_ai_bed] input sweep: "
                    f"uploaded={input_sweep_result['uploaded']} failed={input_sweep_result['failed']} "
                    f"backlog={input_sweep_result['backlog']} burned_out={input_sweep_result['burned_out']} "
                    f"stopped_early={input_sweep_result['stopped_early']}"
                )
            except Exception as exc:
                
                
                
                
                try:
                    db.rollback()
                except Exception:
                    pass
                print(f"[product_ops_ai_bed] input sweep failed(忽略,不影响其它结果): {exc}")
        else:
            print("[product_ops_ai_bed] input sweep 已被 config 开关关闭,跳过")

        return result
    finally:
        db.close()
