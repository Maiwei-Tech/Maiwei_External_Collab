"""飞书多维表客户端 — listing 项目独立的飞书 app(SKU 运营文案库)。

**注意**:这个客户端**不复用 backend/feishu/**(那是企业 IM 通知 app,完全不同 app_id)。
listing 用的 app_id 是 external_demo_identity,独立的 token 池。

原 Node 项目:src/sync-feishu-products.js / sync-feishu-to-fs-data.js(git history commit `06e35e6` 之前)

Phase 1: stub — 接口和签名先定下来,实际同步实现放 Phase 后续(飞书 sync job)。
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

import requests

from config import config





_NO_PROXY = {"http": None, "https": None}



_token_cache: Dict[str, Any] = {"token": None, "exp_at": 0}


def _get_tenant_access_token() -> str:
    """获取 / 刷新 tenant_access_token(2h TTL)。"""
    now = time.time()
    if _token_cache["token"] and _token_cache["exp_at"] - now > 60:
        return _token_cache["token"]

    cfg = (config.get("listing") or {}).get("feishu") or {}
    app_id = cfg.get("app_id")
    app_secret = cfg.get("app_secret")  
    if not app_id or not app_secret:
        raise RuntimeError("listing.feishu.app_id / app_secret 未配置")

    res = requests.post(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        json={"app_id": app_id, "app_secret": app_secret},
        timeout=cfg.get("timeout_ms", 30000) / 1000,
        proxies=_NO_PROXY,
    )
    res.raise_for_status()
    data = res.json()
    if data.get("code") != 0:
        raise RuntimeError(f"飞书 token 获取失败: {data}")
    _token_cache["token"] = data["tenant_access_token"]
    _token_cache["exp_at"] = now + int(data.get("expire", 7200)) - 300
    return _token_cache["token"]


def list_bitable_records(page_token: Optional[str] = None, page_size: int = 100) -> Dict[str, Any]:
    """分页拉取多维表记录。

    原 Node:server.js / sync-feishu-products.js
    返回 {items: [...], page_token, has_more}
    """
    cfg = (config.get("listing") or {}).get("feishu") or {}
    base = cfg.get("app_token")
    table_id = cfg.get("table_id")
    if not base or not table_id:
        raise RuntimeError("listing.feishu.app_token / table_id 未配置")

    token = _get_tenant_access_token()
    url = f"https://open.feishu.cn/open-apis/bitable/v1/apps/{base}/tables/{table_id}/records"
    params: Dict[str, Any] = {"page_size": min(page_size, 500)}
    if page_token:
        params["page_token"] = page_token

    res = requests.get(
        url,
        headers={"Authorization": f"Bearer {token}"},
        params=params,
        timeout=cfg.get("timeout_ms", 30000) / 1000,
        proxies=_NO_PROXY,
    )
    res.raise_for_status()
    data = res.json()
    if data.get("code") != 0:
        raise RuntimeError(f"飞书 list 失败: {data}")
    payload = data.get("data") or {}
    return {
        "items": payload.get("items", []),
        "page_token": payload.get("page_token"),
        "has_more": bool(payload.get("has_more")),
    }


def search_record_by_sku(sku: str) -> Optional[Dict[str, Any]]:
    """按 SKU 字段精确匹配单条记录。

    原 Node:bitable.records.search 调用
    Phase 1 暂为 stub,实际使用走 fs_data 缓存表更快。
    """
    return None




from urllib.parse import urlparse
import time as _time
import threading as _threading


_image_cache: Dict[str, tuple[str, bytes, float]] = {}
_image_cache_lock = _threading.Lock()

_IMAGE_CACHE_MAX_BYTES = 64 * 1024 * 1024
_IMAGE_CACHE_MAX_ITEM_BYTES = 8 * 1024 * 1024


def _is_allowed_feishu_image_url(url: str) -> bool:
    """See the collaboration README for environment and data scope."""
    try:
        p = urlparse(url)
        return (
            p.hostname == "open.feishu.cn"
            and p.path.startswith("/open-apis/drive/v1/medias/")
            and p.path.endswith("/download")
        )
    except Exception:
        return False


def _get_cached_image(url: str) -> Optional[tuple[str, bytes]]:
    with _image_cache_lock:
        e = _image_cache.get(url)
        if not e:
            return None
        ct, buf, exp = e
        if exp <= _time.time():
            _image_cache.pop(url, None)
            return None
        return ct, buf


def _set_cached_image(url: str, content_type: str, buf: bytes, ttl_s: int = 1200, max_size: int = 240) -> None:
    """简单 LRU:写入时先清过期项,再按张数(max_size)和总字节数封顶,淘汰最早插入的;单张过大不缓存。"""
    if len(buf) > _IMAGE_CACHE_MAX_ITEM_BYTES:
        return
    with _image_cache_lock:
        now = _time.time()
        for k in [k for k, e in _image_cache.items() if e[2] <= now]:
            _image_cache.pop(k, None)
        _image_cache.pop(url, None)  
        _image_cache[url] = (content_type, buf, now + ttl_s)
        total = sum(len(e[1]) for e in _image_cache.values())
        while len(_image_cache) > max_size or total > _IMAGE_CACHE_MAX_BYTES:
            
            first = next(iter(_image_cache))
            total -= len(_image_cache.pop(first)[1])


class FeishuImageError(Exception):
    def __init__(self, message: str, status_code: int = 502):
        super().__init__(message)
        self.status_code = status_code


def download_image(url: str) -> tuple[str, bytes]:
    """See the collaboration README for environment and data scope."""
    if not _is_allowed_feishu_image_url(url):
        raise FeishuImageError("Only Feishu drive media download URLs can be proxied.", 400)
    parsed = urlparse(url)
    download_url = url if parsed.query else f"{parsed.scheme}://{parsed.netloc}{parsed.path}"

    cached = _get_cached_image(url)
    if cached:
        return cached

    token = _get_tenant_access_token()
    cfg = (config.get("listing") or {}).get("feishu") or {}
    timeout = cfg.get("timeout_ms", 30000) / 1000

    res = requests.get(
        download_url,
        headers={"Authorization": f"Bearer {token}"},
        timeout=timeout,
        proxies=_NO_PROXY,
    )
    if not res.ok:
        raise FeishuImageError(f"Feishu image download failed: {res.status_code}", res.status_code)

    content_type = res.headers.get("content-type") or "application/octet-stream"
    buf = res.content
    _set_cached_image(url, content_type, buf)
    return content_type, buf
