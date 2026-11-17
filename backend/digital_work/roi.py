"""投入产出只读聚合；节省按需求人自报的原耗时×频次折算，投入只认已登记工时。

口径（改动前先想清楚会不会把账做漂亮）：
- 节省只算已验收(done)且填了原流程单次耗时(baseline_hours>0)的需求，
  从 completed_at 起按 cycle 折算经过的周期数；once 只计一次，不随时间累计。
- 投入 = Entry(kind=time) 实际登记分钟数。没登记的按 0 计并打 unlogged 标记，
  不拿预计工时(estimated_hours)冒充实际投入。
- baseline=0 的完成需求进「无法估算」桶，不进节省合计——宁可少报不虚报。
- 已取消需求的投入是沉没成本，单列。
"""
from datetime import datetime

from sqlalchemy import func

from auth.models import User
from digital_work.models import Demand, Entry

TRIAL_PREFIXES = ("【流程测试】", "【流程试运行】")
DAYS_PER_MONTH = 30.44


def _now():
    return datetime.now()


def accrued_saved_hours(row, now):
    """完成至今累计节省小时；无法估算返回 None。"""
    baseline = float(row.baseline_hours or 0)
    if baseline <= 0:
        return None
    per_cycle = baseline * float(row.frequency or 1)
    if row.cycle == "once":
        return per_cycle
    if not row.completed_at:
        return None
    elapsed_days = max((now - row.completed_at).total_seconds() / 86400, 0)
    periods = {"daily": elapsed_days,
               "weekly": elapsed_days / 7,
               "monthly": elapsed_days / DAYS_PER_MONTH}.get(row.cycle)
    if periods is None:
        return None
    return per_cycle * periods


def roi_report(db, include_trials=False):
    now = _now()
    query = db.query(Demand)
    if not include_trials:
        for prefix in TRIAL_PREFIXES:
            query = query.filter(~Demand.title.startswith(prefix))
    demands = query.all()
    minutes = dict(db.query(Entry.demand_id, func.sum(Entry.minutes))
                   .filter(Entry.kind == "time", Entry.demand_id.in_([r.id for r in demands]))
                   .group_by(Entry.demand_id).all()) if demands else {}
    names = dict(db.query(User.id, User.full_name).all())

    def base(row):
        invested = round((minutes.get(row.id) or 0) / 60, 1)
        return {"id": row.id, "title": row.title, "status": row.status,
                "cycle": row.cycle, "frequency": float(row.frequency or 1),
                "baseline_hours": float(row.baseline_hours or 0),
                "requester_name": names.get(row.requester_id, "待确认"),
                "owner_name": names.get(row.owner_id, "待分配"),
                "completed_at": row.completed_at,
                "invested_hours": invested, "unlogged": (minutes.get(row.id) or 0) == 0}

    items, unmeasured, cancelled = [], [], []
    in_progress_count, in_progress_invested = 0, 0.0
    for row in demands:
        if row.status == "done":
            saved = accrued_saved_hours(row, now)
            data = base(row)
            if saved is None:
                unmeasured.append(data)
            else:
                data.update(saved_hours=round(saved, 1),
                            net_hours=round(saved - data["invested_hours"], 1))
                items.append(data)
        elif row.status == "cancelled":
            cancelled.append(base(row))
        else:
            in_progress_count += 1
            in_progress_invested += (minutes.get(row.id) or 0) / 60
    items.sort(key=lambda x: -x["net_hours"])
    done_count = len(items) + len(unmeasured)
    kpi = {"done_count": done_count,
           "measured_count": len(items),
           "unmeasured_count": len(unmeasured),
           "unlogged_done_count": sum(r["unlogged"] for r in items + unmeasured),
           "cancelled_count": len(cancelled),
           "in_progress_count": in_progress_count,
           "saved_hours_total": round(sum(r["saved_hours"] for r in items), 1),
           "invested_hours_measured": round(sum(r["invested_hours"] for r in items), 1),
           "invested_hours_done": round(sum(r["invested_hours"] for r in items + unmeasured), 1),
           "invested_hours_cancelled": round(sum(r["invested_hours"] for r in cancelled), 1),
           "invested_hours_in_progress": round(in_progress_invested, 1)}
    kpi["net_hours_total"] = round(kpi["saved_hours_total"] - kpi["invested_hours_measured"], 1)
    return {"as_of": now, "kpi": kpi, "items": items,
            "unmeasured": unmeasured, "cancelled": cancelled}
