"""Semantic duplicate guard shared with restock tracking; independent of XLSX formatting."""
from collections import Counter
from datetime import date
import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import defer
from restock_board import supply_shipping as shipping
from restock_board.supply_dispatch_models import RestockDispatch
from restock_board.supply_ticket_models import SupplyTicket
from .models import ShippingApprovalClaim


def fingerprint(payload):
    quantities = Counter()
    for line in payload["lines"]:
        quantities[(line["sku"], line["msku"])] += line["quantity"]
    content = [payload["store"], payload["lane"], payload["ship_date"],
               sorted((sku, msku, qty) for (sku, msku), qty in quantities.items())]
    return hashlib.sha256(json.dumps(content, ensure_ascii=False).encode()).hexdigest()


def from_ticket(ticket, ship_date):
    return {"store": ticket["site_id"], "lane": ticket["transport_mode"], "ship_date": str(ship_date),
            "lines": [{"sku": l["local_sku"], "msku": l["amazon_sku"], "quantity": l["qty"]}
                      for l in ticket["lines"]]}


def reserve(db, payload, reference):
    key = fingerprint(payload)
    existing = db.get(ShippingApprovalClaim, key)
    if existing is None:
        try:
            with db.begin_nested():
                db.add(ShippingApprovalClaim(fingerprint=key, reference=reference))
                db.flush()  
        except IntegrityError:
            existing = db.query(ShippingApprovalClaim).filter_by(fingerprint=key).with_for_update().populate_existing().one()
    if existing and existing.reference != reference:
        
        
        if reference.startswith("restock:") and existing.reference.startswith("restock:"):
            return
        raise HTTPException(409, "相同店铺、日期、运输方式与商品数量已有提交，请核对原计划，不能重复发起")


def check_history(db, payload):
    """Check receipts predating the shared claim table, including delayed business mirrors."""
    key = fingerprint(payload)
    since = date.fromisoformat(payload["ship_date"])
    tables = inspect(db.connection())
    active = {r.ticket_id: r for r in db.query(RestockDispatch).filter(
        RestockDispatch.status.in_(["submitting", "unknown", "succeeded"]),
        RestockDispatch.payload["store"].as_string() == payload["store"],
        RestockDispatch.payload["ship_date"].as_string() == payload["ship_date"])
    } if tables.has_table(RestockDispatch.__tablename__) else {}
    with shipping.business() as conn:
        approvals = shipping.read_approvals(conn, [payload["store"]], since, ship_date=since)
        tickets = []
        for ticket_id in active:
            if ticket_id > 0:
                found, _, _ = shipping.read_source(conn, [payload["store"]], date(2000, 1, 1), ticket_id=ticket_id)
                tickets.extend(found)
    for approval in approvals.values():
        ticket = {"site_id": payload["store"], "transport_mode": payload["lane"], "advice_date": date(2000, 1, 1),
                  "lines": [{"local_sku": l["sku"], "amazon_sku": l["msku"], "qty": l["quantity"]}
                            for l in payload["lines"]]}
        if shipping.same_lines(ticket, approval):
            raise HTTPException(409, "已有匹配的飞书审批，请先核对原审批，不能重复提交")
    from restock_board.supply_portal_shipping import as_ticket
    if tables.has_table(SupplyTicket.__tablename__):
        tickets.extend(as_ticket(r) for r in db.query(SupplyTicket).options(defer(SupplyTicket.file_data)).filter(
            SupplyTicket.store == payload["store"], SupplyTicket.plan_date == since)
            if r.instance_code or -r.id in active)
    for ticket in tickets:
        if (ticket.get("feishu_instance_code") or ticket["ticket_id"] in active) and fingerprint(from_ticket(ticket, since)) == key:
            raise HTTPException(409, "备货跟踪已有相同计划的提交记录，请核对原提交结果")


def reserve_restock(db, ticket, action):
    
    from .settings import effective_settings
    available = inspect(db.connection()).has_table(ShippingApprovalClaim.__tablename__)
    if not available:
        if effective_settings(db).get("direct_exports_enabled"):
            raise HTTPException(503, "发货审批去重表未就绪，请完成迁移149")
        return
    reserve(db, from_ticket(ticket, action.payload["ship_date"]), f"restock:{action.ticket_id}")
