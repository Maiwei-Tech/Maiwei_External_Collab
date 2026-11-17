"""Read verified generator bindings into the existing daily task state machine."""
from collections import defaultdict

from sqlalchemy import inspect

from .supply_shipping_models import RestockTrackShipment


def load(db, conn, tasks, sources=None):
    
    if not tasks or not inspect(db.connection()).has_table(RestockTrackShipment.__tablename__):
        return {}
    from .supply_shipping import read_source, view
    from .supply_dispatch_models import RestockDispatch
    dispatch_ready = inspect(db.connection()).has_table(RestockDispatch.__tablename__)

    stores = defaultdict(list)
    for task in tasks:
        stores[task.store_name].append(task)
    result = {}
    for store, members in stores.items():
        from .supply_ticket_models import SupplyTicket
        if inspect(db.connection()).has_table(SupplyTicket.__tablename__):
            from .supply_portal_shipping import read_portal
            tickets, approvals, _ = read_portal(db, conn, {store}, min(t.opened_at.date() for t in members))
        else:
            tickets, approvals = [], {}
        
        legacy = db.query(RestockTrackShipment).filter(RestockTrackShipment.ticket_id > 0).first()
        if legacy or (dispatch_ready and db.query(RestockDispatch).filter(RestockDispatch.ticket_id > 0).first()):
            old, old_approvals, _ = read_source(conn, {store}, min(t.opened_at.date() for t in members))
            tickets.extend(old)
            approvals.update(old_approvals)
        bindings = {}
        dispatches = {}
        ids = [t["ticket_id"] for t in tickets]
        for offset in range(0, len(ids), 500):
            bindings.update({b.ticket_id: b for b in db.query(RestockTrackShipment).filter(
                RestockTrackShipment.ticket_id.in_(ids[offset:offset + 500]))})
            if dispatch_ready:
                dispatches.update({d.ticket_id: d for d in db.query(RestockDispatch).filter(
                    RestockDispatch.ticket_id.in_(ids[offset:offset + 500]))})
        indexed = defaultdict(list)
        for ticket in tickets:
            dispatch = dispatches.get(ticket["ticket_id"])
            if dispatch and dispatch.status != "prepared":
                ticket = {**ticket, "feishu_instance_code": (dispatch.result or {}).get("instance_code")
                          or "portal_pending_" + dispatch.request_id}
            binding = bindings.get(ticket["ticket_id"])
            if not ticket.get("feishu_instance_code") and not (binding and binding.instance_code):
                continue  
            item = view(ticket, approvals, binding)
            item["started_at"] = (approvals.get((item["approval"] or {}).get("instanceCode")) or {}).get("start_time")
            item["supersedes"] = sorted({approvals[code]["serial_number"] for code in (
                ticket.get("feishu_instance_code"), binding.instance_code if binding else None) if code in approvals})
            for identity in {(l["asin"], l["amazon_sku"], l["local_sku"]) for l in ticket["lines"]}:
                qty = sum(l["qty"] for l in ticket["lines"]
                          if (l["asin"], l["amazon_sku"], l["local_sku"]) == identity)
                indexed[identity].append({**item, "taskQuantity": qty})
        for task in members:
            current = (sources or {}).get((task.sid, task.asin, task.seller_sku.casefold()), {})
            local_sku = current.get("local_sku") or task.local_sku
            items = [i for i in indexed.get((task.asin, task.seller_sku, local_sku), [])
                     if i["adviceDate"] >= task.opened_at.date()]
            
            previous = (task.ship_json or {}).get("generator_tickets", [])
            seen = {i["id"] for i in items}
            for old in previous:
                if old["id"] in seen:
                    continue
                binding = bindings.get(old["id"])
                ticket = next((t for t in tickets if t["ticket_id"] == old["id"]), None)
                if ticket and not ticket.get("feishu_instance_code") and binding and not binding.instance_code:
                    continue  
                items.append({**old, "approval": None, "progress": "原关联票缺失或商品已变化，需复核"})
            result[task.id] = items
    return result


def merge(ship, tickets):
    """Override only linked approvals; unrelated existing shipping evidence is retained."""
    approvals = list(ship["approvals"])
    problems, saved = [], []
    for ticket in tickets:
        a = ticket.get("approval")
        serials = set(ticket.get("supersedes", []))
        if a:
            serials.add(a["serial"])
        existing = [r for r in approvals if r["serial"] in serials]
        approvals = [r for r in approvals if r["serial"] not in serials]
        saved.append({k: ticket.get(k) for k in
                      ("id", "code", "progress", "ledgerStatus", "taskQuantity", "supersedes")})
        if (not a or ticket["progress"] not in ("审批中", "已发出", "审批通过，发出待核实")
                or not ticket.get("started_at")):
            problems.append({"ticket": ticket["code"], "reason": ticket["progress"]})
            continue
        
        rows = existing or [{"serial": a["serial"], "qty": ticket["taskQuantity"],
                             "stage": "planned" if a["status"] == "PENDING" else "transit",
                             "eta": None, "label": ticket["progress"]}]
        for row in rows:
            stage = "planned" if a["status"] == "PENDING" else row["stage"]
            if a["status"] == "APPROVED" and stage in ("planned", "destocked"):
                stage = "transit"
            approvals.append({**row, "status": a["status"], "started_at": ticket["started_at"],
                              "stage": stage,
                              "current_handler": a["handler"], "current_node": a["node"],
                              "fba_codes": a["fbaCodes"], "generator_ticket_id": ticket["id"]})
        if a["status"] == "APPROVED" and not a["fbaCodes"]:
            problems.append({"ticket": ticket["code"], "reason": "审批通过但尚无FBA货件号"})
    return {**ship, "approvals": approvals, "generator_tickets": saved, "generator_problems": problems}
