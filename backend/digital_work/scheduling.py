"""人员排期只记录明确填写的数据，不按进度百分比折算剩余工时。"""
from datetime import date, datetime, timedelta
from decimal import Decimal
from fastapi import HTTPException
from company_calendar.rules import is_workday
from digital_work.models import DevelopmentSchedule


def next_workday(day: date, overrides=None) -> date:
    while not is_workday(day, overrides):
        day += timedelta(days=1)
    return day


def build_capacity_plan(items, start_date: date, daily_hours: float, overrides=None):
    """按公司日历连续排期，同一天剩余容量继续给下一项。"""
    capacity = Decimal(str(daily_hours))
    cursor = next_workday(start_date, overrides)
    available = capacity
    result = []
    for item in items:
        remaining = Decimal(str(item.remaining_hours))
        if remaining == 0:
            result.append({
                "demand_id": item.demand_id,
                "start_date": None,
                "end_date": None,
                "remaining_hours": 0.0,
            })
            continue
        item_start = cursor
        while remaining > available:
            remaining -= available
            cursor = next_workday(cursor + timedelta(days=1), overrides)
            available = capacity
        item_end = cursor
        available -= remaining
        result.append({
            "demand_id": item.demand_id,
            "start_date": item_start,
            "end_date": item_end,
            "remaining_hours": float(item.remaining_hours),
        })
        if available == 0:
            cursor = next_workday(cursor + timedelta(days=1), overrides)
            available = capacity
    return result


def save_schedule(row, plan, user, db):
    record = db.query(DevelopmentSchedule).filter_by(demand_id=row.id, user_id=plan.user_id).first()
    if record is None:
        record = DevelopmentSchedule(demand_id=row.id, user_id=plan.user_id)
        db.add(record)
    old = f"{record.start_date or '未排期'} ～ {record.end_date or '未排期'} / 剩余 {record.remaining_hours if record.remaining_hours is not None else '待核实'} 小时"
    values = plan.model_dump(exclude={"version"})
    
    values["confirmed"] = int(values["confirmed"])
    for key, value in values.items():
        setattr(record, key, value)
    record.updated_by, record.updated_at = user.id, datetime.now()
    return (f"人员 {plan.user_id} 排期：{old} → {plan.start_date or '未排期'} ～ {plan.end_date or '未排期'}"
            f" / 剩余 {plan.remaining_hours if plan.remaining_hours is not None else '待核实'} 小时"
            f" / {'已与开发人核实' if plan.confirmed else '待核实'} / 业务期望 {plan.expected_date or '未填写'}"
            f" / {plan.note}")


def save_assignment_schedules(row, plans, members, user, db):
    ids = [p.user_id for p in plans]
    if len(ids) != len(set(ids)) or set(ids) != set(members):
        raise HTTPException(422, "排期人员须与本次分工人员一致且不可重复")
    return "\n".join(save_schedule(row, p, user, db) for p in plans)
