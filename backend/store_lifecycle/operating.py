"""Store-day series and event comparisons, with no source reads or writes in GETs."""
from __future__ import annotations

import base64
import json
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from sqlalchemy import and_, exists, or_
from sqlalchemy.orm import aliased

from .operating_models import OperatingDaily

EVENT_TYPES = frozenset({"LISTING_CREATED", "LISTING_OBSERVED", "SHIPMENT_DISPATCHED",
                         "LOGISTICS_SIGNED", "AMAZON_RECEIVED", "INVENTORY_AVAILABLE", "AD_CHANGED",
                         "FIRST_SHIPMENT", "CORRECT_FIRST_SHIPMENT"})
AD_METRICS = ("cost", "attributed_sales", "orders", "units", "impressions", "clicks")
AD_SCOPES = {"SP_PRODUCT": "sp_ads", "SB_CAMPAIGN": "sb_ads", "SD_CAMPAIGN": "sd_ads"}
DOMAIN_METRICS = {"sales": ("units", "revenue"), **{domain: AD_METRICS for domain in AD_SCOPES.values()}}
INTEGER_METRICS = {"units", "orders", "impressions", "clicks", "verified_new", "historical_candidates", "first_observed",
                   "verified_batches", "verified_units"}
MAX_EVENTS = 10000
UTC = timezone.utc


def ad_domain(scope):
    if scope not in AD_SCOPES:
        raise HTTPException(422, "不支持的广告类型")
    return AD_SCOPES[scope]


def _is_ads(domain):
    return domain == "ads" or domain in AD_SCOPES.values()


def value(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def decimal(value_):
    if value_ is None or isinstance(value_, bool):
        return None
    try:
        result = Decimal(str(value_))
        return result if result.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def numeric(value_, integer=False):
    number = decimal(value_)
    if number is None:
        return None
    if integer:
        return int(number) if number == number.to_integral_value() else None
    return format(number, "f")


def as_date(value_):
    if isinstance(value_, datetime):
        return value_.date()
    if isinstance(value_, date):
        return value_
    try:
        return date.fromisoformat(str(value_))
    except (ValueError, TypeError):
        return None


def timestamp(value_):
    if value_ is None:
        return None
    if isinstance(value_, str):
        try:
            value_ = datetime.fromisoformat(value_.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value_, datetime):
        return None
    
    return value_.replace(tzinfo=UTC) if value_.tzinfo is None else value_.astimezone(UTC)


def iso(value_):
    return value_.isoformat() if isinstance(value_, (date, datetime)) else value_


def site_zone(profile):
    name = value(profile, "timezone")
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        return None


def period(profile, first=None, last=None, range_days=30, now=None):
    now = timestamp(now or datetime.now(UTC))
    zone = site_zone(profile)
    closed = now.astimezone(zone).date() - timedelta(days=1) if zone else None
    last = as_date(last) if last is not None else (closed or now.date() - timedelta(days=1))
    if last is None:
        raise HTTPException(422, "截止日期无效")
    first = as_date(first) if first is not None else last - timedelta(days=range_days - 1)
    if first is None or last is None or first > last or (last - first).days >= 366:
        raise HTTPException(422, "日期范围须为1至366天")
    if first < date(1900, 1, 1) or last > date(9998, 12, 31):
        raise HTTPException(422, "日期超出支持范围")
    return first, last, closed


def days(first, last):
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def event_date(event, zone):
    precise = timestamp(value(event, "occurred_at"))
    if value(event, "date_precision") == "TIME" and precise and zone:
        return precise.astimezone(zone).date()
    if value(event, "date_precision") == "DAY" and zone and value(event, "source_timezone") == zone.key:
        return as_date(value(event, "occurred_date"))
    return None


def event_dto(event, zone):
    return {"id": str(value(event, "id")), "profile_id": value(event, "profile_id"),
            "type": value(event, "type"), "occurred_at": iso(timestamp(value(event, "occurred_at"))),
            "occurred_date": iso(event_date(event, zone)), "date_precision": value(event, "date_precision"),
            "source_date": iso(value(event, "occurred_date")),
            "date_aligned": event_date(event, zone) is not None,
            "source_timezone": value(event, "source_timezone"),
            "observed_at": iso(timestamp(value(event, "observed_at"))),
            "recorded_at": iso(timestamp(value(event, "recorded_at"))),
            "evidence_status": value(event, "evidence_status"), "quantity": numeric(value(event, "quantity")),
            "unit": value(event, "unit"), "payload": value(event, "payload") or {},
            "source": value(event, "source"), "source_event_id": value(event, "source_event_id"),
            "corrects_id": value(event, "corrects_id"),
            "evidence": value(event, "evidence") or []}


def _missing_domain(domain):
    return {**{key: None for key in DOMAIN_METRICS[domain]}, "currency": None,
            "scope": next((scope for scope, name in AD_SCOPES.items() if name == domain), "STORE"),
            "quality": "MISSING", "coverage_status": "UNKNOWN", "maturity_status": "UNKNOWN",
            "valid_days": 0, "source_version": None, "source": None, "source_as_of": None,
            "synced_at": None, "timezone": None, "timezone_status": "UNVERIFIED",
            "date_basis": None, "attribution_window_days": None, "coverage_review_id": None, "error_code": "NO_DATA"}


def _row_domain(row, domain):
    result = _missing_domain(domain)
    if row is None:
        return result
    metrics = value(row, "metrics") or {}
    for key in DOMAIN_METRICS[domain]:
        result[key] = numeric(metrics.get(key), key in INTEGER_METRICS)
    for key in ("currency", "scope", "quality", "coverage_status", "maturity_status", "source_version", "source",
                "timezone", "timezone_status", "date_basis", "attribution_window_days", "coverage_review_id", "error_code"):
        result[key] = value(row, key, result.get(key))
    for key in ("source_as_of", "synced_at"):
        result[key] = iso(timestamp(value(row, key)))
    result["valid_days"] = int(result["quality"] == "OK" and result["coverage_status"] == "VERIFIED")
    return result


def _ratio(numerator, denominator):
    n, d = decimal(numerator), decimal(denominator)
    return numeric(n / d) if n is not None and d is not None and d > 0 else None


def _add_efficiency(domain):
    known_window = domain.get("attribution_window_days") and domain.get("currency")
    domain["acos"] = _ratio(domain.get("cost"), domain.get("attributed_sales")) if known_window else None
    domain["roas"] = _ratio(domain.get("attributed_sales"), domain.get("cost")) if known_window else None
    return domain


def event_totals(events, first, last, zone):
    buckets = defaultdict(lambda: {"created": set(), "candidates": set(), "observed": set(), "batches": {}})
    for event in events:
        day = event_date(event, zone)
        if not day or not first <= day <= last:
            continue
        payload = value(event, "payload") or {}
        kind, state = value(event, "type"), value(event, "evidence_status")
        sku = payload.get("seller_sku") or payload.get("sku")
        bucket = buckets[day]
        if kind == "LISTING_CREATED" and state == "VERIFIED" and sku and payload.get("is_parent") is not True:
            bucket["created"].add(sku)  
        elif kind == "LISTING_CREATED" and state == "PENDING":
            bucket["candidates"].add(str(value(event, "id")))
        elif kind == "LISTING_OBSERVED" and state != "REJECTED":
            bucket["observed"].add(sku or str(value(event, "id")))
        elif kind == "SHIPMENT_DISPATCHED" and state == "VERIFIED" and payload.get("dispatch_batch_id"):
            
            batch = (payload.get("shipment_id"), payload["dispatch_batch_id"])
            quantity = decimal(value(event, "quantity"))
            if batch not in bucket["batches"]:
                bucket["batches"][batch] = quantity
            elif bucket["batches"][batch] != quantity:
                bucket["batches"][batch] = None
    result = {}
    for day, bucket in buckets.items():
        quantities = list(bucket["batches"].values())
        has_listing = bool(bucket["created"] or bucket["candidates"] or bucket["observed"])
        result[day] = {
            "listings": {"verified_new": len(bucket["created"]) or None,
                         "historical_candidates": len(bucket["candidates"]) or None,
                         "first_observed": len(bucket["observed"]) or None,
                         "quality": "OK" if has_listing else "MISSING",
                         "coverage_status": "OBSERVED" if has_listing else "UNKNOWN"},
            "shipments": {"verified_batches": len(quantities) or None,
                          "verified_units": numeric(sum(quantities), True)
                          if quantities and all(q is not None for q in quantities) else None,
                          "quality": "OK" if quantities and all(q is not None for q in quantities) else "MISSING",
                          "coverage_status": "OBSERVED" if quantities else "UNKNOWN"},
        }
    return result


def _weekly_domain(items, name):
    keys = (AD_METRICS if name == "ads" else DOMAIN_METRICS.get(name)) or ({"listings": ("verified_new", "historical_candidates", "first_observed"),
                                       "shipments": ("verified_batches", "verified_units")}[name])
    result = {}
    currencies = {item.get("currency") for item in items
                  if any(item.get(key) is not None for key in keys if key not in INTEGER_METRICS)}
    for key in keys:
        numbers = [decimal(item.get(key)) for item in items]
        present = [n for n in numbers if n is not None]
        result[key] = numeric(sum(present), key in INTEGER_METRICS) if present else None
        if key not in INTEGER_METRICS and len(currencies) > 1:
            result[key] = None
    coverage = "UNKNOWN"
    if all(item.get("coverage_status") == "VERIFIED" and item.get("quality") == "OK" for item in items):
        coverage = "VERIFIED"
    elif any(item.get("coverage_status") in {"VERIFIED", "OBSERVED", "PARTIAL"} or
             any(item.get(key) is not None for key in keys) for item in items):
        coverage = "PARTIAL"
    result.update(currency=next(iter(currencies)) if len(currencies) == 1 else None,
                  quality="OK" if all(item.get("quality") == "OK" for item in items) else "MISSING",
                  coverage_status=coverage,
                  valid_days=sum(item.get("valid_days", 0) for item in items))
    if _is_ads(name):
        windows = {item.get("attribution_window_days") for item in items}
        result["attribution_window_days"] = next(iter(windows)) if len(windows) == 1 else None
        scopes = {item.get("scope") for item in items}
        result["scope"] = next(iter(scopes)) if len(scopes) == 1 else None
        _add_efficiency(result)
        if len(currencies) != 1 or any(item.get("currency") is None or item.get("cost") is None
                                      or item.get("attributed_sales") is None for item in items):
            result["acos"] = result["roas"] = None
    return result


def group_weeks(points, allow_ads):
    groups = defaultdict(list)
    for point in points:
        day = as_date(point["date"])
        groups[day - timedelta(days=day.weekday())].append(point)
    return [{"date": group[0]["date"], "through": group[-1]["date"], "expected_days": len(group),
             **{domain: _weekly_domain([p[domain] for p in group], domain)
                for domain in ("sales", "listings", "shipments")},
             "sp_ads": _weekly_domain([p["sp_ads"] for p in group], "sp_ads") if allow_ads else None,
             "ads": _weekly_domain([p["ads"] for p in group], "ads") if allow_ads else None}
            for group in groups.values()]


def _source_info(rows, domain, first, last):
    selected = [r for r in rows if value(r, "domain") == domain]
    present = [r for r in selected if any(v is not None for v in (value(r, "metrics") or {}).values())]
    latest = max(selected, key=lambda r: timestamp(value(r, "synced_at")) or datetime.min.replace(tzinfo=UTC), default=None)
    base = _row_domain(latest, domain)
    dates = sorted({as_date(value(r, "date")) for r in present})
    result = {key: base.get(key) for key in ("source", "source_as_of", "synced_at", "timezone", "timezone_status",
                                            "date_basis", "maturity_status", "currency", "attribution_window_days")}
    result.update(scope=next((scope for scope, name in AD_SCOPES.items() if name == domain), "STORE"), covered_from=iso(dates[0]) if dates else None,
                  covered_to=iso(dates[-1]) if dates else None, latest_data_date=iso(dates[-1]) if dates else None,
                  coverage_status="VERIFIED" if len(selected) == len(days(first, last)) and all(
                      value(r, "coverage_status") == "VERIFIED" and value(r, "quality") == "OK"
                      for r in selected) else "OBSERVED" if present else "UNKNOWN")
    if _is_ads(domain):
        result["ad_type"] = result["scope"].split("_")[0]
        result["excluded_ad_types"] = [kind for kind in ("SP", "SB", "SD") if kind != result["ad_type"]]
    return result


def build_series(profile, rows, events, first, last, *, granularity="day", allow_ads=False, ad_scope="SP_PRODUCT", now=None):
    selected_ad_domain = ad_domain(ad_scope)
    first, last, closed = period(profile, first, last, now=now)
    zone = site_zone(profile)
    rows = [r for r in rows if first <= as_date(value(r, "date")) <= last
            and value(r, "is_current", True) and str(value(r, "profile_id")) == str(value(profile, "id"))]
    index = {(as_date(value(r, "date")), value(r, "domain")): r for r in rows}
    events = [e for e in events if str(value(e, "profile_id")) == str(value(profile, "id"))
              and (allow_ads or value(e, "type") != "AD_CHANGED")]
    totals = event_totals(events, first, last, zone)
    points = []
    for day in days(first, last):
        counts = totals.get(day, {})
        points.append({"date": iso(day), "through": iso(day), "expected_days": 1,
                       "sales": _row_domain(index.get((day, "sales")), "sales"),
                       "sp_ads": _add_efficiency(_row_domain(index.get((day, "sp_ads")), "sp_ads")) if allow_ads else None,
                       "ads": _add_efficiency(_row_domain(index.get((day, selected_ad_domain)), selected_ad_domain)) if allow_ads else None,
                       "listings": counts.get("listings", {"verified_new": None, "historical_candidates": None,
                            "first_observed": None, "quality": "MISSING", "coverage_status": "UNKNOWN"}),
                       "shipments": counts.get("shipments", {"verified_batches": None, "verified_units": None,
                            "quality": "MISSING", "coverage_status": "UNKNOWN"})})
    if granularity not in {"day", "week"}:
        raise HTTPException(422, "仅支持日/周粒度")
    return {"shop_id": str(value(profile, "id")), "site_timezone": zone.key if zone else None,
            "closed_through": iso(closed), "from": iso(first), "to": iso(last), "granularity": granularity,
            "date_warning": None if zone else "站点时区未核验；默认日期仅为UTC查询范围，不用于完整日对比",
            "ad_scope": ad_scope, "available_ad_scopes": list(AD_SCOPES), "permissions": {"ads": allow_ads},
            "points": group_weeks(points, allow_ads) if granularity == "week" else points,
            "sources": {"sales": _source_info(rows, "sales", first, last),
                        "sp_ads": _source_info(rows, "sp_ads", first, last) if allow_ads else None,
                        "ads": _source_info(rows, selected_ad_domain, first, last) if allow_ads else None},
            "unavailable_domains": {} if allow_ads else {"sp_ads": "FORBIDDEN", "ads": "FORBIDDEN"}}


def _window(points, domain, metric, first, last, closed, zone, *, ratio=None):
    subset = [p for p in points if first <= as_date(p["date"]) <= last]
    reasons, missing, valid = set(), [], 0
    values, denominators, currencies, versions, windows = [], [], set(), set(), set()
    provisional = False
    for point in subset:
        day = as_date(point["date"])
        data = point[domain]
        number = decimal(data.get(metric))
        denominator = decimal(data.get(ratio)) if ratio else None
        good = True
        if closed is None:
            reasons.add("TIMEZONE_UNVERIFIED")
            good = False
        elif day > closed:
            reasons.add("FUTURE_DATES")
            good = False
        if number is None or (ratio and denominator is None):
            missing.append(iso(day))
            reasons.add("MISSING_DAYS")
            good = False
        if data.get("coverage_status") != "VERIFIED":
            reasons.add("COVERAGE_UNVERIFIED")
            good = False
        if data.get("quality") != "OK":
            reasons.add("SOURCE_UNAVAILABLE")
            good = False
        if not zone or data.get("timezone_status") != "VERIFIED" or data.get("timezone") != zone.key:
            reasons.add("TIMEZONE_UNVERIFIED")
            good = False
        if data.get("date_basis") != "SITE_DAY":
            reasons.add("DATE_BASIS_UNVERIFIED")
            good = False
        if metric not in INTEGER_METRICS:
            currencies.add(data.get("currency"))
        versions.add(data.get("source_version"))
        if (_is_ads(domain) and metric in {"attributed_sales", "orders", "units"}) or ratio:
            windows.add(data.get("attribution_window_days"))
            if not data.get("attribution_window_days"):
                reasons.add("ATTRIBUTION_UNVERIFIED")
                good = False
        if number is not None:
            values.append(number)
        if denominator is not None:
            denominators.append(denominator)
        valid += int(good)
        if _is_ads(domain) and data.get("maturity_status") != "FINAL":
            provisional = True
    if len(currencies) > 1 or None in currencies:
        reasons.add("CURRENCY_MISMATCH")
    if len(versions) > 1 or None in versions:
        reasons.add("SOURCE_VERSION_MISMATCH")
    total = sum(values) if values else None
    if len(currencies) > 1:
        total = None
    if ratio:
        denominator_total = sum(denominators) if denominators else None
        total = decimal(_ratio(total, denominator_total))
        if len(values) != len(subset) or len(denominators) != len(subset) or reasons & {
            "ATTRIBUTION_UNVERIFIED", "TIMEZONE_UNVERIFIED", "DATE_BASIS_UNVERIFIED",
            "CURRENCY_MISMATCH", "SOURCE_VERSION_MISMATCH"
        }:
            total = None
        if denominator_total == 0:
            reasons.add("DENOMINATOR_ZERO")
    average = numeric(total / len(values)) if total is not None and values and not ratio else None
    return ({"from": iso(first), "to": iso(last), "expected_days": (last - first).days + 1,
             "valid_days": valid, "missing_dates": missing, "observed_days": len(values),
             "sum": numeric(total), "daily_average": average,
             "currency": next(iter(currencies)) if len(currencies) == 1 else None},
            reasons, currencies, versions, windows, provisional)


def compare_metric(points, domain, metric, anchor, count, closed, zone, *, ratio=None):
    before, br, bc, bv, bw, bp = _window(points, domain, metric, anchor - timedelta(days=count),
                                       anchor - timedelta(days=1), closed, zone, ratio=ratio)
    after, ar, ac, av, aw, ap = _window(points, domain, metric, anchor + timedelta(days=1),
                                      anchor + timedelta(days=count), closed, zone, ratio=ratio)
    reasons = br | ar
    if len(bc | ac) > 1:
        reasons.add("CURRENCY_MISMATCH")
    if len(bv | av) > 1:
        reasons.add("SOURCE_VERSION_MISMATCH")
    if len(bw | aw) > 1:
        reasons.add("ATTRIBUTION_MISMATCH")
    incomparable = reasons & {"TIMEZONE_UNVERIFIED", "DATE_BASIS_UNVERIFIED", "CURRENCY_MISMATCH",
                               "SOURCE_VERSION_MISMATCH", "ATTRIBUTION_UNVERIFIED", "ATTRIBUTION_MISMATCH"}
    status = "INCOMPARABLE" if incomparable else "INCOMPLETE" if reasons - {"DENOMINATOR_ZERO"} else (
        "PROVISIONAL" if bp or ap else "COMPLETE")
    b, a = decimal(before["sum"]), decimal(after["sum"])
    delta = a - b if status in {"COMPLETE", "PROVISIONAL"} and a is not None and b is not None else None
    rate = delta / b if delta is not None and b > 0 and not ratio else None
    if b == 0:
        reasons.add("BASELINE_ZERO")
    result = {"before": before, "after": after, "delta": numeric(delta), "change_rate": numeric(rate),
              "comparison_status": status, "reasons": sorted(reasons)}
    if metric == "cost" and ratio == "attributed_sales":
        result["delta_pp"] = numeric(delta * 100) if delta is not None else None
    return result


def build_comparison(profile, rows, events, event, count, *, allow_ads=False, ad_scope="SP_PRODUCT", now=None):
    zone = site_zone(profile)
    anchor = event_date(event, zone)
    payload = value(event, "payload") or {}
    if value(event, "evidence_status") != "VERIFIED" or not anchor or payload.get("observed_between"):
        raise HTTPException(422, "事件未核验或发生日期未知，不能作为比较锚点")
    if value(event, "date_precision") not in {"TIME", "DAY"}:
        raise HTTPException(422, "事件只有观察区间，不能作为比较锚点")
    if value(event, "date_precision") == "DAY" and (not zone or value(event, "source_timezone") != zone.key):
        raise HTTPException(422, "事件发生日期的时区尚未核验")
    if count not in {7, 14}:
        raise HTTPException(422, "对比窗口仅支持7或14天")
    series = build_series(profile, rows, events, anchor - timedelta(days=count), anchor + timedelta(days=count),
                          allow_ads=allow_ads, ad_scope=ad_scope, now=now)
    closed = as_date(series["closed_through"])
    metrics = {}
    for domain in ("sales", "sp_ads", "ads") if allow_ads else ("sales",):
        for metric in (AD_METRICS if domain == "ads" else DOMAIN_METRICS[domain]):
            metrics[f"{domain}.{metric}"] = compare_metric(series["points"], domain, metric, anchor, count, closed, zone)
    if allow_ads:
        for domain in ("sp_ads", "ads"):
            metrics[f"{domain}.acos"] = compare_metric(series["points"], domain, "cost", anchor, count,
                                                       closed, zone, ratio="attributed_sales")
            metrics[f"{domain}.roas"] = compare_metric(series["points"], domain, "attributed_sales", anchor, count,
                                                       closed, zone, ratio="cost")
    others = [event_dto(e, zone) for e in events if str(value(e, "id")) != str(value(event, "id"))
              and value(e, "evidence_status") == "VERIFIED"
              and (allow_ads or value(e, "type") != "AD_CHANGED")]
    return {"shop_id": str(value(profile, "id")), "event": event_dto(event, zone), "event_date": iso(anchor),
            "window_days": count, "ad_scope": ad_scope, "metrics": metrics, "other_events": others,
            "unaccounted_factors": ["价格", "促销", "断货", "自然流量"],
            "interpretation": "同期变化仅表示关联，不能证明由选定动作导致", "permissions": {"ads": allow_ads}}


def daily_rows(db, profile_id, first, last, allow_ads=False, ad_scope="SP_PRODUCT"):
    selected_ad_domain = ad_domain(ad_scope)
    rows = db.query(OperatingDaily).filter(
        OperatingDaily.profile_id == profile_id, OperatingDaily.date >= first, OperatingDaily.date <= last,
        OperatingDaily.is_current.is_(True),
        OperatingDaily.domain.in_(set(("sales", "sp_ads", selected_ad_domain)) if allow_ads else ["sales"])).all()
    from .coverage import apply_reviews
    return apply_reviews(db, rows, profile_id, first, last, allow_ads)


def _event_query(db, profile_id, allow_ads):
    from .models import LifecycleEvent
    correction = aliased(LifecycleEvent)
    kinds = EVENT_TYPES if allow_ads else EVENT_TYPES - {"AD_CHANGED"}
    return db.query(LifecycleEvent).filter(
        LifecycleEvent.profile_id == profile_id, LifecycleEvent.type.in_(kinds),
        LifecycleEvent.evidence_status != "REJECTED",
        ~exists().where(and_(correction.corrects_id == LifecycleEvent.id,
            correction.profile_id == profile_id, or_(correction.evidence_status == "VERIFIED",
                and_(LifecycleEvent.evidence_status == "PENDING", correction.evidence_status == "PENDING",
                     correction.source == LifecycleEvent.source,
                     LifecycleEvent.payload['recorded_by_system'].as_boolean().is_(True),
                     correction.payload['recorded_by_system'].as_boolean().is_(True))))))


def period_events(db, profile, first, last, allow_ads=False):
    from .models import LifecycleEvent
    minimum = datetime.combine(first - timedelta(days=1), time.min, UTC)
    maximum = datetime.combine(last + timedelta(days=2), time.min, UTC)
    rows = _event_query(db, profile.id, allow_ads).filter(or_(
        LifecycleEvent.occurred_date.between(first, last),
        and_(LifecycleEvent.occurred_at >= minimum, LifecycleEvent.occurred_at < maximum),
    )).limit(MAX_EVENTS + 1).all()
    if len(rows) > MAX_EVENTS:
        raise HTTPException(422, "事件过多，请缩小日期范围")
    zone = site_zone(profile)
    return sorted((e for e in rows if event_date(e, zone) and first <= event_date(e, zone) <= last),
                  key=lambda e: (event_date(e, zone), timestamp(e.occurred_at) or datetime.min.replace(tzinfo=UTC), e.id))


def load_series(db, profile, first=None, last=None, *, range_days=30, granularity="day", allow_ads=False, ad_scope="SP_PRODUCT", now=None):
    first, last, _ = period(profile, first, last, range_days, now)
    return build_series(profile, daily_rows(db, profile.id, first, last, allow_ads, ad_scope),
                        period_events(db, profile, first, last, allow_ads), first, last,
                        granularity=granularity, allow_ads=allow_ads, ad_scope=ad_scope, now=now)


def load_event(db, profile, event_id, allow_ads=False):
    from .models import LifecycleEvent
    event = _event_query(db, profile.id, allow_ads).filter(LifecycleEvent.id == event_id).first()
    if event is None:
        raise HTTPException(404, "事件不存在")
    return event


def list_events(db, profile, first=None, last=None, *, kind=None, cursor=None, size=20, allow_ads=False, now=None):
    from .models import LifecycleEvent
    first, last, _ = period(profile, first, last, now=now)
    if kind is not None and kind not in EVENT_TYPES:
        raise HTTPException(422, "未知事件类型")
    rows = period_events(db, profile, first, last, allow_ads)
    if kind:
        rows = [row for row in rows if row.type == kind]
    after = None
    if cursor:
        try:
            marker = json.loads(base64.urlsafe_b64decode(cursor.encode("ascii")))
            if marker[:4] != [profile.id, iso(first), iso(last), kind]:
                raise ValueError("scope")
            after = tuple(marker[4:])
            if len(after) != 3:
                raise ValueError("position")
        except (ValueError, TypeError, UnicodeError):
            raise HTTPException(422, "分页游标无效") from None
    zone = site_zone(profile)
    def sort_key(row):
        return (iso(event_date(row, zone)), iso(timestamp(row.occurred_at)) or "", row.id)
    if after:
        rows = [row for row in rows if sort_key(row) > after]
    selected = rows[:size]
    next_cursor = base64.urlsafe_b64encode(json.dumps(
        [profile.id, iso(first), iso(last), kind, *sort_key(selected[-1])]).encode()).decode() if len(rows) > size else None
    unaligned_day = and_(LifecycleEvent.date_precision == "DAY", or_(
        LifecycleEvent.source_timezone.is_(None), LifecycleEvent.source_timezone != zone.key)) if zone else (
            LifecycleEvent.date_precision.in_(["DAY", "TIME"]))
    candidates = _event_query(db, profile.id, allow_ads).filter(or_(
        and_(LifecycleEvent.occurred_at.is_(None), LifecycleEvent.occurred_date.is_(None)),
        LifecycleEvent.date_precision == "UNKNOWN", unaligned_day))
    if kind:
        candidates = candidates.filter(LifecycleEvent.type == kind)
    unknown = candidates.order_by(LifecycleEvent.recorded_at.desc(), LifecycleEvent.id).limit(size + 1).all()
    return {"items": [event_dto(row, zone) for row in selected], "next_cursor": next_cursor,
            "candidates": [event_dto(row, zone) for row in unknown[:size]], "candidates_has_more": len(unknown) > size}


def load_comparison(db, profile, event_id, count, *, allow_ads=False, ad_scope="SP_PRODUCT", now=None):
    event = load_event(db, profile, event_id, allow_ads)
    anchor = event_date(event, site_zone(profile))
    if not anchor or count not in {7, 14}:
        raise HTTPException(422, "事件日期未知或窗口无效")
    first, last, _ = period(profile, anchor - timedelta(days=count), anchor + timedelta(days=count), now=now)
    return build_comparison(profile, daily_rows(db, profile.id, first, last, allow_ads, ad_scope),
                            period_events(db, profile, first, last, allow_ads), event, count,
                            allow_ads=allow_ads, ad_scope=ad_scope, now=now)
