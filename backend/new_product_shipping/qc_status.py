"""Read-only quality-check evidence for the shipment draft."""
from time import monotonic
from threading import Lock
from math import isfinite

from purchase_warehouse.lingxing_openapi import get_product_info


_cache = {}
_lock = Lock()
_TTL_SECONDS = 600


def cargo_measure(evidence, shop, channel=""):
    """Classify one unpacked unit using the destination and selected carrier."""
    carriers = {"八稳": 6000, "袋数": 6000, "袋你飞": 6000, "壹壹": 7000,
                "鼎宸": 6000, "易达": 6000, "美邦": 6000}
    divisor = 4000 if str(shop or "").upper().endswith("-AU") else next(
        (value for name, value in carriers.items() if name in str(channel or "")), 5000)
    values = [evidence.get(key) for key in ("length_cm", "width_cm", "height_cm", "weight_g")]
    if not all(isinstance(value, (int, float)) and isfinite(value) and value > 0 for value in values):
        return {"divisor": divisor, "volume_weight_kg": None, "cargo_type": None}
    volume_weight_kg = values[0] * values[1] * values[2] / divisor
    return {"divisor": divisor, "volume_weight_kg": volume_weight_kg,
            "cargo_type": "抛货" if volume_weight_kg > values[3] / 1000 else "重货"}


def classify_qc(info):
    """A product file needs both QC photos and packaging specs."""
    dimensions = {key: info.get(key) if info else None for key in ("length_cm", "width_cm", "height_cm")}
    weight_g = info.get("weight_g") if info else None
    measure = {**dimensions, "weight_g": weight_g}
    if info and info.get("exists") and info.get("has_any_qc_image") and info.get("has_size") and info.get("has_weight"):
        return {"status": "已质检", "source": "领星产品管理：质检图与包装规格均已录入", **measure}
    if info is None or not info.get("exists"):
        return {"status": "待核对", "source": "领星产品资料暂不可查；群记录未接入"}
    missing = []
    if not info.get("has_any_qc_image"):
        missing.append("质检图")
    if not (info.get("has_size") and info.get("has_weight")):
        missing.append("完整包装规格（长宽高与毛重）")
    return {"status": "待核对", "source": "产品管理缺少" + "、".join(missing) + "；群记录未接入", **measure}


def qc_status(sku: str):
    now = monotonic()
    with _lock:
        cached = _cache.get(sku)
        if cached and now - cached[0] < _TTL_SECONDS:
            return cached[1]
    try:
        info = get_product_info(sku)
    except Exception:
        info = None
    result = classify_qc(info)
    with _lock:
        _cache[sku] = (monotonic(), result)
    return result
