"""Shared read-only weekly projection for the page and scheduled reports."""
from datetime import timedelta

from auth.models import User
from ops_opening import service, source


def build_progress(db, access, week_start, employee_ids=None):
    selected_ids = access.allowed_ids if employee_ids is None else access.allowed_ids.intersection(employee_ids)
    people, items = service.progress_roster(db, access, week_start, employee_ids=employee_ids)
    from listing.services.artwork_deadline import opening_adjustments
    penalty_status = "available"
    try:
        penalties = opening_adjustments(db, selected_ids, week_start)
        missing_ids = [uid for uid, count in penalties.items() if count and uid not in people]
        for person in db.query(User).filter(User.id.in_(missing_ids)).all() if missing_ids else []:
            people[person.id] = {"id": person.id, "name": person.full_name, "team_name": "逾期原归属"}
    except Exception:
        import logging
        logging.getLogger(__name__).exception("opening artwork penalty read failed")
        db.rollback()
        penalties = {}
        penalty_status = "unavailable"
    evidence = source.load_source_records(db, set(people), week_start)
    counts = {}
    for product in evidence["products"]:
        key = (product["employee_id"], product["work_date"])
        counts[key] = counts.get(key, 0) + 1
    by_key = {(i.employee_id, i.work_date.isoformat()): i for i in items}
    days = [(week_start + timedelta(days=d)).isoformat() for d in range(7)]
    rows = []
    for uid, person in people.items():
        daily = []
        for day in days:
            item = by_key.get((uid, day))
            count = None if evidence["status"] == "unavailable" or uid in evidence["unmatched_employee_ids"] else counts.get((uid, day), 0)
            daily.append({"work_date": day, "target_count": item.target_count if item else None,
                          "source_count": count, "plan_id": item.plan_id if item else None, "note": item.note if item else ""})
        targets = [d["target_count"] for d in daily if d["target_count"] is not None]
        base = sum(targets) if targets else None
        extra = penalties.get(uid, 0) if penalty_status == "available" else None
        rows.append({**person, "days": daily, "base_target_total": base, "expired_extra": extra,
                     "target_total": base + extra if base is not None and extra is not None else None,
                     "source_total": None if any(d["source_count"] is None for d in daily) else sum(d["source_count"] for d in daily)})
    return {"week_start": week_start, "days": days, "rows": rows, "penalty_status": penalty_status,
            "source": {k: v for k, v in evidence.items() if k not in {"products", "unmatched_employee_ids"}}}
