"""Pure, reproducible calculation: daily closing physical balance, calendar-day rates."""
from __future__ import annotations

import calendar
import hashlib
import json
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

RATES = {"finished": Decimal("0.30"), "component": Decimal("0.10")}
POLICY = "daily-closing-v1"


def integer(value) -> int:
    try:
        n = Decimal(str(value))
        if not n.is_finite() or n != n.to_integral_value():
            raise ValueError
        return int(n)
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("数量缺失或不是整数") from None


def batch_key(row: dict) -> str:
    
    if any(row.get(k) is None or not str(row[k]).strip() for k in ("wid", "batch_no", "sku")):
        raise ValueError("批次身份字段缺失")
    fields = [str(row.get(k, "")) for k in ("wid", "batch_no", "sku", "store_id", "fnsku")]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


def source_date(value) -> date:
    return datetime.fromisoformat(str(value)).date()


def movement(row: dict) -> int:
    
    return sum(integer(row[k]) for k in ("good_num", "bad_num", "qc_num",
                                         "storage_used_lock_num", "storage_defective_lock_num"))


def closing_balances(batch: dict, events: list[dict], start: date, end: date, captured: date) -> dict[date, int]:
    """Reverse all changes through capture day, including today's changes (today isn't billed).

    Lingxing's batch_state_id is NOT unique per event. Equal-minute changes are checked as
    a balance chain, not sorted by that identifier or silently deduplicated.
    """
    balance = integer(batch["balance_num"])
    if balance < 0:
        raise ValueError("当前结存为负数")
    groups = defaultdict(list)
    for event in events:
        timestamp = datetime.fromisoformat(str(event["batch_time"]))
        if not start <= timestamp.date() <= captured:
            raise ValueError("流水时间超出查询范围")
        groups[timestamp].append(event)
    deltas = defaultdict(int)
    for timestamp, rows in sorted(groups.items(), reverse=True):
        
        
        
        degrees, neighbors = defaultdict(int), defaultdict(set)
        total_delta = 0
        for row in rows:
            post, delta = integer(row["balance_num"]), movement(row)
            pre = post - delta
            if min(post, pre) < 0:
                raise ValueError("还原后的批次结存为负数，待复核")
            degrees[post] += 1
            degrees[pre] -= 1
            neighbors[post].add(pre)
            neighbors[pre].add(post)
            total_delta += delta
        prior = balance - total_delta
        degrees[balance] -= 1
        degrees[prior] += 1
        connected, pending = {balance}, [balance]
        while pending:
            for other in neighbors.get(pending.pop(), ()):
                if other not in connected:
                    connected.add(other)
                    pending.append(other)
        if any(degrees.values()) or not neighbors.keys() <= connected:
            raise ValueError("批次流水与结存无法勾稽，待复核")
        balance = prior
        deltas[timestamp.date()] += total_delta
    result = {}
    day = start
    while day <= end:
        balance += deltas[day]
        if balance < 0:
            raise ValueError("日末结存为负数")
        result[day] = balance
        day += timedelta(days=1)
    return result


def calculate_batch(batch: dict, events: list[dict], *, month: date, through: date,
                    captured: date, effective_from: date, classification: dict, review: dict | None = None) -> dict:
    review = review or {}
    kind = review.get("product_kind") or classification.get("product_kind", "unknown")
    owner_id = review.get("owner_user_id") or classification.get("owner_user_id")
    issues = []
    start = max(month, effective_from)
    result = {
        "batch_key": batch_key(batch), "wid": str(batch["wid"]), "warehouse": batch.get("wh_name", ""),
        "sku": batch["sku"], "product_name": batch.get("product_name", ""), "batch_no": batch["batch_no"],
        "store_id": str(batch.get("store_id", "")), "store_name": batch.get("store_name", ""),
        "fnsku": batch.get("fnsku", ""), "product_kind": kind, "owner_user_id": owner_id,
        "owner_name": review.get("owner_name") or classification.get("owner_name", ""),
        "classification_source": "人工确认" if review.get("product_kind") else classification.get("source", "待确认"),
        "review_revision": review.get("revision", 0), "current_quantity": integer(batch["balance_num"]),
        "age_start": None, "rate": str(RATES[kind]) if kind in RATES else None,
        "quantity_days": 0, "overdue_days": 0, "unapproved_quantity_days": 0,
        "amount": None, "days": [], "issues": issues, "approval_evidence": review.get("approvals", []),
        "purchase_plans": batch.get("plan_sn") or [], "source_type": batch.get("type_name", ""),
    }
    try:
        age_start = source_date(review.get("age_start") or batch.get("purchase_in_time"))
        if age_start > captured:
            raise ValueError
        result["age_start"] = age_start.isoformat()
    except (ValueError, TypeError):
        issues.append("入库日期缺失或无效")
        age_start = None
    if batch.get("source_batch_no") and not review.get("age_start"):
        issues.append("源头批次库龄待确认")
    if kind not in RATES:
        issues.append("成品/子件分类待确认")
    if not owner_id:
        issues.append("费用归属运营待确认")
    try:
        
        balances = closing_balances(batch, events, month, through, captured)
    except (ValueError, KeyError, TypeError) as exc:
        issues.append(str(exc) if isinstance(exc, ValueError) else "流水字段缺失")
        return result
    for day, quantity in balances.items():
        if day < start:
            continue
        age = (day - age_start).days if age_start else None
        if age is not None and age < 0 and quantity:
            issues.append("入库日期之前存在库存")
            break
        chargeable = quantity if age is not None and age > 120 else 0
        
        approved = max((integer(a["quantity"]) for a in review.get("approvals", [])
                        if a.get("status") == "approved" and a["start"] <= day.isoformat() <= a["end"]), default=0)
        uncovered = max(0, chargeable - approved)
        result["days"].append({"date": day.isoformat(), "age": age, "quantity": quantity,
                               "chargeable_quantity": chargeable, "unapproved_quantity": uncovered})
        result["quantity_days"] += chargeable
        result["unapproved_quantity_days"] += uncovered
        result["overdue_days"] += int(chargeable > 0)
    
    if not issues:
        amount = RATES[kind] * result["quantity_days"] / calendar.monthrange(month.year, month.month)[1]
        result["amount"] = str(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    return result


def summary(rows: list[dict]) -> dict:
    return {
        "amount": str(sum((Decimal(r["amount"]) for r in rows if r["amount"] is not None), Decimal("0.00"))),
        "batches": len(rows), "pending_batches": sum(bool(r["issues"]) for r in rows),
        "quantity_days": sum(r["quantity_days"] for r in rows),
        "unapproved_batches": sum(r["unapproved_quantity_days"] > 0 for r in rows),
        "unapproved_quantity_days": sum(r["unapproved_quantity_days"] for r in rows),
    }
