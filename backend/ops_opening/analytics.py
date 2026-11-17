"""Read-only date-range observations with company-calendar daily averages."""
from collections import defaultdict
from datetime import date, datetime, timedelta
import logging

from fastapi import HTTPException
from sqlalchemy.exc import SQLAlchemyError

from company_calendar.models import CompanyCalendarDay
from company_calendar.rules import is_workday
from ops_opening import service, source

log = logging.getLogger(__name__)
MAX_DAYS = 93


def validate_range(start, end):
    if start > end:
        raise HTTPException(422, "开始日期不能晚于结束日期")
    if (end - start).days >= MAX_DAYS:
        raise HTTPException(422, "单次最多查询 93 天")
    if end > service.now().date():
        raise HTTPException(422, "不能查询未来日期")


def _calendar(db, start, end):
    try:
        rows = db.query(CompanyCalendarDay).filter(
            CompanyCalendarDay.day >= start, CompanyCalendarDay.day <= end).all()
        overrides = {row.day: row.day_type for row in rows}
        return overrides
    except SQLAlchemyError:
        db.rollback()
        log.warning("opening analytics calendar unavailable", exc_info=False)
        return None


def _sum_known(values):
    known = [value for value in values if value is not None]
    return sum(known) if known else None


def _metrics(target, count, comparison_count, calendar_available, workday_count):
    comparable = calendar_available and target is not None and comparison_count is not None
    return {"base_target_total": target, "source_total": count,
            "comparison_source_total": comparison_count,
            "gap": comparison_count - target if comparable else None,
            "achievement_rate": round(comparison_count / target * 100, 2) if comparable and target else None,
            "daily_average": round(count / workday_count, 2)
            if count is not None and workday_count else None}


def _source_status(statuses):
    if "unavailable" in statuses:
        return "unavailable"
    return "unmatched" if "unmatched" in statuses else "records_only"


def _collect(db, access, start, end, scope, employee_id, team_name):
    validate_range(start, end)
    allowed_ids = access.allowed_ids if scope == "team" else access.allowed_ids & {access.user_id}
    if employee_id is not None and employee_id not in allowed_ids:
        raise HTTPException(404, "员工不在可见范围")
    monday = start - timedelta(days=start.weekday())
    weeks, candidates, options = [], [], {}
    while monday <= end:
        people, items = service.progress_roster(db, access, monday, employee_ids=allowed_ids)
        people = {uid: person for uid, person in people.items() if uid in allowed_ids}
        evidence = source.load_source_records(db, set(people), monday, effective_start=start, effective_end=end)
        for uid, person in people.items():
            option = options.setdefault(uid, {"id": uid, "name": person["name"], "teams": set()})
            option["teams"].add(person["team_name"])
        weeks.append({"start": monday, "people": people, "items": items, "source": evidence})
        candidates.extend(p for p in evidence["products"] if p["employee_id"] in people)
        monday += timedelta(days=7)

    
    
    candidates = [p for p in candidates if start.isoformat() <= p["work_date"] <= end.isoformat()]
    candidates.sort(key=lambda p: (datetime.fromisoformat(p["created_at"]), int(p["source_id"])))
    unique = {}
    for product in candidates:
        unique.setdefault(source.sku_key(product["sku"]), product)
    products = list(unique.values())
    for week in weeks:
        week["selected"] = {uid: person for uid, person in week["people"].items()
                            if (employee_id is None or uid == employee_id)
                            and (team_name is None or person["team_name"] == team_name)}
    if employee_id is not None and employee_id not in options:
        raise HTTPException(404, "员工不在所选期间开品名单")
    by_week = {week["start"]: week for week in weeks}
    selected_products = []
    for product in products:
        day = date.fromisoformat(product["work_date"])
        week = by_week[day - timedelta(days=day.weekday())]
        if product["employee_id"] in week["selected"]:
            selected_products.append(product)
    return weeks, selected_products, options


def build_analytics(db, access, start, end, *, scope="mine", employee_id=None,
                    team_name=None, include_products=False):
    weeks, products, options = _collect(db, access, start, end, scope, employee_id, team_name)
    overrides = _calendar(db, start, end)
    dates = [start + timedelta(days=n) for n in range((end - start).days + 1)]
    working = {day: is_workday(day, overrides) if overrides is not None else None for day in dates}
    workday_count = sum(working.values()) if overrides is not None else None
    counts = defaultdict(int)
    for product in products:
        counts[(product["employee_id"], product["work_date"])] += 1
    people, team_cells, day_cells = {}, defaultdict(list), defaultdict(list)
    source_unavailable = any(week["people"] and week["source"]["status"] == "unavailable" for week in weeks)
    queried_at = []
    for week in weeks:
        evidence = week["source"]
        queried_at.append(evidence["queried_at"])
        by_key = {(item.employee_id, item.work_date): item for item in week["items"]}
        week_days = [day for day in dates if week["start"] <= day <= week["start"] + timedelta(days=6)]
        for uid, person in week["selected"].items():
            row = people.setdefault(uid, {"id": uid, "name": person["name"], "teams": set(), "cells": []})
            row["teams"].add(person["team_name"])
            status = ("unavailable" if source_unavailable else
                      "unmatched" if uid in evidence["unmatched_employee_ids"] else "records_only")
            for day in week_days:
                item = by_key.get((uid, day))
                cell = {"target": item.target_count if item else None,
                        "count": counts[(uid, day.isoformat())] if status == "records_only" else None,
                        "source_status": status, "working": working[day], "id": uid}
                row["cells"].append(cell)
                team_cells[person["team_name"]].append(cell)
                day_cells[day].append(cell)
    
    latest_sync = [p["synced_at"] for p in products if p.get("synced_at")]

    def aggregate(cells):
        target = _sum_known(c["target"] for c in cells)
        count = None if any(c["count"] is None for c in cells) else sum(c["count"] for c in cells)
        
        
        assigned_ids = {c["id"] for c in cells if c["target"] is not None}
        compared = [c for c in cells if c["id"] in assigned_ids]
        comparison_count = (None if not compared or any(c["count"] is None for c in compared)
                            else sum(c["count"] for c in compared))
        complete = (overrides is not None and target is not None
                    and all(c["target"] is not None for c in cells if c["working"]))
        return _metrics(target, count, comparison_count, overrides is not None, workday_count), complete

    rows = []
    for person in people.values():
        metrics, complete = aggregate(person["cells"])
        target_status = ("unassigned" if metrics["base_target_total"] is None else
                         "unknown" if overrides is None else "assigned" if complete else "partial")
        rows.append({"id": person["id"], "name": person["name"],
                     "team_name": " / ".join(sorted(person["teams"])), **metrics,
                     "target_status": target_status,
                     "source_status": _source_status([c["source_status"] for c in person["cells"]])})
    rows.sort(key=lambda row: (row["team_name"], row["name"], row["id"]))
    all_cells = [cell for person in people.values() for cell in person["cells"]]
    metrics, _ = aggregate(all_cells)
    gaps = [row["gap"] for row in rows if row["base_target_total"] is not None]
    known_gaps = bool(gaps) and all(gap is not None for gap in gaps)
    summary = {"people_count": len(rows), **metrics,
               "unassigned_count": sum(row["target_status"] == "unassigned" for row in rows),
               "partial_assignment_count": sum(row["target_status"] == "partial" for row in rows),
               "unmatched_count": sum(row["source_status"] == "unmatched" for row in rows),
               "shortfall_people": sum(gap < 0 for gap in gaps) if known_gaps else None,
               "shortfall_total": sum(max(-gap, 0) for gap in gaps) if known_gaps else None}
    teams = []
    for name, cells in sorted(team_cells.items()):
        values, _ = aggregate(cells)
        teams.append({"team_name": name, **values})
    days = [{"work_date": day.isoformat(), "is_workday": working[day],
             "day_type": overrides.get(day, "workday" if working[day] else "rest") if overrides is not None else None,
             "target_count": _sum_known(c["target"] for c in day_cells[day]),
             "source_count": None if any(c["count"] is None for c in day_cells[day])
             else sum(c["count"] for c in day_cells[day])} for day in dates]
    source_status = "unavailable" if source_unavailable else "records_only"
    evidence = {"status": source_status,
                "message": "产品源暂不可用，不能据此判定零完成" if source_status == "unavailable" else
                "按唯一姓名/别名或已核实身份映射匹配的领星铺货 SKU，仅作源记录核对，非审核通过或绩效结论",
                "queried_at": max(queried_at), "latest_record_sync_at": max(latest_sync) if latest_sync else None,
                "sync_status": "unverified"}
    if include_products:
        
        if any(row["source_status"] != "records_only" for row in rows):
            evidence.update(status="unavailable", message="所选员工源记录待核实，暂不能提供完整产品明细")
            products = []
        return {"items": products, "source": evidence}
    return {"start": start.isoformat(), "end": end.isoformat(), "workday_count": workday_count,
            "calendar_status": "available" if overrides is not None else "unavailable",
            "target_basis": "base_plan_only", "summary": summary, "days": days, "rows": rows,
            "teams": teams,
            "employees": [{"id": person["id"], "name": person["name"],
                           "team_names": sorted(person["teams"]),
                           "team_name": " / ".join(sorted(person["teams"]))} for person in options.values()],
            "team_options": sorted({team for person in options.values() for team in person["teams"]}),
            "source": evidence}
