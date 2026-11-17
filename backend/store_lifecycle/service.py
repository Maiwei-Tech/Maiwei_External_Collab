"""Transactional lifecycle actions. No network calls, source scans, jobs or DDL."""
import base64
import hashlib
import hmac
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from sqlalchemy import and_, func, or_
from auth.models import User
from stores.models import Store, user_store_acl
from . import acl
from .identity_match import marketplace_label, normalized_name
from .identity_reconciliation import AMAZON_PLATFORMS
from .models import StoreProfile, LifecycleEvent, NurtureDay, BenefitRecord, BenefitProfile, utcnow, uid

OPERATING_TYPES = {'LISTING_CREATED', 'LISTING_OBSERVED', 'SHIPMENT_DISPATCHED', 'LOGISTICS_SIGNED', 'AMAZON_RECEIVED', 'INVENTORY_AVAILABLE', 'AD_CHANGED'}
SOURCE_OBSERVATION_REASONS = {
    ('inventory', 'INVENTORY_AVAILABLE'): 'FIRST_OBSERVATION_NOT_ACTUAL_AVAILABILITY',
    ('listing', 'LISTING_OBSERVED'): 'CATALOG_DATE_NOT_CREATION_PROOF',
    ('amazon_receiving', 'AMAZON_RECEIVED'): 'CURRENT_STATUS_HAS_NO_RECEIPT_TIMESTAMP',
}
PREVIEW_ACTIONS = {'START_NURTURE', 'HANDOVER', 'FIRST_SHIPMENT', 'CORRECT_FIRST_SHIPMENT', 'STOP_CONFIRM', 'RESTORE', 'CORRECT_EVENT'}
STAGES = {'UNVERIFIED', 'REQUESTED', 'PENDING_HANDOVER', 'NURTURING', 'OPERATING', 'STOPPING', 'STOPPED'}
NURTURE_TIMEZONE = 'Asia/Shanghai'
_PROFILE_TIMEZONE = object()


def fail(message, code=422):
    raise HTTPException(code, message)


def check_version(obj, version):
    if obj.version != version:
        fail('记录已更新，请刷新后重试', 409)


def day(value):
    try:
        return date.fromisoformat(str(value))
    except (ValueError, TypeError):
        fail('请输入有效日期 YYYY-MM-DD')


def nonempty(payload, name, limit=1000):
    value = payload.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        fail(f'{name}不能为空且不能超过{limit}字')
    return value.strip()


def rules():
    cfg = acl.settings().get('nurture_rules', {})
    cfg = cfg if isinstance(cfg, dict) else {}
    
    zone = cfg.get('timezone', NURTURE_TIMEZONE)
    valid_zone = zone == NURTURE_TIMEZONE
    enabled = cfg.get('enabled') is True and cfg.get('confirmed') is True and bool(cfg.get('version')) and valid_zone
    return {'enabled': enabled, 'version': str(cfg.get('version') or ''), 'timezone': zone if valid_zone else None,
            'reason': None if enabled else '养店考核尚未启用或配置不符（须北京时间及规则版本）；只登记候选事实，不生成考核任务'}


def business_today():
    return utcnow().astimezone(ZoneInfo(NURTURE_TIMEZONE)).date()


def nurture_event_date(event):
    if event.occurred_at:
        return utc(event.occurred_at).astimezone(ZoneInfo(NURTURE_TIMEZONE)).date()
    if event.date_precision == 'DAY' and event.source_timezone == NURTURE_TIMEZONE:
        return event.occurred_date
    return None


def linked_nurture_source(db, profile, event_id, *, shipment=False):
    event = db.get(LifecycleEvent, event_id)
    kinds = {'SHIPMENT_DISPATCHED'} if shipment else {'LISTING_CREATED', 'LISTING_OBSERVED'}
    if event is None or event.profile_id != profile.id or event.type not in kinds:
        fail('来源事件不存在或不属于当前店铺', 404)
    required = 'VERIFIED' if shipment else 'PENDING'
    if event.evidence_status != required or db.query(LifecycleEvent.id).filter_by(corrects_id=event.id).first():
        fail('来源事件已更新或核验状态不符合，请刷新；首发引用须先核验实际发出', 409)
    return event


def nurture_source_candidates(db, profile, first, last, cursor=None):
    """Read-only bounded bridge. Observations are never assigned to a nurture task automatically."""
    if not profile.new_shop_confirmed:
        return {'items': [], 'next_cursor': None}
    corrected = db.query(LifecycleEvent.corrects_id).filter(LifecycleEvent.corrects_id.is_not(None))
    query = db.query(LifecycleEvent).filter(LifecycleEvent.profile_id == profile.id,
        ~LifecycleEvent.id.in_(corrected),
        or_(and_(LifecycleEvent.type.in_(['LISTING_CREATED', 'LISTING_OBSERVED']), LifecycleEvent.evidence_status == 'PENDING'),
            and_(LifecycleEvent.type == 'SHIPMENT_DISPATCHED', LifecycleEvent.evidence_status.in_(['PENDING', 'VERIFIED']))))
    zone = ZoneInfo(NURTURE_TIMEZONE)
    first_at = datetime.combine(first, datetime.min.time(), zone).astimezone(timezone.utc)
    last_at = datetime.combine(last + timedelta(days=1), datetime.min.time(), zone).astimezone(timezone.utc)
    query = query.filter(or_(and_(LifecycleEvent.occurred_at >= first_at, LifecycleEvent.occurred_at < last_at),
        and_(LifecycleEvent.occurred_at.is_(None), LifecycleEvent.date_precision == 'DAY',
             LifecycleEvent.source_timezone == NURTURE_TIMEZONE, LifecycleEvent.occurred_date >= first, LifecycleEvent.occurred_date <= last),
        and_(LifecycleEvent.occurred_at.is_(None), or_(LifecycleEvent.occurred_date.is_(None),
             LifecycleEvent.date_precision != 'DAY', LifecycleEvent.source_timezone.is_(None), LifecycleEvent.source_timezone != NURTURE_TIMEZONE))))
    if cursor:
        anchor = query.filter(LifecycleEvent.id == cursor).first()
        if anchor is None:
            fail('候选来源游标已失效，请重新刷新', 422)
        query = query.filter(or_(LifecycleEvent.recorded_at < anchor.recorded_at,
            and_(LifecycleEvent.recorded_at == anchor.recorded_at, LifecycleEvent.id < anchor.id)))
    rows = query.order_by(LifecycleEvent.recorded_at.desc(), LifecycleEvent.id.desc()).limit(51).all()
    items = []
    for event in rows[:50]:
        on = nurture_event_date(event)
        items.append({**event_view(event), 'business_date': str(on) if on else None,
                      'date_assignment': 'BEIJING_DATE' if on else 'DATE_NEEDS_CONFIRMATION',
                      'next_action': 'REGISTER_LISTING_EVIDENCE' if event.type.startswith('LISTING_') else
                      'CONFIRM_FIRST_SHIPMENT' if event.evidence_status == 'VERIFIED' else 'VERIFY_DISPATCH'})
    return {'items': items, 'next_cursor': rows[49].id if len(rows) > 50 else None}


def validate_files(db, user, ids, kind, object_id):
    if ids:
        from .attachments import validate_attachments
        validate_attachments(db, user, ids, kind, object_id)


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value and value.tzinfo is None else value


def profile_todos(profile):
    todos = [{'type': 'STOP_ITEM', 'id': item['id'], 'kind': item['kind'], 'status': item['status'],
              'owner_user_id': item.get('owner_user_id'), 'due_date': item.get('due_date')}
             for item in profile.stop_items or [] if item['status'] != 'COMPLETED']
    if not profile.portal_store_id or not profile.sid or not profile.seller_id or not profile.marketplace_id:
        todos.append({'type': 'IDENTITY_UNVERIFIED'})
    if profile.amazon_status == 'AT_RISK':
        todos.append({'type': 'ACCOUNT_RISK'})
    if profile.stage == 'NURTURING':
        todos.append({'type': 'NURTURE', 'rules_enabled': rules()['enabled'], 'date': business_today()})
    return todos


def profile_view(profile, user, db=None, *, snapshot=None, monitored=None):
    store = db.get(Store, profile.portal_store_id) if db is not None and profile.portal_store_id else None
    owner = db.get(User, profile.owner_user_id) if db is not None and profile.owner_user_id else None
    cfg = rules()
    if snapshot is None:
        from .sources import shop_snapshot, _empty_snapshot
        snapshot = shop_snapshot(db, profile.id) if db is not None else _empty_snapshot()
    result = {key: getattr(profile, key) for key in ('id', 'name', 'sid', 'region', 'currency', 'timezone', 'stage', 'version', 'owner_user_id')}
    if monitored is None:
        from .monitor_membership import is_monitored
        monitored = is_monitored(db, profile.id) if db is not None else True
    result['monitored'] = monitored
    result.update(owner_name=owner.full_name if owner else None, marketplace=profile.region or profile.marketplace_id,
                  marketplace_label=marketplace_label(profile.region, profile.marketplace_id),
                  account_status=profile.amazon_status, sync_status='UNBOUND' if not profile.portal_store_id else 'ARCHIVED' if store and store.status == 'archived' else 'UNKNOWN',
                  identity={key: getattr(profile, key) for key in ('portal_store_id', 'business_row_id', 'sid', 'seller_id', 'marketplace_id')},
                  capabilities={key: acl.has_capability(user, key) for key in ('manage', 'finance', 'ads', 'configure')},
                  nurture={'new_shop_confirmed': profile.new_shop_confirmed, 'start_date': profile.nurture_start,
                           'first_shipment_date': profile.first_shipment_date, 'paused_at': profile.nurture_paused_at,
                           'rules_enabled': cfg['enabled'], 'rule_version': profile.nurture_rule_version}, rules=cfg,
                  snapshot={})
    result['snapshot'].update(snapshot)
    if not acl.has_capability(user, 'finance'):
        for key in ('balance', 'expenses', 'operating_expenses'):
            result['snapshot'].pop(key, None)
    result['erp_authorization'] = snapshot.get('erp_authorization', {'value': None, 'quality': 'MISSING', 'source_as_of': None})
    result['portal_store_status'] = store.status if store else None
    erp = result['erp_authorization']
    if erp.get('quality') == 'OK' and isinstance(erp.get('value'), str) and erp['value'].strip():
        result['sync_status'] = erp['value']
    result['capabilities']['record'] = acl.can_record(user, profile)
    result['todos'] = profile_todos(profile)
    result['issue_count'] = len(result['todos'])
    return result


def require_active_store(status):
    if status != 'active':
        fail('店铺状态异常或已停用，暂不能接入监控', 409)


def create_profile(db, user, body):
    store = None
    if body.portal_store_id:
        acl.require_capability(user, 'manage')
        if body.portal_store_id not in acl.visible_store_ids(db, user):
            fail('店铺不存在或不可访问', 404)
        store = db.query(Store).filter_by(id=body.portal_store_id).with_for_update().one_or_none()
        if store is None:
            fail('店铺不存在或不可访问', 404)
        if str(store.platform or '').lower() not in ('amazon', '亚马逊', 'amz'):
            fail('首期仅支持已明确为亚马逊的店铺')
        require_active_store(store.status)
        if db.query(StoreProfile.id).filter_by(portal_store_id=store.id).first():
            fail('该店铺已建立档案', 409)
    profile = new_profile(user, store.name if store else body.name, store.region if store else body.region, store)
    save_created_profiles(db, user, [profile], body.reason)
    return profile


def new_profile(user, name, region, store=None):
    return StoreProfile(id=uid(), name=name, region=region, portal_store_id=store.id if store else None,
                        owner_user_id=store.owner_user_id if store else user.id, applicant_user_id=user.id,
                        stage='UNVERIFIED' if store else 'REQUESTED')


def save_created_profiles(db, user, profiles, reason):
    db.add_all(profiles)
    db.flush()
    for profile in profiles:
        append_event(db, profile, user, 'PROFILE_CREATED', payload={'reason': reason}, status='VERIFIED', flush=False)
    db.flush()


def append_event(db, profile, user, kind, *, payload=None, evidence=None, status='PENDING', when=None,
                 on=None, corrects_id=None, source_id=None, quantity=None, unit=None, object_type='profile', object_id=None,
                 source_timezone=_PROFILE_TIMEZONE, flush=True):
    event = LifecycleEvent(id=uid(), profile_id=profile.id if profile else None, object_type=object_type,
                           object_id=object_id or profile.id, type=kind, payload=payload or {}, evidence=evidence or [],
                           evidence_status=status, occurred_at=when.astimezone(timezone.utc) if when else None,
                           occurred_date=on, date_precision='TIME' if when else 'DAY' if on else 'UNKNOWN',
                           source_timezone=(profile.timezone if profile else None) if source_timezone is _PROFILE_TIMEZONE else source_timezone, actor_user_id=user.id,
                           corrects_id=corrects_id, source='manual', source_event_id=source_id, quantity=quantity, unit=unit)
    db.add(event)
    if flush:
        db.flush()
    return event


def event_view(event, user=None):
    keys = ('id', 'profile_id', 'object_type', 'object_id', 'type', 'occurred_at', 'occurred_date', 'date_precision', 'source_timezone',
            'observed_at', 'recorded_at', 'actor_user_id', 'source', 'source_event_id', 'evidence_status', 'unit', 'payload', 'evidence', 'corrects_id')
    result = {key: getattr(event, key) for key in keys}
    for key in ('occurred_at', 'observed_at', 'recorded_at'):
        result[key] = utc(result[key])
    result['quantity'] = str(event.quantity) if event.quantity is not None else None
    if user is not None and event.type == 'STOP_ITEM' and event.payload.get('kind') == 'FUNDS' and not acl.has_capability(user, 'finance'):
        result['payload'] = {k: v for k, v in event.payload.items() if k in {'item_id', 'kind', 'status', 'owner_user_id', 'due_date'}}
        result['evidence'] = []
    return result


def visible_events(db, profile_id, user):
    query = db.query(LifecycleEvent).filter_by(profile_id=profile_id)
    if not acl.has_capability(user, 'ads'):
        query = query.filter(LifecycleEvent.type != 'AD_CHANGED')
    return query


def _fingerprint(body, profile, user):
    value = body.model_dump(mode='json', exclude={'preview_token'})
    return hashlib.sha256(json.dumps({'body': value, 'profile': profile.id, 'version': profile.version, 'user': user.id, 'rules': rules()}, sort_keys=True).encode()).hexdigest()


def _secret():
    from config import config
    secret = config.get('auth', {}).get('jwt_secret_key')
    if not secret:
        fail('预览签名服务未配置', 503)
    return str(secret).encode()


def preview_event(db, user, profile, body, *, identity_catalog=None):
    check_version(profile, body.version)
    acl.require_capability(user, 'manage')
    validate_action(db, user, profile, body, identity_catalog=identity_catalog)
    validate_files(db, user, body.evidence, 'profile', profile.id)
    payload = {'fingerprint': _fingerprint(body, profile, user), 'expires': int(utcnow().timestamp()) + 600}
    data = base64.urlsafe_b64encode(json.dumps(payload, sort_keys=True).encode()).decode()
    signature = hmac.new(_secret(), ('store-lifecycle-preview:' + data).encode(), hashlib.sha256).hexdigest()
    start = body.occurred_date or (body.occurred_at.astimezone(ZoneInfo(rules()['timezone'] or 'Asia/Shanghai')).date() if body.occurred_at else profile.nurture_start)
    days = db.query(NurtureDay.date).filter(NurtureDay.profile_id == profile.id)
    if start:
        days = days.filter(NurtureDay.date >= start)
    dates = [str(row[0]) for row in days.order_by(NurtureDay.date).all()]
    if body.action == 'CORRECT_EVENT':
        target = db.get(LifecycleEvent, body.payload['event_id'])
        linked = db.query(NurtureDay).filter_by(profile_id=profile.id).all()
        dates = sorted(set(dates) | {str(row.date) for row in linked if any(e.get('event_id') == target.id for e in row.evidence)})
    if body.action in {'START_NURTURE', 'HANDOVER'} and rules()['enabled'] and start:
        dates = [str(start + timedelta(days=i)) for i in range(min((business_today() - start).days + 1, 366))]
    target_stage = profile.stage
    if body.action in {'START_NURTURE', 'HANDOVER'}:
        target_stage = 'NURTURING'
    elif body.action in {'FIRST_SHIPMENT', 'CORRECT_FIRST_SHIPMENT'} and profile.stage == 'NURTURING':
        target_stage = 'OPERATING'
    elif body.action == 'STOP_CONFIRM':
        target_stage = 'STOPPED'
    elif body.action == 'RESTORE':
        target_stage = 'NURTURING' if profile.new_shop_confirmed and not profile.first_shipment_date else 'OPERATING'
    return {'preview_token': data + '.' + signature, 'version': profile.version, 'expires_in': 600,
            'affected_dates': dates, 'action': body.action, 'target_stage': target_stage,
            'note': '仅预览；确认后追加历史，更正首发不恢复当前已停用店铺', 'rules': rules()}


def _check_preview(body, profile, user):
    try:
        data, signature = str(body.preview_token).split('.')
        expected = hmac.new(_secret(), ('store-lifecycle-preview:' + data).encode(), hashlib.sha256).hexdigest()
        payload = json.loads(base64.urlsafe_b64decode(data))
        valid = hmac.compare_digest(signature, expected) and payload['expires'] >= utcnow().timestamp() and payload['fingerprint'] == _fingerprint(body, profile, user)
    except (ValueError, KeyError, TypeError):
        valid = False
    if not valid:
        fail('预览已失效，请重新预览', 409)


def _owner(db, user, profile, owner_id):
    if not isinstance(owner_id, int) or isinstance(owner_id, bool):
        fail('owner_user_id必须为有效用户ID')
    owner = db.get(User, owner_id)
    if not owner or not owner.is_active:
        fail('负责人不是有效员工')
    if profile.portal_store_id:
        binding = db.execute(user_store_acl.select().where(user_store_acl.c.store_id == profile.portal_store_id, user_store_acl.c.user_id == owner_id)).first()
        if binding is None:
            fail('新负责人尚无该店铺绑定；请先完成店铺授权')
    elif owner_id != profile.applicant_user_id:
        fail('临时档案负责人必须为申请人，正式绑定后再交接')
    return owner_id


def occurrence(body):
    if body.occurred_at and body.occurred_date:
        fail('发生时间与发生日期只提交一种')
    if body.occurred_at:
        if body.occurred_at > utcnow():
            fail('实际发生时间不能在未来')
        return body.occurred_at.astimezone(ZoneInfo(rules()['timezone'] or 'Asia/Shanghai')).date()
    if body.occurred_date and body.occurred_date > business_today():
        fail('实际发生日期不能在未来')
    return body.occurred_date


def validate_action(db, user, profile, body, *, identity_catalog=None):
    action, data = body.action, body.payload
    if len(json.dumps(data, ensure_ascii=False)) > 16000:
        fail('事件内容过长')
    funds_item = action == 'STOP_ITEM' and any(item['id'] == data.get('item_id') and item['kind'] == 'FUNDS' for item in profile.stop_items)
    if funds_item and acl.has_capability(user, 'finance'):
        pass
    elif action in OPERATING_TYPES or action in {'NURTURE_EVIDENCE', 'STOP_ITEM'}:
        acl.require_record(user, profile)
    else:
        acl.require_capability(user, 'manage')
    on = occurrence(body)
    if action == 'AD_CHANGED':
        acl.require_capability(user, 'ads')
    if action not in {'BIND_IDENTITY', 'RENAME', 'OWNER_CHANGE', 'VERIFY_EVENT', 'STOP_ITEM'} and on is None:
        fail('该动作必须提供实际发生日期或带时区时间')
    if action in {'FIRST_SHIPMENT', 'CORRECT_FIRST_SHIPMENT', 'OPEN_CONFIRMED', 'STOP_CONFIRM', 'RESTORE', 'ACCOUNT_STATUS'}:
        if not body.evidence:
            fail('该核验动作必须关联凭证')
    if action in {'FIRST_SHIPMENT', 'CORRECT_FIRST_SHIPMENT'}:
        nonempty(data, 'shipment_id', 200)
        nonempty(data, 'reason')
        validate_operating(data, 'INVENTORY_AVAILABLE')
        if data.get('quantity') is not None and (not isinstance(data['quantity'], int) or isinstance(data['quantity'], bool) or data['quantity'] <= 0):
            fail('已知实际发货件数必须为正整数；未知请留空')
        if not profile.new_shop_confirmed or not profile.nurture_start or on < profile.nurture_start:
            fail('首发必须属于已确认新店，且不能早于养店开始日')
        if action == 'FIRST_SHIPMENT' and profile.first_shipment_date:
            fail('已有首发事实，请使用更正流程', 409)
        if action == 'CORRECT_FIRST_SHIPMENT' and not profile.first_shipment_date:
            fail('尚无首发事实可更正')
        if data.get('source_event_ref'):
            source = linked_nurture_source(db, profile, data['source_event_ref'], shipment=True)
            if nurture_event_date(source) is None or nurture_event_date(source) != on or source.payload.get('shipment_id') != data['shipment_id']:
                fail('首发的北京时间日期及货件必须与引用的已核验发出事实一致')
    if action in {'START_NURTURE', 'HANDOVER'}:
        if profile.stage not in {'REQUESTED', 'PENDING_HANDOVER', 'UNVERIFIED'} or profile.nurture_start:
            fail('不能对已有养店周期或经营店重新开启养店')
        if data.get('new_shop_confirmed') is not True:
            fail('必须明确确认这是新店')
        _owner(db, user, profile, data.get('owner_user_id'))
    if action == 'IMPORT_OLD' and (profile.stage != 'UNVERIFIED' or profile.new_shop_confirmed or profile.nurture_start):
        fail('仅首次接入的待核档案可以确认老店现状')
    if action == 'STOP_CONFIRM' and profile.stage != 'STOPPING':
        fail('请先登记停用事项')
    if action == 'STOP_CONFIRM' and profile.nurture_start and on < profile.nurture_start:
        fail('实际停用不能早于已确认的开始日期')
    if action == 'RESTORE' and profile.stage not in {'STOPPED', 'STOPPING'}:
        fail('仅停用或处理中店铺可恢复')
    if action == 'RESTORE' and profile.new_shop_confirmed and not profile.first_shipment_date:
        if data.get('resume_nurture') is not True or not data.get('gap_reason'):
            fail('未首发新店恢复须明确继续原养店周期及空档处理说明')
    if action in {'OWNER_CHANGE'}:
        _owner(db, user, profile, data.get('owner_user_id'))
    if action == 'BIND_IDENTITY':
        store_id = data.get('portal_store_id')
        if not isinstance(store_id, int) or isinstance(store_id, bool) or store_id not in acl.visible_store_ids(db, user):
            fail('目标店铺不可访问', 404)
        if profile.portal_store_id and store_id != profile.portal_store_id:
            fail('正式档案不能换绑另一店铺')
        store = db.query(Store).filter_by(id=store_id).populate_existing().with_for_update().one_or_none()
        if store is None:
            fail('目标店铺不可访问', 404)
        if str(store.platform or '').lower() not in AMAZON_PLATFORMS:
            fail('首期仅支持亚马逊店铺')
        if not profile.portal_store_id:
            require_active_store(store.status)
        for key in ('sid', 'seller_id', 'marketplace_id'):
            value = nonempty(data, key, 100 if key == 'seller_id' else 80)
            if getattr(profile, key) and getattr(profile, key) != value:
                fail('正式身份存在冲突，不允许覆盖历史身份', 409)
            data[key] = value
        if data.get('business_row_id'):
            nonempty(data, 'business_row_id', 80)
            if profile.business_row_id and profile.business_row_id != data['business_row_id']:
                fail('业务行身份存在冲突，不允许覆盖', 409)
        if data.get('timezone'):
            try:
                ZoneInfo(data['timezone'])
            except (ZoneInfoNotFoundError, TypeError, ValueError):
                fail('无效IANA时区')
        if data.get('currency') and (not isinstance(data['currency'], str) or len(data['currency']) != 3 or not data['currency'].isascii() or not data['currency'].isalpha() or not data['currency'].isupper()):
            fail('币种必须为三位大写代码')
        if identity_catalog is None:
            fail('业务店铺目录暂时无法核验，请稍后重试', 503)
        identity, reason = identity_catalog.match(store, profile, currency=data.get('currency'))
        if reason:
            fail(reason, 409)
        for key in ('sid', 'seller_id', 'marketplace_id', 'business_row_id'):
            if (key != 'business_row_id' or data.get(key)) and data[key] != identity[key]:
                fail('填写的身份与所选门户店铺的业务主档不一致，请核对', 409)
        names = db.query(Store.name).filter(Store.id != store_id, func.lower(Store.platform).in_(AMAZON_PLATFORMS))
        store_name = normalized_name(store.name)
        if any(normalized_name(name) == store_name for (name,) in names):
            fail('门户内有多家同名亚马逊店铺，请先核对门户店铺资料', 409)
        occupied = db.query(StoreProfile.id).filter(StoreProfile.id != profile.id, or_(
            StoreProfile.portal_store_id == store_id, StoreProfile.sid == identity['sid'],
            StoreProfile.business_row_id == identity['business_row_id'],
            and_(StoreProfile.seller_id == identity['seller_id'], StoreProfile.marketplace_id == identity['marketplace_id'])))
        if occupied.first():
            fail('目标身份已关联其他档案', 409)
        data['business_row_id'] = identity['business_row_id']
        if identity.get('currency'):
            data['currency'] = identity['currency']
    if action == 'RENAME':
        nonempty(data, 'name', 120)
    if action in {'STOP_REQUEST', 'STOP_CONFIRM', 'IMPORT_OLD', 'RESTORE', 'OWNER_CHANGE'}:
        nonempty(data, 'reason')
    if action == 'ACCOUNT_STATUS' and data.get('status') not in {'UNVERIFIED', 'NORMAL', 'AT_RISK', 'STOPPED'}:
        fail('无效账号状态')
    if action in OPERATING_TYPES:
        validate_operating(data, action)
    if action == 'NURTURE_EVIDENCE':
        if not profile.new_shop_confirmed:
            fail('仅已确认的新店可登记养店候选证据')
        validate_operating(data, 'LISTING_OBSERVED')
    if action in {'VERIFY_EVENT', 'CORRECT_EVENT'}:
        target = db.get(LifecycleEvent, data.get('event_id'))
        if target is None or target.profile_id != profile.id or target.type not in OPERATING_TYPES:
            fail('待核验事件不存在', 404)
        source_reason = SOURCE_OBSERVATION_REASONS.get((target.source, target.type))
        if (action == 'VERIFY_EVENT' and source_reason
                and (target.payload.get('observation_only') is True or target.payload.get('reason') == source_reason)):
            fail('这是系统观察记录。有实际发生日期和凭证时，可以另行登记经营事实。')
        if target.type == 'AD_CHANGED':
            acl.require_capability(user, 'ads')
        if db.query(LifecycleEvent.id).filter(LifecycleEvent.corrects_id == target.id, LifecycleEvent.evidence_status == 'VERIFIED').first():
            fail('该事件已有有效核验或更正，请刷新', 409)
        if action == 'VERIFY_EVENT' and target.evidence_status != 'PENDING':
            fail('仅候选事件可核验')
        nonempty(data, 'reason')
        if not (body.evidence or target.evidence):
            fail('核验事件须有关联凭证')
    return on


def validate_operating(data, kind):
    nonempty(data, 'reason')
    if kind in {'LISTING_CREATED', 'LISTING_OBSERVED'}:
        nonempty(data, 'seller_sku', 200)
        if kind == 'LISTING_CREATED' and (data.get('is_parent') is not False or data.get('first_creation') is not True):
            fail('必须核对非父体Seller SKU首次创建事实')
    if kind in {'SHIPMENT_DISPATCHED', 'LOGISTICS_SIGNED', 'AMAZON_RECEIVED'}:
        nonempty(data, 'shipment_id', 200)
        nonempty(data, 'dispatch_batch_id', 200)
        count = data.get('quantity')
        if not isinstance(count, int) or isinstance(count, bool) or not 0 < count < 10**14:
            fail('物流事件必须提供正整数件数')
    if data.get('quantity') is not None:
        try:
            quantity = Decimal(str(data['quantity']))
        except (InvalidOperation, ValueError):
            fail('件数必须为有限非负数')
        if not quantity.is_finite() or quantity < 0 or quantity >= 10**14 or quantity.as_tuple().exponent < -4:
            fail('件数必须为有限非负数，最多四位小数')
    if data.get('unit') is not None:
        nonempty(data, 'unit', 30)
    if kind == 'AD_CHANGED':
        nonempty(data, 'object_id', 200)
        nonempty(data, 'ad_type', 20)
        nonempty(data, 'change', 1000)


def _unique_listing(db, profile, data, ignore_id=None):
    corrected = db.query(LifecycleEvent.corrects_id).filter(LifecycleEvent.corrects_id.is_not(None), LifecycleEvent.evidence_status == 'VERIFIED')
    existing = db.query(LifecycleEvent).filter(LifecycleEvent.profile_id == profile.id, LifecycleEvent.type == 'LISTING_CREATED',
               LifecycleEvent.evidence_status == 'VERIFIED', ~LifecycleEvent.id.in_(corrected)).all()
    if any(e.id != ignore_id and e.payload.get('seller_sku') == data['seller_sku'] for e in existing):
        fail('该Seller SKU已核验首次创建，重复回执不增加新建', 409)


def _unique_shipment(db, profile, kind, data, ignore_id=None):
    corrected = db.query(LifecycleEvent.corrects_id).filter(LifecycleEvent.corrects_id.is_not(None), LifecycleEvent.evidence_status == 'VERIFIED')
    existing = db.query(LifecycleEvent).filter(LifecycleEvent.profile_id == profile.id, LifecycleEvent.type == kind,
               LifecycleEvent.evidence_status == 'VERIFIED', ~LifecycleEvent.id.in_(corrected)).all()
    if any(e.id != ignore_id and (e.payload.get('shipment_id'), e.payload.get('dispatch_batch_id')) ==
           (data['shipment_id'], data['dispatch_batch_id']) for e in existing):
        fail('该货件批次已有有效事件，请使用更正流程', 409)


def apply_event(db, user, profile, body, *, identity_catalog=None):
    check_version(profile, body.version)
    on = validate_action(db, user, profile, body, identity_catalog=identity_catalog)
    validate_files(db, user, body.evidence, 'profile', profile.id)
    if body.action in PREVIEW_ACTIONS:
        _check_preview(body, profile, user)
    action, data = body.action, dict(body.payload)
    if body.client_request_id:
        old = db.query(LifecycleEvent).filter_by(profile_id=profile.id, source='manual', source_event_id=body.client_request_id, type=action).first()
        if old:
            fail('请求编号已使用，请刷新记录', 409)
    status, kind, corrects = 'VERIFIED', action, None
    if action in OPERATING_TYPES or action == 'NURTURE_EVIDENCE':
        status = 'PENDING'
    if action == 'BIND_IDENTITY':
        for key in ('portal_store_id', 'business_row_id', 'sid', 'seller_id', 'marketplace_id', 'currency', 'timezone'):
            if data.get(key) is not None:
                setattr(profile, key, data[key])
        store = db.get(Store, profile.portal_store_id)
        profile.owner_user_id = store.owner_user_id
    elif action == 'OPEN_CONFIRMED':
        if profile.stage not in {'REQUESTED', 'UNVERIFIED'}:
            fail('当前阶段不能登记开通')
        profile.stage = 'PENDING_HANDOVER'
    elif action in {'START_NURTURE', 'HANDOVER'}:
        profile.stage, profile.new_shop_confirmed = 'NURTURING', True
        profile.owner_user_id, profile.nurture_start = data['owner_user_id'], on
        profile.nurture_rule_version = rules()['version'] if rules()['enabled'] else None
    elif action in {'FIRST_SHIPMENT', 'CORRECT_FIRST_SHIPMENT'}:
        if action == 'CORRECT_FIRST_SHIPMENT':
            prior = db.query(LifecycleEvent).filter(LifecycleEvent.profile_id == profile.id, LifecycleEvent.type.in_(['FIRST_SHIPMENT', 'CORRECT_FIRST_SHIPMENT'])).order_by(LifecycleEvent.recorded_at.desc(), LifecycleEvent.id.desc()).first()
            corrects = prior.id if prior else None
        profile.first_shipment_date = on
        if profile.stage == 'NURTURING':
            profile.stage = 'OPERATING'
    elif action == 'IMPORT_OLD':
        target = data.get('stage', 'OPERATING')
        if target not in {'UNVERIFIED', 'OPERATING', 'STOPPING', 'STOPPED'}:
            fail('老店接入阶段不合法')
        profile.stage = target
        if target in {'STOPPING', 'STOPPED'} and not profile.stop_items:
            profile.stop_items = [{'id': uid(), 'kind': k, 'status': 'PENDING', 'owner_user_id': profile.owner_user_id, 'due_date': None, 'evidence': []} for k in ('INVENTORY', 'FUNDS', 'APPROVAL', 'ARCHIVE')]
    elif action == 'STOP_REQUEST':
        if profile.stage == 'STOPPED':
            fail('店铺已停用；请维护未结事项')
        profile.stage = 'STOPPING'
        if not profile.stop_items:
            profile.stop_items = [{'id': uid(), 'kind': k, 'status': 'PENDING', 'owner_user_id': profile.owner_user_id, 'due_date': None, 'evidence': []} for k in ('INVENTORY', 'FUNDS', 'APPROVAL', 'ARCHIVE')]
    elif action == 'STOP_CONFIRM':
        profile.stage = 'STOPPED'
        if profile.new_shop_confirmed and not profile.first_shipment_date:
            profile.nurture_paused_at = on
    elif action == 'RESTORE':
        profile.stage = 'NURTURING' if profile.new_shop_confirmed and not profile.first_shipment_date else 'OPERATING'
        profile.nurture_paused_at = None
    elif action == 'RENAME':
        profile.aliases = list(dict.fromkeys([*(profile.aliases or []), profile.name]))
        profile.name = data['name'].strip()
    elif action == 'OWNER_CHANGE':
        profile.owner_user_id = data['owner_user_id']
    elif action == 'ACCOUNT_STATUS':
        profile.amazon_status = data['status']
    elif action == 'STOP_ITEM':
        items = [dict(item) for item in profile.stop_items]
        item = next((item for item in items if item['id'] == data.get('item_id')), None)
        if not item:
            fail('处置项不存在', 404)
        desired = data.get('status', 'PENDING')
        if desired not in {'PENDING', 'IN_PROGRESS', 'COMPLETED'}:
            fail('无效处置状态')
        if desired == 'COMPLETED':
            acl.require_capability(user, 'finance' if item['kind'] == 'FUNDS' else 'manage')
            if not body.evidence:
                fail('完成处置须有凭证')
        item.update(status=desired, reason=nonempty(data, 'reason'), evidence=body.evidence)
        data['kind'] = item['kind']
        if data.get('owner_user_id') is not None:
            item['owner_user_id'] = _owner(db, user, profile, data['owner_user_id'])
        if data.get('due_date'):
            item['due_date'] = day(data['due_date']).isoformat()
        profile.stop_items = items
    elif action in {'VERIFY_EVENT', 'CORRECT_EVENT'}:
        target = db.get(LifecycleEvent, data['event_id'])
        kind, corrects = target.type, target.id
        correction = data.get('replacement', {}) if action == 'CORRECT_EVENT' else {}
        data = {**target.payload, **correction, 'verification_reason': data['reason']}
        validate_operating(data, kind)
        if kind == 'LISTING_CREATED':
            _unique_listing(db, profile, data, ignore_id=target.id)
        if kind in {'SHIPMENT_DISPATCHED', 'LOGISTICS_SIGNED', 'AMAZON_RECEIVED'}:
            _unique_shipment(db, profile, kind, data, ignore_id=target.id)
        if action == 'VERIFY_EVENT':
            on = target.occurred_date
        if not on and not (body.occurred_at or target.occurred_at):
            fail('未核对真实发生日期，不可确认为正式事件')
        body.evidence = list(dict.fromkeys([*target.evidence, *body.evidence]))
        if action == 'VERIFY_EVENT':
            body.occurred_at = target.occurred_at.replace(tzinfo=timezone.utc) if target.occurred_at and target.occurred_at.tzinfo is None else target.occurred_at
    source_zone = _PROFILE_TIMEZONE
    if action in {'FIRST_SHIPMENT', 'CORRECT_FIRST_SHIPMENT', 'START_NURTURE', 'HANDOVER'}:
        source_zone = rules()['timezone'] if rules()['enabled'] else None
    if action in {'VERIFY_EVENT', 'CORRECT_EVENT'}:
        source_zone = target.source_timezone
    event = append_event(db, profile, user, kind, payload=data, evidence=body.evidence, status=status,
                         when=body.occurred_at, on=on if body.occurred_at is None else None,
                         corrects_id=corrects, source_id=body.client_request_id, quantity=data.get('quantity'), unit=data.get('unit', '件') if data.get('quantity') is not None else None,
                         source_timezone=source_zone)
    if kind == 'LISTING_CREATED' and status == 'VERIFIED':
        _reconcile_listing_days(db, profile, event, user)
    profile.version += 1
    profile.updated_at = utcnow()
    if action in {'START_NURTURE', 'HANDOVER', 'RESTORE'}:
        materialize_nurture_days(db, profile)
    if action in {'FIRST_SHIPMENT', 'CORRECT_FIRST_SHIPMENT', 'STOP_CONFIRM'}:
        for row in db.query(NurtureDay).filter_by(profile_id=profile.id).all():
            row.status = day_status(row, profile)
            row.version += 1
    db.flush()
    return event


def day_status(row, profile, today=None):
    today = today or business_today()
    if not profile.nurture_start or row.date < profile.nurture_start or (profile.first_shipment_date and row.date >= profile.first_shipment_date):
        return 'NOT_APPLICABLE'
    decisions = row.verification or []
    latest = decisions[-1]['decision'] if decisions else None
    if latest == 'EXEMPT':
        return 'EXEMPT'
    if row.verified_count >= row.target:
        return 'COMPLETED'
    if latest == 'CONFIRM_MISSING':
        return 'CONFIRMED_MISSING'
    if any(e.get('status') == 'PENDING' for e in row.evidence or []):
        return 'PENDING_CONFIRMATION'
    if profile.nurture_paused_at and row.date >= profile.nurture_paused_at:
        return 'PENDING_REVIEW'
    return 'TODAY_PENDING' if row.date >= today else 'PENDING_REVIEW'


def _reconcile_listing_days(db, profile, event, user):
    """Reference one effective fact from both views; never guess a source-date conversion."""
    materialize_nurture_days(db, profile)
    rows = db.query(NurtureDay).filter_by(profile_id=profile.id).all()
    for row in rows:
        entries = [dict(entry) for entry in row.evidence or []]
        affected = [entry for entry in entries if event.corrects_id and entry.get('event_id') == event.corrects_id]
        if affected:
            for entry in affected:
                entry['status'] = 'CORRECTED'
                entry['superseded_by'] = event.id
            row.evidence = entries
            row.verified_count = len({entry['seller_sku'] for entry in entries if entry['status'] == 'VERIFIED'})
            row.verification = [*(row.verification or []), {'decision': 'CORRECTED', 'event_id': event.id,
                                  'reason': event.payload.get('verification_reason'), 'actor_user_id': user.id, 'at': utcnow().isoformat()}]
            row.version += 1
            row.status = day_status(row, profile)
    cfg = rules()
    if not cfg['enabled'] or not profile.new_shop_confirmed:
        return
    if event.occurred_at:
        on = utc(event.occurred_at).astimezone(ZoneInfo(cfg['timezone'])).date()
    elif event.source_timezone == cfg['timezone']:
        on = event.occurred_date
    else:
        return
    target = next((row for row in rows if row.date == on and row.rule_version == cfg['version']), None)
    if target is None:
        return
    _reference_listing_day(target, profile, event, on, user.id)


def _reference_listing_day(target, profile, event, on, actor_user_id):
    if any(entry.get('event_id') == event.id for entry in target.evidence or []):
        return
    target.evidence = [*(target.evidence or []), {'id': uid(), 'event_id': event.id, 'seller_sku': event.payload['seller_sku'],
                       'status': 'VERIFIED', 'source': 'verified_event', 'source_event_id': event.id,
                       'occurred_date': str(on), 'first_creation': True, 'is_parent': False,
                       'reason': event.payload.get('verification_reason') or event.payload.get('reason'),
                       'attachments': event.evidence, 'recorded_by': actor_user_id, 'recorded_at': utcnow().isoformat()}]
    target.verified_count = len({entry['seller_sku'] for entry in target.evidence if entry['status'] == 'VERIFIED'})
    target.verification = [*(target.verification or []), {'decision': 'VERIFIED', 'event_id': event.id,
                           'reason': '引用同一已核验首次创建事实', 'actor_user_id': actor_user_id, 'at': utcnow().isoformat()}]
    target.version += 1
    target.status = day_status(target, profile)


def materialize_nurture_days(db, profile, *, through=None):
    """Scheduler/action caller owns transaction; at most 366 new dates per call."""
    cfg = rules()
    if not cfg['enabled'] or not profile.new_shop_confirmed or not profile.nurture_start:
        return {'created': 0, 'reason': cfg['reason'] or '不适用新店养店'}
    if profile.nurture_rule_version and profile.nurture_rule_version != cfg['version']:
        return {'created': 0, 'reason': '规则版本变化，需业务评审；历史记录未改写'}
    profile.nurture_rule_version = cfg['version']
    end = min(through or business_today(), business_today())
    if profile.first_shipment_date:
        end = min(end, profile.first_shipment_date - timedelta(days=1))
    if profile.nurture_paused_at:
        end = min(end, profile.nurture_paused_at - timedelta(days=1))
    last = db.query(func.max(NurtureDay.date)).filter_by(profile_id=profile.id).scalar()
    start = max(profile.nurture_start, last + timedelta(days=1)) if last else profile.nurture_start
    count, created = 0, {}
    stop = min(end, start + timedelta(days=365))
    cursor = start
    while cursor <= stop:
        row = NurtureDay(id=uid(), profile_id=profile.id, date=cursor, owner_user_id=profile.owner_user_id, rule_version=cfg['version'], target=1, verified_count=0, evidence=[], verification=[])
        row.status = day_status(row, profile)
        db.add(row)
        created[cursor] = row
        cursor += timedelta(days=1)
        count += 1
    if count:
        db.flush()  
        
        
        zone = ZoneInfo(NURTURE_TIMEZONE)
        first_at = datetime.combine(start, datetime.min.time(), zone).astimezone(timezone.utc)
        last_at = datetime.combine(stop + timedelta(days=1), datetime.min.time(), zone).astimezone(timezone.utc)
        corrected = db.query(LifecycleEvent.corrects_id).filter(LifecycleEvent.corrects_id.is_not(None), LifecycleEvent.evidence_status == 'VERIFIED')
        facts = db.query(LifecycleEvent).filter(LifecycleEvent.profile_id == profile.id,
            LifecycleEvent.type == 'LISTING_CREATED', LifecycleEvent.evidence_status == 'VERIFIED', ~LifecycleEvent.id.in_(corrected),
            or_(and_(LifecycleEvent.occurred_at >= first_at, LifecycleEvent.occurred_at < last_at),
                and_(LifecycleEvent.occurred_at.is_(None), LifecycleEvent.source_timezone == NURTURE_TIMEZONE,
                     LifecycleEvent.date_precision == 'DAY', LifecycleEvent.occurred_date >= start,
                     LifecycleEvent.occurred_date <= stop))).limit(5001).all()
        if len(facts) > 5000:
            fail('本次生成日期内核验事实超过5000条，请缩小生成日期范围', 409)
        for fact in facts:
            on = nurture_event_date(fact)
            if on in created and fact.payload.get('seller_sku') and fact.payload.get('is_parent') is False and fact.payload.get('first_creation') is True and fact.evidence:
                _reference_listing_day(created[on], profile, fact, on, fact.actor_user_id)
        profile.version += 1
        profile.updated_at = utcnow()
    db.flush()
    return {'created': count, 'through': str(stop) if count else None, 'remaining': stop < end}


def day_view(row, profile):
    result = {key: getattr(row, key) for key in ('id', 'profile_id', 'date', 'owner_user_id', 'rule_version', 'target', 'verified_count', 'version', 'evidence', 'verification')}
    result['status'] = day_status(row, profile)
    return result


def get_day(db, user, day_id):
    row = db.get(NurtureDay, day_id)
    if row is None:
        fail('日记录不存在', 404)
    profile = acl.get_profile(db, user, row.profile_id, lock=True)
    db.refresh(row)
    return row, profile


def add_day_evidence(db, user, row, profile, body):
    acl.require_record(user, profile)
    check_version(row, body.version)
    if body.occurred_date != row.date:
        fail('补录必须归属真实发生日期，请选择对应日期')
    if row.date > business_today():
        fail('不能登记未来事实')
    if body.source_event_ref:
        source = linked_nurture_source(db, profile, body.source_event_ref)
        if source.payload.get('seller_sku') != body.seller_sku:
            fail('Seller SKU与来源候选不一致，请先核对来源')
    validate_files(db, user, body.attachments, 'nurture_day', row.id)
    entries = list(row.evidence or [])
    if body.source_event_id and any(e.get('source') == body.source and e.get('source_event_id') == body.source_event_id for e in entries):
        fail('同源证据已登记', 409)
    value = body.model_dump(mode='json', exclude={'version'})
    value.update(id=uid(), status='PENDING', recorded_by=user.id, recorded_at=utcnow().isoformat())
    entries.append(value)
    row.evidence, row.version = entries, row.version + 1
    row.status = day_status(row, profile)
    profile.version += 1
    append_event(db, profile, user, 'NURTURE_EVIDENCE', on=row.date, payload={'day_id': row.id, 'evidence_id': value['id'], 'seller_sku': body.seller_sku}, evidence=body.attachments)
    return row


def verify_day(db, user, row, profile, body):
    acl.require_capability(user, 'manage')
    check_version(row, body.version)
    if not rules()['enabled'] or row.rule_version != rules()['version']:
        fail('当前养店规则未启用或版本未确认，暂不能核验日考核', 409)
    if body.decision == 'EXEMPT':
        _check_day_preview(user, row, profile, body)
        if not body.evidence:
            fail('豁免须关联不可操作事实的凭证')
    validate_files(db, user, body.evidence, 'nurture_day', row.id)
    if body.decision != 'VERIFIED' and (body.is_parent is not None or body.first_creation is not None):
        fail('仅确认新建事实时可以补充核验属性')
    entries = [dict(e) for e in row.evidence or []]
    amendment = None
    if body.decision in {'VERIFIED', 'REJECTED'}:
        candidate = next((e for e in entries if e['id'] == body.evidence_id), None)
        if not candidate or candidate['status'] != 'PENDING':
            fail('候选证据不存在或已核验', 409)
        if body.decision == 'VERIFIED':
            before = {key: candidate.get(key) for key in ('is_parent', 'first_creation')}
            before['attachments'] = list(candidate.get('attachments') or [])
            for key in ('is_parent', 'first_creation'):
                value = getattr(body, key)
                if value is not None:
                    candidate[key] = value
            candidate['attachments'] = list(dict.fromkeys([*before['attachments'], *body.evidence]))
            if len(candidate['attachments']) > 5:
                fail('核验事实最多关联5个不同凭证')
            if candidate.get('is_parent') is not False or candidate.get('first_creation') is not True:
                fail('必须核对非父体Seller SKU首次创建事实；未知信息不能计为新建')
            if not candidate.get('attachments'):
                fail('核验新建必须有关联凭证')
            validate_files(db, user, candidate['attachments'], 'nurture_day', row.id)
            after = {key: candidate.get(key) for key in ('is_parent', 'first_creation', 'attachments')}
            if before != after:
                amendment = {'before': before, 'after': after}
            source = linked_nurture_source(db, profile, candidate['source_event_ref']) if candidate.get('source_event_ref') else None
            _unique_listing(db, profile, candidate)
            event = append_event(db, profile, user, 'LISTING_CREATED', on=row.date, payload={**candidate, 'reason': body.reason, 'nurture_day_id': row.id}, evidence=candidate['attachments'], status='VERIFIED', quantity=1, unit='个', source_timezone=rules()['timezone'], corrects_id=source.id if source else None)
            candidate['event_id'] = event.id
        candidate['status'] = body.decision
    elif body.decision == 'CONFIRM_MISSING':
        if row.date >= business_today() or row.verified_count:
            fail('未闭日或已有核验成果不能确认未完成')
    elif body.decision == 'EXEMPT' and body.reason.strip() in {'周末', '星期六', '星期日'}:
        fail('周末不能自动作为豁免理由，须记录不可操作事实')
    row.evidence = entries
    row.verified_count = len({e['seller_sku'] for e in entries if e['status'] == 'VERIFIED'})
    review = {'decision': body.decision, 'reason': body.reason, 'evidence_id': body.evidence_id, 'actor_user_id': user.id, 'at': utcnow().isoformat()}
    if amendment:
        review['amendment'] = amendment
    row.verification = [*(row.verification or []), review]
    row.version += 1
    row.status = day_status(row, profile)
    profile.version += 1
    append_event(db, profile, user, 'NURTURE_VERIFIED', on=row.date, status='VERIFIED', payload={'day_id': row.id, **row.verification[-1]}, evidence=body.evidence)
    return row


def _day_fingerprint(user, row, profile, body):
    value = {'day_id': row.id, 'day_version': row.version, 'profile_version': profile.version, 'user': user.id,
             'rules': rules(), 'body': body.model_dump(mode='json', exclude={'preview_token'})}
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def preview_day_verification(user, row, profile, body):
    acl.require_capability(user, 'manage')
    check_version(row, body.version)
    if body.decision != 'EXEMPT':
        fail('只有豁免会改变分母并需要影响预览')
    if not rules()['enabled'] or row.rule_version != rules()['version']:
        fail('养店规则未启用或版本未确认', 409)
    if not body.evidence:
        fail('豁免须关联不可操作事实的凭证')
    value = {'fingerprint': _day_fingerprint(user, row, profile, body), 'expires': int(utcnow().timestamp()) + 600}
    data = base64.urlsafe_b64encode(json.dumps(value, sort_keys=True).encode()).decode()
    signature = hmac.new(_secret(), ('nurture-day-preview:' + data).encode(), hashlib.sha256).hexdigest()
    return {'preview_token': data + '.' + signature, 'affected_dates': [row.date], 'expires_in': 600,
            'note': '确认后该日不进入应执行分母；原证据保留'}


def _check_day_preview(user, row, profile, body):
    try:
        data, signature = str(body.preview_token).split('.')
        expected = hmac.new(_secret(), ('nurture-day-preview:' + data).encode(), hashlib.sha256).hexdigest()
        value = json.loads(base64.urlsafe_b64decode(data))
        valid = hmac.compare_digest(signature, expected) and value['expires'] >= utcnow().timestamp() and value['fingerprint'] == _day_fingerprint(user, row, profile, body)
    except (ValueError, KeyError, TypeError):
        valid = False
    if not valid:
        fail('日记录影响预览已失效，请重新预览', 409)


def benefit_ids(db, benefit_id):
    return [r[0] for r in db.query(BenefitProfile.profile_id).filter_by(benefit_id=benefit_id).all()]


def get_benefit(db, user, benefit_id, *, lock=False):
    query = db.query(BenefitRecord).filter_by(id=benefit_id)
    if lock:
        query = query.with_for_update()
    benefit = query.first()
    if benefit is None or not set(benefit_ids(db, benefit_id)).intersection(acl.visible_profile_ids(db, user)):
        fail('优惠记录不存在或不可访问', 404)
    return benefit


def full_benefit_access(db, user, benefit):
    linked = set(benefit_ids(db, benefit.id))
    if benefit.scope == 'SHOP':
        return bool(linked) and linked.issubset(acl.visible_profile_ids(db, user))
    account = {row[0] for row in db.query(StoreProfile.id).filter_by(seller_id=benefit.seller_id)}
    return (acl.has_capability(user, 'manage') or acl.has_capability(user, 'finance')) and bool(linked) and (linked | account).issubset(acl.visible_profile_ids(db, user))


def benefit_view(db, user, benefit):
    ids = benefit_ids(db, benefit.id)
    allowed = set(acl.visible_profile_ids(db, user))
    basic = {key: getattr(benefit, key) for key in ('id', 'name', 'scope', 'qualification', 'usage_status', 'version', 'policy_source', 'policy_version', 'claim_deadline', 'use_deadline')}
    basic['profile_ids'] = [i for i in ids if i in allowed]
    basic['shared_details_available'] = full_benefit_access(db, user, benefit)
    if basic['shared_details_available']:
        for key in ('currency', 'amount', 'used', 'remaining', 'value_kind', 'seller_id', 'starts_on', 'start_basis', 'evidence', 'verified_by', 'verified_at'):
            value = getattr(benefit, key)
            basic[key] = str(value) if isinstance(value, Decimal) else value
    return basic


def create_benefit(db, user, body):
    ids = sorted(set(body.profile_ids))
    profiles = [acl.get_profile(db, user, key, lock=True) for key in ids]
    if body.scope == 'SHOP' and len(profiles) != 1:
        fail('店铺范围优惠只允许关联一个店铺')
    if body.scope == 'SELLER':
        if not (acl.has_capability(user, 'manage') or acl.has_capability(user, 'finance')):
            fail('共享权益需账号范围管理或财务职责', 403)
        if not body.seller_id or any(p.seller_id != body.seller_id for p in profiles):
            fail('共享权益必须核对同一卖家账号')
        all_ids = {p.id for p in db.query(StoreProfile).filter_by(seller_id=body.seller_id).all()}
        if not all_ids.issubset(acl.visible_profile_ids(db, user)):
            fail('无账号全部关联店铺权限', 403)
    else:
        acl.require_record(user, profiles[0])
    scope_key = body.seller_id if body.scope == 'SELLER' else profiles[0].id
    if db.query(BenefitRecord.id).filter_by(scope=body.scope, scope_key=scope_key, policy_key=body.policy_key).first():
        fail('同范围同政策已有权益台账', 409)
    benefit = BenefitRecord(id=uid(), scope=body.scope, scope_key=scope_key, profile_id=profiles[0].id if body.scope == 'SHOP' else None,
                            seller_id=body.seller_id if body.scope == 'SELLER' else profiles[0].seller_id, name=body.name,
                            policy_key=body.policy_key, policy_source=body.policy_source, policy_version=body.policy_version,
                            value_kind=body.value_kind, applicant_user_id=user.id)
    db.add(benefit)
    db.flush()
    db.add_all([BenefitProfile(benefit_id=benefit.id, profile_id=p.id) for p in profiles])
    append_event(db, None, user, 'BENEFIT_CREATED', status='VERIFIED', payload={'name': benefit.name}, object_type='benefit', object_id=benefit.id)
    return benefit


def verify_benefit(db, user, benefit, body):
    if not (acl.has_capability(user, 'manage') or acl.has_capability(user, 'finance')) or not full_benefit_access(db, user, benefit):
        fail('缺少优惠范围核验职责', 403)
    check_version(benefit, body.version)
    if body.qualification != 'PENDING' and not body.evidence:
        fail('核验资格必须提供凭证')
    if body.usage_status is not None and body.qualification != 'APPLICABLE':
        fail('只有核验适用的优惠才能登记使用状态')
    validate_files(db, user, body.evidence, 'benefit', benefit.id)
    amounts = (body.amount, body.used, body.remaining)
    if any(x is not None for x in amounts) and not body.currency:
        fail('金额必须有币种')
    if all(x is not None for x in amounts) and body.amount - body.used != body.remaining:
        fail('额度、已使用和余额不一致')
    if body.usage_status == 'EXHAUSTED' and body.remaining != 0:
        fail('已用完必须有余额为零的核验事实')
    if body.usage_status == 'EXPIRED' and (not body.use_deadline or body.use_deadline >= business_today()):
        fail('已到期必须有已过去的使用截止日')
    if body.usage_status == 'AVAILABLE' and (body.remaining is None or body.remaining <= 0 or not body.use_deadline or body.use_deadline < business_today()):
        fail('可用状态须有正数剩余额度和有效使用截止日')
    if body.starts_on and (not body.start_basis or (body.use_deadline and body.use_deadline < body.starts_on)):
        fail('权益开始时间必须有依据且不晚于使用截止日')
    for key, value in body.model_dump(exclude={'version', 'reason'}).items():
        setattr(benefit, key, value)
    benefit.version += 1
    benefit.verified_by, benefit.verified_at = user.id, utcnow()
    append_event(db, None, user, 'BENEFIT_VERIFIED', status='VERIFIED', payload=body.model_dump(mode='json'), evidence=body.evidence,
                 object_type='benefit', object_id=benefit.id)
    return benefit
