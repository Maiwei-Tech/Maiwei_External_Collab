"""Bounded, read-only Lingxing campaign reports; never invoked by a page GET.

Campaign rows are a separate grain from the existing SP product-ad daily cache.
Callers must keep the source scope and must not add the two grains together.
"""
from __future__ import annotations

import re
import time
from datetime import date
from decimal import Decimal, InvalidOperation


ENDPOINTS = {
    "SP": "/pb/openapi/newad/spCampaignReports",
    "SB": "/pb/openapi/newad/hsaCampaignReports",
    "SD": "/pb/openapi/newad/sdCampaignReports",
}
METRICS = ("impressions", "clicks", "cost", "orders", "attributed_sales", "units")
INTEGER_METRICS = frozenset({"impressions", "clicks", "orders", "units"})
PAGE_SIZE = 1000
MAX_PAGES = 5
MAX_SECONDS = 25


def _native_request(path, body):
    
    
    from mwkj2_api.ads_overview_router import _lingxing_openapi_post

    return _lingxing_openapi_post(path, body, timeout=6)


def _identifier(value):
    if isinstance(value, bool) or not re.fullmatch(r"[1-9][0-9]*", str(value or "")):
        raise ValueError("AD_REPORT_IDENTITY_INVALID")
    return str(value)


def _number(value, *, integer=False):
    if value is None or isinstance(value, bool):
        raise ValueError("AD_REPORT_METRIC_INVALID")
    try:
        result = Decimal(str(value))
    except (ValueError, TypeError, InvalidOperation):
        raise ValueError("AD_REPORT_METRIC_INVALID") from None
    if not result.is_finite() or result < 0 or (integer and result != result.to_integral_value()):
        raise ValueError("AD_REPORT_METRIC_INVALID")
    return result


def read_campaign_day(ad_type, sid, day, *, currency=None, expected_profile_id=None, requester=None):
    """Read exactly one shop/day/type, returning only validated aggregate values.

    SP and SD use the explicit 14-day attribution fields. SB's generic fields
    retain an unknown attribution window, rather than borrowing SP's definition.
    Fully paged rows prove enumeration, not source completeness or finality.
    An empty report stays missing: it may mean no activity or unavailable history.
    The caller owns persistence, ACL, scheduling and any older-cache preservation.
    """
    if ad_type not in ENDPOINTS:
        raise ValueError("AD_TYPE_UNSUPPORTED")
    if type(day) is not date:
        raise ValueError("AD_REPORT_DATE_INVALID")
    sid = _identifier(sid)
    expected = _identifier(expected_profile_id) if expected_profile_id is not None else None
    if currency is not None and not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("AD_REPORT_CURRENCY_INVALID")
    request = requester or _native_request
    base = {"sid": int(sid), "report_date": day.isoformat(), "length": PAGE_SIZE}
    if ad_type != "SB":
        base["show_detail"] = 1
    totals = {key: Decimal(0) for key in METRICS}
    seen, seen_tokens = set(), set()
    profile_id, expected_total, next_token = expected, None, None
    deadline = time.monotonic() + MAX_SECONDS
    for page in range(MAX_PAGES):
        if time.monotonic() >= deadline:
            raise ValueError("AD_REPORT_TIME_LIMIT")
        body = {**base, "offset": len(seen)}
        if next_token:
            body["next_token"] = next_token
        payload = request(ENDPOINTS[ad_type], body)
        if not isinstance(payload, dict) or payload.get("code") not in (0, "0"):
            raise ValueError("AD_REPORT_UNAVAILABLE")
        rows = payload.get("data")
        if not isinstance(rows, list) or len(rows) > PAGE_SIZE:
            raise ValueError("AD_REPORT_SHAPE_INVALID")
        total = _number(payload.get("total"), integer=True)
        if total > PAGE_SIZE * MAX_PAGES:
            raise ValueError("AD_REPORT_ROW_LIMIT")
        if expected_total is not None and total != expected_total:
            raise ValueError("AD_REPORT_CHANGED_DURING_READ")
        expected_total = total
        for row in rows:
            if not isinstance(row, dict) or row.get("report_date") != day.isoformat():
                raise ValueError("AD_REPORT_DATE_MISMATCH")
            row_profile = _identifier(row.get("profile_id"))
            if profile_id is not None and row_profile != profile_id:
                raise ValueError("AD_REPORT_PROFILE_MISMATCH")
            profile_id = row_profile
            campaign = _identifier(row.get("campaign_id"))
            if campaign in seen:
                raise ValueError("AD_REPORT_DUPLICATE_CAMPAIGN")
            seen.add(campaign)
            for key in METRICS:
                field = "sales" if key == "attributed_sales" else key
                if ad_type != "SB" and key in {"orders", "attributed_sales", "units"}:
                    field += "_14d"
                totals[key] += _number(row.get(field), integer=key in INTEGER_METRICS)
        if len(seen) > total:
            raise ValueError("AD_REPORT_TOTAL_MISMATCH")
        if len(seen) == total:
            break
        if not rows:
            raise ValueError("AD_REPORT_INCOMPLETE")
        next_token = payload.get("next_token")
        if next_token is not None and not isinstance(next_token, str):
            raise ValueError("AD_REPORT_SHAPE_INVALID")
        if next_token:
            if next_token in seen_tokens:
                raise ValueError("AD_REPORT_REPEATED_CURSOR")
            seen_tokens.add(next_token)
    else:
        raise ValueError("AD_REPORT_PAGE_LIMIT")
    has_rows = bool(seen)
    return {
        "date": day,
        "ad_type": ad_type,
        "source": "lingxing_openapi",
        "source_scope": f"{ad_type}_CAMPAIGN",
        "metrics": {
            key: (int(number) if key in INTEGER_METRICS else format(number, "f")) if has_rows else None
            for key, number in totals.items()
        },
        "currency": currency,
        "attribution_window_days": 14 if ad_type != "SB" else None,
        "source_rows": len(seen),
        "pagination_complete": True,
        "coverage_status": "UNKNOWN",
        "quality": "OK" if has_rows else "MISSING",
        "error_code": None if has_rows else "NO_DATA",
    }
