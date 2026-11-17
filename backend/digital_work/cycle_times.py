"""按交接事件累计自然耗时；缺失区间保留未知，不按更新时间补造。"""
from datetime import datetime
from digital_work.flow import task_state

PHASES = {"intake": "提交至分配", "preparation": "分配至开工 / 返工准备", "development": "开发至交付", "feedback": "交付至反馈", "supplement": "需求补充"}
STAGES = {"待受理分配": "intake", "待分配": "intake", "待完善交接": "intake", "待开始开发": "preparation", "待返工": "preparation", "开发中": "development", "待需求人反馈": "feedback", "待补充需求": "supplement"}


def calculate(row, events, now=None):
    now = now or datetime.now()
    events = sorted([e for e in events if e.flow_snapshot], key=lambda e: (e.created_at, e.id))
    terminal = row.status in {"done", "cancelled"}
    archived = next((e.created_at for e in events if e.flow_snapshot.get("to_stage") == "已归档"), None)
    end = (archived or row.completed_at) if terminal else now
    seconds = {key: 0.0 for key in PHASES}
    cursor = row.created_at
    stage = None
    phase_start = None
    unknown = 0.0
    self_accepted = any(
        event.flow_snapshot.get("action") == "需求人反馈：本人验收通过"
        for event in events
    )
    if events and events[0].flow_snapshot.get("action") == "运营提交":
        stage = events[0].flow_snapshot.get("to_stage")
        phase_start = cursor
    if end is None or end < cursor:
        return {"seconds": seconds, "total_seconds": None, "unknown_seconds": None, "complete": False,
                "self_accepted": self_accepted,
                "current_phase": None, "current_seconds": None, "as_of": now}
    for event in events:
        if event.created_at < cursor or event.created_at > end:
            continue
        snapshot = event.flow_snapshot
        
        consistent = stage == snapshot.get("from_stage") or snapshot.get("action") == "运营提交"
        duration = (event.created_at - cursor).total_seconds()
        key = STAGES.get(stage) if consistent else None
        if key:
            seconds[key] += duration
        elif stage != "已归档":
            unknown += duration
        next_stage = snapshot.get("to_stage")
        if STAGES.get(next_stage) != STAGES.get(stage) or not consistent:
            phase_start = event.created_at
        stage, cursor = next_stage, event.created_at
    current = task_state(row)[1]
    key = STAGES.get(stage) if stage == current else None
    tail = (end - cursor).total_seconds()
    if key:
        seconds[key] += tail
    elif tail > 0 and stage != "已归档":
        unknown += tail
    total = (end - row.created_at).total_seconds()
    complete = unknown < 0.001 and bool(events) and events[0].flow_snapshot.get("action") == "运营提交"
    return {"seconds": seconds, "total_seconds": total, "unknown_seconds": unknown, "complete": complete,
            "self_accepted": self_accepted,
            "current_phase": key if not terminal else None,
            "current_seconds": (end - phase_start).total_seconds() if key and phase_start and not terminal else None,
            "as_of": end}
