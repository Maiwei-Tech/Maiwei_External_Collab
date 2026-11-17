"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import datetime
import hashlib
import hmac
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote, urlparse



import requests

_ALGO = "AWS4-HMAC-SHA256"
_SERVICE = "s3"
_PUT_TIMEOUT_S = 30
_HEAD_TIMEOUT_S = 8
_PUT_ATTEMPTS = 2  



_MIRROR_CACHE: Dict[str, Tuple[str, float]] = {}
_MIRROR_CACHE_TTL_S = 6 * 3600
_MIRROR_CACHE_MAX = 4000  




_PREFETCH_WORKERS = 6





_PREFETCH_BUDGET_S = float(os.environ.get("LISTING_S3_PREFETCH_BUDGET_S", "25"))



_EXECUTOR: Optional[ThreadPoolExecutor] = None
_EXECUTOR_LOCK = threading.Lock()



_INFLIGHT: Dict[str, Any] = {}
_INFLIGHT_LOCK = threading.Lock()


def _executor() -> ThreadPoolExecutor:
    global _EXECUTOR
    if _EXECUTOR is None:
        with _EXECUTOR_LOCK:
            if _EXECUTOR is None:
                _EXECUTOR = ThreadPoolExecutor(
                    max_workers=_PREFETCH_WORKERS, thread_name_prefix="img-s3"
                )
    return _EXECUTOR

_EXT_BY_TYPE = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
_TYPE_BY_EXT = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


def _conf() -> Dict[str, Any]:
    """读 listing.s3 配置。惰性 import config,让本模块的单测不必依赖 backend/.env。"""
    try:
        from config import config

        return dict((config.get("listing") or {}).get("s3") or {})
    except Exception:
        return {}


def _setting(key: str, env_var: str) -> str:
    """env > config.listing.s3.<key>;两者都空返空串。"""
    return str(os.environ.get(env_var) or _conf().get(key) or "").strip()


def bucket() -> str:
    return _setting("bucket", "LISTING_S3_BUCKET")


def region() -> str:
    return _setting("region", "LISTING_S3_REGION")


def _access_key() -> str:
    return _setting("access_key", "LISTING_S3_ACCESS_KEY")


def _secret_key() -> str:
    return _setting("secret_key", "LISTING_S3_SECRET_KEY")


def _prefix() -> str:
    return (_setting("prefix", "LISTING_S3_PREFIX") or "listing").strip("/")


def is_enabled() -> bool:
    """四要素齐备才算配置好。任缺一项 → 整条 S3 中转静默跳过。"""
    return bool(bucket() and region() and _access_key() and _secret_key())


def _host() -> str:
    return f"{bucket()}.s3.{region()}.amazonaws.com"


def public_url(key: str) -> str:
    return f"https://{_host()}/{quote(key, safe='/~')}"


def is_s3_url(url: str) -> bool:
    """已经是本桶的 URL(别把自己的图再镜像一遍)。"""
    if not isinstance(url, str) or not bucket():
        return False
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host == _host().lower()


def _url_suffix(url: str) -> str:
    try:
        return Path(urlparse(url).path).suffix.lower()
    except Exception:
        return ""


def _key_ext(url: str) -> str:
    """key 里的扩展名 —— ★只能从源 URL 推,必须是 source_url 的纯函数。

    因为 `_object_exists` 探针跑在下载**之前**,那时还不知道真实 content-type。
    若 key 的扩展名取自下载后的 content-type,探针(只能猜)与实际存的 key 就会分叉
    —— 对无扩展名的源 URL(如 files.superbed.cn/proxy/<hex>)永远探不中,每次提交
    都重新下载+上传。真实类型由 PUT 的 Content-Type 头承载,Amazon 读的是它,不是后缀。
    """
    suffix = _url_suffix(url)
    if suffix == ".jpeg":
        return ".jpg"
    return suffix if suffix in _TYPE_BY_EXT else ".jpg"


def _content_type_for(content_type: Optional[str], url: str) -> str:
    """下载拿到的 content-type → 回给 Amazon 的可信 Content-Type。

    S3 把它原样回给 Amazon,给错(如 application/octet-stream)可能被拒。图床的
    content-type 可能带 `; charset=...` 或不可信,故先查表,再按 URL 后缀兜底。
    """
    ct = (content_type or "").split(";", 1)[0].strip().lower()
    if ct in _EXT_BY_TYPE:
        return ct
    return _TYPE_BY_EXT.get(_url_suffix(url), "image/jpeg")


def _object_key(source_url: str, ext: str) -> str:
    """按源 URL 内容寻址,天然幂等:同一张图重复提交复用同一对象。

    不掺 sku —— sku 经 router 链路可能是空串(schemas.py:335 无 min_length),
    掺进去会拼出 `listing//xxx.jpg`;且同图跨 SKU 复用反而省流量。
    图变了 → 美工重传 → 图床短 ID 变 → 源 URL 变 → key 自然变,不会命中旧图。
    """
    return f"{_prefix()}/{hashlib.md5(source_url.encode('utf-8')).hexdigest()}{ext}"


def _sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _signing_key(secret: str, datestamp: str, rgn: str) -> bytes:
    k = _sign(("AWS4" + secret).encode("utf-8"), datestamp)
    k = _sign(k, rgn)
    k = _sign(k, _SERVICE)
    return _sign(k, "aws4_request")


def _put_object(key: str, body: bytes, content_type: str) -> None:
    """SigV4 签名 PUT。失败抛异常(由 mirror_image_url 统一吞)。"""
    ak, sk, rgn, host = _access_key(), _secret_key(), region(), _host()
    now = datetime.datetime.now(datetime.timezone.utc)
    amzdate = now.strftime("%Y%m%dT%H%M%SZ")
    datestamp = now.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(body).hexdigest()
    canonical_uri = "/" + quote(key, safe="/~")

    
    canonical_headers = (
        f"content-type:{content_type}\n"
        f"host:{host}\n"
        f"x-amz-content-sha256:{payload_hash}\n"
        f"x-amz-date:{amzdate}\n"
    )
    signed_headers = "content-type;host;x-amz-content-sha256;x-amz-date"
    canonical_request = "\n".join(
        ["PUT", canonical_uri, "", canonical_headers, signed_headers, payload_hash]
    )
    scope = f"{datestamp}/{rgn}/{_SERVICE}/aws4_request"
    string_to_sign = "\n".join(
        [
            _ALGO,
            amzdate,
            scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )
    signature = hmac.new(
        _signing_key(sk, datestamp, rgn), string_to_sign.encode("utf-8"), hashlib.sha256
    ).hexdigest()

    resp = requests.put(
        f"https://{host}{canonical_uri}",
        data=body,
        headers={
            "Authorization": (
                f"{_ALGO} Credential={ak}/{scope}, "
                f"SignedHeaders={signed_headers}, Signature={signature}"
            ),
            "x-amz-date": amzdate,
            "x-amz-content-sha256": payload_hash,
            "Content-Type": content_type,
        },
        timeout=_PUT_TIMEOUT_S,
    )
    if resp.status_code != 200:
        
        raise RuntimeError(f"S3 PUT 返回 HTTP {resp.status_code}")


def _object_exists(key: str) -> bool:
    """匿名 HEAD 探对象是否还在(桶是公共读,匿名探正是 Amazon 的视角)。

    ★ 只有 200 才算存在:桶策略只给了 GetObject 没给 ListBucket,S3 对不存在的
    key 返 **403** 而不是 404(故意不泄漏存在性)。把 403 当异常会导致每次都重传。
    """
    try:
        resp = requests.head(public_url(key), timeout=_HEAD_TIMEOUT_S)
        return resp.status_code == 200
    except Exception:
        return False


def _cache_get(source_url: str) -> Optional[str]:
    hit = _MIRROR_CACHE.get(source_url)
    if not hit:
        return None
    url, expires_at = hit
    if time.time() >= expires_at:
        _MIRROR_CACHE.pop(source_url, None)
        return None
    return url


def _cache_put(source_url: str, s3_url: str) -> None:
    if len(_MIRROR_CACHE) >= _MIRROR_CACHE_MAX:
        now = time.time()
        for k, (_, exp) in list(_MIRROR_CACHE.items()):
            if now >= exp:
                _MIRROR_CACHE.pop(k, None)
        if len(_MIRROR_CACHE) >= _MIRROR_CACHE_MAX:  
            _MIRROR_CACHE.clear()
    _MIRROR_CACHE[source_url] = (s3_url, time.time() + _MIRROR_CACHE_TTL_S)


def _do_mirror(
    source_url: str,
    *,
    sku: Optional[str] = None,
    image_kind: Optional[str] = None,
) -> Optional[str]:
    """真干活的:HEAD 探针 → 图床下载 → 推 S3。**永不抛异常。**"""
    try:
        
        
        key = _object_key(source_url, _key_ext(source_url))
        if _object_exists(key):
            hit_url = public_url(key)
            _cache_put(source_url, hit_url)
            return hit_url

        from listing.services import image_proxy

        content_type, buf = image_proxy.load_public_image_for_download(source_url)
        if not buf:
            raise RuntimeError("图床返回空字节")
        content_type = _content_type_for(content_type, source_url)

        last_exc: Optional[Exception] = None
        for attempt in range(_PUT_ATTEMPTS):
            try:
                _put_object(key, buf, content_type)
                last_exc = None
                break
            except Exception as exc:  
                last_exc = exc
                if attempt + 1 < _PUT_ATTEMPTS:
                    time.sleep(0.5)
        if last_exc is not None:
            raise last_exc

        s3_url = public_url(key)
        _cache_put(source_url, s3_url)
        print(
            f"[image-s3] 中转 {sku or '-'}/{image_kind or '-'} "
            f"{len(buf)} bytes -> {s3_url}"
        )
        return s3_url
    except Exception as exc:
        
        print(f"[image-s3] 中转跳过({str(exc)[:120]}): {str(source_url)[:80]}")
        return None


def _mirror_worker(source_url: str, sku: Optional[str]) -> Optional[str]:
    """预热线程的活。★ 必须在 _cache_put 之后才摘 in-flight 牌子(_do_mirror 内部已 put),
    否则会出现「牌子摘了但缓存还没写」的窗口 → 请求线程又去重做一遍。"""
    try:
        return _do_mirror(source_url, sku=sku)
    finally:
        with _INFLIGHT_LOCK:
            _INFLIGHT.pop(source_url, None)


def mirror_image_url(
    url: str,
    *,
    sku: Optional[str] = None,
    image_kind: Optional[str] = None,
) -> Optional[str]:
    """图片 URL → S3 公网直链。**永不抛异常**;未启用/在飞/任何失败均返 None。

    返 None 时调用方须回落原 URL(现状行为),绝不能因此阻断提交。
    """
    try:
        if not isinstance(url, str):
            return None
        source_url = url.strip()
        if not source_url.startswith(("http://", "https://")):
            return None
        if not is_enabled():
            return None
        if is_s3_url(source_url):
            return source_url  

        cached = _cache_get(source_url)
        if cached:
            return cached

        
        
        
        
        
        with _INFLIGHT_LOCK:
            if source_url in _INFLIGHT:
                return None

        return _do_mirror(source_url, sku=sku, image_kind=image_kind)
    except Exception as exc:
        print(f"[image-s3] 中转跳过({str(exc)[:120]}): {str(url)[:80]}")
        return None


def prefetch(urls: Iterable[str], *, sku: Optional[str] = None) -> None:
    """See the collaboration README for environment and data scope."""
    try:
        if not is_enabled():
            return
        todo: List[str] = []
        seen = set()
        for u in urls:
            if not isinstance(u, str) or u in seen:
                continue
            seen.add(u)
            if _cache_get(u) is None:
                todo.append(u)
        if len(todo) < 2:
            return  

        t0 = time.time()
        futures = []
        with _INFLIGHT_LOCK:
            for u in todo:
                if u in _INFLIGHT:
                    continue  
                
                fut = _executor().submit(_mirror_worker, u, sku)
                _INFLIGHT[u] = fut
                futures.append(fut)
        if not futures:
            return

        _, pending = wait(futures, timeout=(_PREFETCH_BUDGET_S or None))
        ok = sum(1 for u in todo if _cache_get(u))
        if pending:
            print(
                f"[image-s3] 预热 {sku or '-'} 超预算 {_PREFETCH_BUDGET_S:.0f}s:"
                f"{ok}/{len(todo)} 张就绪,其余本次回落图床、后台继续传"
            )
        else:
            print(
                f"[image-s3] 预热 {sku or '-'}: {ok}/{len(todo)} 张 {time.time() - t0:.1f}s"
            )
    except Exception as exc:
        print(f"[image-s3] 预热跳过({str(exc)[:120]})")
