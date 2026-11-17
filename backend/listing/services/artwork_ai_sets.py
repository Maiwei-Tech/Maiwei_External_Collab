from __future__ import annotations

import base64
import io
import json
import re
import zipfile
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import quote

from fastapi import HTTPException

from auth.dept_head import get_member_full_names_under_user_as_head
from auth.utils import is_admin
from listing import queries
from listing.db import get_db_engine
from listing.services.image_proxy import ImageProxyError, load_public_image_for_download
from product_ops.ai_service import build_auto_generation_input
from product_ops.models import ProductOpsAiImageSet, ProductOpsAiSkuState
from prompt_gen import storage
from prompt_gen.models import PromptGenDrawDevHistory


ImageUrlBuilder = Callable[[int, str], str]
ImageLoader = Callable[[str], Tuple[str, bytes]]

_IMAGE_EXT_BY_CONTENT_TYPE = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}


def collect_latest_ai_image_sets(
    db,
    skus: Iterable[str],
    image_url_builder: ImageUrlBuilder,
) -> Dict[str, List[Dict[str, Any]]]:
    sku_list = _clean_skus(skus)
    if not sku_list:
        return {}

    state_rows = (
        db.query(ProductOpsAiSkuState)
        .filter(
            ProductOpsAiSkuState.sku.in_(sku_list),
            ProductOpsAiSkuState.latest_set_id.isnot(None),
        )
        .all()
    )
    states_by_sku = {row.sku: row for row in state_rows}
    set_ids = [row.latest_set_id for row in state_rows if row.latest_set_id]
    if not set_ids:
        return {}

    image_sets = (
        db.query(ProductOpsAiImageSet)
        .filter(ProductOpsAiImageSet.id.in_(set_ids))
        .all()
    )
    sets_by_id = {row.id: row for row in image_sets}

    out: Dict[str, List[Dict[str, Any]]] = {}
    for sku in sku_list:
        state = states_by_sku.get(sku)
        image_set = sets_by_id.get(state.latest_set_id) if state else None
        if not image_set or image_set.sku != sku:
            continue
        images = _successful_image_payloads(image_set, image_url_builder)
        if not images:
            continue
        out[sku] = [_ai_set_payload(image_set, images)]
    return out


def collect_group_ai_image_set(
    db,
    group_id: Any,
    image_url_builder: ImageUrlBuilder,
) -> Optional[Dict[str, Any]]:
    image_set = (
        db.query(ProductOpsAiImageSet)
        .filter(ProductOpsAiImageSet.group_id == int(group_id))
        .order_by(ProductOpsAiImageSet.version.desc(), ProductOpsAiImageSet.id.desc())
        .first()
    )
    if not image_set:
        return None
    images = _successful_image_payloads(image_set, image_url_builder)
    if not images:
        return None
    return _ai_set_payload(image_set, images)


def overlay_ai_image_sets(artwork_out, db):
    shaped = _deep_model_copy(artwork_out)
    items = _response_items(shaped)
    member_skus: List[str] = []
    for item in items:
        member_skus.extend(_member_skus_for_overlay(item))
    by_sku = collect_latest_ai_image_sets(
        db,
        member_skus,
        image_url_builder=_artwork_ai_image_url,
    )
    for item in items:
        group_id = _item_group_id(item)
        if group_id and _item_is_combo(item):
            one = collect_group_ai_image_set(db, group_id, _artwork_ai_image_url)
            _set_item_ai_image_sets(item, [one] if one else [])
        elif _item_is_variant_group(item):
            sets: List[Dict[str, Any]] = []
            for member_sku in _item_family_member_skus(item):
                sets.extend(by_sku.get(member_sku, []))
            _set_item_ai_image_sets(item, sets)
        else:
            _set_item_ai_image_sets(item, by_sku.get(_item_sku(item), []))
    return shaped


def _image_set_or_404(db, set_id: int) -> ProductOpsAiImageSet:
    image_set = (
        db.query(ProductOpsAiImageSet)
        .filter(ProductOpsAiImageSet.id == set_id)
        .first()
    )
    if not image_set:
        raise HTTPException(404, "AI generated set not found")
    return image_set


def assert_ai_set_visible_to_artwork_user(db, user, image_set: ProductOpsAiImageSet) -> ProductOpsAiImageSet:
    if is_admin(user):
        return image_set

    sku = _clean_text(getattr(image_set, "sku", ""))
    designer = ""
    if sku:
        designer = _clean_text(queries.fetch_artwork_task_designer(get_db_engine(), sku))

    current_name = _clean_text(getattr(user, "full_name", "")) or _clean_text(getattr(user, "username", ""))
    if designer and current_name and designer == current_name:
        return image_set

    member_names = {
        _clean_text(name)
        for name in get_member_full_names_under_user_as_head(user, db)
        if _clean_text(name)
    }
    if designer and designer in member_names:
        return image_set

    raise HTTPException(403, "No permission to view this AI generated set")


def _image_match(image_set: ProductOpsAiImageSet, role: str) -> Dict[str, Any]:
    role_text = _clean_text(role)
    for image in _image_entries(image_set):
        if _clean_text(image.get("role")) == role_text and bool(image.get("ok")):
            return image
    raise HTTPException(404, "AI generated image not found")


def load_ai_image_bytes(
    db,
    image_set: ProductOpsAiImageSet,
    role: str,
    image_loader: ImageLoader = load_public_image_for_download,
) -> Tuple[str, bytes]:
    image = _image_match(image_set, role)
    abs_path = _safe_local_image_path(image.get("path"))
    if abs_path:
        try:
            if abs_path.exists():
                return storage.content_type_of(str(abs_path)), abs_path.read_bytes()
        except OSError:
            pass

    urls = _candidate_bed_urls(db, image_set, image)
    last_error: Optional[Exception] = None
    for url in urls:
        try:
            return image_loader(url)
        except ImageProxyError as exc:
            last_error = exc

    if isinstance(last_error, ImageProxyError):
        raise HTTPException(last_error.status_code, str(last_error))
    raise HTTPException(404, "AI generated image file not found")


def build_ai_set_zip(db, image_set: ProductOpsAiImageSet) -> bytes:
    images = _successful_image_entries(image_set)
    if not images:
        raise HTTPException(404, "AI generated set has no successful images")

    folder = _safe_zip_component(f"{image_set.sku}-AI生成套图", "AI-generated-set")
    out = io.BytesIO()
    success_count = 0
    errors: List[str] = []

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for index, image in enumerate(images, start=1):
            role = _clean_text(image.get("role")) or f"image-{index}"
            try:
                content_type, buf = load_ai_image_bytes(db, image_set, role)
            except Exception as exc:
                errors.append(f"{role} -> {exc}")
                continue
            if not buf:
                errors.append(f"{role} -> empty image")
                continue
            ext = _image_extension(content_type)
            role_part = _safe_zip_component(role, f"image-{index}")
            zf.writestr(f"{folder}/{index:02d}-{role_part}.{ext}", buf)
            success_count += 1
        if errors:
            zf.writestr(f"{folder}/download-errors.txt", "\n".join(errors))

    if success_count == 0:
        raise HTTPException(502, "AI generated set zip could not load any image")
    return out.getvalue()


def build_workbench_input_payload(
    row: Dict[str, Any],
    image_loader: ImageLoader = load_public_image_for_download,
) -> Dict[str, Any]:
    built = build_auto_generation_input(row or {})
    sku = _clean_text((row or {}).get("sku") or (row or {}).get("SKU"))
    main_image = None
    if built.main_image_url:
        try:
            content_type, image_bytes = image_loader(built.main_image_url)
            main_image = {
                "filename": f"{_safe_zip_component(sku, 'sku')}-main.{_image_extension(content_type)}",
                "contentType": content_type,
                "base64": base64.b64encode(image_bytes).decode("ascii"),
            }
        except ImageProxyError:
            main_image = None
    return {
        "sku": sku,
        "productName": built.product_name or "",
        "dimensions": built.dimensions or "",
        "competitorUrl": built.competitor_url,
        "mainImage": main_image,
    }


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _clean_skus(skus: Iterable[str]) -> List[str]:
    out: List[str] = []
    seen: set[str] = set()
    for value in skus or []:
        sku = _clean_text(value)
        if sku and sku not in seen:
            seen.add(sku)
            out.append(sku)
    return out


def _parse_json(value: Any, fallback: Any) -> Any:
    if value in (None, ""):
        return fallback
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def _image_entries(image_set: ProductOpsAiImageSet) -> List[Dict[str, Any]]:
    raw = _parse_json(image_set.images_json, [])
    if not isinstance(raw, list):
        return []
    return [image for image in raw if isinstance(image, dict)]


def _successful_image_entries(image_set: ProductOpsAiImageSet) -> List[Dict[str, Any]]:
    return [
        image
        for image in _image_entries(image_set)
        if bool(image.get("ok")) and _clean_text(image.get("role"))
    ]


def _successful_image_payloads(
    image_set: ProductOpsAiImageSet,
    image_url_builder: ImageUrlBuilder,
) -> List[Dict[str, Any]]:
    images: List[Dict[str, Any]] = []
    for image in _successful_image_entries(image_set):
        role = _clean_text(image.get("role"))
        images.append(
            {
                "role": role,
                "filename": image.get("filename") or "",
                "size": int(image.get("size") or 0),
                "url": image_url_builder(int(image_set.id), role),
            }
        )
    return images


def _ai_set_payload(
    image_set: ProductOpsAiImageSet,
    images: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    return {
        "setId": int(image_set.id),
        "sku": image_set.sku,
        "version": int(image_set.version or 0),
        "source": image_set.source or "",
        "status": image_set.status or "",
        "decision": image_set.decision or "",
        "imagesOk": int(image_set.images_ok or 0),
        "imagesTotal": int(image_set.images_total or 0),
        "images": list(images),
        "createdAt": _iso_or_none(getattr(image_set, "created_at", None)),
    }


def _iso_or_none(value: Any) -> Optional[str]:
    if not value:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _artwork_ai_image_url(set_id: int, role: str) -> str:
    return f"/api/listing/artwork-ai-images/{set_id}/{quote(role, safe='')}"


def _deep_model_copy(model):
    if isinstance(model, dict):
        import copy

        return copy.deepcopy(model)
    if hasattr(model, "model_copy"):
        return model.model_copy(deep=True)
    if hasattr(model, "copy"):
        return model.copy(deep=True)
    import copy

    return copy.deepcopy(model)


def _response_items(response) -> List[Any]:
    if isinstance(response, dict):
        items = response.get("items")
    else:
        items = getattr(response, "items", None)
    return items if isinstance(items, list) else []


def _item_sku(item) -> str:
    if isinstance(item, dict):
        return _clean_text(item.get("sku"))
    return _clean_text(getattr(item, "sku", ""))


def _item_field(item, name: str) -> Any:
    if isinstance(item, dict):
        return item.get(name)
    return getattr(item, name, None)


def _item_group_id(item) -> Optional[int]:
    value = _item_field(item, "groupId")
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _item_is_combo(item) -> bool:
    if bool(_item_field(item, "isComboFamily")):
        return True
    return _clean_text(_item_field(item, "taskType")) == "combo"


def _item_family_member_skus(item) -> List[str]:
    members = _item_field(item, "familyMembers")
    if not isinstance(members, list):
        return []
    out: List[str] = []
    for member in members:
        sku = _clean_text(member.get("sku")) if isinstance(member, dict) else ""
        if sku:
            out.append(sku)
    return out


def _item_is_variant_group(item) -> bool:
    if not _item_group_id(item) or _item_is_combo(item):
        return False
    return len(_item_family_member_skus(item)) > 1


def _member_skus_for_overlay(item) -> List[str]:
    if _item_group_id(item) and _item_is_combo(item):
        return []
    if _item_is_variant_group(item):
        return _item_family_member_skus(item)
    return [_item_sku(item)]


def _set_item_ai_image_sets(item, value: List[Dict[str, Any]]) -> None:
    if isinstance(item, dict):
        item["aiImageSets"] = value
        return
    try:
        setattr(item, "aiImageSets", value)
    except ValueError:
        object.__setattr__(item, "aiImageSets", value)


def _candidate_bed_urls(
    db,
    image_set: ProductOpsAiImageSet,
    image: Dict[str, Any],
) -> List[str]:
    urls: List[str] = []
    first = _clean_text(image.get("bed_url"))
    if first:
        urls.append(first)

    history_url = _history_bed_url(db, image_set, _clean_text(image.get("role")))
    if history_url and history_url not in urls:
        urls.append(history_url)
    return urls


def _history_bed_url(db, image_set: ProductOpsAiImageSet, role: str) -> str:
    if not image_set.drawdev_history_id:
        return ""
    history = (
        db.query(PromptGenDrawDevHistory)
        .filter(PromptGenDrawDevHistory.id == image_set.drawdev_history_id)
        .first()
    )
    if not history:
        return ""
    raw = _parse_json(history.images_json, [])
    if not isinstance(raw, list):
        return ""
    for image in raw:
        if not isinstance(image, dict):
            continue
        if _clean_text(image.get("role")) == role and _clean_text(image.get("bed_url")):
            return _clean_text(image.get("bed_url"))
    return ""


def _safe_local_image_path(path_value: Any):
    local_path = _clean_text(path_value)
    if not local_path:
        return None
    ext = local_path.rsplit(".", 1)[-1].lower() if "." in local_path else ""
    if ext not in storage.ALLOWED_EXT:
        return None
    try:
        resolved = storage.absolute_path(local_path).resolve()
        root = storage.STORAGE_ROOT.resolve()
        resolved.relative_to(root)
    except (OSError, RuntimeError, ValueError):
        return None
    return resolved


def _image_extension(content_type: str) -> str:
    base = _clean_text(content_type).split(";", 1)[0].lower()
    return _IMAGE_EXT_BY_CONTENT_TYPE.get(base, "jpg")


def _safe_zip_component(value: Any, fallback: str) -> str:
    text = _clean_text(value) or fallback
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", text)
    text = re.sub(r"\s+", " ", text).strip(". ")[:100]
    return text or fallback
