"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, Optional





REUSE_MODES = ("reuse_all", "reuse_dims_need_photos", "manual", "unavailable")


def fetch_reuse(sku: str, *, client=None) -> Dict[str, Any]:
    """查这个交付 SKU 的历史质检资料。**整段 fail-soft,不抛。**"""
    s = (sku or "").strip()
    if not s:
        return {"mode": "manual", "reason": "no_sku", "sku": s}

    lx = client
    if lx is None:
        from purchase_warehouse import lingxing_openapi as _lx

        lx = _lx

    try:
        info = lx.get_product_info(s)
    except Exception as exc:  # noqa: BLE001
        print(f"[pw-qc] 查历史质检资料失败(不影响质检): {exc}")
        return {"mode": "unavailable", "reason": "lookup_failed", "sku": s}

    if info is None:
        
        return {"mode": "unavailable", "reason": "not_configured", "sku": s}
    if not info.get("exists"):
        return {"mode": "manual", "reason": "new_product", "sku": s}
    if not (info.get("has_size") and info.get("has_weight")):
        return {"mode": "manual", "reason": "incomplete", "sku": s}

    dims = {
        "length_cm": info.get("length_cm"),
        "width_cm": info.get("width_cm"),
        "height_cm": info.get("height_cm"),
        "weight_g": info.get("weight_g"),
    }
    urls = info.get("qc_image_urls") or []
    if info.get("has_usable_images"):
        
        
        
        
        
        
        return {"mode": "reuse_all", "sku": s, "dims": dims,
                "qc_image_urls": list(urls),
                "qc_image_file_ids": list(info.get("qc_image_file_ids") or []),
                "qc_image_count": int(info.get("qc_image_count") or len(urls))}
    return {"mode": "reuse_dims_need_photos", "sku": s, "dims": dims,
            "qc_image_urls": [], "qc_image_file_ids": [], "qc_image_count": 0}


def unit_reuse(db, unit_id: int, *, fetch=None) -> Dict[str, Any]:
    """给某个质检单元查历史质检资料。

    ⚠️ **只回填,不落库。** 质检员照常提交,提交时写的是他确认过的值 ——
    历史资料只是省掉「重新量一遍」这一步,不代表系统替他做了判断。

    ⚠️ **已经录过的值不覆盖**(由前端保证:只填空字段)。现场可能已经量过了,
    或者这批换了包装 —— 实物为准。
    """
    from .models import WarehouseQcUnit

    unit = db.get(WarehouseQcUnit, unit_id)
    if unit is None:
        raise ValueError("质检单元不存在")
    got = (fetch or fetch_reuse)(unit.target_sku)
    got["unit_id"] = unit.id
    got["target_sku"] = unit.target_sku

    
    
    
    
    
    
    
    
    
    from . import service as qc_service

    
    
    
    
    
    try:
        remark = qc_service.fetch_plan_remark(unit)
        got["is_new_product"] = qc_service.judge_is_new(
            db, unit, mode=got.get("mode"), plan_remark=remark)
        got["pp_new_remark"] = remark if qc_service.pp_says_new(remark) else None
    except Exception as exc:                                # noqa: BLE001
        
        
        print(f"[pw-qc] 新品判定降级(只看领星): {exc}")
        got["is_new_product"] = got.get("mode") != "reuse_all"
        got["pp_new_remark"] = None

    try:
        draft = qc_service.sibling_draft(db, unit)
    except Exception as exc:                                # noqa: BLE001
        print(f"[pw-qc] 同 SKU 草稿查询跳过(不影响质检): {exc}")
        draft = None
    got["sibling_draft"] = draft

    
    
    
    
    try:
        got["sku_spec"] = qc_service.get_pack_spec(db, unit.target_sku)
    except Exception as exc:                                # noqa: BLE001
        print(f"[pw-qc] SKU 打包规格查询跳过(不影响质检): {exc}")
        got["sku_spec"] = None
    return got
