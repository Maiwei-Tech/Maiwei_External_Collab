"""Human-operated lifecycle endpoints. Mount under /api/store-lifecycle."""
from datetime import date, datetime, timezone
from typing import Literal
from hashlib import sha256
import json
from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session
from database import get_db
from portal.menu_access import require_menu
from stores.models import Store, user_store_acl
from auth.models import User
from . import acl, identity_reconciliation as identities, service
from . import monitor_membership
from .identity_match import marketplace_filter, marketplace_label
from .schemas import MonitoringChange
from .models import StoreProfile, LifecycleEvent, NurtureDay, BenefitRecord, BenefitProfile
from .monitor_membership import monitored_filter
from .schemas import BulkConnect, ProfileCreate, EventWrite, EvidenceWrite, DayVerify, BenefitCreate, BenefitVerify
from .sources import snapshot_map, shop_snapshot
from .overview import actionable_count, review_flags, matches_issue, summarize

router = APIRouter(tags=['店铺全周期管理'])
current_user = require_menu('store_lifecycle')


def commit(db):
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '记录已存在或身份冲突，请刷新核对')


@router.get('/capabilities')
def capabilities(user=Depends(current_user)):
    return {'capabilities': {key: acl.has_capability(user, key) for key in ('manage', 'finance', 'ads', 'configure')},
            'nurture_rules': service.rules()}


def amazon_stores(db, user):
    acl.require_capability(user, 'manage')
    return db.query(Store).filter(Store.id.in_(acl.visible_store_ids(db, user)),
                                  Store.status == 'active',
                                  func.lower(Store.platform).in_(['amazon', 'amz', '亚马逊']))


@router.get('/store-candidates')
@router.get('/shop-candidates')
def store_candidates(q: str = Query('', max_length=120), page: int = Query(1, ge=1), size: int = Query(100, ge=1, le=100),
                     db: Session = Depends(get_db), user=Depends(current_user)):
    """Explicit initialization choices. Reading never silently creates profiles."""
    mapped = db.query(StoreProfile.portal_store_id).filter(StoreProfile.portal_store_id.is_not(None))
    query = amazon_stores(db, user).filter(~Store.id.in_(mapped))
    if q:
        query = query.filter(Store.name.contains(q, autoescape=True))
    total = query.count()
    stores = query.order_by(Store.id).offset((page - 1) * size).limit(size).all()
    return {'items': [{'id': row.id, 'name': row.name, 'region': row.region, 'platform': row.platform, 'owner_user_id': row.owner_user_id,
                       'marketplace_label': marketplace_label(row.region),
                       'status': row.status} for row in stores], 'total': total, 'page': page, 'size': size}


def bulk_plan(db, user, *, lock=False):
    mapped = db.query(StoreProfile.portal_store_id).filter(StoreProfile.portal_store_id.is_not(None))
    query = (amazon_stores(db, user).filter(~Store.id.in_(mapped))
             .with_entities(Store.id, Store.name, Store.region, Store.owner_user_id).order_by(Store.id))
    if lock:
        query = query.with_for_update()
    stores = query.all()
    
    linked = {r[0] for r in mapped.filter(StoreProfile.portal_store_id.in_([s.id for s in stores]))} if lock else set()
    temporary_names = {r[0].strip().casefold() for r in db.query(StoreProfile.name).filter(
        StoreProfile.portal_store_id.is_(None))}
    ready, review = [], []
    for store in stores:
        if store.id not in linked:
            (review if store.name.strip().casefold() in temporary_names else ready).append(store)
    fingerprint = sha256(json.dumps([list(s) for s in ready], ensure_ascii=False).encode()).hexdigest()
    return ready, review, fingerprint


@router.get('/bulk-connect')
def preview_bulk_connect(db: Session = Depends(get_db), user=Depends(current_user)):
    ready, review, preview = bulk_plan(db, user)
    return {'stores': [{'id': s.id, 'name': s.name} for s in ready], 'needs_review': [s.name for s in review], 'preview': preview}


@router.post('/bulk-connect')
def bulk_connect(body: BulkConnect, db: Session = Depends(get_db), user=Depends(current_user)):
    ready, _, preview = bulk_plan(db, user)
    if not ready:
        return {'created': 0, 'matched': 0, 'needs_review': [], 'deferred': 0}
    if preview != body.preview or not body.store_ids.issubset(s.id for s in ready):
        raise HTTPException(409, '可接入的店铺已变化，请重新预览后确认。')
    catalog = identities.read_catalog_after_precheck(db, user)
    ready, _, preview = bulk_plan(db, user, lock=True)
    if preview != body.preview or not body.store_ids.issubset(s.id for s in ready):
        raise HTTPException(409, '可接入的店铺已变化，请重新预览后确认。')
    profiles = [service.new_profile(user, s.name, s.region, s) for s in ready if s.id in body.store_ids]
    for profile in profiles:
        profile.stage = 'OPERATING'
    try:
        service.save_created_profiles(db, user, profiles, '批量接入已有亚马逊店铺')
        result = identities.match_created(db, profiles, catalog, user)
        commit(db)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '店铺档案已变化，请重新预览。')
    return {'created': len(profiles), **result}


@router.post('/identity-reconciliation')
def complete_shop_identities(db: Session = Depends(get_db), user=Depends(current_user)):
    result = identities.reconcile_existing(db, user=user)
    commit(db)
    return result


@router.post('/shops/{profile_id}/monitoring')
def change_monitoring(profile_id: str, body: MonitoringChange, db: Session = Depends(get_db), user=Depends(current_user)):
    acl.require_capability(user, 'manage')
    profile = acl.get_profile(db, user, profile_id, lock=True)
    if not profile.portal_store_id:
        raise HTTPException(409, '仅已接入的正式店铺可以移出或恢复监控')
    current = monitor_membership.is_monitored(db, profile.id)
    if current != body.monitored:
        service.check_version(profile, body.version)
        if not body.monitored and profile.stage == 'NURTURING':
            raise HTTPException(409, '新店正在养店，不能移出监控')
        action = monitor_membership.RESTORED if body.monitored else monitor_membership.REMOVED
        reason = '管理员恢复店铺监控' if body.monitored else '管理员将店铺移出监控'
        service.append_event(db, profile, user, action, payload={'reason': reason}, status='VERIFIED')
        profile.version += 1
        commit(db)
    return {'id': profile.id, 'version': profile.version, 'monitored': body.monitored}


@router.get('/owner-candidates')
def owner_candidates(db: Session = Depends(get_db), user=Depends(current_user)):
    ids = [p.owner_user_id for p in acl.visible_profiles_query(db, user) if p.owner_user_id]
    rows = db.query(User).filter(User.id.in_(ids), User.is_active.is_(True)).order_by(User.full_name, User.id).all()
    return {'items': [{'id': row.id, 'name': row.full_name} for row in rows]}


@router.get('/shops/{profile_id}/owner-candidates')
def shop_owner_candidates(profile_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    profile = acl.get_profile(db, user, profile_id)
    acl.require_capability(user, 'manage')
    query = db.query(User).filter(User.is_active.is_(True))
    if profile.portal_store_id:
        query = query.join(user_store_acl, user_store_acl.c.user_id == User.id).filter(user_store_acl.c.store_id == profile.portal_store_id)
    else:
        query = query.filter(User.id == profile.applicant_user_id)
    return {'items': [{'id': row.id, 'name': row.full_name} for row in query.order_by(User.full_name, User.id)]}


@router.get('/shops')
def shops(q: str = Query('', max_length=120), marketplace: str | None = None, owner: int | None = None,
          stage: str | None = None, issue: str | None = None, page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
          monitoring: Literal['active', 'removed'] = 'active',
          sort: Literal['attention', 'name_asc', 'name_desc'] = 'attention',
          db: Session = Depends(get_db), user=Depends(current_user)):
    active = monitoring == 'active'
    condition = monitored_filter()
    query = acl.visible_profiles_query(db, user).filter(condition if active else ~condition)
    if q:
        query = query.filter(StoreProfile.name.contains(q, autoescape=True))
    if marketplace:
        query = query.filter(marketplace_filter(StoreProfile.region, StoreProfile.marketplace_id, marketplace))
    if owner:
        query = query.filter(StoreProfile.owner_user_id == owner)
    if stage:
        query = query.filter(StoreProfile.stage == stage)
    if issue and issue not in {'UNBOUND', 'STOPPING', 'AT_RISK', 'NEEDS_ATTENTION', 'DATA_REVIEW'}:
        raise HTTPException(422, '不支持的待办筛选')
    flags = {key: value for key, value in review_flags(db, query, monitored=active).items() if matches_issue(value, issue)}
    query = query.filter(StoreProfile.id.in_(flags))
    summary = summarize(flags)
    total = summary['total']
    urgent = StoreProfile.id.in_([key for key, value in flags.items() if actionable_count(value['todos'])])
    ordering = [StoreProfile.name.asc() if sort == 'name_asc' else StoreProfile.name.desc()] if sort != 'attention' else [case((urgent, 0), else_=1), StoreProfile.updated_at.desc()]
    rows = query.order_by(*ordering, StoreProfile.id).offset((page - 1) * size).limit(size).all()
    snapshots = snapshot_map(db, [row.id for row in rows])
    items = []
    for row in rows:
        view = service.profile_view(row, user, db, snapshot=snapshots[row.id], monitored=active)
        view['todos'] = flags[row.id]['todos']
        view['issue_count'] = actionable_count(view['todos'])
        items.append(view)
    return {'items': items, 'total': total, 'page': page, 'size': size, 'summary': summary}


@router.post('/shops', status_code=201)
def create_shop(body: ProfileCreate, db: Session = Depends(get_db), user=Depends(current_user)):
    if body.portal_store_id:
        acl.require_capability(user, 'manage')
        if body.portal_store_id not in acl.visible_store_ids(db, user):
            raise HTTPException(404, '目标店铺不可访问')
        service.require_active_store(db.query(Store.status).filter_by(id=body.portal_store_id).scalar())
        catalog = identities.read_catalog_after_precheck(db, user)
    try:
        profile = service.create_profile(db, user, body)
        if body.portal_store_id:
            identities.match_created(db, [profile], catalog, user)
        commit(db)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '该店铺已建档，请刷新')
    return service.profile_view(profile, user, db)


@router.get('/shops/{profile_id}')
def detail(profile_id: str, db: Session = Depends(get_db), user=Depends(current_user)):
    profile = acl.get_profile(db, user, profile_id)
    result = service.profile_view(profile, user, db, snapshot=shop_snapshot(db, profile.id))
    result['events'] = [service.event_view(e, user) for e in service.visible_events(db, profile_id, user).order_by(LifecycleEvent.recorded_at.desc(), LifecycleEvent.id.desc()).limit(30)]
    benefits = db.query(BenefitRecord).join(BenefitProfile).filter(BenefitProfile.profile_id == profile.id).all()
    result['benefits'] = [service.benefit_view(db, user, b) for b in benefits]
    result['stop_items'] = [{k: v for k, v in item.items() if k not in {'evidence', 'reason'} or item['kind'] != 'FUNDS' or acl.has_capability(user, 'finance')}
                            for item in profile.stop_items]
    todos = review_flags(db, db.query(StoreProfile).filter(StoreProfile.id == profile.id),
                         monitored=result['monitored'])[profile.id]['todos']
    result['todos'] = todos
    result['issue_count'] = actionable_count(todos)
    return result


@router.get('/shops/{profile_id}/events')
def events(profile_id: str, cursor: str | None = None, type: str | None = None,
           size: int = Query(50, ge=1, le=100), page: int | None = Query(None, ge=1),
           db: Session = Depends(get_db), user=Depends(current_user)):
    acl.get_profile(db, user, profile_id)
    query = service.visible_events(db, profile_id, user)
    if type:
        query = query.filter(LifecycleEvent.type == type)
    if cursor:
        if page is not None:
            raise HTTPException(422, '页码和游标只能使用一种')
        anchor = query.filter(LifecycleEvent.id == cursor).first()
        if not anchor:
            raise HTTPException(422, '无效游标')
        query = query.filter((LifecycleEvent.recorded_at < anchor.recorded_at) | ((LifecycleEvent.recorded_at == anchor.recorded_at) & (LifecycleEvent.id < anchor.id)))
    ordered = query.order_by(LifecycleEvent.recorded_at.desc(), LifecycleEvent.id.desc())
    if page is not None:
        total = query.with_entities(func.count(LifecycleEvent.id)).scalar()
        offset = (page - 1) * size
        rows = ordered.offset(offset).limit(size).all() if offset < total else []
        return {'items': [service.event_view(e, user) for e in rows], 'next_cursor': None,
                'page': page, 'size': size, 'total': total}
    rows = ordered.limit(size + 1).all()
    return {'items': [service.event_view(e, user) for e in rows[:size]], 'next_cursor': rows[size - 1].id if len(rows) > size else None}


def event_binding_catalog(db, user, profile_id, body):
    if body.action != 'BIND_IDENTITY':
        return None
    acl.require_capability(user, 'manage')
    profile = acl.get_profile(db, user, profile_id)
    service.check_version(profile, body.version)
    target = body.payload.get('portal_store_id')
    if type(target) is not int or target not in acl.visible_store_ids(db, user):
        raise HTTPException(404, '目标店铺不可访问')
    if profile.portal_store_id and target != profile.portal_store_id:
        raise HTTPException(409, '正式档案不能换绑另一店铺')
    if not profile.portal_store_id:
        service.require_active_store(db.query(Store.status).filter_by(id=target).scalar())
    return identities.read_catalog_after_precheck(db, user)


@router.post('/shops/{profile_id}/events/preview')
def preview(profile_id: str, body: EventWrite, db: Session = Depends(get_db), user=Depends(current_user)):
    catalog = event_binding_catalog(db, user, profile_id, body)
    profile = acl.get_profile(db, user, profile_id)
    return service.preview_event(db, user, profile, body, identity_catalog=catalog)


@router.post('/shops/{profile_id}/events')
def write_event(profile_id: str, body: EventWrite, db: Session = Depends(get_db), user=Depends(current_user)):
    catalog = event_binding_catalog(db, user, profile_id, body)
    profile = acl.get_profile(db, user, profile_id, lock=True)
    try:
        event = service.apply_event(db, user, profile, body, identity_catalog=catalog)
        commit(db)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '身份或事件已存在，请刷新核对')
    return {'event': service.event_view(event, user), 'profile': service.profile_view(profile, user, db)}


@router.get('/nurture-days')
def nurture_days(shop: str, start: date | None = Query(None, alias='from'), end: date | None = Query(None, alias='to'),
                 status: str | None = None, candidate_cursor: str | None = None,
                 db: Session = Depends(get_db), user=Depends(current_user)):
    profile = acl.get_profile(db, user, shop)
    today = service.business_today()
    end, start = end or today, start or today.replace(day=1)
    if end < start or (end - start).days > 365:
        raise HTTPException(422, '单次日期区间最多366天')
    rows = db.query(NurtureDay).filter(NurtureDay.profile_id == shop, NurtureDay.date >= start, NurtureDay.date <= end).order_by(NurtureDay.date).all()
    views = [service.day_view(row, profile) for row in rows]
    closed = [row for row in views if row['date'] < today and row['status'] not in {'EXEMPT', 'NOT_APPLICABLE'}]
    completed = sum(row['status'] == 'COMPLETED' for row in closed)
    cfg = service.rules()
    return {'items': [row for row in views if status is None or row['status'] == status], 'rules_enabled': cfg['enabled'],
            'source_candidates': service.nurture_source_candidates(db, profile, start, end, candidate_cursor),
            'reason': cfg['reason'], 'timezone': cfg['timezone'], 'today': today, 'rule_version': profile.nurture_rule_version,
            'summary': {'completed': completed, 'denominator': len(closed), 'pending': sum(row['status'] in {'PENDING_REVIEW', 'PENDING_CONFIRMATION'} for row in closed),
                        'confirmed_missing': sum(row['status'] == 'CONFIRMED_MISSING' for row in closed),
                        'completion_rate': completed / len(closed) if closed else None},
            'capabilities': {'manage': acl.has_capability(user, 'manage'), 'record': acl.can_record(user, profile)}}


@router.post('/nurture-days/{day_id}/evidence')
def add_evidence(day_id: str, body: EvidenceWrite, db: Session = Depends(get_db), user=Depends(current_user)):
    row, profile = service.get_day(db, user, day_id)
    service.add_day_evidence(db, user, row, profile, body)
    commit(db)
    return service.day_view(row, profile)


@router.post('/nurture-days/{day_id}/verify')
def verify_day(day_id: str, body: DayVerify, db: Session = Depends(get_db), user=Depends(current_user)):
    row, profile = service.get_day(db, user, day_id)
    service.verify_day(db, user, row, profile, body)
    commit(db)
    return service.day_view(row, profile)


@router.post('/nurture-days/{day_id}/verify/preview')
def preview_day(day_id: str, body: DayVerify, db: Session = Depends(get_db), user=Depends(current_user)):
    row, profile = service.get_day(db, user, day_id)
    service.validate_files(db, user, body.evidence, 'nurture_day', row.id)
    return service.preview_day_verification(user, row, profile, body)


@router.get('/benefits')
def benefits(shop: str | None = None, qualification: str | None = None, expires_before: date | None = None,
             page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100), db: Session = Depends(get_db), user=Depends(current_user)):
    ids = [acl.get_profile(db, user, shop).id] if shop else acl.visible_profile_ids(db, user)
    query = db.query(BenefitRecord).filter(BenefitRecord.id.in_(db.query(BenefitProfile.benefit_id).filter(BenefitProfile.profile_id.in_(ids))))
    if qualification:
        query = query.filter(BenefitRecord.qualification == qualification)
    if expires_before:
        query = query.filter(BenefitRecord.use_deadline <= expires_before)
    total = query.count()
    rows = query.order_by(BenefitRecord.created_at.desc(), BenefitRecord.id).offset((page - 1) * size).limit(size).all()
    return {'items': [service.benefit_view(db, user, b) for b in rows], 'total': total, 'page': page, 'size': size}


@router.post('/benefits', status_code=201)
def create_benefit(body: BenefitCreate, db: Session = Depends(get_db), user=Depends(current_user)):
    try:
        benefit = service.create_benefit(db, user, body)
        commit(db)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, '该政策范围已有权益记录')
    return service.benefit_view(db, user, benefit)


@router.post('/benefits/{benefit_id}/verify')
def verify_benefit(benefit_id: str, body: BenefitVerify, db: Session = Depends(get_db), user=Depends(current_user)):
    benefit = service.get_benefit(db, user, benefit_id, lock=True)
    service.verify_benefit(db, user, benefit, body)
    commit(db)
    return service.benefit_view(db, user, benefit)
