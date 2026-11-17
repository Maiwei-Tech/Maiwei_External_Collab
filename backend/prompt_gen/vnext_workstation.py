"""Portal history continuation for an already created Draw vNext project.

The vNext snapshot remains the authority for card status and current versions.
History images change only after vNext has made an official delivery; every
reconciled file is checked against the immutable version hash first.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

from PIL import Image
from sqlalchemy.orm import Session

from prompt_gen import storage
from prompt_gen.job_assets import cleanup_asset_paths, safe_asset_path
from prompt_gen.job_progress import upsert_drawdev_event
from prompt_gen.models import PromptGenDrawDevHistory, PromptGenJob
from prompt_gen.vnext_bridge import (
    VNextBridgeError,
    VNextClient,
    has_active_tasks,
    latest_user_question,
    workstation_metadata,
    workstation_prompts,
)


def _object(value: object) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            pass
    return {}


def _array(value: object) -> list[dict[str, Any]]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            value = []
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def history_project_id(row: PromptGenDrawDevHistory) -> str:
    source = _object(row.input_snapshot_json)
    project_id = str(source.get("vnext_project_id") or "")
    if source.get("workflow") != "vnext" or not project_id or row.batch_id != project_id:
        raise ValueError("这条历史记录不是可续改的 vNext 项目")
    return project_id


def is_vnext_history(row: PromptGenDrawDevHistory) -> bool:
    return _object(row.input_snapshot_json).get("workflow") == "vnext"


def history_synced_version_map(row: PromptGenDrawDevHistory) -> dict[str, str]:
    sync = _object(_object(row.metadata_json).get("vnext_final_sync"))
    return {
        str(key): str(value)
        for key, value in _object(sync.get("version_map")).items()
    }


def history_images(row: PromptGenDrawDevHistory) -> list[dict[str, Any]]:
    return _array(row.images_json)


def _assets(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted(
        _array(snapshot.get("assets")),
        key=lambda item: int(item.get("display_order") or 0),
    )


def current_version(snapshot: dict[str, Any], asset_id: str) -> dict[str, Any] | None:
    asset = next((item for item in _assets(snapshot) if item.get("asset_id") == asset_id), None)
    if not asset:
        return None
    version_id = asset.get("current_version_id")
    return next(
        (item for item in _array(asset.get("versions")) if item.get("version_id") == version_id),
        None,
    )


def project_state(
    snapshot: dict[str, Any], *, synced_version_map: dict[str, str] | None = None
) -> dict[str, Any]:
    project = _object(snapshot.get("project"))
    status = str(project.get("status") or "")
    issues = _array(snapshot.get("review_issues"))
    assets = []
    for asset in _assets(snapshot):
        asset_id = str(asset.get("asset_id") or "")
        version = current_version(snapshot, asset_id)
        version_id = str((version or {}).get("version_id") or "")
        assets.append({
            "asset_id": asset_id,
            "title": str(asset.get("title") or asset_id)[:200],
            "display_order": int(asset.get("display_order") or 0),
            "status": str(asset.get("status") or ""),
            "version_id": version_id,
            "version_number": int((version or {}).get("version_number") or 0),
            "qa_status": str((version or {}).get("qa_status") or ""),
            "issues": [
                {
                    "issue_code": str(issue.get("issue_code") or "")[:100],
                    "severity": str(issue.get("severity") or "")[:30],
                    "status": str(issue.get("status") or "")[:30],
                    "evidence": str(issue.get("evidence") or "")[:500],
                }
                for issue in issues
                if issue.get("asset_id") == asset_id and issue.get("version_id") == version_id
            ],
        })
    active = has_active_tasks(snapshot)
    delivery = _object(snapshot.get("delivery"))
    version_map = {item["asset_id"]: item["version_id"] for item in assets if item["version_id"]}
    latest_feedback = next(
        (task for task in reversed(_array(snapshot.get("tasks")))
         if task.get("task_type") == "interpret_feedback"),
        None,
    )
    return {
        "project_id": str(project.get("project_id") or ""),
        "status": status,
        "active": active,
        "question": latest_user_question(snapshot),
        "assets": assets,
        "feedback": {
            "status": str(latest_feedback.get("status") or ""),
            "error_code": str(latest_feedback.get("error_code") or ""),
        } if latest_feedback else None,
        "can_deliver": status == "READY_FOR_REVIEW" and not active,
        "delivered": status == "DELIVERED" and bool(delivery),
        "synced": status == "DELIVERED" and bool(delivery)
        and synced_version_map == version_map
        and _object(delivery.get("version_map")) == version_map,
    }


def delivery_descriptors(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    project = _object(snapshot.get("project"))
    delivery = _object(snapshot.get("delivery"))
    assets = _assets(snapshot)
    target_count = int(project.get("target_image_count") or 0)
    if project.get("status") != "DELIVERED" or not delivery:
        raise VNextBridgeError("项目尚未正式交付，无法同步历史。", status_code=409)
    if not assets or len(assets) != target_count or has_active_tasks(snapshot):
        raise VNextBridgeError("正式交付的图片数量或任务状态不完整。", status_code=409)
    version_map = _object(delivery.get("version_map"))
    if set(version_map) != {str(asset.get("asset_id") or "") for asset in assets}:
        raise VNextBridgeError("正式交付的版本清单不完整。", status_code=409)
    descriptors = []
    for asset in assets:
        asset_id = str(asset.get("asset_id") or "")
        version = current_version(snapshot, asset_id)
        if (
            asset.get("status") not in {"PASSED", "APPROVED"}
            or not version
            or version_map.get(asset_id) != version.get("version_id")
        ):
            raise VNextBridgeError("正式交付版本与当前审核版本不一致。", status_code=409)
        expected_hash = str(version.get("output_hash") or "")
        if len(expected_hash) != 64:
            raise VNextBridgeError("正式交付图片缺少校验值。", status_code=409)
        descriptors.append({
            "asset_id": asset_id,
            "version_id": str(version["version_id"]),
            "version_number": int(version.get("version_number") or 0),
            "hash": expected_hash,
            "width": int(version.get("width") or 0),
            "height": int(version.get("height") or 0),
        })
    return descriptors


def _valid_existing(path: str, expected_hash: str) -> bool:
    if not path:
        return False
    try:
        file = safe_asset_path(path)
        return file.is_file() and hashlib.sha256(file.read_bytes()).hexdigest() == expected_hash
    except (OSError, RuntimeError, storage.StorageError):
        return False


def _verify_png(raw: bytes, descriptor: dict[str, Any]) -> None:
    if hashlib.sha256(raw).hexdigest() != descriptor["hash"]:
        raise VNextBridgeError("正式交付图片校验失败，请重试。")
    try:
        with Image.open(io.BytesIO(raw)) as image:
            if image.format != "PNG" or image.size != (descriptor["width"], descriptor["height"]):
                raise ValueError("unexpected image type or dimensions")
            image.verify()
    except (OSError, ValueError) as exc:
        raise VNextBridgeError("正式交付图片格式校验失败，请重试。") from exc


async def prepare_delivery_images(
    client: VNextClient,
    project_id: str,
    snapshot: dict[str, Any],
    existing_images: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Download only changed versions; caller must clean new_paths if commit fails."""
    existing = {str(item.get("role") or ""): item for item in existing_images}
    images: list[dict[str, Any]] = []
    new_paths: list[str] = []
    try:
        for descriptor in delivery_descriptors(snapshot):
            role = descriptor["asset_id"]
            prior = existing.get(role) or {}
            prior_path = str(prior.get("path") or "") if prior.get("ok") else ""
            if await asyncio.to_thread(_valid_existing, prior_path, descriptor["hash"]):
                images.append({
                    "role": role, "ok": True, "path": prior_path,
                    "filename": str(prior.get("filename") or f"{role}.png"),
                    "size": int(prior.get("size") or 0),
                    "attempts": descriptor["version_number"], "error": None,
                })
                continue
            raw = await client.version_image(project_id, role, descriptor["version_id"])
            await asyncio.to_thread(_verify_png, raw, descriptor)
            path, size = await asyncio.to_thread(storage.save_raw_image, raw, "png")
            new_paths.append(path)
            images.append({
                "role": role, "ok": True, "path": path,
                "filename": f"{role}.png", "size": size,
                "attempts": descriptor["version_number"], "error": None,
            })
    except Exception:
        await asyncio.to_thread(cleanup_asset_paths, new_paths)
        raise
    return images, new_paths


def reconcile_history(
    db_factory: Callable[[], Session],
    *,
    row_id: int,
    project_id: str,
    snapshot: dict[str, Any],
    images: list[dict[str, Any]],
) -> list[str]:
    """Atomically replace Portal's partial history and source-job summary.

    Returns the image paths this commit stopped referencing, for the caller to
    delete. Nothing that can fail runs after the commit: the caller treats a
    normal return as "committed" and must not clean up the new files after that.
    """
    descriptors = delivery_descriptors(snapshot)
    version_map = {item["asset_id"]: item["version_id"] for item in descriptors}
    prompts = workstation_prompts(snapshot)
    if len(prompts) != len(descriptors) or len(images) != len(descriptors):
        raise VNextBridgeError("交付图片与提示词数量不一致。", status_code=409)
    db = db_factory()
    try:
        row_query = db.query(PromptGenDrawDevHistory).filter_by(id=row_id)
        job_query = db.query(PromptGenJob)
        bind = db.get_bind()
        if bind is not None and bind.dialect.name != "sqlite":
            row_query = row_query.with_for_update()
            job_query = job_query.with_for_update()
        row = row_query.one_or_none()
        try:
            actual_project_id = history_project_id(row) if row is not None else ""
        except ValueError:
            actual_project_id = ""
        if row is None or row.uploader_id <= 0 or actual_project_id != project_id:
            raise VNextBridgeError("历史记录已变更，请刷新后重试。", status_code=409)
        job = job_query.filter_by(id=row.source_job_id).one_or_none()
        if (
            job is None or job.status != "succeeded"
            or int(job.result_history_id or 0) != row_id
        ):
            raise VNextBridgeError("源任务状态已变更，请刷新后重试。", status_code=409)
        old_meta = _object(row.metadata_json)
        old_sync = _object(old_meta.get("vnext_final_sync"))
        old_images = _array(row.images_json)
        if old_sync.get("version_map") == version_map and old_images == images:
            return []
        replaced_paths = sorted(
            {str(item.get("path") or "") for item in old_images if item.get("path")}
            - {str(item.get("path") or "") for item in images if item.get("path")}
        )

        delivery = _object(snapshot.get("delivery"))
        old_meta.update(workstation_metadata(snapshot))
        old_meta["vnext_final_sync"] = {
            "project_id": project_id,
            "delivery_created_at": str(delivery.get("created_at") or ""),
            "version_map": version_map,
            "synced_at": datetime.now().isoformat(),
        }
        input_snapshot = _object(row.input_snapshot_json)
        input_snapshot["vnext_delivery"] = {
            "created_at": str(delivery.get("created_at") or ""),
            "version_map": version_map,
        }
        row.images_json = json.dumps(images, ensure_ascii=False)
        row.prompts_json = json.dumps(prompts, ensure_ascii=False)
        row.metadata_json = json.dumps(old_meta, ensure_ascii=False)
        row.input_snapshot_json = json.dumps(input_snapshot, ensure_ascii=False)
        row.images_ok = row.images_total = len(images)
        job.images_ok = job.images_total = len(images)
        job.outcome = "full"
        events = _array(job.events_json)
        for image in images:
            events = upsert_drawdev_event(events, {"type": "image", **image})
        events = upsert_drawdev_event(events, {
            "type": "progress",
            "stage": "portal.delivery_synced",
            "current": len(images),
            "total": len(images),
            "message": f"正式交付已同步 {len(images)}/{len(images)}",
            "updated_at": datetime.now().isoformat(),
        })
        job.events_json = json.dumps(events, ensure_ascii=False)
        db.commit()
        return replaced_paths
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
