"""同一PO/SKU的意见按明确来货范围关联，不把整单数量扣到首箱。"""
from collections import defaultdict
from uuid import uuid4

from sqlalchemy import inspect

from . import service, workflow as w, handoffs
from .models import WarehouseExceptionResolution as Resolution, WarehouseExceptionWorkEvent as Event, WarehouseResolutionHandoff as Handoff


def _rows(db, exc):
    from purchase_warehouse.qc.models import WarehouseQcItem as Item
    connection=db.connection()
    schema=connection.get_execution_options().get("schema_translate_map",{}).get(None)
    if not inspect(connection).has_table(Item.__tablename__,schema=schema):
        return []
    return db.query(Item).filter_by(exception_id=exc.id).order_by(Item.id).all()


def _latest(db, eid):
    result={}
    for event in db.query(Event).filter_by(exception_id=eid,action="opinion_scope").order_by(Event.id):
        result[event.payload_json["resolution_id"]]=event
    return result


def options(db, exc, *, excluding=None):
    if not w.available(db):
        return []
    from purchase_warehouse.qc.termination import coverage_quantity
    from purchase_warehouse.qc.models import WarehouseQcUnit as Unit
    rows=_rows(db,exc); scopes=w._scope_events(db,exc.id)
    grouped={}
    for row in rows:
        original=coverage_quantity(row,exc)
        if original is None:
            continue  
        root=w._scope_item_id(db,row)
        extra=scopes.get(root)
        unit=db.get(Unit,row.unit_id) if row.unit_id else None
        option={"qc_item_id":root,"row_id":row.id,"unit_id":row.unit_id,
            "sku":row.sku,"order_sn":row.order_sn,"logistics_no":row.logistics_no,
            "capacity":original+(extra.payload_json["additional_quantity"] if extra else 0),
            "active":bool(unit and unit.status!="已终止")}
        previous=grouped.get(root)
        if previous is None or option["active"] or not previous["active"]:
            grouped[root]=option
    latest=_latest(db,exc.id)
    allocated=defaultdict(int)
    for res in db.query(Resolution).filter_by(exception_id=exc.id):
        if res.id==excluding:
            continue
        sources=(latest[res.id].receipt_json["allocations"] if res.id in latest else
                 [{"qc_item_id":next(iter(grouped)),"quantity":res.quantity}] if len(grouped)==1 else [])
        for item in sources:
            allocated[item["qc_item_id"]]+=item["quantity"]
    for root,option in grouped.items():
        option["available_quantity"]=max(0,option["capacity"]-allocated[root])
    return list(grouped.values())


def allocations(db, res):
    latest=_latest(db,res.exception_id).get(res.id)
    if latest:
        return latest.receipt_json["allocations"],latest.id
    exc=w._exception(db,res.exception_id)
    choices=options(db,exc,excluding=res.id)
    if len(choices)==1:
        return [{"qc_item_id":choices[0]["qc_item_id"],"quantity":res.quantity}],None
    return None,None


def prepare(db, exc, quantity, supplied, *, excluding=None):
    if not w.available(db):
        return None
    choices=options(db,exc,excluding=excluding)
    if not choices:
        if supplied:
            raise w.Conflict("原意见尚未关联明确实物范围，不能用其他货品代替")
        return None
    if not supplied:
        if len(choices)!=1:
            raise w.Conflict("同一异常关联多批来货，请明确本条意见对应的来货与数量")
        supplied=[{"qc_item_id":choices[0]["qc_item_id"],"quantity":quantity}]
    supplied=[s.model_dump() if hasattr(s,"model_dump") else s for s in supplied]
    if sum(s["quantity"] for s in supplied)!=quantity:
        raise w.Conflict("各批分配数量合计须等于本条意见数量；不清楚时先保留原意见待核对")
    normalized=[];seen=set()
    for item in supplied:
        choice=next((c for c in choices if item["qc_item_id"] in (c["qc_item_id"],c["row_id"])),None)
        if choice is None or choice["qc_item_id"] in seen:
            raise w.Conflict("来货范围不属于原异常，或同一批原货被重复选择")
        seen.add(choice["qc_item_id"])
        if item["quantity"]>choice["available_quantity"]:
            raise w.Conflict("本条意见超过该批已确认且尚未分配的处理范围，请先核对每批数量")
        normalized.append({"qc_item_id":choice["qc_item_id"],"quantity":item["quantity"]})
    return normalized


def record(db, exc, res, sources, user, *, request=None):
    if sources is None:
        return None
    data=(request.model_dump(mode="json") if request is not None else {"request_id":str(uuid4())})
    data.update(resolution_id=res.id,exception_id=exc.id)
    if request is None:
        data["allocations"]=sources
    return w._append(db,"opinion_scope",data,{"resolution_id":res.id,"allocations":sources,
        "message":"原意见的来货范围已记录；仅为人工核对关联，不代表实际退货或入库已完成"},user,eid=exc.id)


def set_scope(db,rid,request,user):
    from purchase_warehouse.qc.quantity_batches import lock_request
    w._require(db);lock_request(db,request.request_id)
    exc,res,h=handoffs.lock_resolution(db,rid)
    if not w._can_decide(exc,user):
        raise PermissionError("原意见来货范围由该异常的采购或运营负责人核对")
    data=request.model_dump(mode="json")|{"resolution_id":rid,"exception_id":exc.id}
    saved=w._request(db,request.request_id,"opinion_scope",data,user)
    if saved:
        return saved.receipt_json
    latest=_latest(db,exc.id).get(rid)
    if request.expected_event_id!=(latest.id if latest else None) or request.expected_decision_revision!=(h.decision_revision if h else 0):
        raise w.Conflict("原意见或来货关联已变化，请保留输入并重新核对")
    sources=prepare(db,exc,res.quantity,request.allocations,excluding=rid)
    if sources is None:
        raise w.Conflict("原意见暂无可明确关联的实物范围")
    if any(any(a["resolution_id"]==rid for a in event.receipt_json.get("allocations",[]))
           for event in w._active_rounds(db,[exc.id]).values()):
        raise w.Conflict("原意见已用于仓库整轮核对，请先恢复仍在场的原货，再更正关联")
    return record(db,exc,res,sources,user,request=request)


def deduction(db, unit_id):
    """只在有新版事实/范围时接管；旧票沿既有口径，歧义明确未知。"""
    if not w.available(db):
        return None
    from purchase_warehouse.qc.models import WarehouseQcItem as Item
    rows=db.query(Item).filter_by(unit_id=unit_id).all()
    eids={r.exception_id for r in rows if r.exception_id}
    if not eids or not db.query(Event.id).filter(Event.exception_id.in_(eids)).first():
        return None
    roots={w._scope_item_id(db,r):r.sku for r in rows}
    result={"gone":{},"pending":0}
    for res in db.query(Resolution).filter(Resolution.exception_id.in_(eids)):
        if res.goods_disposition not in ("退回供应商","报废","留仓待定") and not res.return_decision:
            continue
        sources,_=allocations(db,res)
        if sources is None:
            result["unconfirmed"]=True
            continue
        for item in sources:
            sku=roots.get(item["qc_item_id"])
            if not sku:
                continue
            if res.goods_disposition=="留仓待定":
                result["pending"]+=item["quantity"]
            else:
                result["gone"][sku]=result["gone"].get(sku,0)+item["quantity"]
    return result


def reported_quantity(db, unit_id):
    if not w.available(db):
        return False,None
    from purchase_warehouse.qc.models import WarehouseQcItem as Item
    rows=db.query(Item).filter_by(unit_id=unit_id).all()
    eids={r.exception_id for r in rows if r.exception_id}
    if not eids or not db.query(Event.id).filter(Event.exception_id.in_(eids)).first():
        return False,None
    linked=[r for r in rows if r.exception_id]
    return True,(None if any(r.exception_quantity is None for r in linked)
                 else sum(r.exception_quantity for r in linked))


def qc_assignee(db,exc,res):
    if not w.available(db):
        return False,None
    latest=_latest(db,exc.id).get(res.id)
    if latest is None:
        return False,None
    from purchase_warehouse.qc.models import WarehouseQcUnit as Unit
    rows=_rows(db,exc);people=set()
    for allocation in latest.receipt_json["allocations"]:
        members=[r for r in rows if w._scope_item_id(db,r)==allocation["qc_item_id"]]
        active = [r for r in members if r.unit_id and (unit := db.get(Unit, r.unit_id)) and unit.status != "已终止"]
        if active:
            members = active
        people_for_source=set()
        for row in members:
            unit=db.get(Unit,row.unit_id) if row.unit_id else None
            uid=(unit.qc_started_by if unit else None) or row.qc_user_id or row.precheck_by
            if uid:
                people_for_source.add(uid)
        if not people_for_source:
            event=db.query(Event).filter(Event.action=="report",Event.qc_item_id.in_([r.id for r in members]))\
                .order_by(Event.id.desc()).first()
            if event:
                people_for_source.add(event.actor_id)
            elif any(r.id==exc.source_ref for r in members) and exc.reported_by:
                people_for_source.add(exc.reported_by)
        if len(people_for_source)!=1:
            return True,None
        people.update(people_for_source)
    return True,next(iter(people)) if len(people)==1 else None
