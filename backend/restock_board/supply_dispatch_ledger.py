"""Idempotent writeback for Portal-created receipts only; never adjusts reservation/line quantities."""
import json
from sqlalchemy import text
from fastapi import HTTPException
from .supply_shipping import hash_ticket, read_source, same_lines


def update(conn, action):
    code = (action.result or {}).get("instance_code")
    if action.status != "succeeded" or not code:
        raise HTTPException(409, "没有成功提交回执，不能回写生成器")
    lock = " FOR UPDATE" if conn.dialect.name != "sqlite" else ""
    ticket = conn.execute(text("SELECT * FROM shipment_plan_ticket WHERE ticket_id=:id" + lock),
                          {"id": action.ticket_id}).mappings().first()
    if not ticket:
        raise HTTPException(409, "生成器发货票已不存在")
    ticket = dict(ticket)
    ticket["lines"] = [dict(r) for r in conn.execute(text(
        "SELECT * FROM shipment_plan_line WHERE ticket_id=:id" + lock), {"id": action.ticket_id}).mappings()]
    if hash_ticket(ticket) != action.payload["fingerprint"]:
        raise HTTPException(409, "票内容已变化，停止回写，请核对原提交")
    old_code = ticket.get("feishu_instance_code")
    if old_code and old_code != code:
        raise HTTPException(409, "生成器已有不同审批号，停止回写")
    before = ticket["status"]
    if before not in ("EXPORTED", "SUBMITTED", "SENT_UNABSORBED", "ABSORBED"):
        raise HTTPException(409, "票已取消或不处于可回写状态，请人工核对")
    if before in ("SENT_UNABSORBED", "ABSORBED"):
        if old_code != code:
            raise HTTPException(409, "已发出票缺少一致审批号，不能补写")
        return before
    target = "SUBMITTED"
    _, approvals, _ = read_source(conn, {ticket["site_id"]}, ticket["advice_date"], action.ticket_id)
    approval = approvals.get(code)
    if approval and same_lines(ticket, approval) and approval["status"] == "APPROVED" and approval["fba_codes"]:
        target = "SENT_UNABSORBED"
    if before == target and old_code == code:
        return target
    conn.execute(text("UPDATE shipment_plan_ticket SET status=:status,feishu_instance_code=:code WHERE ticket_id=:id"),
                 {"status": target, "code": code, "id": action.ticket_id})
    conn.execute(text("""INSERT INTO shipment_plan_event
        (entity_type,entity_id,event_type,detail_json,operator) VALUES ('ticket',:id,:event,:detail,'portal_restock')"""),
        {"id": action.ticket_id, "event": "SENT" if target == "SENT_UNABSORBED" else "SUBMIT",
         "detail": json.dumps({"from": before, "to": target, "feishu_instance_code": code,
                               "portal_request_id": action.request_id})})
    return target


def writeback(action):
    from .supply_jobs import _business_conn, _read_write
    conn = _business_conn()
    try:
        _read_write(conn)
        with conn.begin():
            return update(conn, action)
    finally:
        conn.close()
