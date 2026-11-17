"""纯规则：上一自然周/再上一自然周；缺失数据不补成零。"""
from datetime import timedelta
from zoneinfo import ZoneInfo

from restock_board.operator_keywords import MARKETS as KEYWORD_MARKETS


AMAZON_MARKETS = {**KEYWORD_MARKETS, "AMEN7PMS3EDWL": "BE", "A28R8C7NBKEWEA": "IE",
                  "A1805IZSGTT6HS": "NL", "A1C3SOZRARQ6R3": "PL", "A2NODRKZP88ZB9": "SE"}

CN_TZ = ZoneInfo("Asia/Shanghai")
MARKET_ZONES = {
    "US": "America/Los_Angeles", "CA": "America/Los_Angeles",
    "UK": "Europe/London", "DE": "Europe/Berlin", "FR": "Europe/Paris",
    "IT": "Europe/Rome", "ES": "Europe/Madrid", "JP": "Asia/Tokyo",
    "AU": "Australia/Sydney", "BE": "Europe/Brussels", "IE": "Europe/Dublin",
    "NL": "Europe/Amsterdam", "PL": "Europe/Warsaw", "SE": "Europe/Stockholm",
}


def previous_week(now):
    today = now.astimezone(CN_TZ).date()
    return today - timedelta(days=today.weekday() + 7)


def week_closed(now, market, start):
    zone = MARKET_ZONES.get(market)
    return bool(zone and now.astimezone(ZoneInfo(zone)).date() >= start + timedelta(days=7))


def candidates(members, daily, start, limit=20):
    previous = start - timedelta(days=7)
    def total(asin, first):
        return sum(daily.get(asin, {}).get((first + timedelta(days=i)).isoformat(), 0) for i in range(7))
    def top(first):
        return sorted((a for a in members if total(a, first) > 0), key=lambda a: (-total(a, first), a))[:limit]
    return sorted(set(top(start)) | set(top(previous)))


def detect(asin, daily, start, *, missing=(), traffic=None):
    previous = start - timedelta(days=7)
    days = daily.get(asin, {})
    baseline = sum(days.get((previous + timedelta(days=i)).isoformat(), 0) for i in range(7))
    current = sum(days.get((start + timedelta(days=i)).isoformat(), 0) for i in range(7))
    flags = []
    if not missing and baseline >= 20:
        if (sum(days.get((previous + timedelta(days=i)).isoformat(), 0) for i in (4, 5, 6)) >= 5
                and all(days.get((start + timedelta(days=i)).isoformat(), 0) == 0 for i in (4, 5, 6))):
            flags.append("近3天无销量")
        if baseline - current >= 10 and current <= baseline * 0.7:
            flags.append("销量下降")
    result = {"asin": asin, "previous_units": baseline if not missing else None,
              "units": current if not missing else None, "flags": flags,
              "loss": max(0, baseline - current) if not missing else 0}
    if traffic:
        old, new = traffic
        old_s, new_s = old["sessions"], new["sessions"]
        result.update(previous_sessions=old_s, sessions=new_s)
        if old_s >= 100 and old_s - new_s >= 50 and new_s <= old_s * 0.7:
            flags.append("访客量下降")
        if old_s >= 100 and new_s >= 100:
            old_rate, new_rate = old["units"] / old_s, new["units"] / new_s
            result.update(previous_unit_session_pct=old_rate * 100, unit_session_pct=new_rate * 100)
            if old["units"] >= 20 and old_rate - new_rate >= 0.02 and new_rate <= old_rate * 0.7:
                flags.append("转化变差")
    return result


def analyze(members, daily, start, *, missing=(), traffic=None):
    alerts = []
    for asin in candidates(members, daily, start):
        pair = (traffic or {}).get(asin)
        item = detect(asin, daily, start, missing=missing, traffic=pair)
        if item["flags"]:
            alerts.append(item)
    return sorted(alerts, key=lambda x: ("近3天无销量" not in x["flags"], -x["loss"], x["asin"]))
