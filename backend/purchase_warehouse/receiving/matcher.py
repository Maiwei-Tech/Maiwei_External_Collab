"""面单条码挑选 —— 一张快递面单上通常有 3-5 个码。

判定优先级(设计文档 §4.3):
  1. 格式过滤   主流单号 10-18 位、纯数字或字母+数字,排除 8 位以下的分拣码
  2. 面积排序   主运单号在面单上物理尺寸最大(行业惯例)
  3. 反向验证   在 service 层:首选在采购数据里查不到、次选查得到 → 自动改用次选

第 3 条把「条码选错了」和「这单本就不是本公司货」区分开。缺了它,选错码会被
误判为外部货主的货直接进待认领区,且无从定位错因。

挑选放服务端而不是客户端:反向验证必须查采购库,只能在服务端;挑选逻辑
跟它放一起,避免前后端各写一份。客户端只上报「解出了什么」,不做判断。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from purchase_warehouse.waybills import parse_waybill

_MIN_LEN = 8
_MAX_LEN = 18
_ALNUM = re.compile(r"^[0-9A-Za-z]+$")


def _qualifies(raw: str) -> bool:
    return _MIN_LEN <= len(raw) <= _MAX_LEN and bool(_ALNUM.match(raw))


def _area(item: Dict[str, Any]) -> float:
    try:
        return float(item.get("area") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def pick_waybill_candidates(candidates: List[Dict[str, Any]]) -> List[str]:
    """See the collaboration README for environment and data scope."""
    scored: Dict[str, float] = {}
    children: Dict[str, float] = {}
    for item in candidates or []:
        raw = str((item or {}).get("raw") or "").strip()
        try:
            code = parse_waybill(raw)
        except ValueError:
            continue
        raw = code["number"]
        if not _qualifies(raw):
            continue
        area = _area(item)
        if code["kind"] == "child":
            children[raw] = max(children.get(raw, 0.0), area)
        
        if raw not in scored or area > scored[raw]:
            scored[raw] = area
    
    if len(children) > 1:
        raise ValueError("识别到多个箱号，请对准当前这箱的运单条码重扫")
    if children:
        return list(children)
    return [raw for raw, _ in sorted(scored.items(), key=lambda kv: -kv[1])]

