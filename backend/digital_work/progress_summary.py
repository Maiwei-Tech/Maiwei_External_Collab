"""Shared demand counts; no private time-entry or rating data."""
from collections import Counter
from datetime import date, timedelta

from sqlalchemy import or_
from digital_work.models import Demand, Entry


def summarize(db, owner_id, requester_id, week_end):
    query = db.query(Demand)
    if owner_id is not None:
        query = query.filter(Demand.owner_id.is_(None) if owner_id == 0 else or_(Demand.owner_id == owner_id, Demand.developers.any(user_id=owner_id)))
    if requester_id is not None:
        query = query.filter(Demand.requester_id == requester_id)
    rows = query.with_entities(Demand.id, Demand.status, Demand.delivered_at, Demand.completed_at).all()
    counts = dict(Counter(row.status for row in rows))
    monday = week_end - timedelta(days=week_end.weekday())
    weeks = [monday - timedelta(weeks=i) for i in range(12)]
    buckets = {w: {"delivered": set(), "completed": set()} for w in weeks}
    actions = {"开发完成，提交反馈": "delivered", "需求人反馈：验收通过": "completed",
               "需求人反馈：本人验收通过": "completed"}
    recorded = set()

    def add(did, kind, timestamp):
        if timestamp is None:
            return
        day = timestamp.date()
        week = day - timedelta(days=day.weekday())
        if week in buckets and day <= date.today():
            buckets[week][kind].add(did)

    
    events = db.query(Entry.demand_id, Entry.created_at, Entry.flow_snapshot).filter(
        Entry.demand_id.in_(query.with_entities(Demand.id)), Entry.kind == "audit",
        Entry.flow_snapshot.isnot(None)).all()
    for event in events:
        kind = actions.get((event.flow_snapshot or {}).get("action"))
        if kind:
            recorded.add((event.demand_id, kind))
            add(event.demand_id, kind, event.created_at)
    missing = {"delivered": 0, "completed": 0}
    for row in rows:
        for kind, timestamp in (("delivered", row.delivered_at), ("completed", row.completed_at)):
            if (row.id, kind) not in recorded:
                add(row.id, kind, timestamp)
                if timestamp is None and (row.status == "done" or (kind == "delivered" and row.status == "acceptance")):
                    missing[kind] += 1
    return {"total": len(rows), "counts": counts,
            "unfinished": sum(n for s, n in counts.items() if s not in {"done", "cancelled"}),
            "missing_dates": missing,
            "weeks": [{"start": w, "end": w + timedelta(days=6),
                       **{k: len(v) for k, v in buckets[w].items()}} for w in weeks]}
