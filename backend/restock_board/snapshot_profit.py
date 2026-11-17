"""Read saved actual order-profit evidence, using the execution workbook contract."""
from datetime import date, datetime
from math import isfinite


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def snapshot_profit_fields(record, payload):
    raw = payload.get("profitEvidence")
    if raw is None:
        return {}
    evidence = dict(available=False, source="restock_snapshot.LingXing.OrderProfit",
                    note="备货快照的实际订单利润证据不完整或与当前商品不符。")
    fields = dict(profitEvidence=evidence)
    if not isinstance(raw, dict):
        return fields
    if (raw.get("version") != "lingxing-cny-profit-v1" or raw.get("status") != "verified"
            or raw.get("source") != "LingXing.OrderProfit" or raw.get("currency") != "CNY"
            or raw.get("identityScope") != "shop_asin" or raw.get("modelQuantitiesChanged") is not False
            or any(not str(raw.get(key) or "").strip()
                   or str(raw[key]).strip().casefold() != str(record.get(key) or "").strip().casefold()
                   for key in ("shop", "asin"))):
        return fields
    try:
        start, end = (date.fromisoformat(raw[key]) for key in ("startDate", "endDate"))
        period_days = (end - start).days + 1
        fetched = datetime.fromisoformat(raw["fetchedAt"])
        if not 1 <= period_days <= 90 or str(end) != str(record.get("snapshot_date"))[:10] or fetched.tzinfo is None:
            return fields
    except (ValueError, TypeError, KeyError):
        return fields
    profit, revenue, units, unit, margin = (raw.get(key) for key in (
        "actualGrossProfitCny", "actualSalesAmountCny", "actualUnits", "actualUnitProfitCny", "grossMarginRate"))
    if (not all(_number(value) for value in (profit, revenue, units, margin))
            or revenue <= 0 or units < 0 or int(units) != units
            or abs(margin - profit / revenue) > 0.002
            or (units > 0 and (not _number(unit) or abs(unit - profit / units) > 0.01))
            or (units == 0 and unit is not None)):
        return fields
    evidence.update(available=True, currency="CNY", identityScope="shop_asin",
                    shop=record["shop"], asin=record["asin"], periodStart=str(start), periodEnd=str(end),
                    periodDays=period_days, dataThrough=raw["fetchedAt"], profitCny=profit,
                    revenueCny=revenue, units=units, unitProfitCny=unit, margin=margin,
                    note="备货快照实际订单毛利；店铺×ASIN汇总，非单独MSKU；统计区间及毛利率与执行清单一致。")
    return fields
