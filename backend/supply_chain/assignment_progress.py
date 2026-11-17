"""Weekly assigned-SKU cohorts, followed through their current outcome."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from auth.models import User
from supply_chain.models import Event, Task

KEYS = ("assigned", "approved", "cancelled", "in_progress", "rejected", "failed", "direct", "other")
ACTIVE = {"pending_assignment", "assigned", "sourcing", "returned", "needs_info", "pending_review"}


def _totals(rows):
    result = dict.fromkeys(KEYS, 0)
    result["assigned"] = len(rows)
    for row in rows:
        result[row["outcome"]] += 1
    return result


def collect(db, week_start: date, *, assignee_id=None, now=None):
    now = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    if now.tzinfo is not None:
        now = now.astimezone(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    today = now.date()
    if week_start.weekday() != 0:
        raise HTTPException(422, "请选择周一作为统计周起点")
    if week_start > today:
        raise HTTPException(422, "不能查看尚未开始的统计周")
    week_end = week_start + timedelta(days=6)
    start = datetime.combine(week_start, time.min)
    end = start + timedelta(days=7)
    records = (db.query(Event, Task).join(Task, Event.task_id == Task.id)
               .filter(Event.action == "assign", Event.created_at >= start,
                       Event.created_at < end, Event.created_at <= now)
               .order_by(Event.created_at, Event.id).all())
    names = {uid: full_name or username for uid, full_name, username
             in db.query(User.id, User.full_name, User.username)}

    def person_name(uid):
        return names.get(uid, f"历史采购#{uid}" if uid is not None else "分配归属待核实")

    
    
    seen, tasks = set(), []
    for event, task in records:
        if task.id in seen:
            continue
        seen.add(task.id)
        uid = (event.snapshot or {}).get("assignee_id")
        uid = uid if type(uid) is int and uid > 0 else None
        if task.workflow_version == 3:
            outcome = "direct"  
        elif task.status in {"approved", "cancelled", "rejected", "failed"}:
            outcome = task.status
        else:
            outcome = "in_progress" if task.status in ACTIVE else "other"
        tasks.append({"task_id": task.id, "sku": task.sku, "product_name": task.product_name,
                      "assigned_at": event.created_at.isoformat(),
                      "assigned_date": event.created_at.date().isoformat(),
                      "user_id": uid, "name": person_name(uid),
                      "current_assignee_name": person_name(task.assignee_id),
                      "status": task.status, "workflow_version": task.workflow_version,
                      "outcome": outcome})
    people = [{"user_id": uid, "name": person_name(uid),
               **_totals([row for row in tasks if row["user_id"] == uid])}
              for uid in {row["user_id"] for row in tasks}]
    people.sort(key=lambda row: (-row["assigned"], row["name"]))
    if assignee_id is not None:
        tasks = [row for row in tasks if row["user_id"] == assignee_id]
    days = []
    day = week_start
    while day <= min(week_end, today):
        days.append({"date": day.isoformat(),
                     **_totals([row for row in tasks if row["assigned_date"] == day.isoformat()])})
        day += timedelta(days=1)
    return {"week_start": week_start.isoformat(), "week_end": week_end.isoformat(),
            "as_of": now.isoformat() + "+08:00", "assignee_id": assignee_id,
            "totals": _totals(tasks), "daily": days, "people": people, "tasks": tasks,
            "basis": "按周内首次分配记录去重，结果为当前状态；不是本周发生的审核或取消数量"}
