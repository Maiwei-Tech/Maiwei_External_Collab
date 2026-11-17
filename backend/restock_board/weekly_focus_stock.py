"""Dated restock snapshot facts; never equate local stock with allocatable stock."""
from datetime import timedelta

from sqlalchemy import text

from restock_board.weekly_focus_evidence import recent
from restock_board.weekly_focus_opportunities import number


def build_supply_evidence(stock, response, *, now):
    """Conservative planning gap, not warehouse allocation or an arrival promise."""
    result = dict(complete=False, fresh=False, responseTaken=response.get("responseTaken"))
    if (stock.get("available") is not True or response.get("complete") is not True
            or response.get("fresh") is not True
            or not isinstance(response.get("responseTaken"), bool)
            or not recent(stock.get("asOf"), now, hours=24)
            or not recent(response.get("asOf"), now, hours=24)):
        return {**result, "reason": "库存快照或采购发货响应证据不足"}
    quantities = stock.get("quantities", {})
    fields = ("local_stock", "purchasing_qty", "fba_available", "fba_reserved",
              "inbound_air", "inbound_sea", "inbound_unknown", "daily_sales")
    if any(number(quantities.get(key)) is None or number(quantities.get(key)) < 0 for key in fields):
        return {**result, "reason": "库存数量或销量缺失"}
    q = {key: number(quantities[key]) for key in fields}
    
    
    inbound = q["inbound_air"] + q["inbound_sea"] + q["inbound_unknown"]
    coverage = q["fba_available"] + q["fba_reserved"] + inbound
    return {**result, "complete": True, "fresh": True,
        "responseTaken": response["responseTaken"] or q["purchasing_qty"] > 0 or inbound > 0,
        "uncoveredUnits14d": max(0, q["daily_sales"] * 14 - coverage),
        "localStock": q["local_stock"], "stockBasis": "dated_snapshot",
        "asOf": stock["asOf"], "responseAsOf": response["asOf"],
        "responseBasis": response.get("responseBasis"),
        "externalExecutionVerified": False,
        "basis": "14天快照日均销量减FBA可售、预留及全部已知在途；不保证在途14天内到货。本地库存须核对可分配量。采购发货按已同步记录判断，可能延迟。"}


def read_stock_snapshot(conn, offer, *, now):
    result = dict(available=False, source="restock_suggestion_daily_snapshot")
    
    rows = conn.execute(text("""
        SELECT r.snapshot_date,r.generated_at,r.local_stock,r.purchasing_qty,
               r.fba_available,r.fba_reserved,r.inbound_air,r.inbound_sea,
               r.inbound_unknown,r.daily_sales
        FROM restock_suggestion_daily_snapshot r
        JOIN amz_shop_list s ON s.Shop_Name=r.shop
        WHERE s.sid=:sid AND r.snapshot_date>=:start AND r.snapshot_date<=:end
          AND r.asin=:asin AND r.seller_sku=:sku AND r.local_sku=:local
        ORDER BY r.snapshot_date DESC
        LIMIT 3
    """), dict(sid=str(offer["sid"]), start=now.date()-timedelta(days=1), end=now.date(),
               asin=offer["asin"], sku=offer["sellerSku"], local=offer.get("localSku"))).mappings().all()
    if not rows or (len(rows) > 1 and rows[0]["snapshot_date"] == rows[1]["snapshot_date"]):
        return result
    row = rows[0]
    fields = ("local_stock", "purchasing_qty", "fba_available", "fba_reserved",
              "inbound_air", "inbound_sea", "inbound_unknown", "daily_sales")
    if not recent(row["generated_at"], now, hours=24) or any(
            number(row[k]) is None or number(row[k]) < 0 for k in fields):
        return result
    return {**result, "available": True, "asOf": str(row["generated_at"]),
            "snapshotDate": str(row["snapshot_date"]),
            "quantities": {k: number(row[k]) for k in fields},
            "note": "备货快照口径；本地库存不等于当前可分配数量，不能据此自动提交发货"}
