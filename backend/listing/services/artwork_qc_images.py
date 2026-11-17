"""Read Lingxing QC file IDs using the same source as prompt-gen's SKU picker."""
from collections import OrderedDict
import logging
import threading
import time

from fastapi import HTTPException

_cache = OrderedDict()
_lock = threading.Lock()
_TTL = 120
_MAX_SKUS = 128


def get_materials(sku):
    
    from purchase_warehouse.lingxing_openapi import get_product_info

    with _lock:
        cached = _cache.get(sku)
        if cached and time.monotonic() - cached[0] < _TTL:
            _cache.move_to_end(sku)
            return cached[1]
        try:
            info = get_product_info(sku)
        except Exception:
            logging.getLogger(__name__).warning("artwork.qc_lookup_failed sku=%s", sku)
            info = None
        if not isinstance(info, dict) or (not info.get("exists") and info.get("msg")):
            raise HTTPException(503, "领星质检资料暂时无法读取，请稍后重试")
        file_ids = []
        for value in info.get("qc_image_file_ids") or []:
            if isinstance(value, bool) or not str(value).isdigit():
                continue
            fid = int(value)
            if fid > 0 and fid not in file_ids:
                file_ids.append(fid)
        result = {"fileIds": file_ids, "count": max(len(file_ids), int(info.get("qc_image_count") or 0))}
        _cache[sku] = (time.monotonic(), result)
        _cache.move_to_end(sku)
        while len(_cache) > _MAX_SKUS:
            _cache.popitem(last=False)
        return result
