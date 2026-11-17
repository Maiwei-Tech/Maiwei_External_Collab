"""Read-only presentation of a SKU's Lingxing QC images, separate from artwork."""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlencode, urlsplit


_PREVIEW_PATH = re.compile(r"/api/file/previewimg/id/([1-9][0-9]*)/type/[0-9]+\.html")


def _json_array(value: Any) -> list:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return []
    return value if isinstance(value, list) else []


def _positive_file_id(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value).strip()
    return int(text) if re.fullmatch(r"[1-9][0-9]*", text) else None


def _http_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or any(ord(c) < 32 for c in value):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return None
        if parts.username or parts.password:
            return None
        parts.port  
    except ValueError:
        return None
    return value


def preview_file_id(value: Any) -> int | None:
    url = _http_url(value)
    if not url:
        return None
    parts = urlsplit(url)
    if parts.hostname != "erp.lingxing.com" or parts.port not in (None, 80, 443):
        return None
    match = _PREVIEW_PATH.fullmatch(parts.path)
    return int(match[1]) if match else None


def qc_file_ids(row: dict) -> set[int]:
    """IDs must come from the current SKU's source record, never the client."""
    ids = {fid for value in _json_array(row.get("mysql_qc_image_urls"))
           if (fid := preview_file_id(value)) is not None}
    for item in _json_array(row.get("mysql_qc_images")):
        if isinstance(item, dict) and (fid := _positive_file_id(item.get("file_id"))) is not None:
            ids.add(fid)
    return ids


def product_qc_image_urls(sku: str, row: dict) -> list[str]:
    """Keep the full ordered URL array; replace authenticated previews only."""
    urls: list[str] = []
    seen: set[str] = set()
    for value in _json_array(row.get("mysql_qc_image_urls")):
        url = _http_url(value)
        if not url:
            continue
        fid = preview_file_id(url)
        if fid is not None:
            url = "/api/listing/product-qc-image?" + urlencode({"sku": sku, "file_id": fid})
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls
