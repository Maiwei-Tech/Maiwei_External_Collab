"""Shared read-only current task state for lists, reports and reminders."""
from datetime import date, datetime, time

from restock_chain.calc import chain_near

from .supply_decisions import decision_status
from .supply_tracking import derive_status, in_execution, deadline, OPEN_PURCHASE, OPEN_SHIP, PURCHASE_SYNC_STAGE

BLOCKS = {
    "due_today": "今日截止待处理",
    "operator_overdue": "运营处理逾期", "purchase_overdue": "采购下单逾期",
    "approval_overdue": "发货审批逾期", "purchase_arrival": "采购到货待核实",
    "shipment_arrival": "FBA到货待核实", "review": "运营待复核", "verify": "执行结果待核实",
    "chain_deadline_near": "临近最晚下单日",
}


def _chain_open(task, purchase_stage):
    """还没动手,且运营没有明确不采购:要采购的没下采购单(无采购 / 只有计划),要发货的没提交发货。"""
    if task.decision in ("暂缓", "不补"):
        return False
    if task.chain_kind == "ship":
        return not task.ship_stage
    if task.decision in ("确认", "改量") and sum(((task.decision_json or {}).get("buy") or {}).values()) <= 0:
        return False
    return purchase_stage in (None, "待采购下单")


def projection(task, now, workday, *, purchase=None):
    purchase_stage, purchase_due = purchase if purchase is not None else (task.purchase_stage, task.purchase_due_at)
    purchase_view = dict(purchaseStage=purchase_stage, purchaseDueAt=purchase_due.isoformat() if purchase_due else None)
    if task.closed_at:
        return dict(status=task.status, responsibility=task.responsibility, dueAt=None,
                    block=None, blockLabel="暂无上述卡点", blockers=[], overdue=False, **purchase_view)
    status, responsibility = derive_status(category=task.category, owner_known=task.owner_user_id is not None,
        decision=task.decision, due_at=task.due_at, purchase_stage=purchase_stage,
        purchase_due=purchase_due, ship_stage=task.ship_stage, ship_due=task.ship_due_at, now=now)
    info = task.decision_json or {}
    candidates = []
    def add(stage, responsibility, due=None, late=False):
        key = {"运营": "operator_overdue", "采购": "purchase_overdue", "审批": "approval_overdue"}.get(responsibility)
        if not key:
            if stage in ("采购结果待核", "发货待核实", "采购进度待同步"):
                key = "verify"
            elif late and stage in ("物流在途", "采购在途"):
                key = "shipment_arrival" if stage == "物流在途" else "purchase_arrival"
            elif stage == "待复核":
                key = "review"
            elif due and due.date() == now.date() and stage in ("待运营确认", "系统判断不补", "待提采购计划", "待提交发货"):
                key = "due_today"
        candidates.append(dict(status=stage, responsibility=responsibility,
            dueAt=due.isoformat() if due else None, key=key, label=BLOCKS.get(key),
            overdue=responsibility in ("运营", "采购", "审批")))

    if task.purchase_stage == "采购结果待核" and (task.category == "系统问题" or not task.owner_user_id):
        add("采购结果待核", "系统")  
    if task.category != "系统问题" and task.owner_user_id:
        
        if task.ship_stage in OPEN_SHIP:
            stage, resp = derive_status(category="要本地发", owner_known=True, decision=None, due_at=None,
                purchase_stage=None, purchase_due=None, ship_stage=task.ship_stage,
                ship_due=task.ship_due_at, now=now)
            add(stage, resp, task.ship_due_at if stage == "发货审批中" else None,
                (task.ship_json or {}).get("late"))
        if purchase_stage in OPEN_PURCHASE:
            stage, resp = derive_status(category="要采购", owner_known=True, decision=None, due_at=None,
                purchase_stage=purchase_stage, purchase_due=purchase_due,
                ship_stage=None, ship_due=None, now=now)
            add(stage, resp, purchase_due if stage == "待采购下单" else None,
                (task.purchase_json or {}).get("late"))
        if task.decision in ("确认", "改量") and info.get("decidedAt"):
            pending = [(group, stage, days) for group, stage, days in
                (("buy", "待提采购计划", 1), ("local", "待提交发货", 2))
                if sum((info.get(group) or {}).values()) > 0 and
                not (purchase_stage if group == "buy" else task.ship_stage)]
            if info.get("reviewExpired") and pending:
                add("待复核", "进行中")
            elif not info.get("reviewExpired"):
                for group, stage, days in pending:
                    start = info.get("localDecidedAt") if group == "local" else None
                    due = deadline(datetime.fromisoformat(start or info["decidedAt"]), days, workday)
                    add(stage, "运营" if now > due else "进行中", due)
        elif not in_execution(purchase_stage, task.ship_stage):
            current = decision_status(task, now, workday)
            if current:
                status, responsibility = current
            due = task.due_at
            if status == "待复核":
                due = datetime.combine(date.fromisoformat(info["reviewDate"]), time(18)) if info.get("reviewDate") else None
            elif status not in ("待运营确认", "运营逾期", "系统判断不补"):
                due = None
            add(status, responsibility, due)
    if not candidates:
        add(status, responsibility)
    
    
    if (task.chain_deadline and task.chain_kind in ("order", "ship") and task.category != "系统问题"
            and task.owner_user_id and _chain_open(task, purchase_stage)
            and chain_near(task.chain_deadline, now.date(), workday)):
        first = candidates[0]
        candidates.append(dict(status=first["status"], responsibility=first["responsibility"],
                               dueAt=first["dueAt"], key="chain_deadline_near",
                               label=BLOCKS["chain_deadline_near"], overdue=False))
    
    
    
    ranked = sorted((c for c in candidates if c["key"]), key=lambda c:
        (c["key"] == "chain_deadline_near", not c["overdue"], 0 if c["key"] == "verify" else 1,
         c["dueAt"] or "9999", list(BLOCKS).index(c["key"])))
    blockers, seen = [], set()
    for candidate in ranked:
        if candidate["key"] not in seen:
            blockers.append(candidate)
            seen.add(candidate["key"])
    primary = ranked[0] if ranked else candidates[0]
    return dict(status=primary["status"], responsibility=primary["responsibility"], dueAt=primary["dueAt"],
                block=primary["key"], blockLabel="；".join(c["label"] for c in blockers) or "暂无上述卡点",
                blockers=blockers, overdue=any(c["overdue"] for c in candidates), **purchase_view)


def completed_purchase_views(db, tasks):
    """Normalize stale pending stages from saved evidence, without writing or querying ERP.

    An unresolved/new submission must not be hidden by an older completed plan.
    """
    from .supply_tracking_models import RestockTrackLink
    from .purchase_action_models import PurchaseAction
    candidates = {}
    for task in tasks:
        evidence = task.purchase_json or {}
        plans = evidence.get("plans") or []
        if (not task.closed_at and task.purchase_stage == "待采购下单" and plans and
                not evidence.get("orders") and all(
                    p.get("status_code") == -2 if "status_code" in p else p.get("status") == "已完成"
                    for p in plans) and all(p.get("plan_sn") for p in plans)):
            candidates[task.id] = {p["plan_sn"] for p in plans}
    if not candidates:
        return {}
    links = db.query(RestockTrackLink).filter(RestockTrackLink.task_id.in_(candidates),
        RestockTrackLink.doc_type == "purchase_action").all()
    actions = {a.id: a for a in db.query(PurchaseAction).filter(
        PurchaseAction.id.in_({link.doc_key for link in links})).all()} if links else {}
    blocked = set()
    for link in links:
        action = actions.get(link.doc_key)
        if action and action.status in ("failed", "superseded"):
            continue
        refs = set((action.result or {}).get("plan_sns") or []) if action else set()
        if not action or action.status != "success" or not refs or not refs <= candidates[link.task_id]:
            blocked.add(link.task_id)
    return {task_id: (PURCHASE_SYNC_STAGE, None) for task_id in candidates if task_id not in blocked}


def block_keys(state):
    return {b["key"] for b in state["blockers"]}


def task_work_view(task, state):
    """Actionable work wins over waiting, including independent execution branches."""
    if task.closed_at:
        return ""
    if state["blockers"] or state["status"] in (
        "待运营确认", "运营逾期", "系统判断不补", "待复核", "待提采购计划", "待提交发货"
    ):
        return "action"
    if task.decision in ("确认", "改量") and not (task.decision_json or {}).get("reviewExpired"):
        info = task.decision_json or {}
        if ((sum((info.get("buy") or {}).values()) > 0 and not state["purchaseStage"]) or
                (sum((info.get("local") or {}).values()) > 0 and not task.ship_stage)):
            return "action"
    if state["status"] in ("采购在途", "物流在途"):
        return "arrival"
    return ""


def state_for_block(state, key):
    """A filtered row/export must show that branch's deadline, not another one."""
    if not key:
        return state
    block = next(b for b in state["blockers"] if b["key"] == key)
    return {**state, **{k: block[k] for k in ("status", "responsibility", "dueAt", "overdue")},
            "block": key, "blockLabel": block["label"], "blockers": [block]}


def states_for(db, tasks, now=None):
    from .supply_jobs import now_cn, _workday_fn
    now = now or now_cn()
    calendar = None
    def workday(day):
        nonlocal calendar
        if calendar is None:
            calendar = _workday_fn(db, min((t.opened_at.date() for t in tasks), default=now.date()))
        return calendar(day)
    purchases = completed_purchase_views(db, tasks)
    return {t.id: projection(t, now, workday, purchase=purchases.get(t.id)) for t in tasks}
