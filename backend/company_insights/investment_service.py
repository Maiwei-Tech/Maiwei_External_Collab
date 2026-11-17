"""Expense snapshots, explicit attribution and original-currency conservation."""
from collections import defaultdict
from datetime import date
from decimal import Decimal
import hashlib
import json

from sqlalchemy import text, bindparam
from sqlalchemy.exc import IntegrityError

from .investment_models import InvestmentEntry as Entry, InvestmentAudit as Audit, InvestmentSourceRun as Run, now
from . import investment_source as source


class Conflict(ValueError):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def snapshot(row):
    return {key: (str(value) if isinstance(value, (Decimal, date)) else value)
            for key in ("source_key", "source_kind", "source", "source_period", "period", "occurred_on",
                        "date_basis", "amount", "currency", "category", "state", "source_valid", "shop_hints",
                        "sku_hint", "allocations", "linked_to", "payment_state", "payment_reference", "note", "version", "reviewed")
            for value in (getattr(row, key),)}


def audit(db, row, actor, event, before):
    db.add(Audit(entry_id=row.id, actor_uid=actor, event=event, before=before, after=snapshot(row)))


def initial_entry(item, month):
    hints = item["shop_hints"]
    return Entry(**dict(item, source_hash=digest(item), source_period=month,
        period=item["occurred_on"].strftime("%Y-%m"),
        allocations=[{"sid": hints[0], "sku": item["sku_hint"], "amount": str(item["amount"]),
                      "basis": "来源精确店铺/SKU"}] if len(hints) == 1 and item["amount"] is not None else []))


def upsert_source(db, item, month, actor):
    row = db.query(Entry).filter(Entry.source_key == item["source_key"]).with_for_update().one_or_none()
    if row is None:
        try:
            with db.begin_nested():
                row = initial_entry(item, month)
                db.add(row)
                db.flush()
        except IntegrityError:
            row = db.query(Entry).filter(Entry.source_key == item["source_key"]).with_for_update().one()
        else:
            audit(db, row, actor, "source_import", {})
            return row
    return update_source(db, row, item, month, actor)


def update_source(db, row, item, month, actor):
    fingerprint = digest(item)
    if item["source_kind"] == "manual" and row.source_hash != fingerprint:
        raise Conflict("该单据已登记且资料不同，请核对原记录，不重复补录")
    if row.source_hash != fingerprint or row.source_valid != item["source_valid"] or row.source_period != month:
        before = snapshot(row)
        
        for key, value in item.items():
            setattr(row, key, value)
        row.state = "excluded" if not item["source_valid"] else "pending" if row.reviewed else item["state"]
        if not row.reviewed:
            hints = item["shop_hints"]
            row.allocations = ([{"sid": hints[0], "sku": item["sku_hint"], "amount": str(item["amount"]),
                                 "basis": "来源精确店铺/SKU"}] if len(hints) == 1 and item["amount"] is not None else [])
        row.source_hash = fingerprint
        row.source_period = month
        row.period = item["occurred_on"].strftime("%Y-%m")
        row.linked_to = None
        row.payment_reference = ""
        row.version += 1
        row.updated_at = now()
        audit(db, row, actor, "source_changed", before)
    row.fetched_at = now()
    return row


def apply_refresh(db, batches, month, shops, actor, include_unassigned):
    ids = {s["sid"] for s in shops}
    results = []
    for batch in batches:
        if batch.get("error"):
            results.append({"kind": batch["kind"], "status": "error", "error": batch["error"]})
            continue
        items = [item for item in batch["items"] if (set(item["shop_hints"]) & ids)
                 or include_unassigned and not item["shop_hints"]]
        keys = {item["source_key"] for item in items}
        existing = {row.source_key: row for row in db.query(Entry).filter(Entry.source_key.in_(keys))
                    .order_by(Entry.source_key).with_for_update().all()} if keys else {}
        new_items = [item for item in items if item["source_key"] not in existing]
        new_rows = [initial_entry(item, month) for item in new_items]
        if new_rows:
            try:
                with db.begin_nested():
                    db.add_all(new_rows)
                    db.flush()
            except IntegrityError:
                
                for item in sorted(new_items, key=lambda item: item["source_key"]):
                    upsert_source(db, item, month, actor)
            else:
                for row in new_rows:
                    audit(db, row, actor, "source_import", {})
        for item in sorted(items, key=lambda item: item["source_key"]):
            if item["source_key"] in existing:
                update_source(db, existing[item["source_key"]], item, month, actor)
        
        old = db.query(Entry).filter(Entry.source_kind == batch["kind"], Entry.source_period == month).order_by(Entry.source_key).with_for_update().all()
        for row in old:
            if row.source_key in keys or not row.source_valid:
                continue
            hints = set(row.shop_hints)
            if not (hints and hints <= ids or include_unassigned and not hints):
                continue
            before = snapshot(row)
            row.source_valid, row.state = 0, "excluded"
            row.version += 1
            row.updated_at = now()
            audit(db, row, actor, "source_absent", before)
        results.append({"kind": batch["kind"], "status": "complete", "rows": len(items)})
    db.add(Run(period=month, shop_ids=sorted(ids), results=results, actor_uid=actor))
    db.flush()
    return results


def payment_validity(db, rows):
    """Recheck approval and money on GET/review, without reading original forms or bank information."""
    payments = [row for row in rows if row.source_kind == "payment"]
    if not payments:
        return {}
    codes = {row.source_key.split(":")[1] for row in payments}
    current = {}
    for offset in range(0, len(codes), 200):
        part = sorted(codes)[offset:offset+200]
        statement = text("""SELECT l.instance_code,l.row_number,l.amount,l.currency,l.included,l.exclusion_reason,
            i.status,i.reverted FROM feishu_payment_lines l JOIN feishu_payment_instances i
            ON i.instance_code=l.instance_code WHERE l.instance_code IN :codes""").bindparams(bindparam("codes", expanding=True))
        for value in db.execute(statement, {"codes": part}).mappings():
            current[f"payment:{value['instance_code']}:{value['row_number']}"] = value
    result = {}
    for row in payments:
        value = current.get(row.source_key)
        result[row.id] = bool(value and value["status"] == "APPROVED" and value["reverted"] in (False, 0)
            and (value["included"] or value["exclusion_reason"] in {"MISSING_SHOP", "MISSING_GROUP", "MISSING_SHOP_AND_GROUP"})
            and source.number(value["amount"]) == row.amount
            and str(value["currency"] or "").upper() == str(row.source.get("originalCurrency", row.currency) or "").upper())
    return result


def load_entries(db, month):
    query = db.query(Entry)
    if month != "all":
        source.month_range(month)
        query = query.filter(Entry.period == month)
    rows = query.order_by(Entry.occurred_on.desc(), Entry.id).limit(20001).all()
    if len(rows) > 20000 or sum(len(row.allocations or []) for row in rows) > 100000:
        raise ValueError("费用快照超过当前读取上限，请选择具体月份")
    return rows


def accessible(row, ids, administrator=False):
    return administrator or bool(set(row.shop_hints or []) & ids
        or any(str(a.get("sid")) in ids for a in row.allocations or []))


def present(row, ids, administrator=False, validity=None):
    allocations = [a for a in row.allocations or [] if str(a.get("sid")) in ids]
    all_ids = set(row.shop_hints or []) | {str(a.get("sid")) for a in row.allocations or []}
    full = administrator or bool(all_ids) and all_ids <= ids
    invalid = not row.source_valid or (validity or {}).get(row.id) is False
    source_view = row.source if full else {"description": "跨店费用，仅展示当前权限分摊部分"}
    if not administrator and row.source_kind == "payment":
        source_view = {"reference": row.source.get("reference"), "description": "飞书费用，原始说明仅管理员核对"}
    return {"id": row.id, "sourceKind": row.source_kind,
        "source": source_view,
        "amount": str(row.amount) if full and row.amount is not None else None,
        "visibleAmount": str(sum((source.number(a["amount"]) for a in allocations), Decimal(0))) if row.amount is not None else None,
        "currency": row.currency, "category": row.category, "state": "excluded" if invalid else row.state,
        "sourceChanged": invalid, "period": row.period, "occurredOn": row.occurred_on.isoformat(),
        "dateBasis": row.date_basis, "shopHints": [sid for sid in row.shop_hints if sid in ids],
        "skuHint": row.sku_hint if full else "", "allocations": allocations, "linkedTo": row.linked_to if full else None,
        "paymentState": row.payment_state if full else "unverified",
        "paymentReference": row.payment_reference if administrator else "", "note": row.note if administrator else "",
        "version": row.version, "updatedAt": row.updated_at.isoformat(), "fetchedAt": row.fetched_at.isoformat()}


def build_report(rows, shops, rates, *, administrator=False, company_scope=False, validity=None):
    ids = {s["sid"] for s in shops}
    selected = [r for r in rows if accessible(r, ids, administrator and company_scope)]
    by_shop = {s["sid"]: {"sid": s["sid"], "name": s["name"], "categories": defaultdict(Decimal),
                          "knownCny": Decimal(0), "unknownFx": 0} for s in shops}
    products = {}
    totals = defaultdict(Decimal)
    counts = defaultdict(int)
    missing_fx = 0
    unallocated = Decimal(0)
    def cny(row, amount):
        rate = Decimal(1) if row.currency == "CNY" else rates.get((row.occurred_on.year, row.occurred_on.month, row.currency))
        return amount * Decimal(str(rate)) if rate is not None else None
    for row in selected:
        item = present(row, ids, administrator, validity)
        counts[item["state"]] += 1
        if item["state"] != "confirmed":
            continue
        allocations = item["allocations"]
        scope_amount = sum((source.number(a["amount"]) for a in allocations), Decimal(0))
        
        public = (row.amount - scope_amount) \
            if administrator and company_scope and row.amount is not None else Decimal(0)
        value = cny(row, scope_amount + public)
        if value is None:
            missing_fx += 1
        else:
            totals[row.category] += value
            unallocated += cny(row, public)
        for allocation in allocations:
            sid, sku = str(allocation["sid"]), allocation.get("sku", "")
            amount = cny(row, source.number(allocation["amount"]))
            target = by_shop[sid]
            if amount is None:
                target["unknownFx"] += 1
            else:
                target["knownCny"] += amount
                target["categories"][row.category] += amount
            if sku:
                product = products.setdefault((sid, sku), {"sid": sid, "shop": target["name"], "sku": sku,
                    "knownCny": Decimal(0), "categories": defaultdict(Decimal), "unknownFx": 0})
                if amount is None:
                    product["unknownFx"] += 1
                else:
                    product["knownCny"] += amount
                    product["categories"][row.category] += amount
    def output(item):
        return {**item, "knownCny": round(float(item["knownCny"]), 2),
                "categories": {key: round(float(value), 2) for key, value in item["categories"].items()}}
    return {"summary": {"knownCny": round(float(sum(totals.values())), 2), "unknownFx": missing_fx,
            "unallocatedCny": round(float(unallocated), 2), "counts": dict(counts)},
            "categories": [{"key": key, "label": source.CATEGORIES[key], "knownCny": round(float(totals[key]), 2)}
                           for key in source.CATEGORIES if key != "unknown"],
            "shops": [output(item) for item in by_shop.values()],
            "products": sorted([output(item) for item in products.values()], key=lambda x: -x["knownCny"]),
            "entries": selected}


def review(db, row, body, actor, shops, validity=None):
    if row.version != body.expectedVersion:
        raise Conflict("费用资料已变化，请刷新后重新核对")
    if body.state in {"confirmed", "funding"} and (not row.source_valid or (validity or {}).get(row.id) is False):
        raise Conflict("原申请状态或金额已变化，请刷新来源后重新核对")
    if row.source.get("fundingOnly") and body.state == "confirmed":
        raise ValueError("信用卡充值只能单独列为资金流，不计入费用")
    if body.state == "confirmed" and (body.category == "unknown" or not body.currency or not body.independentExpenseConfirmed):
        raise ValueError("请补齐费用类型和币种，并确认已核实且未与其他单据重复计费")
    if row.source_kind == "payment" and body.category == "advertising" and body.state == "confirmed":
        raise ValueError("广告付款请列为资金流或关联已有广告消耗，避免重复计费")
    if row.currency and row.currency != body.currency:
        raise ValueError("原始币种不能改写；缺币种的来源才可补填")
    source_paid = row.source_kind == "purchase" and row.source.get("paymentStatus") == "已付清"
    if body.paymentState == "paid" and not body.paymentReference.strip() and not source_paid:
        raise ValueError("核实已付款需填写付款凭证或对账编号")
    ids = {s["sid"] for s in shops}
    allocations = [a.model_dump(mode="json") for a in body.allocations]
    if any(a["sid"] not in ids for a in allocations):
        raise PermissionError("分摊包含当前不可见店铺")
    identities = [(a["sid"], a["sku"].strip()) for a in allocations]
    if len(identities) != len(set(identities)):
        raise ValueError("同一店铺和SKU不能重复分摊")
    amount = row.amount
    parts = [source.number(a["amount"]) for a in allocations]
    if (amount is None and parts) or (amount is not None and (any(n is None or n * amount < 0 for n in parts) or abs(sum(parts)) > abs(amount))):
        raise ValueError("分摊金额须与原单同方向，合计不能超过原单金额")
    if body.state == "linked":
        target = db.query(Entry).filter(Entry.id == body.linkedTo).one_or_none()
        if target is None or target.id == row.id or target.state != "confirmed" or not target.source_valid or payment_validity(db, [target]).get(target.id) is False:
            raise ValueError("请关联另一条已确认费用，当前行将不再计费")
    before = snapshot(row)
    values = {"state": body.state, "category": body.category, "currency": body.currency or None,
        "occurred_on": body.occurredOn, "period": body.occurredOn.strftime("%Y-%m"), "date_basis": "人工核实费用发生日期",
        "allocations": allocations, "linked_to": body.linkedTo if body.state == "linked" else None,
        "payment_state": body.paymentState, "payment_reference": body.paymentReference.strip(),
        "note": body.note.strip(), "reviewed": 1, "version": row.version + 1, "updated_at": now()}
    changed = db.query(Entry).filter(Entry.id == row.id, Entry.version == body.expectedVersion).update(values, synchronize_session=False)
    if changed != 1:
        raise Conflict("费用已被其他人修改，请刷新")
    db.flush()
    db.refresh(row)
    audit(db, row, actor, "review", before)
    return row
