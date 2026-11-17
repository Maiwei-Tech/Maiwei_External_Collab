"""See the collaboration README for environment and data scope."""
from datetime import datetime, time, timedelta

URGENCY_ORDER = ("已断货", "紧急", "二次补货", "常规")

OPS_CATEGORIES = ("要采购", "要本地发", "系统判断不补")
DUE_TIME = time(18, 0)
REOPEN_DAYS = 7
NOT_NEEDED_DAYS = 2          
PURCHASE_ORDER_DAYS = 3      
APPROVAL_DAYS = 2            


SHIP_STAGES = {"planned": "发货审批中", "destocked": "发货审批中", "transit": "物流在途",
               "arrival_due": "物流在途", "receipt_missing": "物流在途", "received_inferred": "已到仓"}
LATE_SHIP_STAGES = ("arrival_due", "receipt_missing")
PURCHASE_SYNC_STAGE = "采购进度待同步"
OPEN_PURCHASE = ("待采购下单", "采购在途", PURCHASE_SYNC_STAGE, "采购结果待核")
OPEN_SHIP = ("发货审批中", "发货待核实", "物流在途")


def sources_of(src):
    """这个产品今天为什么要开任务：建议 / 预警 / 断货品（可以同时命中几个）。"""
    if not src:
        return []
    found = []
    if src.get("buy_total", 0) > 0 or src.get("local_total", 0) > 0:
        found.append("建议")
    if {"urgent", "second"} & set(src.get("alert_kinds") or ()):
        found.append("预警")
    if src.get("in_snapshot") and src.get("fba_available", 0) <= 0 and src.get("sales_14d", 0) > 0:
        found.append("断货品")
    return found


def classify(src):
    """建议表里没有 → 系统问题；要采购 / 要本地发；建议为 0 时先看货在不在路上。"""
    if not src.get("in_snapshot"):
        return "系统问题"
    if src.get("buy_total", 0) > 0:
        return "要采购"
    if src.get("local_total", 0) > 0:
        return "要本地发"
    if src.get("transit", 0) > 0:
        return "物流在途"
    if src.get("buying", 0) > 0:
        return "采购在途"
    return "系统判断不补"


def urgency_of(src):
    """急缓全部用数据侧给的字段判断，门户不自己算紧急线。"""
    kinds = set(src.get("alert_kinds") or ())
    if ((src.get("in_snapshot") and src.get("fba_available", 0) <= 0)
            or "urgent" in kinds or src.get("head_status") == "已断货"):
        return "已断货"
    if src.get("bridge_state") == "gap" or "紧急" in str(src.get("restock_method") or ""):
        return "紧急"
    if "second" in kinds:
        return "二次补货"
    return "常规"


def add_workdays(day, n, is_workday):
    """从 day 起数第 n 个工作日；n=0 时，day 是工作日就是 day，否则顺延到下一个工作日。"""
    current = day
    while not is_workday(current):
        current += timedelta(days=1)
    counted = 0
    while counted < n:
        current += timedelta(days=1)
        if is_workday(current):
            counted += 1
    return current


def deadline(start, days, is_workday):
    """start 之后第 days 个工作日的 18:00；18:00 以后才下发的从第二天算。"""
    day = start.date() if start.time() < DUE_TIME else start.date() + timedelta(days=1)
    return datetime.combine(add_workdays(day, days, is_workday), DUE_TIME)


def operator_due(start, category, urgency, initial, is_workday):
    """运营处理期限。首日存量：已断货、紧急 2 个工作日，其余 5 个工作日。"""
    if category not in OPS_CATEGORIES:
        return None
    if category == "系统判断不补":
        days = 5 if initial else 2          
    elif initial:
        days = 2 if urgency in ("已断货", "紧急") else 5
    else:
        days = {"已断货": 0, "紧急": 0, "二次补货": 1}.get(urgency, 2)
    return deadline(start, days, is_workday)


def purchase_progress(purchase, today, is_workday):
    """采购部分 → (阶段, 采购下单期限, 是否到货延迟)。只认任务下发后新建的采购计划。"""
    plans = purchase.get("plans") or []
    orders = purchase.get("orders") or []
    if orders:
        pending = sum(o.get("pending") or 0 for o in orders)
        purchased = sum(o.get("purchased") or 0 for o in orders)
        if purchased > 0 and pending <= 0:
            return "已到货", None, False
        late = any((o.get("pending") or 0) > 0 and o.get("expect_arrive") and o["expect_arrive"] < today
                   for o in orders)
        return "采购在途", None, late
    if plans:
        
        
        pending_plans = [p for p in plans if p.get("status_code") == 2 or
                         ("status_code" not in p and p.get("status") != "已完成")]
        if not pending_plans:
            completed = all(p.get("status_code") == -2 or p.get("status") == "已完成" for p in plans)
            return PURCHASE_SYNC_STAGE if completed else "采购结果待核", None, False
        first = min(p["created_at"] for p in pending_plans)
        return "待采购下单", deadline(first, PURCHASE_ORDER_DAYS, is_workday), False
    return None, None, False


def ship_progress(ship, is_workday, fba_inbound=0):
    """发货部分 → (阶段, 审批期限, 是否到货延迟)。同时有几张审批时取最卡的那张。"""
    if ship.get("generator_problems"):
        return "发货待核实", None, False
    approvals = ship.get("approvals") or []
    stages = {SHIP_STAGES.get(a.get("stage")) for a in approvals}
    if "发货审批中" in stages:
        first = min(a["started_at"] for a in approvals if SHIP_STAGES.get(a.get("stage")) == "发货审批中")
        return "发货审批中", deadline(first, APPROVAL_DAYS, is_workday), False
    unverified = [a for a in approvals if SHIP_STAGES.get(a.get("stage")) == "物流在途"
                  and not a.get("fba_codes") and fba_inbound <= 0]
    if unverified:
        return "发货待核实", None, False
    if "物流在途" in stages:
        return "物流在途", None, any(a.get("stage") in LATE_SHIP_STAGES for a in approvals)
    if "已到仓" in stages:
        return "已到仓", None, False
    return None, None, False


def in_execution(purchase_stage, ship_stage):
    """在执行 = 还有没走完的单据：采购计划没下单 / 采购没到齐 / 审批没批 / 货还在路上。"""
    return purchase_stage in OPEN_PURCHASE or ship_stage in OPEN_SHIP


def derive_status(*, category, owner_known, decision, due_at, purchase_stage, purchase_due,
                  ship_stage, ship_due, now):
    """返回 (状态, 责任)。页面只显示最卡的那一部分，详情里采购、发货分开看。"""
    if category == "系统问题" or not owner_known:
        return "系统问题", "系统"
    if ship_stage == "发货审批中":
        return ship_stage, "审批" if ship_due and now > ship_due else "进行中"
    if ship_stage == "发货待核实":
        return ship_stage, "系统"
    if ship_stage == "物流在途":
        return ship_stage, "物流"
    if purchase_stage == "采购在途":
        return purchase_stage, "供应"
    if purchase_stage == "待采购下单":
        return purchase_stage, "采购" if purchase_due and now > purchase_due else "进行中"
    if purchase_stage == PURCHASE_SYNC_STAGE:
        return purchase_stage, "系统"
    if purchase_stage == "采购结果待核":
        return purchase_stage, "系统"
    if category == "物流在途":
        return "物流在途", "物流"
    if category == "采购在途":
        return "采购在途", "供应"
    if decision in ("暂缓", "不补"):
        return "已暂缓 / 不补", "已处理"
    overdue = bool(due_at and now > due_at)
    if category == "系统判断不补":
        return "系统判断不补", "运营" if overdue else "进行中"
    return ("运营逾期", "运营") if overdue else ("待运营确认", "进行中")


def close_decision(*, stockout_seen, not_needed_since, src, fba, executing, inbound_seen, today,
                   last_observed_date=None):
    """→ (关闭原因或 None, 新的 not_needed_since)。

    src：今天的来源（快照里没有、预警也没命中时为 None，按建议为 0 处理）。
    fba：今天的 FBA 库存 {"available", "inbound"}，拿不到为 None。
    inbound_seen：发出以后见过 FBA 在途数量大于 0（刚发出时亚马逊可能还没登记在途，
    不能把「在途为 0」当成「货到了」）。
    """
    wants_more = bool(src) and (src.get("buy_total", 0) > 0 or src.get("local_total", 0) > 0)
    alerted = bool(src) and bool({"urgent", "second"} & set(src.get("alert_kinds") or ()))
    available = None
    if fba is not None:
        available = fba.get("available")
    elif src and src.get("in_snapshot"):
        available = src.get("fba_available")
    if not wants_more and not alerted and not executing:
        if stockout_seen and available is not None and available > 0:
            return "已补上", None
        if not stockout_seen and inbound_seen and fba is not None and fba.get("inbound", 0) <= 0:
            return "已补上", None
    stockout_now = available is not None and available <= 0
    if wants_more or alerted or stockout_now or executing:
        return None, None
    
    if not_needed_since and last_observed_date is not None and (today - last_observed_date).days not in (0, 1):
        not_needed_since = None
    since = not_needed_since or today
    if (today - since).days >= NOT_NEEDED_DAYS - 1:
        return "不再需要", since
    return None, since


def can_reopen(closed_at, today):
    """关闭后 7 天内同一产品又需要补，重开原任务（算同一个缺口）。"""
    return closed_at is not None and (today - closed_at.date()).days <= REOPEN_DAYS
