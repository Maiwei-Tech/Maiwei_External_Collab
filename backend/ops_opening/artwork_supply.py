"""Join the authorized opening cohort to its purchasing and artwork evidence."""
from datetime import datetime, timedelta
import logging

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from ops_opening import source
from ops_opening.access import can_view_artwork_capacity, roster

log = logging.getLogger(__name__)


def _monday(day):
    return day - timedelta(days=day.weekday())


def _week_owners(db, access, scope, monday):
    allowed = access.allowed_ids if scope == "team" else access.allowed_ids & {access.user_id}
    people = {p["id"] for p in roster(db, access, week_start=monday)} & allowed
    names = source.unique_names(db, people) if people else {}
    return names, people - set(names.values())


def _cohort(names, first, now):
    from listing.db import get_db_engine

    with get_db_engine().connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))
        rows, dates, _ = source.read_dated_rows(conn, names, first, now.date() + timedelta(days=1),
                                                now.date(), source.MAX_RECORDS, display=False)
    unique = {}
    for row in rows:  
        created = datetime.fromtimestamp(int(row["create_time"]), source.ZONE)
        key = source.sku_key(row["sku"])
        opened = dates.get(key) or created.date()
        if created > now or not first <= opened <= now.date() or key in unique:
            continue
        owner_name = str(row["product_developer"] or "").strip().casefold()
        uid = names.get(owner_name)
        if uid is not None:
            unique[key] = {"sku": row["sku"], "source_id": str(row["id"]), "opened_on": opened,
                           "work_date": opened.isoformat(), "employee_id": uid}
    return unique


def _capacity(db, access, scope, now, pipeline):
    first = _monday(now.date())
    try:
        if not can_view_artwork_capacity(db, access, scope, first):
            return None
    except SQLAlchemyError:
        
        return None
    finally:
        db.rollback()
    from ops_opening.analytics import _calendar
    from ops_opening.artwork_capacity import build_artwork_capacity
    from ops_opening.artwork_capacity_source import CapacityRosterMismatch, load_artwork_capacity

    try:
        calendar = _calendar(db, first - timedelta(days=28), first + timedelta(days=13))
        db.rollback()
        facts = load_artwork_capacity(db, access, now)
        return build_artwork_capacity(now, facts=facts, calendar_overrides=calendar, week_pipeline=pipeline)
    except CapacityRosterMismatch:
        return {"status": "unavailable", "note": "美工姓名无法和在职账号一一对应，请先核对通讯录。"}
    except (SQLAlchemyError, ValueError, RuntimeError) as exc:
        log.warning("opening artwork capacity unavailable: %s", type(exc).__name__)
        return {"status": "unavailable", "note": "暂时读不到铺货美工任务或交付记录，请稍后刷新。"}
    finally:
        db.rollback()


def forecast(db, access, scope, weekly_demand=None, *, refresh_week=None, max_queries=None):
    from ops_opening.artwork_supply_forecast import build_week_forecast
    from ops_opening.artwork_supply_source import load_artwork_supply_facts
    from ops_opening.artwork_trace_source import enrich_traces
    from ops_opening.artwork_transit_estimate import estimate_transit

    now = datetime.now(source.ZONE)
    first = _monday(now.date())
    if refresh_week is not None:
        if not access.can_manage:
            raise HTTPException(403, "更新物流需开品任务管理权限")
        if refresh_week != first:
            raise HTTPException(409, "已进入新的一周，请刷新预测后再更新物流")
    response = {"scope": scope, "as_of": now.date().isoformat(), "queried_at": now.isoformat(timespec="seconds"),
                "week_start": first.isoformat(), "week_end": (first + timedelta(days=6)).isoformat(),
                "history_start": first.isoformat(),
                "source_status": "available", "source_message": "按查询时业务库已同步的开品、采购和作图记录统计。", "forecast": None}
    try:
        names, unmatched = _week_owners(db, access, scope, first)
    except SQLAlchemyError as exc:
        log.warning("opening artwork supply roster unavailable: %s", type(exc).__name__)
        return {**response, "source_status": "unavailable", "source_message": "开品人员范围暂时无法读取，请稍后刷新"}
    finally:
        
        db.rollback()
    if not names:
        return {**response, "source_status": "unmatched" if unmatched else "empty",
                "source_message": "开品归属待核实" if unmatched else "当前可见范围没有铺货开品人员"}
    try:
        cohort = _cohort(names, first, now)
        facts = load_artwork_supply_facts(list(cohort.values()), now) if cohort else {}
        if set(facts) != set(cohort):
            raise ValueError("incomplete stage evidence")
        trace = enrich_traces(db, facts, access.user_id, now,
                              refresh=refresh_week is not None, max_queries=max_queries, can_manage=access.can_manage)
        response["trace_refresh"] = {**trace, "can_refresh": access.can_manage}
        response["transit_basis"] = estimate_transit(db, facts, now)
        combined = [{**product, **facts[key]} for key, product in cohort.items()]
        response["forecast"] = build_week_forecast(combined, now.date(), weekly_demand=weekly_demand)
    except (SQLAlchemyError, ValueError, RuntimeError) as exc:
        log.warning("opening artwork supply source unavailable: %s", type(exc).__name__)
        return {**response, "source_status": "unavailable",
                "source_message": "开品、采购或作图数据未能完整读取，请稍后刷新"}
    report = response["forecast"]
    report["artwork_capacity"] = _capacity(db, access, scope, now, report["week_pipeline"])
    if unmatched:
        response.update(source_status="partial", source_message=f"有 {len(unmatched)} 人的开品归属待核实，仅预测已匹配范围")
    return response
