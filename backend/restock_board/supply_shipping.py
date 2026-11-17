"""Read generator tickets and reconcile exact approvals. Generator ledger stays read-only."""
from collections import Counter
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt
from sqlalchemy import bindparam, inspect, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from auth.models import User
from database import get_db
from config import config
from .supply_access import permission, resolve_scope
from .supply_tracking_models import RestockTrackTask
from .supply_shipping_models import RestockTrackShipment
from .supply_jobs import now_cn

router = APIRouter(prefix="/shipments", tags=["备货发货票"])
MODES = {"AIR": "空运", "TRUCK": "卡航", "SEA": "海运"}
LEDGER = {"DRAFT": "草稿", "EXPORTED": "已导出", "SUBMITTED": "已提交",
          "SENT_UNABSORBED": "已发出待吸收", "ABSORBED": "已吸收", "CANCELLED": "已取消"}


@contextmanager
def business():
    from .supply_jobs import _business_conn, _read_only, _read_write
    conn = _business_conn()
    try:
        _read_only(conn)
        yield conn
    except SQLAlchemyError as exc:
        raise HTTPException(503, "发货台账或审批数据读取失败，请稍后重试") from exc
    finally:
        try:
            _read_write(conn)
        finally:
            conn.close()


def query(conn, sql, params, expanding=()):
    stmt = text(sql)
    for name in expanding:
        stmt = stmt.bindparams(bindparam(name, expanding=True))
    return [dict(r) for r in conn.execute(stmt, params).mappings()]


def shops_for(db, scope):
    rows = scope.query(db.query(RestockTrackTask)).with_entities(
        RestockTrackTask.sid, RestockTrackTask.store_name).distinct().all()
    return {name: str(sid) for sid, name in rows if name}


def can_link(scope, sid):
    return scope.admin or (not scope.readonly and sid in scope.writable_sids)


def approval_claims(db):
    """Existing receipts also protect historical automatic submissions without a binding."""
    from collections import defaultdict
    claims = defaultdict(set)
    tables = inspect(db.connection())
    if tables.has_table(RestockTrackShipment.__tablename__):
        for code, tid in db.query(RestockTrackShipment.instance_code, RestockTrackShipment.ticket_id):
            if code:
                claims[code].add(tid)
    from .supply_ticket_models import SupplyTicket
    if tables.has_table(SupplyTicket.__tablename__):
        for code, tid in db.query(SupplyTicket.instance_code, SupplyTicket.id).filter(SupplyTicket.instance_code.isnot(None)):
            claims[code].add(-tid)
    from .supply_dispatch_models import RestockDispatch
    if tables.has_table(RestockDispatch.__tablename__):
        for tid, result in db.query(RestockDispatch.ticket_id, RestockDispatch.result).filter_by(status="succeeded"):
            if (result or {}).get("instance_code"):
                claims[result["instance_code"]].add(tid)
    return claims


def check_approval_claim(db, ticket_id, code):
    """One approval belongs to one plan across manual, automatic and old receipts."""
    if code and approval_claims(db).get(code, set()) - {ticket_id}:
        raise HTTPException(409, "该审批已属于另一份发货计划，不能重复关联；请核对原计划")
    from shipping_approval.models import ShippingApprovalPlan
    if code and inspect(db.connection()).has_table(ShippingApprovalPlan.__tablename__):
        if db.query(ShippingApprovalPlan.id).filter_by(instance_code=code).first():
            raise HTTPException(409, "该审批属于直出发货计划，不能重复关联到备货跟踪")


def claim_submission(db, action):
    code = (action.result or {}).get("instance_code")
    if action.status != "succeeded" or not code:
        raise HTTPException(409, "缺少成功的审批提交回执，不能回写关联")
    check_approval_claim(db, action.ticket_id, code)
    record = db.query(RestockTrackShipment).filter_by(ticket_id=action.ticket_id).with_for_update().first()
    if record and record.instance_code and (record.instance_code != code or
                                           record.ticket_hash != action.payload["fingerprint"]):
        raise HTTPException(409, "原审批关联或计划内容已变化，停止回写")
    if record is None:
        record = RestockTrackShipment(ticket_id=action.ticket_id, events=[])
        db.add(record)
    if record.instance_code != code:
        record.events = [*(record.events or []), {"before": record.instance_code, "after": code,
            "reason": "门户提交成功回执", "actor": "系统", "at": now_cn().isoformat()}]
    record.instance_code, record.ticket_hash = code, action.payload["fingerprint"]
    record.updated_by, record.updated_at = action.owner_id, now_cn()
    db.flush()  


def hash_ticket(ticket):
    value = {k: ticket.get(k) for k in ("ticket_id", "site_id", "advice_date", "transport_mode", "output_hash")}
    value["lines"] = sorted((l["line_id"], l["asin"], l["amazon_sku"], l["local_sku"], l["qty"])
                            for l in ticket["lines"])
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def same_lines(ticket, approval):
    """An entire ticket must match the entire approval, not a same-SKU partial overlap."""
    if (approval["delivery_store"] != ticket["site_id"] or
            approval["transport_mode"] != MODES.get(ticket["transport_mode"]) or
            not approval.get("start_time") or approval["start_time"].date() < ticket["advice_date"]):
        return False
    expected, actual = Counter(), Counter()
    for row in ticket["lines"]:
        if not row["amazon_sku"] or not row["local_sku"] or not isinstance(row["qty"], int) or row["qty"] <= 0:
            return False
        expected[(row["amazon_sku"], row["local_sku"])] += row["qty"]
    for row in approval["lines"]:
        try:
            qty = Decimal(str(row.get("plan_quantity")))
        except (InvalidOperation, ValueError):
            return False
        if (row["delivery_store"] != ticket["site_id"] or not row["msku"] or not row["sku_code"]
                or not qty.is_finite() or qty <= 0 or int(qty) != qty):
            return False
        actual[(row["msku"], row["sku_code"])] += int(qty)
    return bool(expected) and expected == actual


def read_source(conn, stores, since, ticket_id=None):
    if not stores:
        return [], {}, {}
    params = {"stores": sorted(stores), "since": since, "ticket_id": ticket_id}
    tickets = query(conn, """SELECT ticket_id,ticket_code,site_id,advice_date,transport_mode,status,
        est_total_weight_kg,output_file,output_hash,feishu_instance_code,created_at,updated_at
        FROM shipment_plan_ticket WHERE site_id IN :stores AND advice_date >= :since"""
        + (" AND ticket_id=:ticket_id" if ticket_id else "") + " ORDER BY ticket_id DESC LIMIT 1001",
        params, ("stores",))
    if len(tickets) > 1000:
        raise HTTPException(503, "发货票超过1000张，请缩小日期或店铺范围")
    by_id = {t["ticket_id"]: {**t, "lines": []} for t in tickets}
    if by_id:
        lines = query(conn, """SELECT line_id,ticket_id,asin,amazon_sku,local_sku,chinese_name,qty,absorbed
            FROM shipment_plan_line WHERE ticket_id IN :ids ORDER BY line_id LIMIT 10001""",
            {"ids": list(by_id)}, ("ids",))
        if len(lines) > 10000:
            raise HTTPException(503, "发货明细过多，请缩小范围")
        for line in lines:
            by_id[line["ticket_id"]]["lines"].append(line)
    by_instance = read_approvals(conn, {t["site_id"] for t in tickets}, min((t["advice_date"] for t in tickets), default=since))
    imports = query(conn, """SELECT site_id,MAX(advice_date) latest_date FROM shipment_plan_import
        WHERE site_id IN :stores AND status='COMPLETED' GROUP BY site_id""", params, ("stores",))
    return list(by_id.values()), by_instance, {r["site_id"]: r["latest_date"] for r in imports}


def read_approvals(conn, stores, since, *, ship_date=None):
    approval_params = {"stores": sorted(stores),
                       "since": since}
    date_filter = "start_time >= :since"
    if ship_date is not None:
        
        date_filter = "delivery_date >= :ship_date AND delivery_date < :next_day"
        approval_params.update(ship_date=ship_date, next_day=ship_date + timedelta(days=1))
    approvals = query(conn, """SELECT serial_number,instance_code,status,start_time,delivery_store,
        transport_mode,current_handler,current_node FROM shipping_process
        WHERE delivery_store IN :stores AND """ + date_filter + " ORDER BY start_time DESC LIMIT 2001",
        approval_params, ("stores",)) if stores else []
    if len(approvals) > 2000:
        raise HTTPException(503, "审批记录过多，请缩小日期或店铺范围")
    by_instance = {}
    serials = {}
    for row in approvals:
        if not row["instance_code"]:
            continue
        if row["instance_code"] in by_instance:
            raise HTTPException(503, "审批实例号重复，请先核对源数据")
        row.update(lines=[], fba_codes=[])
        by_instance[row["instance_code"]] = row
        serials[row["serial_number"]] = row
    if serials:
        lines = query(conn, """SELECT serial_number,delivery_store,msku,sku_code,plan_quantity
            FROM sku_details WHERE serial_number IN :ids LIMIT 20001""", {"ids": list(serials)}, ("ids",))
        if len(lines) > 20000:
            raise HTTPException(503, "审批明细过多，请缩小范围")
        for row in lines:
            serials[row["serial_number"]]["lines"].append(row)
        for row in query(conn, "SELECT instance_code,fba_code FROM amz_fba_info WHERE instance_code IN :ids",
                         {"ids": list(by_instance)}, ("ids",)):
            if row["fba_code"]:
                by_instance[row["instance_code"]]["fba_codes"].append(row["fba_code"])
    return by_instance


def view(ticket, approvals, binding=None):
    source_code = ticket.get("feishu_instance_code") or None
    manual_code = binding.instance_code if binding else None
    code = manual_code or source_code
    conflict = bool(source_code and manual_code and source_code != manual_code)
    conflict |= bool(manual_code and binding.ticket_hash != hash_ticket(ticket))
    approval = approvals.get(code)
    candidates = [a for a in approvals.values() if a["status"] not in ("CANCELED", "REJECTED")
                  and a["instance_code"] not in ticket.get("claimed_elsewhere", set()) and same_lines(ticket, a)]
    state = "未核实提交"
    if conflict:
        state = "关联信息已变化，需复核"
    elif code and (not approval or not same_lines(ticket, approval)):
        state = "关联审批缺失或明细不一致"
    elif approval:
        if ticket["status"] == "CANCELLED" and approval["status"] not in ("CANCELED", "REJECTED"):
            state = "台账取消与审批冲突"
        elif approval["status"] in ("CANCELED", "REJECTED"):
            state = "审批已取消" if approval["status"] == "CANCELED" else "审批已驳回"
        elif approval["status"] == "APPROVED":
            state = "已发出" if approval["fba_codes"] else "审批通过，发出待核实"
        elif approval["status"] == "PENDING":
            state = "审批中"
        else:
            state = "审批状态待核实"
    verified = bool(approval and not conflict and same_lines(ticket, approval))
    def brief(a):
        return {"instanceCode": a["instance_code"], "serial": a["serial_number"], "status": a["status"],
                "startedAt": a["start_time"], "handler": a["current_handler"], "node": a["current_node"],
                "fbaCodes": sorted(set(a["fba_codes"]))}
    return {"id": ticket["ticket_id"], "code": ticket["ticket_code"], "store": ticket["site_id"],
        "adviceDate": ticket["advice_date"], "planDate": str(ticket["plan_date"]) if ticket.get("plan_date") else None, "channel": MODES.get(ticket["transport_mode"], "渠道待核"),
        "ledgerStatus": LEDGER.get(ticket["status"], ticket["status"]), "progress": state,
        "quantity": sum(l["qty"] for l in ticket["lines"]), "weightKg": ticket["est_total_weight_kg"],
        "lines": [{"asin": l["asin"], "msku": l["amazon_sku"], "sku": l["local_sku"],
                   "name": l["chinese_name"], "quantity": l["qty"]} for l in ticket["lines"]],
        "approval": brief(approval) if verified else None,
        "candidates": [brief(a) for a in candidates], "version": binding.version if binding else 0,
        "manualLinked": bool(manual_code), "sourceLinked": bool(source_code),
        "fingerprint": hash_ticket(ticket), "events": binding.events if binding else [],
        "fileName": PureWindowsPath(ticket["output_file"]).name if ticket.get("output_file") else None}


def output_root():
    value = os.getenv("RESTOCK_SHIPPING_OUTPUT_ROOT") or config.get("restock_tracking", {}).get("shipping_output_root")
    return Path(value).resolve() if value else None


def load_for(db, user, since, store="", ticket_id=None):
    scope = resolve_scope(user, db)
    stores = shops_for(db, scope)
    if store:
        if store not in stores:
            raise HTTPException(403, "无权查看该店铺的发货票")
        stores = {store: stores[store]}
    with business() as conn:
        if ticket_id is not None and ticket_id > 0:
            tickets, approvals, imports = read_source(conn, stores, since, ticket_id)
        else:
            from .supply_portal_shipping import read_portal
            tickets, approvals, imports = read_portal(db, conn, stores, since, ticket_id)
    if ticket_id and not tickets:
        raise HTTPException(404, "发货票不存在或不在授权范围")
    ready = inspect(db.get_bind()).has_table(RestockTrackShipment.__tablename__)
    bindings = {b.ticket_id: b for b in db.query(RestockTrackShipment).populate_existing().filter(
        RestockTrackShipment.ticket_id.in_([t["ticket_id"] for t in tickets]))} if ready and tickets else {}
    claims = approval_claims(db) if tickets else {}
    for ticket in tickets:
        ticket["claimed_elsewhere"] = {code for code, ids in claims.items() if ids - {ticket["ticket_id"]}}
    return scope, stores, tickets, approvals, imports, bindings, ready


@router.get("")
def listing(start_date: date | None = None, store: str = "", task_id: int | None = None,
            user: User = Depends(permission), db: Session = Depends(get_db)):
    since = start_date or now_cn().date() - timedelta(days=90)
    task = None
    if task_id is not None:
        task = resolve_scope(user, db).query(db.query(RestockTrackTask)).filter_by(id=task_id).first()
        if not task:
            raise HTTPException(404, "备货任务不存在或不在授权范围")
        store, since = task.store_name, task.opened_at.date()
    scope, stores, tickets, approvals, imports, bindings, ready = load_for(db, user, since, store)
    items = []
    for ticket in tickets:
        if task and not any(l["asin"] == task.asin and l["amazon_sku"] == task.seller_sku
                            and l["local_sku"] == task.local_sku for l in ticket["lines"]):
            continue
        item = view(ticket, approvals, bindings.get(ticket["ticket_id"]))
        item.update(canLink=ready and can_link(scope, stores[ticket["site_id"]]),
                    canDownload=bool(ticket.get("portal") or (output_root() and ticket.get("output_hash") and ticket.get("output_file"))))
        items.append(item)
    
    
    progress = None
    if task:
        shipping = task.ship_json or {}
        progress = {"store": task.store_name, "productName": task.product_name,
            "sellerSku": task.seller_sku, "snapshotDate": (task.latest_json or {}).get("snapshot_date"),
            "transit": (task.latest_json or {}).get("transit"),
            "approvals": [{key: a.get(key) for key in (
                "serial", "started_at", "qty", "label", "eta", "current_node", "current_handler", "fba_codes"
            )} for a in (shipping.get("approvals") or [])],
            "suspectedSerials": [a.get("serial") for a in (shipping.get("suspected") or [])]}
    return {"items": items, "taskProgress": progress, "stores": sorted(stores), "latestImports": imports, "bindingReady": ready,
            "checkedAt": now_cn(), "note": "台账状态不等于实际提交。候选审批仅供核对，确认关联后才用于票进度。"}


class LinkInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    version: StrictInt = Field(ge=0)
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    instance_code: str | None = Field(default=None, max_length=64)
    reason: str = Field(min_length=1, max_length=500)
    confirmed: StrictBool


@router.patch("/{ticket_id}/approval")
def link(ticket_id: int, body: LinkInput, user: User = Depends(permission), db: Session = Depends(get_db)):
    scope, stores, tickets, approvals, _, _, ready = load_for(db, user, date(2000, 1, 1), ticket_id=ticket_id)
    ticket = tickets[0]
    if not ready:
        raise HTTPException(503, "发货票关联表未建立，请先完成部署迁移")
    if not can_link(scope, stores[ticket["site_id"]]):
        raise HTTPException(403, "仅店铺负责人或管理员可确认关联")
    if ticket_id < 0:
        from .supply_ticket_models import SupplyTicket
        row = db.query(SupplyTicket).filter_by(id=-ticket_id).with_for_update().populate_existing().one()
        if row.status == "CANCELLED":
            raise HTTPException(409, "已取消的门户票不能关联审批")
    from .supply_dispatch_models import RestockDispatch
    if inspect(db.connection()).has_table(RestockDispatch.__tablename__):
        submission = db.query(RestockDispatch).filter_by(ticket_id=ticket_id).with_for_update().first()
        if submission and submission.status != "prepared":
            raise HTTPException(409, "本票已有门户提交，请通过读取原提交结果核实，不能手工覆盖关联")
    if not body.confirmed or hash_ticket(ticket) != body.fingerprint:
        raise HTTPException(409, "请重新核对发货票明细后确认")
    if ticket.get("feishu_instance_code"):
        raise HTTPException(409, "生成器已有审批实例号，不能在门户覆盖，请核对源台账")
    approval = approvals.get(body.instance_code)
    if body.instance_code and (not approval or not same_lines(ticket, approval)
                              or approval["status"] in ("CANCELED", "REJECTED")):
        raise HTTPException(409, "审批的店铺、渠道、SKU或整票数量不一致，不能关联")
    check_approval_claim(db, ticket_id, body.instance_code)
    record = db.query(RestockTrackShipment).filter_by(ticket_id=ticket_id).with_for_update().first()
    if (record.version if record else 0) != body.version:
        raise HTTPException(409, "关联已被更新，请刷新后重试")
    previous = record.instance_code if record else None
    if record is None:
        record = RestockTrackShipment(ticket_id=ticket_id, events=[])
        db.add(record)
    record.instance_code = body.instance_code
    record.ticket_hash = body.fingerprint
    record.updated_by, record.updated_at = user.id, now_cn()
    record.events = [*(record.events or []), {"before": previous, "after": body.instance_code,
        "reason": body.reason, "actor": user.full_name or user.username, "at": record.updated_at.isoformat()}]
    try:
        db.commit()
    except (IntegrityError, StaleDataError) as exc:
        db.rollback()
        raise HTTPException(409, "该审批已关联其他发货票，或关联被同时更新，请刷新核对") from exc
    return view(ticket, approvals, record)


@router.get("/{ticket_id}/file")
def download(ticket_id: int, user: User = Depends(permission), db: Session = Depends(get_db)):
    _, _, tickets, _, _, _, _ = load_for(db, user, date(2000, 1, 1), ticket_id=ticket_id)
    ticket = tickets[0]
    if ticket.get("portal"):
        from .supply_portal_shipping import attachment
        return attachment(db, ticket_id)
    root = output_root()
    if root is None:
        raise HTTPException(503, "尚未配置生成器发货文件挂载目录")
    if not ticket.get("output_file") or not ticket.get("output_hash"):
        raise HTTPException(409, "发货文件或校验值缺失，请核对生成器导出记录")
    name = PureWindowsPath(ticket["output_file"]).name
    path = (root / ticket["advice_date"].isoformat() / "发货计划" / name).resolve()
    if not path.is_relative_to(root) or path.suffix.lower() != ".xlsx":
        raise HTTPException(409, "发货文件路径不合法")
    try:
        with path.open("rb") as stream:
            data = stream.read(25 * 1024 * 1024 + 1)
    except OSError as exc:
        raise HTTPException(503, "发货文件暂时不可读取，请检查挂载和文件是否存在") from exc
    if len(data) > 25 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != ticket["output_hash"]:
        raise HTTPException(409, "发货文件与导出记录不一致或过大，请重新核对")
    from urllib.parse import quote
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}"})
