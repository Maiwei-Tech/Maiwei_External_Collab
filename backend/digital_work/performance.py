"""月度工作事实汇总；不生成评分，不写回工时或历史节点。"""
from datetime import datetime, time

from sqlalchemy import or_

from auth.models import User
from digital_work.models import Demand, Entry


def monthly_report(db, start, end, allowed_ids, include_trials=False):
    start_at, end_at = datetime.combine(start, time.min), datetime.combine(end, time.min)
    people = {u.id: u for u in db.query(User).all()}

    def allowed(uid):
        return allowed_ids is None or uid in allowed_ids

    def person_name(uid):
        person = people.get(uid)
        return (person.full_name or person.username) if person else "待确认人员"

    def in_month(value):
        return bool(value and start_at <= value < end_at)

    def department(uid):
        person = people.get(uid)
        depts = person.departments if person else []
        if len(depts) == 1:
            return str(depts[0].id), depts[0].name
        return ("multiple", "多部门待确认") if len(depts) > 1 else ("unknown", "部门未确认")

    times = db.query(Entry).filter(Entry.kind == "time", Entry.work_date >= start, Entry.work_date < end)
    if allowed_ids is not None:
        times = times.filter(Entry.author_id.in_(allowed_ids))
    time_rows = times.order_by(Entry.work_date, Entry.id).all()
    
    events = db.query(Entry).filter(Entry.kind == "audit", Entry.created_at >= start_at, Entry.created_at < end_at).all()
    event_ids = [e.demand_id for e in events if e.flow_snapshot]
    query = db.query(Demand).filter(or_(
        *[column.between(start_at, end_at) for column in
          (Demand.created_at, Demand.assigned_at, Demand.started_at, Demand.delivered_at, Demand.completed_at)],
        Demand.id.in_([e.demand_id for e in time_rows] + event_ids),
    ))
    if not include_trials:
        query = query.filter(~Demand.title.startswith("【流程测试】"), ~Demand.title.startswith("【流程试运行】"))
    demands = {r.id: r for r in query.all()}
    tasks = {}

    def task(uid, row):
        key = (uid, row.id)
        if key not in tasks:
            tasks[key] = {"developer_id": uid, "developer_name": person_name(uid), "id": row.id,
                          "title": row.title, "status": row.status, "progress": row.progress,
                          "requester_name": person_name(row.requester_id), "department": department(row.requester_id)[1],
                          "assigned": False, "started": False, "delivered": False, "completed": False,
                          "minutes": 0, "time_entries": 0}
        return tasks[key]

    
    all_events = db.query(Entry).filter(Entry.kind == "audit", Entry.demand_id.in_(demands)).all() if demands else []
    recorded = set()
    actions = {"负责人分配": "assigned", "开始开发": "started", "开发完成，提交反馈": "delivered",
               "需求人反馈：验收通过": "completed", "需求人反馈：本人验收通过": "completed"}
    for entry in all_events:
        snapshot = entry.flow_snapshot or {}
        field = actions.get(snapshot.get("action"))
        if not field:
            continue
        recorded.add((entry.demand_id, field))
        if not in_month(entry.created_at):
            continue
        row = demands[entry.demand_id]
        if field in {"started", "delivered"}:
            uid = entry.author_id
        elif field == "assigned":
            
            uid = snapshot.get("owner_id") or (snapshot.get("to_handler_id")
                  if snapshot.get("to_stage") in {"待开始开发", "开发中", "待返工"} else row.owner_id)
        else:
            uid = row.owner_id  
        if uid and allowed(uid):
            task(uid, row)[field] = True

    for row in demands.values():
        if row.owner_id and allowed(row.owner_id):
            for field, value in (("assigned", row.assigned_at), ("started", row.started_at),
                                 ("delivered", row.delivered_at), ("completed", row.completed_at)):
                if (row.id, field) not in recorded and in_month(value):
                    task(row.owner_id, row)[field] = True
    time_details = []
    for entry in time_rows:
        row = demands.get(entry.demand_id)
        if not row:
            continue
        item = task(entry.author_id, row)
        item["minutes"] += entry.minutes or 0
        item["time_entries"] += 1
        time_details.append({"id": entry.id, "demand_id": row.id, "title": row.title,
                             "developer_id": entry.author_id, "developer_name": person_name(entry.author_id),
                             "work_date": entry.work_date, "minutes": entry.minutes, "content": entry.content})

    developers = {}
    for item in tasks.values():
        uid = item["developer_id"]
        group = developers.setdefault(uid, {"id": uid, "name": item["developer_name"], "tasks": 0,
            "assigned": 0, "started": 0, "delivered": 0, "completed": 0, "minutes": 0, "time_entries": 0, "unlogged": 0})
        group["tasks"] += 1
        group["unlogged"] += int(item["time_entries"] == 0)
        for field in ("assigned", "started", "delivered", "completed", "minutes", "time_entries"):
            group[field] += int(item[field])

    departments, department_tasks = {}, []
    for row in demands.values():
        if not allowed(row.requester_id):
            continue
        submitted, accepted = in_month(row.created_at), in_month(row.completed_at)
        if not (submitted or accepted):
            continue
        dept_id, dept_name = department(row.requester_id)
        group = departments.setdefault(dept_id, {"id": dept_id, "name": dept_name, "submitted": 0,
            "done": 0, "cancelled": 0, "pending": 0, "accepted": 0, "completion_rate": None})
        group["accepted"] += int(accepted)
        if submitted:
            group["submitted"] += 1
            group["done" if row.status == "done" else "cancelled" if row.status == "cancelled" else "pending"] += 1
        department_tasks.append({"id": row.id, "title": row.title, "department_id": dept_id,
            "department": dept_name, "requester_name": person_name(row.requester_id),
            "owner_name": person_name(row.owner_id) if row.owner_id else "待分配",
            "status": row.status, "created_at": row.created_at, "completed_at": row.completed_at,
            "submitted": submitted, "accepted": accepted})
    for group in departments.values():
        denominator = group["submitted"] - group["cancelled"]
        group["completion_rate"] = round(group["done"] / denominator * 100, 1) if denominator else None
    return {"developers": sorted(developers.values(), key=lambda x: (-x["minutes"], -x["tasks"], x["id"])),
            "tasks": sorted(tasks.values(), key=lambda x: (x["developer_id"], -x["id"])),
            "time_records": time_details,
            "departments": sorted(departments.values(), key=lambda x: (-x["submitted"], x["id"])),
            "department_tasks": sorted(department_tasks, key=lambda x: -x["id"])}
