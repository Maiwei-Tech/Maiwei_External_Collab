"""Bounded Portal-cache drilldown; no source reads and no GET writes."""
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_
from sqlalchemy.orm import Session

from database import get_db
from portal.menu_access import require_menu
from .acl import get_profile, has_capability
from .detail_models import StoreDetailRow
from .detail_sources import HISTORY_DOMAINS, MONEY_DOMAINS, snapshot_output, expense_cache_summary
from .operating import as_date, days, period, timestamp

router = APIRouter(tags=["店铺经营明细"])
menu_access = require_menu("store_lifecycle")
LISTING_SEARCH_FIELDS = ("seller_sku", "asin", "local_sku", "item_name")
DETAIL_SEARCH_FIELDS = {
    "listing_catalog": LISTING_SEARCH_FIELDS,
    "listing_history": LISTING_SEARCH_FIELDS,
    "fba_inventory": ("seller_sku", "fnsku", "asin"),
    "local_inventory": ("sku", "fnsku", "warehouse"),
}


@router.get("/shops/{profile_id}/details/{domain}")
def detail(profile_id: str,
           domain: Literal["listing_catalog", "listing_history", "inventory_history", "fba_inventory", "local_inventory", "balance", "operating_expenses"],
           page: int = Query(1, ge=1, le=1000), size: int = Query(50, ge=1, le=100),
           first: date | None = Query(None, alias="from"), last: date | None = Query(None, alias="to"),
           q: str = Query("", max_length=120),
           db: Session = Depends(get_db), user=Depends(menu_access)):
    profile = get_profile(db, user, profile_id)
    if domain in MONEY_DOMAINS and not has_capability(user, "finance"):
        raise HTTPException(404, "明细不存在或不可访问")
    snapshot = snapshot_output(db, profile.id, domain)
    query = db.query(StoreDetailRow).filter_by(profile_id=profile.id, domain=domain)
    keyword = q.strip()
    if keyword:
        search_fields = DETAIL_SEARCH_FIELDS.get(domain)
        if search_fields is None:
            raise HTTPException(422, "此类明细不支持关键词筛选")
        query = query.filter(or_(*(
            StoreDetailRow.payload[key].as_string().icontains(keyword, autoescape=True)
            for key in search_fields
        )))
    if domain in HISTORY_DOMAINS:
        first, last, _ = period(profile, first, last)
        query = query.filter(StoreDetailRow.record_date.between(first, last))
        stored = snapshot["summary"].get(domain, {})
        coverage = [{**p, "from": str(max(first, as_date(p["from"]))), "to": str(min(last, as_date(p["to"])))}
            for p in stored.get("coverage_periods", []) if as_date(p["from"]) <= last and as_date(p["to"]) >= first]
        missing = set(days(first, last))
        for part in coverage:
            if part["status"] == "OBSERVED":
                missing.difference_update(days(as_date(part["from"]), as_date(part["to"])))
        summary = expense_cache_summary(db, profile.id, first, last) if domain == "operating_expenses" else {
            **stored, "value": None, "quality": "PARTIAL" if query.count() else "MISSING",
            "error_code": "SOURCE_COVERAGE_UNVERIFIED", "scope_complete": False,
        }
        times = [timestamp(p["synced_at"]) for p in coverage if p.get("synced_at")]
        summary.update(coverage_periods=coverage, missing_days=[str(day) for day in sorted(missing)],
                       synced_at=min(times).isoformat() if times else None)
        if domain != "operating_expenses":
            summary.update(requested_from=str(first), requested_to=str(last),
                observed_days=[str(day) for day in days(first, last) if day not in missing],
                empty_days=[str(day) for part in coverage if part["status"] == "NO_DATA"
                            for day in days(as_date(part["from"]), as_date(part["to"]))],
                record_count=query.count())
        if missing:
            summary["quality"] = "PARTIAL" if query.count() else "MISSING"
        failures = [p for p in coverage if p["status"] == "ERROR"]
        if failures:
            summary.update(quality="ERROR", error_code=failures[-1]["error_code"])
        snapshot.update(summary={domain: summary}, period_from=str(first), period_to=str(last),
                        synced_at=summary["synced_at"], quality=summary["quality"], error_code=summary["error_code"])
    elif first is not None or last is not None:
        raise HTTPException(422, "请在历史记录中选择日期；当前库存和商品目录展示最近快照")
    total = query.count()
    snapshot["record_count"] = total
    rows = query.order_by(StoreDetailRow.record_date.desc().nullslast(), StoreDetailRow.record_key,
                         StoreDetailRow.id).offset((page - 1) * size).limit(size).all()
    trend = []
    if domain == "inventory_history":
        
        observed = {row.record_date: {"date": row.record_date, "available": row.available, "in_transit": row.in_transit,
                  "unsellable": row.unsellable} for row in query.with_entities(
            StoreDetailRow.record_date,
            StoreDetailRow.payload["observed_available"].as_integer().label("available"),
            StoreDetailRow.payload["observed_in_transit"].as_integer().label("in_transit"),
            StoreDetailRow.payload["observed_unsellable"].as_integer().label("unsellable"),
        ).order_by(StoreDetailRow.record_date).limit(366).all()}
        trend = [observed.get(day, {"date": day, "available": None, "in_transit": None, "unsellable": None})
                 for day in days(first, last)]
    return {"profile_id": profile.id, "domain": domain, "snapshot": snapshot, "trend": trend,
            "items": [{"id": row.id, "record_key": row.record_key,
                       "record_date": row.record_date, **row.payload} for row in rows],
            "page": page, "size": size, "total": total, "has_more": page * size < total}
