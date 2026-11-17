
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

from listing.perf_adjust_models import ADJ_TYPES, ArtworkPerfAdjustment


def _validate_scope(month: str, business_line: str, *, optional_month=False):
    if business_line not in {"puhuo", "jingpu"}:
        raise ValueError("businessLine 只能是 puhuo 或 jingpu")
    if optional_month and not month:
        return
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise ValueError("month 要写成 YYYY-MM")
    try:
        datetime.strptime(month, "%Y-%m")
    except ValueError as exc:
        raise ValueError("month 不是有效月份") from exc


def _query(db, *, month, designer, business_line, designer_names=None):
    _validate_scope(month, business_line, optional_month=True)
    query = db.query(ArtworkPerfAdjustment).filter(ArtworkPerfAdjustment.business_line == business_line)
    if month:
        query = query.filter(ArtworkPerfAdjustment.month == month)
    if designer:
        query = query.filter(ArtworkPerfAdjustment.designer_name == designer)
    if designer_names is not None:
        query = query.filter(ArtworkPerfAdjustment.designer_name.in_(designer_names))
    return query


def _item(row, *, reversal_id=None, can_manage=False):
    return {
        "id": row.id, "month": row.month, "designer": row.designer_name,
        "businessLine": row.business_line, "deltaSets": float(row.delta_sets),
        "deltaSetsText": format(Decimal(str(row.delta_sets)), ".2f"), "type": row.adj_type,
        "reason": row.reason, "operator": row.operator_name, "reviewedBy": row.reviewed_by,
        "reversesId": row.reverses_id, "createdAt": row.created_at.isoformat() if row.created_at else None,
        "reversed": reversal_id is not None, "reversedById": reversal_id,
        "canReverse": bool(can_manage and row.adj_type != "reversal" and reversal_id is None),
    }


def add_adjustment(db, *, month: str, designer_name: str, delta_sets: float,
                   adj_type: str, reason: str, operator_name: str,
                   operator_uid: Optional[int] = None,
                   business_line: str = "puhuo",
                   reverses_id: Optional[int] = None) -> Dict[str, Any]:
    m = (month or "").strip()
    try:
        _validate_scope(m, business_line)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if adj_type not in ADJ_TYPES:
        return {"ok": False, "error": "adj_type 只能是 %s" % "/".join(ADJ_TYPES)}
    if not (reason or "").strip():
        return {"ok": False, "error": "调整必须写原因 —— 没有理由不成账"}
    if not (designer_name or "").strip():
        return {"ok": False, "error": "designer_name 必填"}
    if len(designer_name.strip()) > 64:
        return {"ok": False, "error": "美工姓名过长"}
    try:
        delta = Decimal(str(delta_sets))
    except (InvalidOperation, ValueError):
        return {"ok": False, "error": "delta_sets 必须是数字"}
    if not delta.is_finite() or delta == 0:
        return {"ok": False, "error": "delta_sets 必须是非零有限数字"}
    if abs(delta) > Decimal("999999.99") or delta != delta.quantize(Decimal("0.01")):
        return {"ok": False, "error": "delta_sets 最多两位小数，绝对值不能超过 999999.99"}
    if adj_type != "reversal" and reverses_id is not None:
        return {"ok": False, "error": "只有冲销流水可以填写 reverses_id"}
    if adj_type == "reversal":
        if isinstance(reverses_id, bool) or not re.fullmatch(r"[1-9]\d*", str(reverses_id or "")):
            return {"ok": False, "error": "冲销必须指明冲的是哪一笔(reverses_id)"}
        
        orig = db.query(ArtworkPerfAdjustment).filter(
            ArtworkPerfAdjustment.id == int(reverses_id)).populate_existing().with_for_update().one_or_none()
        if orig is None:
            return {"ok": False, "error": "找不到要冲销的那笔流水"}
        if orig.month != m or orig.designer_name != designer_name.strip() or orig.business_line != business_line:
            return {"ok": False, "error": "冲销必须与原笔同月、同人、同业务线"}
        if orig.adj_type == "reversal":
            return {"ok": False, "error": "冲销流水不能再次冲销，请新增正确的调整"}
        if db.query(ArtworkPerfAdjustment.id).filter(
                ArtworkPerfAdjustment.reverses_id == orig.id).first() is not None:
            return {"ok": False, "status": 409, "error": "该流水已冲销，请刷新后查看"}
        
        if Decimal(str(orig.delta_sets)) + delta != 0:
            return {"ok": False,
                    "error": "冲销必须与原笔等额反向(原笔 %s)" % orig.delta_sets}
        reverses_id = orig.id
    row = ArtworkPerfAdjustment(
        month=m, designer_name=designer_name.strip(), business_line=business_line,
        delta_sets=delta, adj_type=adj_type,
        reason=reason.strip(), operator_name=operator_name.strip()[:64],
        operator_uid=operator_uid, reverses_id=reverses_id)
    db.add(row)
    db.flush()
    return {"ok": True, "id": row.id, "businessLine": business_line,
            "item": _item(row, can_manage=True)}


def list_adjustments(db, *, month: str = "", designer: str = "",
                     limit: int = 500, business_line: str = "puhuo",
                     designer_names=None, can_manage=False) -> List[Dict[str, Any]]:
    q = _query(db, month=(month or "").strip(), designer=(designer or "").strip(),
               business_line=business_line, designer_names=designer_names)
    rows = q.order_by(ArtworkPerfAdjustment.id.desc()).limit(
        max(1, min(int(limit or 500), 2000))).all()
    reverse_rows = db.query(ArtworkPerfAdjustment.reverses_id, ArtworkPerfAdjustment.id).filter(
        ArtworkPerfAdjustment.reverses_id.in_([row.id for row in rows])).all() if rows else []
    reversal_ids = dict(reverse_rows)
    return [_item(row, reversal_id=reversal_ids.get(row.id), can_manage=can_manage) for row in rows]


def monthly_breakdown(db, *, month: str,
                      designer: str = "", business_line: str = "puhuo",
                      designer_names=None) -> Dict[str, Any]:
    """某月的调整分项:special / backfill / reversal 各自求和 + 明细条数。
    「系统完成套数」由调用方从任务表算,这里不越界。"""
    q = _query(db, month=(month or "").strip(), designer=(designer or "").strip(),
               business_line=business_line, designer_names=designer_names)
    out = {t: {"sets": Decimal("0"), "count": 0} for t in ADJ_TYPES}
    for r in q.all():
        out[r.adj_type]["sets"] += Decimal(str(r.delta_sets))
        out[r.adj_type]["count"] += 1
    net = sum(v["sets"] for v in out.values())
    for value in out.values():
        value["sets"] = float(value["sets"])
    out["net"] = float(net)
    return out
