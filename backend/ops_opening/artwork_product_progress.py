"""Current sourcing and artwork stages of the authorized SKUs opened in a date range."""
from datetime import datetime, timedelta
import logging

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from listing.db import get_db_engine
from ops_opening import analytics, service, source
from ops_opening.access import roster
from ops_opening.artwork_supply_source import load_product_progress_counts
from ops_opening.models import OpeningActiveDay, OpeningPlanItem


log = logging.getLogger(__name__)


def _monday(day):
    return day - timedelta(days=day.weekday())


def _week_names(db, access, scope, start, end, today):
    allowed = access.allowed_ids if scope == "team" else access.allowed_ids & {access.user_id}
    week, final, current = _monday(start), _monday(end), _monday(today)
    ids = {}
    while week <= final:
        ids[week] = set()
        week += timedelta(days=7)
    if _monday(start) < current and allowed:
        
        
        days = db.query(OpeningActiveDay.work_date, OpeningPlanItem.employee_id).join(
            OpeningPlanItem, OpeningPlanItem.id == OpeningActiveDay.item_id).filter(
            OpeningActiveDay.employee_id.in_(allowed), OpeningPlanItem.employee_id.in_(allowed),
            OpeningActiveDay.work_date >= _monday(start), OpeningActiveDay.work_date < min(current, final + timedelta(days=7))
        ).distinct()
        for day, uid in days:
            ids[_monday(day)].add(uid)
    if current in ids:
        ids[current] = {p["id"] for p in roster(db, access, week_start=current)} & allowed
    mappings, weeks, missing = {}, {}, set()
    directory = source.name_directory(db) if any(ids.values()) else None
    for week, uids in ids.items():
        key = frozenset(uids)
        if key not in mappings:
            mappings[key] = source.unique_names(db, uids, directory=directory) if uids else {}
        weeks[week] = mappings[key]
        missing.update(uids - set(weeks[week].values()))
    return weeks, missing


def _products(conn, weeks, start, end, now):
    names = {name for mapping in weeks.values() for name in mapping}
    if not names:
        return []
    until = end + timedelta(days=1)
    rows, dates, _ = source.read_dated_rows(conn, names, start, until, now.date(), source.MAX_RECORDS, display=False)
    unique = {}
    for row in rows:  
        created = datetime.fromtimestamp(int(row["create_time"]), source.ZONE)
        key = source.sku_key(row["sku"])
        opened = dates.get(key) or created.date()
        if created > now or not start <= opened < until or key in unique:
            continue
        owner = str(row["product_developer"] or "").strip().casefold()
        if owner in weeks[_monday(opened)]:
            unique[key] = {"sku": row["sku"], "source_id": row["id"]}
    return list(unique.values())


def product_progress(db, access, scope, start, end):
    analytics.validate_range(start, end)
    now = service.now().replace(tzinfo=source.ZONE)
    response = {"start": start.isoformat(), "end": end.isoformat(), "as_of": now.isoformat(timespec="seconds"),
                "source_status": "available", "source_message": "按开品日期筛选，展示查询时的最新进度。", "counts": None}
    try:
        try:
            weeks, missing = _week_names(db, access, scope, start, end, now.date())
        finally:
            db.rollback()
        if not any(weeks.values()):
            if missing:
                return {**response, "source_status": "unmatched", "source_message": "开品人员归属待核实。"}
            return {**response, "source_status": "empty", "source_message": "所选期间没有可见的开品人员。",
                    "counts": {"opened": 0, "purchased": 0, "submitted": 0, "in_progress": 0}}
        with get_db_engine().connect() as conn:
            if conn.dialect.name == "mysql":
                conn.execute(text("SET TRANSACTION READ ONLY"))
            products = _products(conn, weeks, start, end, now)
            counts = load_product_progress_counts(conn, products, now.replace(tzinfo=None))
    except (SQLAlchemyError, ValueError, TypeError, OverflowError, RuntimeError) as exc:
        log.warning("opening product progress source unavailable: %s", type(exc).__name__)
        limited = isinstance(exc, ValueError) and any(token in str(exc) for token in ("too large", "上限", "超过"))
        return {**response, "source_status": "unavailable",
                "source_message": "所选期间数据超过核对上限，请缩短日期范围。" if limited
                else "开品、采购或作图来源暂未完整读取，请稍后重试。"}
    notes = []
    if missing:
        notes.append(f"有 {len(missing)} 人的开品归属待核实，仅统计已匹配人员")
    if counts["submitted"] is None:
        notes.append("部分作图状态待核实，已开品和有效采购数量可查看")
    if notes:
        response.update(source_status="partial", source_message="。".join(notes) + "。")
    return {**response, "counts": counts}
