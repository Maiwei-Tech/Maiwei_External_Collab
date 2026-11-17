"""补货链路接口。门禁与「加入采购清单」后端一致:菜单 + 店铺可见范围。只读写门户 PG。"""
from collections import Counter
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from auth.models import User
from database import get_db
from portal.menu_access import require_any_menu
from restock_board.router import _get_engine, _resolve_user_sid_filter
from restock_chain import calc, service
from restock_chain.models import CalendarEvent, ChainResult, ProductEvent, PurchaseCycle
from restock_chain.schemas import EventOverrideBody, PurchaseCycleBody, SummaryRequest

router = APIRouter(prefix="/api/restock-chain", tags=["补货链路"])
permission = require_any_menu("amz_restock_workbench", "amz")


def _allowed(user, db):
    """None = 不限(管理员);set = 可见 sid(空 set = 无可见店铺,一律拒)。"""
    with _get_engine().connect() as conn:
        allowed = _resolve_user_sid_filter(user, db, conn, None)
    return None if allowed is None else {str(v) for v in allowed}


def _check(allowed, sid):
    if allowed is not None and str(sid) not in allowed:
        raise HTTPException(403, "无权访问该店铺")


def _today():
    from restock_board.supply_jobs import now_cn
    return now_cn().date()


@router.get("/product")
def product(sid: str = Query(..., max_length=32), asin: str = Query(..., max_length=32),
            seller_sku: str = Query(..., max_length=128), user: User = Depends(permission),
            db: Session = Depends(get_db)):
    sid = sid.strip()
    _check(_allowed(user, db), sid)
    row = db.get(ChainResult, (sid, asin.strip().upper(), seller_sku.strip()))
    if row is None:
        return {"status": "no_data"}
    return service.chain_view(db, row, _today())


@router.post("/queue-summary")
def queue_summary(body: SummaryRequest, user: User = Depends(permission), db: Session = Depends(get_db)):
    allowed = _allowed(user, db)
    items = []
    for o in body.offers:
        sid = o.sid.strip()
        if allowed is not None and sid not in allowed:
            continue
        row = db.get(ChainResult, (sid, o.asin.strip().upper(), o.seller_sku.strip()))
        if row and row.result_json:
            items.append(dict(sid=row.sid, asin=row.asin, sellerSku=row.seller_sku,
                              **service.summary(row.result_json)))
    return {"items": items}


@router.put("/purchase-cycle")
def put_purchase_cycle(body: PurchaseCycleBody, user: User = Depends(permission), db: Session = Depends(get_db)):
    allowed = _allowed(user, db)
    sids = {r.sid for r in db.query(ChainResult.sid).filter(ChainResult.local_sku == body.sku)}
    if not sids:
        raise HTTPException(404, "没有这个本地 SKU 的链路数据")
    if allowed is not None and not (sids & allowed):
        raise HTTPException(403, "无权修改该产品")
    row = db.get(PurchaseCycle, body.sku) or PurchaseCycle(sku=body.sku)
    if body.adopt:
        if row.suggested_days is None:
            raise HTTPException(409, "还没有统计建议值")
        row.adopted_days, row.manual_days = row.suggested_days, None
    else:
        row.manual_days = body.days  
    row.updated_by, row.updated_at = getattr(user, "username", None), datetime.now()
    db.add(row)
    db.commit()
    return service.purchase_view(db, body.sku)


@router.put("/product-event")
def put_product_event(body: EventOverrideBody, user: User = Depends(permission), db: Session = Depends(get_db)):
    sid = body.sid.strip()
    _check(_allowed(user, db), sid)
    if db.get(CalendarEvent, body.event_id) is None:
        raise HTTPException(404, "事件不存在")
    key = dict(sid=sid, asin=body.asin.strip().upper(), seller_sku=body.seller_sku.strip(),
               event_id=body.event_id)
    row = db.query(ProductEvent).filter_by(**key).first() or ProductEvent(
        **key, auto_join=False, basis="none", judged_at=datetime.now())
    row.override_join = body.join
    row.override_reason = body.reason.strip() or None
    row.override_by, row.override_at = getattr(user, "username", None), datetime.now()
    db.add(row)
    db.commit()
    return {"eventId": body.event_id, "override": row.override_join, "overrideReason": row.override_reason}


@router.get("/calendar")
def calendar(user: User = Depends(permission), db: Session = Depends(get_db)):
    allowed = _allowed(user, db)
    today = _today()
    affected = {}
    for r in db.query(ChainResult).filter(ChainResult.target_event_id.isnot(None)):
        if allowed is None or r.sid in allowed:
            affected.setdefault(r.target_event_id, Counter())[r.channel] += 1
    stops = service.load_stops(db)
    out = []
    for e in db.query(CalendarEvent).order_by(CalendarEvent.start_date):
        item = dict(id=e.id, kind=e.kind, site=e.site, name=e.name, start=e.start_date.isoformat(),
                    end=e.end_date.isoformat(), note=e.note, affected=dict(affected.get(e.id, {})))
        if e.kind == "demand_peak" and e.end_date >= today and e.site:
            need = e.start_date - timedelta(days=e.deal_lead_days or 0)
            item["deadlines"] = {
                ch: calc.channel_deadline(need, t["days"], calc.DEFAULT_PURCHASE_DAYS, "order", stops)[0].isoformat()
                for ch, t in service.transit_for_site(db, e.site).items()}
        out.append(item)
    return {"events": out, "today": today.isoformat()}
