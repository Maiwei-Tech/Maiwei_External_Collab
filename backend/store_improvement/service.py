"""See the collaboration README for environment and data scope."""
from collections import OrderedDict
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from threading import Lock
from time import monotonic, sleep
from zoneinfo import ZoneInfo

from purchase_warehouse.lingxing_openapi import _request

PROJECT = "a89-uk-20261015"
SHOP = "DEMO-2E96-UK"
SID = 13540
OPERATOR = "演示人员008"
REVIEWER = "演示人员018"
START = date(2026, 10, 15)
END = date(2026, 11, 15)
TARGET = 20000
PAGE_SIZE = 5000
_LOCK = Lock()
_CACHE = OrderedDict()
_LAST_CALL = 0.0


class SourceUnavailable(Exception):
    pass


def today():
    
    return datetime.now(ZoneInfo("Europe/London")).date()


def now():
    return datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)


def window_dates(window, day=None, on=None):
    on = on or today()
    cutoff = min(on - timedelta(days=1), END)
    if window == "baseline":
        return START - timedelta(days=28), START - timedelta(days=1)
    if window == "current":
        return (START, min(on, END)) if on >= START else None
    if window == "completed":
        return (START, cutoff) if cutoff >= START else None
    if window in ("recent", "previous"):
        end = cutoff - timedelta(days=7 if window == "previous" else 0)
        begin = end - timedelta(days=6)
        return (begin, end) if begin >= START else None
    if window.startswith("week") and window[4:] in {"1", "2", "3", "4", "5"}:
        begin = START + timedelta(days=(int(window[4:]) - 1) * 7)
        end = min(begin + timedelta(days=6), END, cutoff)
        return (begin, end) if end >= begin else None
    if window == "cumulative" and day and START <= day <= min(on, END):
        return START, day
    raise ValueError("无效观察窗口")


def number(value, required=False):
    if value is None or str(value).strip() == "":
        if required:
            raise SourceUnavailable("订单利润必要字段缺失")
        return None
    try:
        result = Decimal(str(value).replace(",", ""))
        if not result.is_finite():
            raise InvalidOperation
        return result
    except InvalidOperation as exc:
        raise SourceUnavailable("订单利润字段无效") from exc


def ratio(numerator, denominator):
    return round(float(numerator / denominator * 100), 4) if numerator is not None and denominator is not None and denominator > 0 else None


def normalize(row):
    if not isinstance(row, dict):
        raise SourceUnavailable("订单利润行格式无效")
    if row.get("currency_code") != "CNY":
        raise SourceUnavailable("领星未返回人民币")
    identities = row.get("price_list")
    if not isinstance(identities, list) or not identities:
        raise SourceUnavailable("利润行缺少店铺与MSKU身份")
    if any(not isinstance(p, dict) for p in identities):
        raise SourceUnavailable("利润行店铺与MSKU身份格式无效")
    keys = {(str(p.get("sid")), str(p.get("seller_sku") or "")) for p in identities}
    if len(keys) != 1 or next(iter(keys))[0] != str(SID) or not next(iter(keys))[1]:
        raise SourceUnavailable("利润行混入其他店铺或多个MSKU")
    p = identities[0]
    result = {"seller_sku": p["seller_sku"], "asin": p.get("asin") or "", "sku": p.get("local_sku") or "",
              "name": p.get("local_name") or p.get("item_name") or p["seller_sku"]}
    fields = {"profit": "gross_profit", "sales": "amount", "units": "volume", "ads": "spend",
              "ad_sales": "ad_sales_amount", "refunds": "refund_amount", "returns": "return_quantity",
              "refund_quantity": "refund_quantity"}
    for key, source in fields.items():
        value = number(row.get(source), required=key in {"profit", "sales", "units"})
        
        if value is not None and key in {"ads", "refunds"}:
            value = -value
        result[key] = float(value) if value is not None else None
    margin = number(row.get("gross_margin"))
    result["margin"] = float(margin * 100) if margin is not None else None
    return derive(result, keep_margin=True)


def derive(row, keep_margin=False):
    if not keep_margin:
        row["margin"] = ratio(row["profit"], row["sales"])
    row["unit_price"] = round(row["sales"] / row["units"], 2) if row["units"] > 0 else None
    row["unit_profit"] = round(row["profit"] / row["units"], 2) if row["units"] > 0 else None
    row["tacos"] = ratio(row["ads"], row["sales"])
    row["acos"] = ratio(row["ads"], row["ad_sales"])
    return row


def aggregate(rows):
    result = {}
    for field in ("profit", "sales", "units", "ads", "ad_sales", "refunds", "returns", "refund_quantity"):
        values = [r[field] for r in rows]
        result[field] = round(sum(values), 2) if all(v is not None for v in values) else None
    return derive(result)


def read_period(start, end):
    """Bounded pagination, serialized reads and 15-minute in-process cache after auth.

    A single endpoint loads a single period. The browser serializes the daily chart
    separately, so a 32-day scan never holds a single HTTP request open.
    """
    global _LAST_CALL
    key = (SID, start, end)
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and monotonic() - cached[0] < 900:
            return deepcopy(cached[1])
        rows, seen, expected = [], set(), None
        for page in range(10):
            sleep(max(0, 1.05 - (monotonic() - _LAST_CALL)))
            try:
                payload = _request("/basicOpen/finance/mreport/OrderProfit", {
                    "offset": page * PAGE_SIZE, "length": PAGE_SIZE, "sids": [SID],
                    "startDate": str(start), "endDate": str(end), "currencyCode": "CNY"}, timeout=30)
            except Exception as exc:
                raise SourceUnavailable("领星订单利润暂不可用") from exc
            finally:
                _LAST_CALL = monotonic()
            if not isinstance(payload, dict) or payload.get("code") not in (0, "0") or not isinstance(payload.get("data"), list):
                raise SourceUnavailable("领星订单利润查询失败")
            try:
                total = int(payload["total"])
            except (KeyError, TypeError, ValueError) as exc:
                raise SourceUnavailable("领星未返回完整分页计数") from exc
            if total < 0 or (expected is not None and total != expected):
                raise SourceUnavailable("查询期间数据变化，请稍后重试")
            expected = total
            items = payload["data"]
            for item in items:
                normalized = normalize(item)
                identity = normalized["seller_sku"]
                if identity in seen:
                    raise SourceUnavailable("订单利润返回重复MSKU，未计入汇总")
                seen.add(identity)
                rows.append(normalized)
            if len(rows) == expected:
                break
            if len(items) < PAGE_SIZE or len(rows) > expected:
                raise SourceUnavailable("订单利润分页不完整")
        else:
            raise SourceUnavailable("订单利润超过单次读取上限")
        result = {"start": str(start), "end": str(end), "days": (end-start).days+1,
                  "queried_at": now().isoformat(timespec="seconds"), "state": "available" if rows else "no_rows",
                  "summary": aggregate(rows) if rows else None, "products": rows,
                  "source": "lingxing.OrderProfit", "currency": "CNY",
                  "settlement": "费用可能回补，尚非最终结算结果"}
        _CACHE[key] = (monotonic(), result)
        while len(_CACHE) > 128:
            _CACHE.popitem(last=False)
        return deepcopy(result)


def report(window, day=None):
    dates = window_dates(window, day)
    if dates is None:
        return {"state": "not_started", "summary": None, "products": [], "start": None, "end": None, "days": 0}
    result = read_period(*dates)
    result["includes_today"] = dates[1] == today()
    return result


def progress(current, recent=None, completed=None):
    summary = current.get("summary")
    elapsed = max(0, min(32, (today()-START).days))
    profit = summary["profit"] if summary else None
    gap = max(0, TARGET-profit) if profit is not None else None
    remaining = 32-elapsed
    avg = recent["summary"]["profit"]/7 if recent and recent.get("summary") and recent.get("days")==7 else None
    trend_summary = (completed or {}).get("summary") if current.get("includes_today") else summary
    trend_profit = trend_summary["profit"] if trend_summary else None
    return {"elapsed": elapsed, "remaining": remaining, "profit": profit,
            "completion": profit/TARGET*100 if profit is not None else None, "gap": gap,
            "expected": elapsed*625, "difference": trend_profit-elapsed*625 if trend_profit is not None else None,
            "required": gap/remaining if gap is not None and remaining else None,
            "recent_daily": avg, "forecast": trend_profit+avg*remaining if trend_profit is not None and avg is not None else None}
