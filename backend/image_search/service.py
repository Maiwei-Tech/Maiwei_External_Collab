from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import PurePath
from typing import Any

import httpx

from config import config


MAX_IMAGE_BYTES = 20 * 1024 * 1024

CONTENT_TYPE_EXTENSIONS: dict[str, frozenset[str]] = {
    "image/jpeg": frozenset({".jpg", ".jpeg"}),
    "image/png": frozenset({".png"}),
    "image/webp": frozenset({".webp"}),
    "image/bmp": frozenset({".bmp"}),
}
ALLOWED_CONTENT_TYPES = frozenset(CONTENT_TYPE_EXTENSIONS)


class ImageUploadError(ValueError):
    """The submitted query image violates the Portal upload contract."""


class ImageSearchUpstreamError(RuntimeError):
    """A stable Portal-facing classification of an upstream failure."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def derive_sku(path: object) -> str:
    """Derive a SKU from either a Windows or POSIX path without exposing it."""

    filename = re.split(r"[\\/]", str(path or ""))[-1]
    if not filename:
        return ""
    return filename.rsplit(".", 1)[0] if "." in filename else filename


def _as_mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def sanitize_search_payload(
    payload: Mapping[str, object],
    *,
    can_view_details: bool,
) -> dict[str, object]:
    """Allowlist fields by current access; upstream paths are never exposed."""

    sanitized_results: list[dict[str, object]] = []
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raw_results = []

    for value in raw_results:
        raw = _as_mapping(value)
        score = max(0.0, min(float(raw.get("score") or 0), 1.0))
        result: dict[str, object] = {"id": int(raw["id"]), "score": score}
        sanitized_results.append(result)
        if not can_view_details:
            continue

        raw_similar = raw.get("similar_items")
        if not isinstance(raw_similar, list):
            raw_similar = []
        similar_items = []
        for similar_value in raw_similar:
            similar = _as_mapping(similar_value)
            similar_items.append(
                {
                    "id": int(similar["id"]),
                    "sku_code": derive_sku(similar.get("path")),
                }
            )

        result.update(
            {
                "sku_code": str(raw.get("sku_code") or derive_sku(raw.get("path"))),
                "product_name": str(raw.get("product_name") or ""),
                "supplier_name": str(raw.get("supplier_name") or ""),
                "purchase_cost": float(raw.get("purchase_cost") or 0),
                "similar_items": similar_items,
            }
        )

    return {
        "query_id": str(payload.get("query_id") or ""),
        "total": len(sanitized_results),
        "can_view_details": can_view_details,
        "results": sanitized_results,
    }


def validate_image_upload(
    filename: str | None,
    content_type: str | None,
    content: bytes,
) -> None:
    """Validate type, suffix and size before contacting the anonymous upstream."""

    if not content:
        raise ImageUploadError("图片内容为空")
    if len(content) > MAX_IMAGE_BYTES:
        raise ImageUploadError("图片不能超过 20MB")

    normalized_type = (content_type or "").lower()
    if normalized_type not in ALLOWED_CONTENT_TYPES:
        raise ImageUploadError("仅支持 JPG、PNG、WEBP、BMP 图片")

    suffix = PurePath(filename or "").suffix.lower()
    if suffix not in CONTENT_TYPE_EXTENSIONS[normalized_type]:
        raise ImageUploadError("文件扩展名与图片类型不匹配")


def get_upstream_url() -> str:
    return str(
        (config.get("image_search") or {}).get(
            "upstream_url",
            "http://192.0.2.1:8005",
        )
    ).rstrip("/")


def _upstream_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return response.text.strip()
    if isinstance(payload, Mapping):
        detail = payload.get("detail") or payload.get("message")
        if isinstance(detail, str):
            return detail
    return ""


def _raise_for_upstream_response(response: httpx.Response, *, image: bool = False) -> None:
    if response.is_success:
        return
    message = _upstream_message(response)
    if image and response.status_code == 404:
        raise ImageSearchUpstreamError("IMAGE_NOT_FOUND", "图片不存在或已从图库移除")
    if response.status_code == 422:
        raise ImageSearchUpstreamError("UPSTREAM_VALIDATION", "图搜服务未接受该图片或参数")
    if response.status_code >= 500 and "not initialized" in message.lower():
        raise ImageSearchUpstreamError("SERVICE_LOADING", "图搜服务正在启动，请稍候重试")
    raise ImageSearchUpstreamError("UPSTREAM_ERROR", "图搜服务暂时不可用")


async def search_upstream(
    *,
    content: bytes,
    filename: str,
    content_type: str,
    top_k: int,
    search_mode: str,
    timeout: float,
) -> Mapping[str, object]:
    try:
        async with httpx.AsyncClient(
            base_url=get_upstream_url(),
            trust_env=False,
            timeout=timeout,
        ) as client:
            response = await client.post(
                "/search",
                files={"file": (filename, content, content_type)},
                data={
                    "top_k": str(top_k),
                    "search_mode": search_mode,
                    "use_rerank": "true",
                },
            )
    except httpx.TimeoutException as exc:
        raise ImageSearchUpstreamError("UPSTREAM_TIMEOUT", "图搜服务响应超时") from exc
    except httpx.RequestError as exc:
        raise ImageSearchUpstreamError("SERVICE_UNREACHABLE", "无法连接图搜服务") from exc

    _raise_for_upstream_response(response)
    payload = response.json()
    if not isinstance(payload, Mapping):
        raise ImageSearchUpstreamError("UPSTREAM_ERROR", "图搜服务返回了无效数据")
    return payload


async def health_upstream() -> Mapping[str, object]:
    try:
        async with httpx.AsyncClient(
            base_url=get_upstream_url(),
            trust_env=False,
            timeout=8.0,
        ) as client:
            response = await client.get("/health")
    except httpx.TimeoutException as exc:
        raise ImageSearchUpstreamError("UPSTREAM_TIMEOUT", "图搜服务状态检查超时") from exc
    except httpx.RequestError as exc:
        raise ImageSearchUpstreamError("SERVICE_UNREACHABLE", "无法连接图搜服务") from exc

    _raise_for_upstream_response(response)
    payload = response.json()
    if not isinstance(payload, Mapping):
        raise ImageSearchUpstreamError("UPSTREAM_ERROR", "图搜服务返回了无效状态")
    return payload


async def image_upstream(
    image_id: int,
    range_header: str | None,
) -> tuple[bytes, int, Mapping[str, str]]:
    headers = {"Range": range_header} if range_header else None
    try:
        async with httpx.AsyncClient(
            base_url=get_upstream_url(),
            trust_env=False,
            timeout=30.0,
        ) as client:
            response = await client.get(f"/image/{image_id}", headers=headers)
    except httpx.TimeoutException as exc:
        raise ImageSearchUpstreamError("UPSTREAM_TIMEOUT", "图片读取超时") from exc
    except httpx.RequestError as exc:
        raise ImageSearchUpstreamError("SERVICE_UNREACHABLE", "无法连接图搜服务") from exc

    _raise_for_upstream_response(response, image=True)
    return response.content, response.status_code, response.headers
