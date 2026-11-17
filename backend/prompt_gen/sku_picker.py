"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import base64
import logging
import re
from typing import Any, Dict, List, Optional

from sqlalchemy import bindparam, text

from listing.queries import fetch_combo_child_materials, parse_combo_sku_list
from listing.services.image_proxy import ImageProxyError, load_public_image_for_download

logger = logging.getLogger(__name__)

MIN_KEYWORD_LEN = 2
DEFAULT_LIMIT = 20
MAX_LIMIT = 50





_LIKE_ESCAPE = "!"

_SEARCH_SQL = text(
    "SELECT sku, product_name, pic_url FROM productList"
    " WHERE sku LIKE :kw ESCAPE '!'"
    " ORDER BY (sku LIKE :prefix ESCAPE '!') DESC, sku"
    " LIMIT :limit"
)


def _escape_like(value: str) -> str:
    """转义 LIKE 通配符。不转义的话,用户敲一个 `%` 就等于把全库拉出来。"""
    out = value.replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2)
    return out.replace("%", f"{_LIKE_ESCAPE}%").replace("_", f"{_LIKE_ESCAPE}_")


def search_skus(engine, keyword: str, limit: int = DEFAULT_LIMIT) -> List[Dict[str, Any]]:
    """按 SKU 模糊搜领星商品。品名只出现在返回里供确认,**不参与匹配**。"""
    kw = (keyword or "").strip()
    if len(kw) < MIN_KEYWORD_LEN:
        return []
    safe = _escape_like(kw)
    capped = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    with engine.connect() as conn:
        rows = conn.execute(
            _SEARCH_SQL,
            {"kw": f"%{safe}%", "prefix": f"{safe}%", "limit": capped},
        ).mappings().all()
    return [
        {
            "sku": r["sku"],
            "productName": r["product_name"] or "",
            "picUrl": r["pic_url"] or "",
        }
        for r in rows
    ]


_PRODUCT_SQL = text(
    "SELECT sku, product_name, pic_url, purchase_remark, sku_list FROM productList"
    " WHERE sku = :sku LIMIT 1"
)




_REMARK_BATCH_SQL = text(
    "SELECT sku, purchase_remark FROM productList WHERE sku IN :skus"
).bindparams(bindparam("skus", expanding=True))

_FS_BATCH_SQL = text(
    "SELECT sku, purchase_notes, purchase_url FROM fs_data WHERE sku IN :skus"
).bindparams(bindparam("skus", expanding=True))

_CONTENT_TYPE_EXT = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}


def _first_text(*values: Any) -> str:
    for value in values:
        text_value = str(value or "").strip()
        if text_value:
            return text_value
    return ""


def _safe_name_part(sku: str) -> str:
    """SKU 进文件名前去掉路径字符 —— 下游 ImagePayload schema 也拒斜杠 / 反斜杠 / 双点。"""
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "-", (sku or "").strip())
    return cleaned.strip("-.") or "sku"


def _load_main_image(url: str, sku: str, image_loader) -> Optional[Dict[str, Any]]:
    """下载领星主图。取不到就返回 None —— 缺图不该让整个预填失败。"""
    if not (url or "").strip():
        return None
    try:
        content_type, raw = image_loader(url)
    except ImageProxyError:
        return None
    if not raw:
        return None
    ext = _CONTENT_TYPE_EXT.get((content_type or "").split(";")[0].strip().lower(), "jpg")
    return {
        "filename": f"{_safe_name_part(sku)}-main.{ext}",
        "contentType": content_type,
        "base64": base64.b64encode(raw).decode("ascii"),
    }


def _dedup_keep_order(values: List[str]) -> List[str]:
    seen: set = set()
    out: List[str] = []
    for v in values:
        key = (v or "").strip()
        if key and key not in seen:
            seen.add(key)
            out.append(key)
    return out


def _combo_child_skus(engine, sku: str, sku_list: Any) -> List[str]:
    """See the collaboration README for environment and data scope."""
    children = list(parse_combo_sku_list(sku_list))
    try:
        dash_rows = fetch_combo_child_materials(engine, [sku]).get(sku) or []
    except Exception:  
        dash_rows = []
    children.extend(_first_text(r.get("sku")) for r in dash_rows)
    return [c for c in _dedup_keep_order(children) if c != sku]


def _build_purchases(conn, sku: str, child_skus: List[str]) -> List[Dict[str, str]]:
    """按「SKU 自身 → 各子件」的顺序装配采购资料条目。

    每条 = {sku, option, url};`sku` 为空表示资料属于被查的 SKU 自己。
    选项口径与美工卡一致:领星 purchase_remark 优先、飞书 purchase_notes 兜底。
    """
    targets = _dedup_keep_order([sku, *child_skus])
    remarks = {
        r["sku"]: r["purchase_remark"]
        for r in conn.execute(_REMARK_BATCH_SQL, {"skus": targets}).mappings()
    }
    materials = {
        r["sku"]: r for r in conn.execute(_FS_BATCH_SQL, {"skus": targets}).mappings()
    }

    entries: List[Dict[str, str]] = []
    seen: set = set()
    for target in targets:
        material = materials.get(target) or {}
        option = _first_text(remarks.get(target), material.get("purchase_notes"))
        url = _first_text(material.get("purchase_url"))
        if not option and not url:
            continue
        
        key = (option, url)
        if key in seen:
            continue
        seen.add(key)
        entries.append(
            {"sku": "" if target == sku else target, "option": option, "url": url}
        )
    return entries


def fetch_sku_input(
    engine,
    sku: str,
    image_loader=load_public_image_for_download,
) -> Optional[Dict[str, Any]]:
    """按 SKU 取作图预填输入 + 采购资料。SKU 不在领星表返回 None(调用方转 404)。"""
    key = (sku or "").strip()
    if not key:
        return None
    with engine.connect() as conn:
        product = conn.execute(_PRODUCT_SQL, {"sku": key}).mappings().first()
        if not product:
            return None

    child_skus = _combo_child_skus(engine, key, product["sku_list"])
    with engine.connect() as conn:
        purchases = _build_purchases(conn, key, child_skus)

    return {
        "sku": product["sku"],
        "productName": product["product_name"] or "",
        "mainImage": _load_main_image(product["pic_url"] or "", product["sku"], image_loader),
        
        "purchases": purchases,
    }









def fetch_qc_image_ids(sku: str, product_info_fn=None) -> Dict[str, Any]:
    """取该 SKU 的质检图 file_id 列表。

    返回 `{"fileIds": [...], "count": N}`。`count` 是领星里的**总张数**
    (`max(file_ids, urls)`),可能大于 fileIds —— 旧字段只暴露一张 URL,
    没有 file_id 的那些取不下来,界面要能说清「有 N 张、这儿能显示 M 张」。

    🔴 **全程 fail-soft**:未配凭证、SKU 不在领星、接口限流超时,一律返回空,
       绝不抛。质检图是附赠品,不能把「选 SKU 填主图」这件主线一起带走。
    """
    key = (sku or "").strip()
    empty = {"fileIds": [], "count": 0}
    if not key:
        return empty
    if product_info_fn is None:
        from purchase_warehouse.lingxing_openapi import get_product_info

        product_info_fn = get_product_info
    try:
        info = product_info_fn(key)
    except Exception as exc:                           # noqa: BLE001
        logger.warning("prompt_gen.qc_images.lookup_failed sku=%s: %s", key, exc)
        return empty
    if not isinstance(info, dict) or not info.get("exists"):
        return empty
    file_ids = [int(f) for f in (info.get("qc_image_file_ids") or []) if f]
    return {
        "fileIds": file_ids,
        "count": int(info.get("qc_image_count") or len(file_ids)),
    }
