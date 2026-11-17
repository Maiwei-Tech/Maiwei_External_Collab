"""weekly_forecast 的查询/写入逻辑(纯业务,不含 HTTP)。

行级权限的唯一实现在这里:`visible_units` 决定「这个人能看/能填哪几个单元」。
★ 铁律:端点必须先用它算出可见集合,再拿请求里的 unit_id 去交集 ——
**绝不信请求体里的 platform/group_name**(照 listing.router._resolve_artwork_view_designer
的回落写法:越界一律收窄到自己,而不是报错后放行)。
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import bindparam, text

from weekly_forecast import weeks
from weekly_forecast.schema import TABLE_CELL, TABLE_UNIT

_UNIT_COLS = ("id", "platform", "group_name", "match_kind", "match_target",
              "owner_uid", "owner_name", "sort_order", "active", "note",
              "warehouse", "auto_actual", "count_in_total")


def list_units(engine: Any, *, only_active: bool = True,
               owner_uids: Optional[Sequence[int]] = None) -> List[Dict[str, Any]]:
    """填报单元列表。owner_uids=None 表示不按人过滤(admin 视角)。"""
    where = ["1=1"]
    params: Dict[str, Any] = {}
    if only_active:
        where.append("active = 1")
    if owner_uids is not None:
        if not owner_uids:
            return []
        where.append("owner_uid IN :uids")
        params["uids"] = tuple(owner_uids)
    sql = text(f"SELECT {', '.join(_UNIT_COLS)} FROM {TABLE_UNIT} "
               f"WHERE {' AND '.join(where)} ORDER BY sort_order, id")
    if "uids" in params:
        sql = sql.bindparams(bindparam("uids", expanding=True))
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).mappings()]


def visible_units(engine: Any, *, is_admin_user: bool,
                  member_uids: Iterable[int]) -> List[Dict[str, Any]]:
    """当前用户可见的填报单元。

    admin:全部;其他人:owner_uid ∈ {自己 + 作为部门 head 所辖的组员}
    (member_uids 由调用方用 auth.dept_head.get_member_ids_under_user_as_head 算好传进来 ——
    这样「本人 + 组长看组员」一行搞定,与仓库其他模块同款)。
    """
    if is_admin_user:
        return list_units(engine)
    return list_units(engine, owner_uids=list(member_uids))


def fetch_cells(engine: Any, unit_ids: Sequence[int],
                week_starts: Sequence[date]) -> Dict[tuple, Dict[str, Any]]:
    """(unit_id, week_start) → 已存的行。没有的键就是「还没填」。"""
    if not unit_ids or not week_starts:
        return {}
    sql = text(
        f"SELECT id, unit_id, week_start, forecast_amount, forecast_purchase_qty, "
        f"forecast_ship_qty, actual_amount, actual_purchase_qty, actual_synced_at, "
        f"reporter_name, submitted_at, note "
        f"FROM {TABLE_CELL} WHERE unit_id IN :us AND week_start IN :ws"
    ).bindparams(bindparam("us", expanding=True), bindparam("ws", expanding=True))
    with engine.connect() as conn:
        rows = conn.execute(sql, {"us": tuple(unit_ids), "ws": tuple(week_starts)}).mappings()
        return {(r["unit_id"], r["week_start"]): dict(r) for r in rows}


def _num(v, *, integer: bool = False):
    """空串/None → None(= 清空该格);其余转数字。负数按 0 处理(预估不可能为负)。"""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    f = max(0.0, f)
    return int(round(f)) if integer else round(f, 2)


def upsert_cells(engine: Any, items: Sequence[Dict[str, Any]], *,
                 allowed_units: Dict[int, Dict[str, Any]],
                 reporter_uid: Optional[int], reporter_name: Optional[str]) -> Dict[str, Any]:
    """批量 upsert 预估值。

    ★ 只写 forecast_*,**绝不碰 actual_***(那是定时任务回算的,人工不该覆盖)。
    ★ platform/group_name 一律从 allowed_units 里取,不用请求体里的值 —— 防越权改别人的行。
    唯一键 (week_start, platform, group_name) 保证重复保存幂等。
    """
    sql = text(f"""
        INSERT INTO {TABLE_CELL}
            (week_start, platform, group_name, unit_id,
             forecast_amount, forecast_purchase_qty, forecast_ship_qty,
             reporter_uid, reporter_name, submitted_at)
        VALUES (:week_start, :platform, :group_name, :unit_id,
                :amount, :pqty, :sqty, :ruid, :rname, NOW())
        ON DUPLICATE KEY UPDATE
            unit_id               = VALUES(unit_id),
            forecast_amount       = VALUES(forecast_amount),
            forecast_purchase_qty = VALUES(forecast_purchase_qty),
            forecast_ship_qty     = VALUES(forecast_ship_qty),
            reporter_uid          = VALUES(reporter_uid),
            reporter_name         = VALUES(reporter_name),
            submitted_at          = NOW()
    """)
    written, skipped = 0, []
    with engine.begin() as conn:
        for it in items or []:
            uid = it.get("unitId") or it.get("unit_id")
            try:
                uid = int(uid)
            except (TypeError, ValueError):
                skipped.append({"unitId": uid, "why": "unitId 非法"})
                continue
            unit = allowed_units.get(uid)
            if not unit:
                skipped.append({"unitId": uid, "why": "无权限或单元不存在"})
                continue
            try:
                ws = weeks.parse_week_start(it.get("weekStart") or it.get("week_start"))
            except Exception:
                skipped.append({"unitId": uid, "why": "weekStart 非法"})
                continue
            conn.execute(sql, {
                "week_start": ws,
                "platform": unit["platform"],      
                "group_name": unit["group_name"],
                "unit_id": uid,
                "amount": _num(it.get("amount")),
                "pqty": _num(it.get("purchaseQty"), integer=True),
                "sqty": _num(it.get("shipQty"), integer=True),
                "ruid": reporter_uid,
                "rname": reporter_name,
            })
            written += 1
    return {"written": written, "skipped": skipped}


def build_grid(engine: Any, units: Sequence[Dict[str, Any]],
               week_starts: Sequence[date]) -> Dict[str, Any]:
    """填报页要的整块数据:周次表头 + 每个单元每周的格子。"""
    unit_ids = [u["id"] for u in units]
    cells = fetch_cells(engine, unit_ids, week_starts)
    return {
        "weeks": [{
            "weekStart": w.isoformat(),
            "label": weeks.iso_week_label(w),
            "end": weeks.week_end_of(w).isoformat(),
        } for w in week_starts],
        "units": [{
            "unitId": u["id"],
            "platform": u["platform"],
            "groupName": u["group_name"],
            "matchKind": u["match_kind"],
            "ownerName": u["owner_name"],
            "note": u["note"],
            "cells": [_cell_out(cells.get((u["id"], w))) for w in week_starts],
        } for u in units],
    }


def _unit_warehouse(u: Dict[str, Any]) -> Optional[str]:
    """单元对应的仓库。warehouse 口径的单元自己就是仓库(SHEIN本地仓…)。"""
    from weekly_forecast.schema import KIND_WAREHOUSE
    if u["match_kind"] == KIND_WAREHOUSE:
        return u["match_target"]
    return u.get("warehouse")


def build_summary(engine: Any, units: Sequence[Dict[str, Any]],
                  week_starts: Sequence[date]) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    cells = fetch_cells(engine, [u["id"] for u in units], week_starts)
    nw = len(week_starts)

    def _blank():
        
        
        return {"forecastAmount": 0.0, "forecastPurchaseQty": 0, "forecastShipQty": 0,
                "actualAmount": 0.0, "actualPurchaseQty": 0, "units": 0, "filled": 0,
                "hasForecast": False, "hasActual": False}

    totals = [_blank() for _ in range(nw)]
    by_wh: Dict[str, List[Dict[str, Any]]] = {}
    pending: List[List[Dict[str, Any]]] = [[] for _ in range(nw)]
    out_units: List[Dict[str, Any]] = []

    for u in units:
        wh = _unit_warehouse(u) or "(未指定仓库)"
        counted = bool(int(u.get("count_in_total", 1) or 0))
        row_cells = []
        for i, w in enumerate(week_starts):
            c = _cell_out(cells.get((u["id"], w)))
            row_cells.append(c)
            filled = any(c[k] is not None for k in ("amount", "purchaseQty", "shipQty"))
            if not filled:
                pending[i].append({"unitId": u["id"], "platform": u["platform"],
                                   "groupName": u["group_name"],
                                   "ownerName": u["owner_name"]})
            if not counted:
                continue    
            for bucket in (totals[i], by_wh.setdefault(wh, [_blank() for _ in range(nw)])[i]):
                bucket["forecastAmount"] += float(c["amount"] or 0)
                bucket["forecastPurchaseQty"] += int(c["purchaseQty"] or 0)
                bucket["forecastShipQty"] += int(c["shipQty"] or 0)
                bucket["actualAmount"] += float(c["actualAmount"] or 0)
                bucket["actualPurchaseQty"] += int(c["actualPurchaseQty"] or 0)
                bucket["units"] += 1
                bucket["filled"] += 1 if filled else 0
                bucket["hasForecast"] = bucket["hasForecast"] or filled
                bucket["hasActual"] = bucket["hasActual"] or c["actualAmount"] is not None
        out_units.append({
            "unitId": u["id"], "platform": u["platform"], "groupName": u["group_name"],
            "matchKind": u["match_kind"], "ownerName": u["owner_name"],
            "warehouse": wh, "note": u["note"],
            "countInTotal": counted,
            "autoActual": bool(int(u.get("auto_actual", 1) or 0)),
            "cells": row_cells,
        })

    for buckets in [totals] + list(by_wh.values()):
        for b in buckets:
            b["forecastAmount"] = round(b["forecastAmount"], 2)
            b["actualAmount"] = round(b["actualAmount"], 2)

    return {
        "weeks": [{
            "weekStart": w.isoformat(),
            "label": weeks.iso_week_label(w),
            "end": weeks.week_end_of(w).isoformat(),
            "isPast": weeks.week_end_of(w) < date.today(),
        } for w in week_starts],
        "units": out_units,
        "totals": totals,
        "byWarehouse": [{"warehouse": k, "cells": v} for k, v in sorted(by_wh.items())],
        "pending": pending,
    }


def _cell_out(row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not row:
        return {"amount": None, "purchaseQty": None, "shipQty": None,
                "actualAmount": None, "actualPurchaseQty": None,
                "reporterName": None, "submittedAt": None}
    return {
        "amount": float(row["forecast_amount"]) if row["forecast_amount"] is not None else None,
        "purchaseQty": row["forecast_purchase_qty"],
        "shipQty": row["forecast_ship_qty"],
        "actualAmount": float(row["actual_amount"]) if row["actual_amount"] is not None else None,
        "actualPurchaseQty": row["actual_purchase_qty"],
        "reporterName": row["reporter_name"],
        "submittedAt": row["submitted_at"].isoformat() if row["submitted_at"] else None,
    }
