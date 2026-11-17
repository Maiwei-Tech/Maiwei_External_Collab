"""Current store/operator authorization on every incident read and mutation."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from auth.models import User
from database import get_db
from portal.menu_access import require_any_menu
from sqlalchemy.orm import Session
from .incidents import ProductIncident, IncidentCreate, IncidentUpdate, create_incident, update_incident, serialize

router = APIRouter(prefix='/api/restock-board/incidents', tags=['经营紧急事项'])
menu = require_any_menu('amz_restock_workbench', 'amz')


def authorized_shops(db, user):
    from mwkj2_api.inventory_router import _get_engine, _resolve_sid_filter, _resolve_restock_operator_scope
    from .weekly_focus_api import canonical_owners
    with _get_engine().connect() as conn:
        sids = _resolve_sid_filter(user, db, conn)
        names = _resolve_restock_operator_scope(user, db)
        rows = conn.execute(text('SELECT sid,Shop_Name,Merchandising FROM amz_shop_list')).mappings().all()
    owners = canonical_owners(db, [r['Merchandising'] for r in rows])
    return {str(r['sid']): dict(shop=r['Shop_Name'] or '', operator=r['Merchandising'] or '',
                              owner_id=owners.get(r['Merchandising'])) for r in rows
            if (sids is None or str(r['sid']) in {str(s) for s in sids})
            and (names is None or r['Merchandising'] in names)}


def allowed_query(db, shops):
    
    
    return db.query(ProductIncident).filter(ProductIncident.sid.in_(list(shops)))


@router.get('')
def list_incidents(page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
                   resolved: bool = False, incident_id: int | None = None,
                   user: User = Depends(menu), db: Session = Depends(get_db)):
    try:
        q = allowed_query(db, authorized_shops(db, user))
        if incident_id is not None:
            q = q.filter(ProductIncident.id == incident_id)
        else:
            q = q.filter(ProductIncident.status == 'resolved') if resolved else q.filter(ProductIncident.status != 'resolved')
        total = q.count()
        rows = q.order_by(ProductIncident.priority, ProductIncident.due_at, ProductIncident.id).offset((page-1)*size).limit(size).all()
        return dict(total=total, items=[serialize(r) for r in rows])
    except SQLAlchemyError as exc:
        raise HTTPException(503, '紧急事项存储暂不可用，请确认部署迁移已完成') from exc


@router.post('')
def report_incident(payload: IncidentCreate, user: User = Depends(menu), db: Session = Depends(get_db)):
    from mwkj2_api.inventory_router import _get_engine
    try:
        shop = authorized_shops(db, user).get(payload.sid)
        if not shop or not shop['owner_id']:
            raise HTTPException(403, '商品不在授权范围或责任运营未唯一绑定')
        with _get_engine().connect() as conn:
            found = conn.execute(text('SELECT 1 FROM listing WHERE sid=:sid AND asin=:asin AND seller_sku=:sku AND is_delete=0 LIMIT 1'),
                dict(sid=payload.sid, asin=payload.asin.upper(), sku=payload.seller_sku)).first()
        if not found:
            raise HTTPException(422, '未找到该店铺下的商品，请重新选择')
        row, created = create_incident(db, payload, user.id, shop)
        from . import incident_notifications
        notification = incident_notifications.prepare(db, row, user.id) if created else None
        db.commit()
        result = dict(created=created, item=serialize(row))
        if notification:
            result['notification'] = incident_notifications.deliver(db, notification)
        return result
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(503, '紧急事项保存失败，请确认部署迁移已完成后重试') from exc


@router.post('/{incident_id}/actions')
def act(incident_id: int, payload: IncidentUpdate, user: User = Depends(menu), db: Session = Depends(get_db)):
    try:
        row = allowed_query(db, authorized_shops(db, user)).filter(ProductIncident.id == incident_id).with_for_update().first()
        if not row:
            raise HTTPException(404, '事项不存在或无权访问')
        update_incident(row, payload, user.id)
        db.commit()
        return serialize(row)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(503, '紧急事项保存失败，请稍后重试') from exc
