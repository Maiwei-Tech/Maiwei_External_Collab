from __future__ import annotations

from typing import Any, Dict, List, Optional
from urllib.parse import quote


MAX_IMAGE_EVENTS = 12
_METADATA_KEYS = {
    "palette_hint",
    "lighting_hint",
    "material_hint",
    "style_anchor",
    "product_name_en",
}


def _safe_nonnegative_int(value: Any, *, maximum: int = 2_147_483_647) -> int:
    try:
        return min(max(0, int(value or 0)), maximum)
    except (TypeError, ValueError, OverflowError):
        return 0


def _metadata(value: Any) -> Dict[str, str]:
    if not isinstance(value, dict):
        return {}
    return {
        str(key): str(item)[:1000]
        for key, item in value.items()
        if key in _METADATA_KEYS
    }


def bounded_drawdev_progress_preview(value: Any) -> Optional[Dict[str, Any]]:
    """Project only the structured source-inspection preview safe for employees."""

    if not isinstance(value, dict) or value.get("kind") != "source_inspections":
        return None
    raw_items = value.get("items")
    if not isinstance(raw_items, list):
        return None
    items: List[Dict[str, Any]] = []
    for raw_item in raw_items[:8]:
        if not isinstance(raw_item, dict):
            continue
        facts: List[Dict[str, str]] = []
        raw_facts = raw_item.get("facts")
        if isinstance(raw_facts, list):
            for raw_fact in raw_facts[:8]:
                if not isinstance(raw_fact, dict):
                    continue
                label = str(raw_fact.get("label") or "")[:32].strip()
                fact_value = str(raw_fact.get("value") or "")[:300].strip()
                if label and fact_value:
                    facts.append({"label": label, "value": fact_value})
        raw_uncertainties = raw_item.get("uncertainties")
        uncertainties = (
            [str(item)[:300] for item in raw_uncertainties[:4] if str(item).strip()]
            if isinstance(raw_uncertainties, list)
            else []
        )
        try:
            source_number = int(raw_item.get("source_number") or 1)
        except (TypeError, ValueError, OverflowError):
            source_number = 1
        if facts or uncertainties:
            items.append({
                "source_number": max(1, min(source_number, 8)),
                "label": str(raw_item.get("label") or "素材")[:60],
                "facts": facts,
                "uncertainties": uncertainties,
            })
    if not items:
        return None
    return {"kind": "source_inspections", "items": items}


def canonicalize_drawdev_event(event: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(event, dict):
        return None
    event_type = str(event.get("type") or "")
    if event_type in {"analysis_en", "analysis_cn"}:
        return {"type": event_type, "text": str(event.get("text") or "")[:30000]}
    if event_type == "phase":
        return {"type": "phase", "phase": str(event.get("phase") or "")[:32]}
    if event_type == "progress":
        total = _safe_nonnegative_int(event.get("total"), maximum=10_000)
        current = min(
            _safe_nonnegative_int(event.get("current"), maximum=10_000),
            total or 10_000,
        )
        stage = str(event.get("stage") or "")[:80]
        message = str(event.get("message") or "")[:240]
        if not stage or not message:
            return None
        progress: Dict[str, Any] = {
            "type": "progress",
            "stage": stage,
            "current": current,
            "total": total,
            "message": message,
            "updated_at": str(event.get("updated_at") or "")[:80],
        }
        for timestamp in ("stage_started_at", "observed_at"):
            if event.get(timestamp):
                progress[timestamp] = str(event[timestamp])[:80]
        preview = bounded_drawdev_progress_preview(event.get("preview"))
        if preview is not None:
            progress["preview"] = preview
        return progress
    if event_type == "competitor":
        return {
            "type": "competitor",
            "ok": bool(event.get("ok")),
            "title": str(event.get("title") or "")[:300],
            "bullets": _safe_nonnegative_int(event.get("bullets")),
            "chars": _safe_nonnegative_int(event.get("chars")),
        }
    if event_type == "prompts":
        raw_prompts = event.get("prompts")
        if not isinstance(raw_prompts, list):
            raw_prompts = []
        prompts = [
            {
                "role": str(item.get("role") or "")[:128],
                "prompt_en": str(item.get("prompt_en") or "")[:30000],
            }
            for item in raw_prompts[:MAX_IMAGE_EVENTS]
            if isinstance(item, dict) and item.get("role") and item.get("prompt_en")
        ]
        return {
            "type": "prompts",
            "prompts": prompts,
            "metadata": _metadata(event.get("metadata")),
            "competitor_insights": str(event.get("competitor_insights") or "")[:30000],
        }
    if event_type == "metadata_cn":
        return {
            "type": "metadata_cn",
            "metadata_cn": _metadata(event.get("metadata_cn")),
            "competitor_insights_cn": str(event.get("competitor_insights_cn") or "")[:30000],
        }
    if event_type == "image":
        ok = bool(event.get("ok"))
        return {
            "type": "image",
            "role": str(event.get("role") or "")[:128],
            "ok": ok,
            "path": str(event.get("path") or "")[:500],
            "filename": str(event.get("filename") or "")[:200],
            "size": _safe_nonnegative_int(event.get("size")),
            "attempts": _safe_nonnegative_int(event.get("attempts"), maximum=1_000_000),
            "error": "" if ok else "该图片生成失败",
        }
    if event_type == "error":
        return {
            "type": "error",
            "error_type": str(event.get("error_type") or "JOB_ERROR")[:64],
            "message": str(event.get("user_hint") or "生成失败，请重新发起")[:500],
        }
    if event_type in {"persisted", "done"}:
        return {"type": event_type}
    return None


def _event_key(event: Dict[str, Any]) -> str:
    if event.get("type") == "image":
        return f"image:{event.get('role') or ''}"
    return str(event.get("type") or "")


def _canonical_existing(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    by_key: Dict[str, Dict[str, Any]] = {}
    sequence = 0
    for event in events:
        if not isinstance(event, dict):
            continue
        canonical = canonicalize_drawdev_event(event)
        if canonical is None:
            continue
        sequence = max(sequence + 1, _safe_nonnegative_int(event.get("seq")))
        canonical["seq"] = sequence
        by_key[_event_key(canonical)] = canonical
    return sorted(by_key.values(), key=lambda item: int(item["seq"]))


def latest_drawdev_progress(events: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for event in reversed(_canonical_existing(events if isinstance(events, list) else [])):
        if event.get("type") == "progress":
            return {
                key: value
                for key, value in event.items()
                if key in {"stage", "current", "total", "message", "updated_at", "preview", "stage_started_at", "observed_at"}
            }
    return None


def upsert_drawdev_event(
    events: List[Dict[str, Any]],
    event: Dict[str, Any],
) -> List[Dict[str, Any]]:
    current = _canonical_existing(events if isinstance(events, list) else [])
    canonical = canonicalize_drawdev_event(event)
    if canonical is None:
        return current
    canonical["seq"] = max(
        (int(item.get("seq") or 0) for item in current),
        default=0,
    ) + 1
    key = _event_key(canonical)
    updated = [item for item in current if _event_key(item) != key]
    updated.append(canonical)

    image_events = [item for item in updated if item.get("type") == "image"]
    if len(image_events) > MAX_IMAGE_EVENTS:
        keep_image_sequences = {
            int(item["seq"])
            for item in sorted(image_events, key=lambda item: int(item["seq"]))[-MAX_IMAGE_EVENTS:]
        }
        updated = [
            item
            for item in updated
            if item.get("type") != "image" or int(item["seq"]) in keep_image_sequences
        ]
    return sorted(updated, key=lambda item: int(item["seq"]))


def public_drawdev_events(job_id: int, events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    public: List[Dict[str, Any]] = []
    for event in _canonical_existing(events if isinstance(events, list) else []):
        item = {key: value for key, value in event.items() if key != "path"}
        if event.get("type") == "image" and event.get("ok") and event.get("path"):
            role = quote(str(event.get("role") or ""), safe="")
            item["url"] = f"/api/prompt-gen/jobs/{int(job_id)}/progress-image/{role}"
        public.append(item)
    return public
