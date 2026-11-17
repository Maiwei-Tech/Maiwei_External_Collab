"""Adapter keeps existing submission/idempotency flow; negative IDs namespace portal tickets."""
from urllib.parse import quote
import hashlib
from fastapi import HTTPException, Response
from sqlalchemy.orm import defer
from .supply_ticket_models import SupplyTicket


def local_plan_context(db, tasks):
    """Frozen task/channel allocations plus exactly verified approval identities."""
    from .supply_tickets import ready
    ready(db)
    selected = {t.id: t for t in tasks}
    result = {t.id: {"allocated": dict(air=0, kahang=0, sea=0), "instances": set()} for t in tasks}
    rows = [r for r in db.query(SupplyTicket).options(defer(SupplyTicket.file_data)).filter(SupplyTicket.status != "CANCELLED")
            if any(line["taskId"] in selected for line in r.payload["lines"])]
    covered = covered_by_business(rows, db=db)
    from .supply_shipping_models import RestockTrackShipment
    bindings = {b.ticket_id: b for b in db.query(RestockTrackShipment).filter(
        RestockTrackShipment.ticket_id.in_([-r.id for r in rows]))} if rows else {}
    for row in rows:
        for line in row.payload["lines"]:
            task = selected.get(line["taskId"])
            if task is None:
                continue
            if (row.sid != task.sid or line["sku"] != task.local_sku or
                    line["msku"] != task.seller_sku or line["asin"] != task.asin):
                raise HTTPException(409, "原发货计划的商品身份与当前任务不一致，请先核对原计划，不能覆盖")
            result[task.id]["allocated"][line["sourceLane"]] += line["qty"]
            if row.id in covered:
                binding = bindings.get(-row.id)
                result[task.id]["instances"].add(row.instance_code or binding.instance_code)
    return result


def as_ticket(row):
    p = row.payload
    return dict(ticket_id=-row.id, ticket_code=f"PH-{row.id:08d}", site_id=row.store,
        advice_date=row.created_at.date(), plan_date=row.plan_date, transport_mode=p["lane"], status=row.status,
        est_total_weight_kg=p["weightKg"], output_file=f"PH-{row.id:08d}-发货计划.xlsx",
        output_hash=row.file_hash, feishu_instance_code=row.instance_code, portal=True,
        lines=[dict(line_id=index+1, asin=l["asin"], amazon_sku=l["msku"],
            local_sku=l["sku"], chinese_name=l["name"], qty=l["qty"], absorbed=0)
            for index, l in enumerate(p["lines"])])


def read_portal(db, conn, stores, since, ticket_id=None):
    from .supply_tickets import ready
    from .supply_shipping import read_approvals
    ready(db)
    query = db.query(SupplyTicket).options(defer(SupplyTicket.file_data)).filter(SupplyTicket.store.in_(stores), SupplyTicket.created_at >= since)
    if ticket_id is not None:
        query = query.filter(SupplyTicket.id == -ticket_id)
    rows = query.order_by(SupplyTicket.id.desc()).limit(1001).all()
    if len(rows) > 1000:
        raise HTTPException(503, "发货票超过1000张，请缩小日期或店铺范围")
    tickets = [as_ticket(row) for row in rows]
    approvals = read_approvals(conn, {r.store for r in rows}, min((r.created_at.date() for r in rows), default=since))
    return tickets, approvals, {}


def attachment(db, ticket_id):
    row = db.get(SupplyTicket, -ticket_id)
    if row is None or hashlib.sha256(row.file_data).hexdigest() != row.file_hash:
        raise HTTPException(409, "门户附件留档缺失或校验失败")
    name = f"PH-{row.id:08d}-发货计划.xlsx"
    return Response(row.file_data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}"})


def covered_by_business(rows, db=None):
    from .supply_shipping import business, read_approvals, same_lines
    from .supply_shipping_models import RestockTrackShipment
    bindings = {b.ticket_id: b for b in db.query(RestockTrackShipment).filter(
        RestockTrackShipment.ticket_id.in_([-r.id for r in rows]))} if db is not None and rows else {}
    linked = []
    for row in rows:
        ticket = as_ticket(row)
        binding = bindings.get(-row.id)
        from .supply_shipping import hash_ticket
        if binding and binding.instance_code:
            if (binding.ticket_hash != hash_ticket(ticket) or
                    (row.instance_code and row.instance_code != binding.instance_code)):
                continue  
            ticket["feishu_instance_code"] = binding.instance_code
        if ticket["feishu_instance_code"]:
            linked.append((row, ticket))
    if not linked:
        return set()
    with business() as conn:
        approvals = read_approvals(conn, {r.store for r, _ in linked}, min(r.created_at.date() for r, _ in linked))
    return {row.id for row, ticket in linked if (a := approvals.get(ticket["feishu_instance_code"]))
            and a["status"] in ("PENDING", "APPROVED") and same_lines(ticket, a)}


def writeback(db, action):
    from .supply_shipping import business, hash_ticket, read_approvals, same_lines
    row = db.query(SupplyTicket).filter_by(id=-action.ticket_id).with_for_update().first()
    code = (action.result or {}).get("instance_code")
    if not row or action.status != "succeeded" or not code:
        raise HTTPException(409, "缺少门户发货票或成功回执")
    ticket = as_ticket(row)
    if hash_ticket(ticket) != action.payload["fingerprint"] or (row.instance_code and row.instance_code != code):
        raise HTTPException(409, "票内容或审批号不一致，停止回写")
    if row.status == "CANCELLED":
        raise HTTPException(409, "票已取消，不能回写")
    row.instance_code = code
    if row.status != "SENT_UNABSORBED":
        row.status = "SUBMITTED"
        with business() as conn:
            approval = read_approvals(conn, {row.store}, row.created_at.date()).get(code)
        if approval and same_lines(ticket, approval) and approval["status"] == "APPROVED" and approval["fba_codes"]:
            row.status = "SENT_UNABSORBED"
    return row.status
