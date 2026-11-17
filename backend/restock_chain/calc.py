"""See the collaboration README for environment and data scope."""
from dataclasses import dataclass
from datetime import date, timedelta

CHANNELS = ("sea", "kahang", "air")  
CHANNEL_LABEL = {"air": "空派", "kahang": "卡航", "sea": "海运"}
DEFAULT_PURCHASE_DAYS = 7
DOMESTIC_DAYS = 2
PEAK_BUFFER_DAYS = 7
PEAK_MONTHS = (11, 12)
IDLE_DAYS = 14
NEAR_WORKDAYS = 3
COVERAGE_FACTOR = 1.0
PEAK_MIN_UNITS = 30
PEAK_RATIO = 1.5
STOP_KINDS = ("cn_factory_stop", "cn_logistics_stop")


def percentile(values, p):
    """最近秩百分位:返回样本里的真实值,不插值。"""
    xs = sorted(values)
    return xs[min(len(xs) - 1, max(0, int(round(p * (len(xs) - 1)))))]


@dataclass(frozen=True)
class Stop:
    kind: str
    start: date
    end: date


def effective_purchase_days(manual_days, adopted_days):
    """生效采购周期:运营填写 > 运营采纳的建议值 > 默认 7 天。建议值本身不生效。"""
    if manual_days:
        return int(manual_days), "manual"
    if adopted_days:
        return int(adopted_days), "adopted"
    return DEFAULT_PURCHASE_DAYS, "default"


def choose_kind(buy_total, local_total):
    """上游建议不需要采购、只需从国内仓发 → ship;其余一律按要采购倒推。"""
    return "ship" if (local_total or 0) > 0 and (buy_total or 0) <= 0 else "order"


def parse_day(text):
    try:
        return date.fromisoformat(str(text or "").strip()[:10])
    except ValueError:
        return None


def _days(n):
    return timedelta(days=n)


def channel_deadline(target, transit_days, purchase_days, kind, stops):
    arrive = target - _days(PEAK_BUFFER_DAYS) if target.month in PEAK_MONTHS else target
    ship_by = arrive - _days(transit_days)
    for s in stops:
        if s.kind == "cn_logistics_stop" and s.start <= ship_by <= s.end:
            ship_by = s.start - _days(1)
    ready_by = ship_by - _days(DOMESTIC_DAYS)
    if kind == "ship":
        return ready_by, ship_by
    order_by = ready_by - _days(purchase_days)
    for s in stops:
        if s.kind == "cn_factory_stop" and order_by <= s.end and ready_by >= s.start:
            ready_by = s.start - _days(1)
            order_by = ready_by - _days(purchase_days)
    return order_by, ship_by


def eta(today, transit_days, purchase_days, kind, stops):
    """今天开始动手,最早哪天可售(补救用)。"""
    ready = today if kind == "ship" else today + _days(purchase_days)
    for s in stops:
        if kind == "order" and s.kind == "cn_factory_stop" and today <= s.end and ready >= s.start:
            ready += _days((s.end - s.start).days + 1)
    ship = ready + _days(DOMESTIC_DAYS)
    for s in stops:
        if s.kind == "cn_logistics_stop" and s.start <= ship <= s.end:
            ship = s.end + _days(1)
    arrive = ship + _days(transit_days)
    return arrive + _days(PEAK_BUFFER_DAYS) if arrive.month in PEAK_MONTHS else arrive


def _target(stockout, events, today):
    cands = []
    if stockout:
        cands.append(dict(date=stockout, reason="stockout", eventId=None, name="预计断货", lyPeakUnits=None))
    for e in events:
        if e["end"] < today:
            continue
        need = e["start"] - _days(e.get("deal_lead_days") or 0)
        cands.append(dict(date=need, reason="event", eventId=e["event_id"], name=e["name"],
                          lyPeakUnits=e.get("ly_peak_units")))
    return min(cands, key=lambda c: c["date"]) if cands else None


def compute_chain(*, today, stockout, events, transit, purchase_days, kind, stops, coverage_qty):
    target = _target(stockout, events, today)
    base = dict(kind=kind, purchaseDays=purchase_days, coverageQty=coverage_qty, coverageShort=False,
                lyPeakUnits=None, recommended=None, remedies=[], channels=[])
    if target is None:
        return dict(base, status="no_target", action="暂不用动", target=None)
    channels = []
    for ch in CHANNELS:
        t = transit.get(ch)
        if not t:
            continue
        latest, ship_by = channel_deadline(target["date"], t["days"], purchase_days, kind, stops)
        channels.append(dict(channel=ch, label=CHANNEL_LABEL[ch], transitDays=t["days"], samples=t["samples"],
                             window=t["window"], latest=latest.isoformat(), shipBy=ship_by.isoformat(),
                             eta=eta(today, t["days"], purchase_days, kind, stops).isoformat(),
                             feasible=latest >= today, daysLeft=(latest - today).days))
    view_target = dict(target, date=target["date"].isoformat())
    if not channels:
        return dict(base, status="no_transit", action="暂不用动", target=view_target)
    feasible = [c for c in channels if c["feasible"]]
    if feasible:
        rec, remedies, status = feasible[0], feasible[1:], "ok"
        if rec["daysLeft"] > IDLE_DAYS:
            action = "暂不用动"
        else:
            action = "从国内仓发货" if kind == "ship" else "下采购单"
    else:
        rec, remedies, status, action = channels[-1], [], "missed", "已错过"
    peak = target.get("lyPeakUnits")
    short = bool(target["reason"] == "event" and peak and coverage_qty < peak * COVERAGE_FACTOR)
    return dict(base, status=status, action=action, target=view_target, recommended=rec, remedies=remedies,
                channels=channels, coverageShort=short, lyPeakUnits=peak)


def chain_near(deadline, today, workday):
    """离最晚日 ≤ NEAR_WORKDAYS 个工作日(含今天截止)。已过的不算临近,另行标「已错过」。"""
    if deadline < today:
        return False
    n, d = 0, today
    while d < deadline:
        d += _days(1)
        if workday(d):
            n += 1
    return n <= NEAR_WORKDAYS
