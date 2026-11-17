"""Preview -> explicit one-time submission -> recover receipt -> idempotent ledger writeback."""
from datetime import date
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from auth.models import User
from database import get_db
from feishu.user_map import get_feishu_uid
from . import supply_shipping as shipping, supply_dispatch_feishu as fs
from .supply_access import permission
from .supply_dispatch_models import RestockDispatch
from .supply_jobs import now_cn
from .supply_dispatch_ledger import writeback

router = APIRouter(prefix="/shipments", tags=["备货发货审批提交"])


def ready(db):
    if not inspect(db.connection()).has_table(RestockDispatch.__tablename__):
        raise HTTPException(503, "发货提交记录表未就绪，请先完成部署迁移142")


def ticket_for(db, user, ticket_id):
    scope, stores, tickets, approvals, _, bindings, _ = shipping.load_for(db, user, date(2000, 1, 1), ticket_id=ticket_id)
    ticket = tickets[0]
    if ticket_id < 0:
        from .supply_ticket_models import SupplyTicket
        from .supply_portal_shipping import as_ticket
        stored = db.query(SupplyTicket).filter_by(id=-ticket_id).with_for_update().populate_existing().one()
        ticket = {**ticket, **as_ticket(stored)}
    if not shipping.can_link(scope, stores[ticket["site_id"]]):
        raise HTTPException(403, "仅店铺负责人或管理员可办理发货提交")
    return ticket, shipping.view(ticket, approvals, bindings.get(ticket_id))


def output(row):
    return {"ticketId": row.ticket_id, "requestId": row.request_id, "status": row.status,
            "version": row.version, "preview": row.payload, "result": row.result, "updatedAt": row.updated_at}


class Prepare(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    ship_date: date
    battery: str = Field(pattern="^(是|否)$")
    transport_preference: str = Field(pattern="^(cost|speed|stable|urgent)$")
    requirements: str = Field(default="", max_length=500)
    note: str = Field(default="", max_length=500)


class Execute(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: StrictInt = Field(ge=1)
    confirmed: StrictBool


def identity(user, cfg):
    uid = get_feishu_uid(user.username)
    department = cfg.get("operator_departments", {}).get(str(user.id))
    if not uid or not department:
        raise HTTPException(409, "当前登录人员缺少飞书账号映射或已核实的发起部门配置")
    return uid, department


def eligible(ticket, item):
    if ticket["status"] != "EXPORTED" or item["sourceLinked"] or item["manualLinked"] or item["candidates"]:
        raise HTTPException(409, "票不是未提交的已导出票，或已有审批关联/候选，请先核对原审批，避免重复提交")


@router.get("/{ticket_id}/submission")
def result(ticket_id: int, user: User = Depends(permission), db: Session = Depends(get_db)):
    ticket_for(db, user, ticket_id)
    ready(db)
    row = db.get(RestockDispatch, ticket_id)
    return {"action": output(row) if row else None}


@router.post("/{ticket_id}/submission/preview")
def prepare(ticket_id: int, body: Prepare, user: User = Depends(permission), db: Session = Depends(get_db)):
    ready(db)
    ticket, item = ticket_for(db, user, ticket_id)
    eligible(ticket, item)
    cfg = fs.settings(db)
    uid, department = identity(user, cfg)
    _, preference_label = fs.preference(cfg["approval_code"], body.transport_preference)
    if body.ship_date < now_cn().date():
        raise HTTPException(409, "发货日期不能早于今天")
    if ticket.get("portal") and body.ship_date != ticket["plan_date"]:
        raise HTTPException(409, f"审批发货日期应与已留档Excel一致：{ticket['plan_date']}；需要改期请取消未提交票后重新凑票")
    country = {"UK": "英国", "DE": "德国", "AU": "澳洲"}.get(ticket["site_id"].rsplit("-", 1)[-1])
    if not country or ticket["transport_mode"] not in fs.LANES:
        raise HTTPException(409, "店铺国家或运输渠道不在已支持范围")
    shipping.download(ticket_id, user, db)  
    fingerprint = shipping.hash_ticket(ticket)
    definition = fs.definition(fs.token(), cfg["approval_code"])
    row = db.query(RestockDispatch).filter_by(ticket_id=ticket_id).with_for_update().first()
    if row and row.status != "prepared":
        raise HTTPException(409, "本票已有提交尝试，请读取原结果，不能新建提交")
    if row and row.owner_id != user.id:
        raise HTTPException(409, "本票已有其他人员的提交预览，请由原人员办理")
    if row is None:
        row = RestockDispatch(ticket_id=ticket_id, request_id=str(uuid.uuid4()), owner_id=user.id)
        db.add(row)
    row.status, row.result, row.updated_at = "prepared", {}, now_cn()
    row.payload = {"fingerprint": fingerprint, "approval_code": cfg["approval_code"], "definition_hash": definition,
        "user_id": uid, "department_id": department, "applicant": user.full_name or user.username,
        "department_name": cfg.get("operator_department_names", {}).get(str(user.id)) or department,
        "approval_name": cfg.get("approval_name") or cfg["approval_code"], "user_note": body.note,
        "store": ticket["site_id"], "country": country, "lane": ticket["transport_mode"],
        "ship_date": body.ship_date.isoformat(), "battery": body.battery, "requirements": body.requirements,
        "transport_preference": body.transport_preference, "transport_preference_label": preference_label,
        "note": f"{ticket['ticket_code']} {body.note}".strip(), "quantity": item["quantity"],
        "file_name": ticket["ticket_code"] + ".xlsx"}
    try:
        db.commit()
    except (IntegrityError, StaleDataError):
        db.rollback()
        raise HTTPException(409, "已有并发预览，请刷新核对") from None
    return output(row)


def reconcile(db, row):
    try:
        
        
        with db.begin_nested():
            shipping.claim_submission(db, row)
            if row.ticket_id < 0:
                from .supply_portal_shipping import writeback as portal_writeback
                state = portal_writeback(db, row)
            else:
                state = writeback(row)
            db.flush()
        row.result = {**row.result, "ledgerStatus": state, "ledgerError": None}
    except Exception:
        
        row.result = {**row.result, "ledgerError": "发货台账尚未回写成功，请核对票内容或稍后读取原结果重试"}
    row.updated_at = now_cn()
    db.commit()


@router.post("/{ticket_id}/submission/execute")
def execute(ticket_id: int, body: Execute, user: User = Depends(permission), db: Session = Depends(get_db)):
    ready(db)
    ticket, item = ticket_for(db, user, ticket_id)
    cfg = fs.settings(db)
    row = db.query(RestockDispatch).filter_by(ticket_id=ticket_id).with_for_update().first()
    if not row or row.owner_id != user.id:
        raise HTTPException(403, "只能提交本人的已保存预览")
    if row.status != "prepared":
        return output(row)  
    if row.version != body.version or not body.confirmed:
        raise HTTPException(409, "请刷新预览并明确确认发起人、附件和审批内容")
    ticket, item = ticket_for(db, user, ticket_id)
    eligible(ticket, item)
    if (shipping.hash_ticket(ticket) != row.payload["fingerprint"] or
            cfg["approval_code"] != row.payload["approval_code"] or
            identity(user, cfg) != (row.payload["user_id"], row.payload["department_id"]) or
            row.payload["ship_date"] < now_cn().date().isoformat()):
        raise HTTPException(409, "票、账号、部门或日期已变化，请重新预览")
    if not row.payload.get("transport_preference"):
        raise HTTPException(409, "旧预览缺少运输要求，请返回修改并重新预览")
    data = shipping.download(ticket_id, user, db).body
    access = fs.token()
    if fs.definition(access, cfg["approval_code"]) != row.payload["definition_hash"]:
        raise HTTPException(409, "审批定义已变化，请重新预览")
    from shipping_approval.dedup import reserve_restock
    try:
        reserve_restock(db, ticket, row)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "相同计划已有并发提交，请读取原结果") from None
    row.status, row.updated_at = "submitting", now_cn()
    db.commit()  
    try:
        attachment = fs.upload(access, row.payload["file_name"], data)
    except Exception:
        
        row.status = "prepared"
        row.result = {"note": "附件上传未完成，尚未调用审批创建；请重新核对后提交"}
        row.updated_at = now_cn()
        db.commit()
        return output(row)
    try:
        row.result = {"attachment_code": attachment}
        db.commit()
        payload = row.payload
        code = fs.create(access, payload, row.request_id, attachment)
        if not isinstance(code, str) or not code:
            raise ValueError("missing receipt")
        row.status, row.result = "succeeded", {**row.result, "instance_code": code}
        row.updated_at = now_cn()
        db.commit()  
    except Exception:
        db.rollback()
        row = db.get(RestockDispatch, ticket_id)
        if row.status != "succeeded":
            row.status = "unknown"
            row.result = {**row.result, "note": "提交结果待核实，仅能读取原结果，不会自动重发"}
            db.commit()
        return output(row)
    from shipping_approval.receipts import remember_number
    remember_number(db, row, access, code, payload)
    reconcile(db, row)
    return output(row)


@router.post("/{ticket_id}/submission/recover")
def recover(ticket_id: int, user: User = Depends(permission), db: Session = Depends(get_db)):
    ready(db)
    ticket_for(db, user, ticket_id)
    row = db.query(RestockDispatch).filter_by(ticket_id=ticket_id).with_for_update().first()
    if not row:
        raise HTTPException(404, "本票没有门户提交记录")
    if row.status in ("submitting", "unknown"):
        data = fs.recover(fs.token(), row.request_id)
        if (not data.get("instance_code") or data.get("approval_code") != row.payload["approval_code"]
                or data.get("user_id") != row.payload["user_id"]):
            raise HTTPException(409, "原提交结果仍未确认，或发起人与审批定义不一致；不能重发")
        receipt = {k: v for k, v in row.result.items() if k != "note"}
        row.status, row.result = "succeeded", {**receipt, "instance_code": data["instance_code"],
                                               "serial_number": data.get("serial_number")}
        row.updated_at = now_cn()
        db.commit()
    if row.status == "succeeded":
        reconcile(db, row)
    return output(row)


def sync_receipts(db):
    """Scheduler calls only for this module's successful submissions; no legacy repair."""
    from shipping_approval.settings import effective_settings
    if not effective_settings(db).get("enabled"):
        return
    if not inspect(db.connection()).has_table(RestockDispatch.__tablename__):
        return
    ids = [r[0] for r in db.query(RestockDispatch.ticket_id).filter_by(status="succeeded")]
    for ticket_id in ids:
        
        
        if ticket_id < 0:
            from .supply_ticket_models import SupplyTicket
            db.query(SupplyTicket).filter_by(id=-ticket_id).with_for_update().first()
        row = db.query(RestockDispatch).populate_existing().filter_by(ticket_id=ticket_id).with_for_update().first()
        if row.result.get("ledgerStatus") not in ("SENT_UNABSORBED", "ABSORBED"):
            reconcile(db, row)
