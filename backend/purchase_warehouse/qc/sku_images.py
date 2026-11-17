"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import logging
from typing import Callable, Dict, Iterable, List, Optional

from sqlalchemy import bindparam, text

logger = logging.getLogger(__name__)


MAX_SKUS = 50

_SQL = text(
    "SELECT sku, pic_url FROM productList WHERE sku IN :skus"
).bindparams(bindparam("skus", expanding=True))

Lookup = Callable[[List[str]], Dict[str, Optional[str]]]




_XBOT_SQL = text(
    "SELECT sku, image_url FROM listing_product_images "
    "WHERE sku IN :skus AND image_type = 'main' "
    "AND source_table = 'xbot_lingxing_upload' "
    "AND COALESCE(status, 'success') = 'success' "
    "AND image_url IS NOT NULL AND TRIM(image_url) <> '' "
    "ORDER BY is_primary DESC, uploaded_at DESC, id DESC"
).bindparams(bindparam("skus", expanding=True))


def _lookup_on(conn, skus: List[str]) -> Dict[str, Optional[str]]:
    """先查 productList,没图的再查新品兜底。

    productList 那句抛错向上抛(= 整批没查成,前端说「图片获取失败」)。
    🔴 **兜底那句抛错只记日志、不向上抛** —— 否则已经从 productList 查到的老品图会跟着
       一起丢掉(sku_images 回 ok=False 时前端一张都不用)。代价:兜底查挂了的那几个新品
       会显示「无图」而不是「图片获取失败」—— 比整屏老品图全没了轻。
       `listing/queries.fetch_xbot_upload_main_image` 同样是吞掉异常回落。
    """
    found: Dict[str, Optional[str]] = {r[0]: r[1] for r in conn.execute(_SQL, {"skus": skus})}
    missing = [s for s in skus if not (found.get(s) or "").strip()]
    if missing:
        try:
            for sku, url in conn.execute(_XBOT_SQL, {"skus": missing}):
                if not (found.get(sku) or "").strip():      
                    found[sku] = url
        except Exception as exc:  # noqa: BLE001
            logger.warning("sku_images: 新品兜底图没查成(不影响已查到的主图): %s", exc)
    return found


def _lookup_productlist(skus: List[str]) -> Dict[str, Optional[str]]:
    from purchase_warehouse import source

    with source.get_source_engine().connect() as conn:
        return _lookup_on(conn, skus)


def _clean(skus: Iterable[Optional[str]]) -> List[str]:
    out: List[str] = []
    for s in skus:
        s = (s or "").strip()
        if s and s not in out:
            out.append(s)
    return out[:MAX_SKUS]


def sku_images(skus: Iterable[Optional[str]], lookup: Optional[Lookup] = None) -> Dict:
    """See the collaboration README for environment and data scope."""
    clean = _clean(skus)
    if not clean:
        return {"ok": True, "images": {}}
    try:
        found = (lookup or _lookup_productlist)(clean)
    except Exception as exc:  # noqa: BLE001 —— 源库连不上不该让页面报错,但要说出来
        logger.warning("sku_images: productList 没查成: %s", exc)
        return {"ok": False, "images": {s: None for s in clean}}
    images: Dict[str, Optional[str]] = {}
    for s in clean:
        url = (found.get(s) or "").strip()
        if url.startswith("http://"):
            url = "https://" + url[len("http://"):]
        images[s] = url or None
    return {"ok": True, "images": images}
