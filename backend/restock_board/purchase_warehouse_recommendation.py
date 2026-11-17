"""Bounded, read-only warehouse suggestions from explicitly scoped PO history."""
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError

WINDOW_DAYS = 90
MAX_ORDERS = 2000


class WarehouseRecommendation(BaseModel):
    plan_sid: str
    recommended_wid: int | None = None
    source: Literal["store_history", "operator_history", "policy", "unavailable"] = "unavailable"
    status: Literal["recommended", "no_history", "ambiguous", "unavailable"] = "unavailable"
    operator: str | None = None
    window_days: int = WINDOW_DAYS
    sample_orders: int = 0
    warehouse_orders: int = 0
    last_order_time: str | None = None
    reason: str


def _history(conn, sids, at):
    """Create-time index bounds the scan; EXISTS counts each physical PO once."""
    query = text(f"""SELECT /*+ MAX_EXECUTION_TIME(3000) */
            o.order_sn, o.wid, o.order_time,
            CASE WHEN o.wid IS NULL OR o.wid <= 0 OR EXISTS (
                SELECT 1 FROM erp_purchase_order_items conflicting
                WHERE conflicting.order_sn = o.order_sn AND conflicting.sid IN :sids
                  AND conflicting.is_deleted = 0 AND COALESCE(conflicting.source_is_delete, 0) = 0
                  AND (conflicting.wid IS NULL OR conflicting.wid <> o.wid))
                THEN 1 ELSE 0 END AS warehouse_conflict
        FROM erp_purchase_orders o
        WHERE o.create_time >= :since AND o.create_time <= :at
          AND o.order_time >= :since AND o.order_time <= :at
          AND o.status IN (1, 2, 3, 9, 121) AND COALESCE(o.sub_status, 0) <> 7
          AND EXISTS (SELECT 1 FROM erp_purchase_order_items i
              WHERE i.order_sn = o.order_sn AND i.sid IN :sids
                AND i.is_deleted = 0 AND COALESCE(i.source_is_delete, 0) = 0)
        ORDER BY o.order_time DESC, o.order_sn DESC LIMIT {MAX_ORDERS + 1}
    """).bindparams(bindparam("sids", expanding=True))
    return conn.execute(query, {"since": at - timedelta(days=WINDOW_DAYS), "at": at,
                                "sids": sorted(sids)}).mappings().all()


def _rank(rows, valid_wids, operator, source, plan_sid):
    if len(rows) > MAX_ORDERS:
        return WarehouseRecommendation(plan_sid=plan_sid, operator=operator, reason="近期采购历史超过核对上限，请手动确认仓库")
    orders = {}
    for row in rows:
        if row.get("warehouse_conflict") != 0:
            return WarehouseRecommendation(plan_sid=plan_sid, operator=operator,
                reason="授权采购行的仓库缺失或与单头不一致，请手动确认仓库")
        sn, wid, ordered = row.get("order_sn"), row.get("wid"), row.get("order_time")
        if not isinstance(sn, str) or not sn.strip() or not isinstance(ordered, datetime):
            return WarehouseRecommendation(plan_sid=plan_sid, operator=operator, reason="近期采购历史字段不完整，请手动确认仓库")
        if sn in orders and orders[sn] != (wid, ordered):
            return WarehouseRecommendation(plan_sid=plan_sid, operator=operator, reason="同一采购单的历史仓库信息冲突，请手动确认")
        orders[sn] = (wid, ordered)
    votes = {}
    for wid, ordered in orders.values():
        if wid in valid_wids:
            vote = votes.setdefault(wid, {"count": 0, "latest": ordered})
            vote["count"] += 1
            vote["latest"] = max(vote["latest"], ordered)
    if not votes:
        return (WarehouseRecommendation(plan_sid=plan_sid, operator=operator,
                    reason="近期历史仓库不在当前有效本地仓选项中，请手动确认") if orders else None)
    best = max((vote["count"], vote["latest"]) for vote in votes.values())
    winners = [wid for wid, vote in votes.items() if (vote["count"], vote["latest"]) == best]
    label = "当前店铺" if source == "store_history" else "该运营当前授权店铺"
    reason = f"按{label}已同步的近90天创建、有下单时间的有效采购单：一单计一次，优先常用仓，频次相同取最近下单仓"
    if len(winners) != 1:
        return WarehouseRecommendation(plan_sid=plan_sid, source=source, status="ambiguous", operator=operator,
            sample_orders=sum(vote["count"] for vote in votes.values()), warehouse_orders=best[0],
            last_order_time=best[1].isoformat(sep=" "), reason=reason + "；仍有完全并列，请手动选择")
    return WarehouseRecommendation(plan_sid=plan_sid, recommended_wid=winners[0], source=source, status="recommended",
        operator=operator, sample_orders=sum(vote["count"] for vote in votes.values()),
        warehouse_orders=best[0], last_order_time=best[1].isoformat(sep=" "), reason=reason)


def recommend_warehouse(conn, offer, allowed, warehouses, *, at):
    """Caller resolves source offer/menu/store ACL first; never considers public SID0.

    Uses PO header warehouse IDs, not purchaser names or remarks. A suggestion
    affects a new draft default only; existing frozen actions are independent.
    """
    sid = str(offer["sid"])
    if not sid.isdigit() or int(sid) <= 0 or str(int(sid)) != sid:
        return WarehouseRecommendation(plan_sid=sid, reason="采购店铺归属待核，公共采购不自动推荐仓库").model_dump()
    valid_wids = {row["wid"] for row in warehouses
                  if isinstance(row.get("wid"), int) and not isinstance(row["wid"], bool) and row["wid"] > 0}
    operator = None
    try:
        shops = conn.execute(text("""SELECT sid, Merchandising FROM amz_shop_list
            WHERE sid=:sid AND Store_status='正常' LIMIT 2"""), {"sid": sid}).mappings().all()
        if len(shops) != 1 or not str(shops[0].get("Merchandising") or "").strip():
            return WarehouseRecommendation(plan_sid=sid, reason="目标店铺运营归属待核，请手动确认仓库").model_dump()
        operator = str(shops[0]["Merchandising"]).strip()
        if operator == "演示人员036":
            preferred = [row for row in warehouses if row["wid"] in valid_wids
                         and row["name"].strip() in {"澳洲演示业务组07", "演示业务组09"}]
            return WarehouseRecommendation(plan_sid=sid, operator=operator,
                recommended_wid=preferred[0]["wid"] if len(preferred) == 1 else None,
                source="policy", status="recommended" if len(preferred) == 1 else "ambiguous",
                reason="运营已确认：演示人员036默认澳洲演示业务组07，可在采购计划中修改并确认" if len(preferred) == 1
                    else "演示人员036默认澳洲演示业务组07未能唯一匹配当前有效仓库，请手动确认").model_dump()
        result = _rank(_history(conn, {sid}, at), valid_wids, operator, "store_history", sid)
        if result is not None:
            return result.model_dump()
        query = text("""SELECT sid, Merchandising FROM amz_shop_list
            WHERE Merchandising=:operator AND Store_status='正常'""" +
            (" AND sid IN :allowed" if allowed is not None else "") + " LIMIT 501")
        if allowed is not None:
            query = query.bindparams(bindparam("allowed", expanding=True))
        related = conn.execute(query, {"operator": operator,
            "allowed": sorted({str(value) for value in allowed}) if allowed is not None else None}).mappings().all()
        if len(related) > 500:
            return WarehouseRecommendation(plan_sid=sid, operator=operator, reason="该运营授权店铺范围过大，请手动确认仓库").model_dump()
        related_sids = {str(row["sid"]) for row in related if str(row["sid"]).isdigit() and int(row["sid"]) > 0
                        and str(row.get("Merchandising") or "").strip() == operator} - {sid}
        if allowed is not None:
            related_sids &= {str(value) for value in allowed}
        if related_sids:
            result = _rank(_history(conn, related_sids, at), valid_wids, operator, "operator_history", sid)
            if result is not None:
                return result.model_dump()
        fallback = [row for row in warehouses if row["name"].strip() == "演示业务组07"]
        return WarehouseRecommendation(plan_sid=sid, recommended_wid=fallback[0]["wid"] if len(fallback) == 1 else None,
            source="policy" if len(fallback) == 1 else "unavailable", status="no_history", operator=operator,
            reason="未找到该范围内可用的近期采购仓库历史；" +
                ("按政策暂选演示业务组07，请运营确认" if len(fallback) == 1 else "默认仓库无法唯一匹配，请手动选择")).model_dump()
    except SQLAlchemyError:
        return WarehouseRecommendation(plan_sid=sid, operator=operator, reason="采购历史暂不可读取，请手动选择仓库").model_dump()
