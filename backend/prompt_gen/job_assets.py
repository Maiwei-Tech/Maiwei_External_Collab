from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

from prompt_gen import storage


def _payload_images(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    images = payload.get("images")
    if isinstance(images, list) and images:
        return [item for item in images if isinstance(item, dict)]
    image = payload.get("image")
    return [image] if isinstance(image, dict) else []


def safe_asset_path(rel_path: str) -> Path:
    candidate = storage.absolute_path(str(rel_path or "")).resolve()
    root = storage.STORAGE_ROOT.resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise storage.StorageError("BAD_PATH", "任务图片路径不在允许目录") from exc
    return candidate


def cleanup_asset_paths(paths: Iterable[str]) -> Dict[str, Any]:
    deleted = 0
    missing = 0
    failed: List[str] = []
    for rel_path in dict.fromkeys(str(path) for path in paths if path):
        try:
            target = safe_asset_path(rel_path)
            if target.exists():
                target.unlink()
                deleted += 1
            else:
                missing += 1
        except Exception:
            failed.append(rel_path)
    return {"deleted": deleted, "missing": missing, "failed": failed}


def save_input_snapshot(payload: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
    saved: List[Dict[str, Any]] = []
    total_bytes = 0
    try:
        for index, image in enumerate(_payload_images(payload)):
            rel_path, size, _raw = storage.save_image(
                str(image.get("base64") or ""),
                str(image.get("filename") or f"input-{index + 1}.png"),
            )
            saved.append({
                "slot": str(image.get("slot") or ("primary" if index == 0 else f"reference_{index}"))[:64],
                "filename": str(image.get("filename") or f"input-{index + 1}.png")[:200],
                "path": rel_path,
                "size": int(size),
                "hint": str(image.get("hint") or "")[:500],
            })
            total_bytes += int(size)
    except Exception:
        cleanup_asset_paths(item["path"] for item in saved)
        raise
    if not saved:
        raise storage.StorageError("BAD_BASE64", "至少需要一张任务图片")
    return ({
        "version": 1,
        "product_name": str(payload.get("product_name") or "")[:200],
        "dimensions": str(payload.get("dimensions") or "")[:500],
        "competitor_url": str(payload.get("competitor_url") or "")[:2000] or None,
        "images": saved,
    }, total_bytes)


def collect_job_asset_paths(snapshot: Dict[str, Any], events: List[Dict[str, Any]]) -> List[str]:
    paths: List[str] = []
    for image in snapshot.get("images") or []:
        if isinstance(image, dict) and image.get("path"):
            paths.append(str(image["path"]))
    for event in events:
        if isinstance(event, dict) and event.get("type") == "image" and event.get("path"):
            paths.append(str(event["path"]))
    return list(dict.fromkeys(paths))
