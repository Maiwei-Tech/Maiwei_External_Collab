"""Match only formally connected Amazon shops. Portal reads never start a source lookup."""
import logging
from collections import Counter

from sqlalchemy import func, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import lazyload

from stores.models import Store
from . import acl
from .identity_match import load_identity_catalog, normalized_name
from .models import LifecycleEvent, StoreProfile
from .monitor_membership import monitored_filter

log = logging.getLogger(__name__)
AMAZON_PLATFORMS = ('amazon', 'amz', '亚马逊')


def load_catalog():
    from .jobs import source_engine
    try:
        with source_engine().connect() as conn:
            return load_identity_catalog(conn)
    except (SQLAlchemyError, ValueError) as exc:
        log.warning("store_lifecycle.identity_source_unavailable type=%s", type(exc).__name__)
        return None


def read_catalog_after_precheck(db, user=None):
    
    
    db.rollback()
    catalog = load_catalog()
    if user is not None:
        acl.load_request_duties(user, db)
        acl.require_capability(user, 'manage')
    return catalog


def missing_identity():
    return or_(*(or_(field.is_(None), field == '') for field in
                 (StoreProfile.sid, StoreProfile.seller_id, StoreProfile.marketplace_id)))


def _pending(db, user, ids=None):
    query = db.query(StoreProfile, Store).join(Store, Store.id == StoreProfile.portal_store_id).filter(
        func.lower(Store.platform).in_(AMAZON_PLATFORMS), missing_identity(), monitored_filter()).options(lazyload(Store.users))
    if user is not None:
        query = query.filter(Store.id.in_(acl.visible_store_ids(db, user)))
    if ids is not None:
        query = query.filter(StoreProfile.id.in_(ids))
    return query


def _apply(db, query, catalog, user):
    result = {'matched': 0, 'needs_review': [], 'deferred': 0}
    if catalog is None:
        result['deferred'] = query.count()
        return result
    rows = query.order_by(StoreProfile.id).populate_existing().with_for_update().all()
    if not rows:
        return result

    
    
    names = Counter(normalized_name(name) for (name,) in db.query(Store.name).filter(
        func.lower(Store.platform).in_(AMAZON_PLATFORMS)))
    occupied_sid, occupied_row, occupied_site = {}, {}, {}
    for pid, sid, row_id, seller, site in db.query(StoreProfile.id, StoreProfile.sid, StoreProfile.business_row_id,
                                                   StoreProfile.seller_id, StoreProfile.marketplace_id):
        if sid:
            occupied_sid.setdefault(sid, set()).add(pid)
        if row_id:
            occupied_row[row_id] = pid
        if seller and site:
            occupied_site.setdefault((seller, site), set()).add(pid)

    for profile, store in rows:
        values, reason = catalog.match(store, profile)
        if names[normalized_name(store.name)] > 1:
            reason = '门户内有多家同名亚马逊店铺，请核对对应店铺。'
        elif values and (occupied_sid.get(values['sid'], set()) - {profile.id}
                         or occupied_row.get(values['business_row_id']) not in (None, profile.id)
                         or occupied_site.get((values['seller_id'], values['marketplace_id']), set()) - {profile.id}):
            reason = '该业务身份已被其他档案使用，请核对。'
        if reason:
            result['needs_review'].append({'id': profile.id, 'name': profile.name, 'reason': reason})
            continue
        for key, value in values.items():
            if not getattr(profile, key):
                setattr(profile, key, value)
        occupied_sid.setdefault(profile.sid, set()).add(profile.id)
        occupied_row[profile.business_row_id] = profile.id
        occupied_site.setdefault((profile.seller_id, profile.marketplace_id), set()).add(profile.id)
        profile.version += 1
        db.add(LifecycleEvent(profile_id=profile.id, object_id=profile.id, type='BIND_IDENTITY',
                              actor_user_id=user.id if user is not None else None, source='amz_shop_list',
                              evidence_status='VERIFIED', payload={'sid': profile.sid,
                                  'business_row_id': profile.business_row_id, 'marketplace_id': profile.marketplace_id,
                                  'reason': '已从业务店铺主档自动匹配'}))
        result['matched'] += 1
    return result


def match_created(db, profiles, catalog, user):
    return _apply(db, _pending(db, user, [p.id for p in profiles]), catalog, user)


def reconcile_existing(db, *, user=None):
    if user is not None:
        acl.require_capability(user, 'manage')
    if not _pending(db, user).with_entities(StoreProfile.id).first():
        return {'matched': 0, 'needs_review': [], 'deferred': 0}
    
    catalog = read_catalog_after_precheck(db, user)
    return _apply(db, _pending(db, user), catalog, user)
