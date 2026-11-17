"""领星质检图 —— 带缓存 + 降采样的共享加载器。

从 `qc/router.py` 抽出来的原因:**商品图 AI 工作台(prompt_gen)也要看这些图**,
但它的用户是美工、没有 `warehouse_qc` 菜单,调不到质检台那个端点(主 router 上挂着
`require_menu("warehouse_qc")`)。于是两边各开一道自己 ACL 的门,但**共用这一个缓存**。

🔴 共用缓存不是为了省代码,是为了外部配额:领星附件下载的令牌桶 = 1,
   `lingxing_openapi.download_file` 内部已按 1.1s/次串行,而质检台和作图台
   抢的是**同一个桶**。各缓存各的等于把同一张图拉两遍、把桶占满。

图 0.5-1.4 MB/张、一个 SKU 4-7 张,所以必须降采样后再缓存。
"""
from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from io import BytesIO
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

CACHE_MAX = 64

_cache: "OrderedDict[int, Tuple[bytes, str]]" = OrderedDict()
_lock = threading.Lock()


def shrink(raw: bytes) -> Tuple[bytes, str]:
    """See the collaboration README for environment and data scope."""
    try:
        from PIL import Image, ImageOps

        im = Image.open(BytesIO(raw))
        im.load()
        im = ImageOps.exif_transpose(im)
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        w, h = im.size
        if max(w, h) > 1280:
            k = 1280.0 / max(w, h)
            im = im.resize((max(1, int(w * k)), max(1, int(h * k))), Image.LANCZOS)
        buf = BytesIO()
        im.save(buf, format="JPEG", quality=78, optimize=True)
        out = buf.getvalue()
        return (out, "image/jpeg") if out else (raw, "image/jpeg")
    except Exception as exc:                           # noqa: BLE001
        logger.warning("qc.lingxing_image.shrink_failed: %s", exc)
        return raw, "image/jpeg"


def load_qc_image(file_id) -> Optional[Tuple[bytes, str]]:
    """按 file_id 取质检图,返回 (图字节, mime);取不到返回 None。

    取不到就是取不到 —— **不回占位图**,否则人会以为图就长这样。
    """
    try:
        fid = int(file_id)
    except (TypeError, ValueError):
        return None
    if fid <= 0:
        return None

    with _lock:
        hit = _cache.get(fid)
        if hit is not None:
            _cache.move_to_end(fid)
            return hit

    from purchase_warehouse import lingxing_openapi as lx

    got = lx.download_file(fid)
    if not got or not got.get("bytes"):
        return None
    shrunk = shrink(got["bytes"])
    with _lock:
        _cache[fid] = shrunk
        while len(_cache) > CACHE_MAX:
            _cache.popitem(last=False)
    return shrunk


def cache_size() -> int:
    with _lock:
        return len(_cache)


def clear_cache() -> None:
    """See the collaboration README for environment and data scope."""
    with _lock:
        _cache.clear()
