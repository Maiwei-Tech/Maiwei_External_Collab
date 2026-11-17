from __future__ import annotations

from collections.abc import Mapping

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import Response

from auth.dependencies import authenticate_eager, oauth2_scheme
from image_search.access import authenticate_search_access
from image_search.schemas import HealthResponse, SearchMode, SearchResponse
from image_search.service import (
    MAX_IMAGE_BYTES,
    ImageSearchUpstreamError,
    ImageUploadError,
    health_upstream,
    image_upstream,
    sanitize_search_payload,
    search_upstream,
    validate_image_upload,
)


router = APIRouter(prefix="/api/image-search", tags=["Image Search"])

_ERROR_STATUS = {
    "INVALID_IMAGE": 400,
    "UPSTREAM_VALIDATION": 400,
    "IMAGE_NOT_FOUND": 404,
    "SERVICE_LOADING": 503,
    "SERVICE_UNREACHABLE": 502,
    "UPSTREAM_ERROR": 502,
    "UPSTREAM_TIMEOUT": 504,
}


def _upstream_http_error(error: ImageSearchUpstreamError) -> HTTPException:
    return HTTPException(
        status_code=_ERROR_STATUS.get(error.code, 502),
        detail={"code": error.code, "message": error.message},
    )


@router.get("/health", response_model=HealthResponse)
async def image_search_health(token: str = Depends(oauth2_scheme)) -> Mapping[str, object]:
    authenticate_eager(token)
    try:
        return await health_upstream()
    except ImageSearchUpstreamError as error:
        raise _upstream_http_error(error) from error


@router.post("/search", response_model=SearchResponse)
async def search_image(
    file: UploadFile = File(...),
    top_k: int = Query(10),
    search_mode: SearchMode = Query(SearchMode.whole),
    token: str = Depends(oauth2_scheme),
) -> Mapping[str, object]:
    can_view_details = authenticate_search_access(token)
    content = await file.read(MAX_IMAGE_BYTES + 1)
    try:
        validate_image_upload(file.filename, file.content_type, content)
    except ImageUploadError as error:
        raise HTTPException(
            status_code=400,
            detail={"code": "INVALID_IMAGE", "message": str(error)},
        ) from error

    try:
        payload = await search_upstream(
            content=content,
            filename=file.filename or "query-image",
            content_type=file.content_type or "application/octet-stream",
            top_k=max(1, min(top_k, 50)),
            search_mode=search_mode.value,
            timeout=120.0 if search_mode is SearchMode.parts else 60.0,
        )
    except ImageSearchUpstreamError as error:
        raise _upstream_http_error(error) from error
    return sanitize_search_payload(payload, can_view_details=can_view_details)


@router.get("/image/{image_id}")
async def get_image(
    image_id: int,
    range_header: str | None = Header(None, alias="Range"),
    token: str = Depends(oauth2_scheme),
) -> Response:
    authenticate_eager(token)
    try:
        content, status_code, upstream_headers = await image_upstream(
            image_id,
            range_header,
        )
    except ImageSearchUpstreamError as error:
        raise _upstream_http_error(error) from error

    allowed_headers = {
        key: value
        for key, value in upstream_headers.items()
        if key.lower() in {"content-type", "content-length", "accept-ranges", "content-range"}
    }
    return Response(content=content, status_code=status_code, headers=allowed_headers)
