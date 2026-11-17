"""Cached, shop-scoped payment history. No native forms or external reads."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, exists, extract, func, inspect, literal, select, union_all

from auth.dependencies import get_current_active_user
from database import get_db
from stores.models import Store
from approval.payment_statistics_models import PaymentInstance, PaymentLine
from approval.payment_statistics_parser import _safe_purpose
from . import acl
from .approval_detail import _safe
from .expense_models import ApprovalLink, PaymentRow
from .form_models import FormSubmission
from .models import StoreProfile
from .operating import timestamp
from .payment_link import APPROVAL_CODE, APPROVAL_CODES
from .history_access import archived_shop_filters, coverage, sync_state, verified_applicant_id

router = APIRouter()


def _rows(db, user, shop):
    profiles = acl.visible_profiles_query(db, user)
    if shop:
        profile = acl.get_profile(db, user, shop)
        profiles = profiles.filter(StoreProfile.id == profile.id)
    visible = profiles.with_entities(StoreProfile.id).subquery()
    own = select(FormSubmission.instance_code).where(
        FormSubmission.flow == 'PAYMENT', FormSubmission.owner_id == user.id,
        FormSubmission.instance_code.is_not(None), FormSubmission.rejected.is_(False))
    finance = acl.has_capability(user, 'finance')
    ready = {'feishu_payment_instances', 'feishu_payment_lines'} <= set(inspect(db.connection()).get_table_names())
    identity = verified_applicant_id(db, user) if ready and not finance else None
    identity_matches = PaymentInstance.raw_data['user_id'].as_string() == identity if identity else literal(False)
    reverted = PaymentInstance.reverted if ready else literal(None)
    linked = select(
        ApprovalLink.instance_code.label('instance_code'), PaymentRow.row_number.label('row_number'),
        ApprovalLink.id.label('link_id'),
        (literal(finance and acl.has_capability(user, 'manage')) | ApprovalLink.instance_code.in_(own)).label('can_refresh'),
        ApprovalLink.sync_error_message.label('sync_warning'),
        ApprovalLink.profile_id.label('shop_id'), StoreProfile.name.label('shop_name'),
        literal(None).label('group_name'), literal(True).label('included'), literal(None).label('exclusion_reason'),
        PaymentRow.purpose.label('purpose'), PaymentRow.amount.label('amount'), PaymentRow.currency.label('currency'),
        ApprovalLink.status.label('status'), reverted.label('reverted'),
        literal('').label('serial'), literal('门户已关联付款').label('source'),
        (extract('epoch', func.coalesce(ApprovalLink.source_started_at, ApprovalLink.created_at)) * 1000).label('started_ms'),
        ApprovalLink.synced_at.label('synced_at'), literal(2).label('priority'),
    ).select_from(ApprovalLink).join(PaymentRow, PaymentRow.link_id == ApprovalLink.id).join(
        StoreProfile, StoreProfile.id == ApprovalLink.profile_id).where(
        ApprovalLink.flow_type == 'PAYMENT', ApprovalLink.approval_code.in_(APPROVAL_CODES),
        ApprovalLink.profile_id.in_(select(visible.c.id)))
    if ready:
        
        
        linked = linked.outerjoin(PaymentInstance,
            (PaymentInstance.instance_code == ApprovalLink.instance_code) &
            (PaymentInstance.approval_code == ApprovalLink.approval_code))
    if not finance:
        linked = linked.where(ApprovalLink.instance_code.in_(own) | identity_matches)

    candidates = [linked]
    if ready:
        linked_archive = select(ApprovalLink.id).join(PaymentRow, PaymentRow.link_id == ApprovalLink.id).where(
            ApprovalLink.instance_code == PaymentInstance.instance_code,
            ApprovalLink.profile_id == StoreProfile.id, ApprovalLink.flow_type == 'PAYMENT',
            ApprovalLink.approval_code.in_(APPROVAL_CODES),
        ).correlate(PaymentInstance, StoreProfile)
        if not finance:
            
            linked_archive = linked_archive.where(ApprovalLink.instance_code.in_(own) |
                ((ApprovalLink.approval_code == PaymentInstance.approval_code) & identity_matches))
        historical = select(
            PaymentInstance.instance_code.label('instance_code'), PaymentLine.row_number.label('row_number'),
            literal(None).label('link_id'), literal(False).label('can_refresh'), literal(None).label('sync_warning'),
            StoreProfile.id.label('shop_id'), Store.name.label('shop_name'),
            PaymentLine.group_name.label('group_name'), PaymentLine.included.label('included'),
            PaymentLine.exclusion_reason.label('exclusion_reason'),
            PaymentLine.purpose.label('purpose'), PaymentLine.amount.label('amount'), PaymentLine.currency.label('currency'),
            PaymentInstance.status.label('status'), PaymentInstance.reverted.label('reverted'),
            PaymentInstance.serial_number.label('serial'), case(
                (PaymentInstance.approval_code == APPROVAL_CODE, '飞书历史付款申请'),
                else_='飞书历史付款申请-运营专用').label('source'),
            PaymentInstance.source_start_ms.label('started_ms'), PaymentInstance.fetched_at.label('synced_at'),
            literal(1).label('priority'),
        ).join(PaymentLine, PaymentLine.instance_code == PaymentInstance.instance_code).join(
            Store, func.lower(func.trim(Store.name)) == func.lower(func.trim(PaymentLine.shop_name))).outerjoin(
            StoreProfile, StoreProfile.portal_store_id == Store.id).where(
            PaymentInstance.approval_code.in_(APPROVAL_CODES),
            *archived_shop_filters(db, user, shop),
            ~exists(linked_archive))
        if not finance:
            
            manages_legacy_shop = (PaymentInstance.approval_code == APPROVAL_CODE) & (Store.owner_user_id == user.id)
            historical = historical.where(PaymentInstance.instance_code.in_(own) | identity_matches | manages_legacy_shop)
        candidates.append(historical)
    combined = union_all(*candidates).subquery()
    ranked = select(*combined.c, func.row_number().over(
        partition_by=(combined.c.instance_code, combined.c.shop_id, combined.c.row_number),
        order_by=(combined.c.synced_at.desc(), combined.c.priority.desc()),
    ).label('position')).subquery()
    return (select(*[ranked.c[key] for key in combined.c.keys()]).where(ranked.c.position == 1).subquery(),
            ready, finance, bool(identity))


def _scope(db, user, shop, first=None, last=None, status=None, q=''):
    rows, ready, finance, identity_linked = _rows(db, user, shop)
    return filter_rows(rows, first, last, status, q), ready, finance, identity_linked


def filter_rows(rows, first=None, last=None, status=None, q=''):
    if first and last and first > last:
        raise HTTPException(422, '开始日期不能晚于结束日期')
    query = select(rows)
    tz = ZoneInfo('Asia/Shanghai')
    if first:
        query = query.where(rows.c.started_ms >= int(datetime.combine(first, time.min, tz).timestamp() * 1000))
    if last and last < date.max:
        query = query.where(rows.c.started_ms < int(datetime.combine(last + timedelta(days=1), time.min, tz).timestamp() * 1000))
    if status:
        query = query.where(rows.c.status == status)
    if q:
        query = query.where(rows.c.serial.contains(q, autoescape=True) | rows.c.instance_code.contains(q, autoescape=True)
                            | rows.c.purpose.contains(q, autoescape=True) | rows.c.shop_name.icontains(q, autoescape=True))
    return query.subquery()


def _view(row):
    value = dict(row)
    value['purpose'] = _safe_purpose(_safe(value['purpose'], 200)) or '用途待核对'
    value['shop_name'] = _safe(value['shop_name'], 120) or '店铺'
    value['group_name'] = _safe(value['group_name'], 120)
    value['reverted'] = None if value['reverted'] is None else bool(value['reverted'])
    value['sync_warning'] = '最近同步未通过核对，暂保留上次结果。' if value['sync_warning'] else None
    value['exclusion_reason'] = '归属或金额币种待核，未计入汇总' if not value['included'] else None
    value['amount'] = str(value['amount']) if value['amount'] is not None else None
    synced = timestamp(value['synced_at'])
    value['synced_at'] = synced.isoformat() if synced else None
    value.pop('priority', None)
    return value


def page_result(db, rows, page, size):
    groups = select(rows.c.instance_code, func.max(rows.c.started_ms).label('started_ms')).group_by(rows.c.instance_code).subquery()
    total = db.scalar(select(func.count()).select_from(groups))
    codes = db.scalars(select(groups.c.instance_code).order_by(groups.c.started_ms.desc().nulls_last(),
        groups.c.instance_code).offset((page - 1) * size).limit(size)).all()
    details = db.execute(select(rows).where(rows.c.instance_code.in_(codes)).order_by(rows.c.row_number)).mappings().all()
    items = []
    for code in codes:
        selected = [_view(row) for row in details if row['instance_code'] == code]
        head = selected[0]
        items.append({key: head[key] for key in ('instance_code', 'serial', 'status', 'reverted', 'started_ms', 'synced_at', 'source')}
                     | {'rows': selected})
    totals = db.execute(select(rows.c.currency, rows.c.status, rows.c.reverted, func.sum(rows.c.amount).label('amount'),
        func.count().label('row_count')).where(rows.c.included.is_(True)).group_by(rows.c.currency, rows.c.status, rows.c.reverted)).mappings().all()
    return {'items': items, 'total': total, 'page': page, 'size': size,
            'totals': [dict(row) | {'amount': str(row['amount']) if row['amount'] is not None else None,
                'reverted': None if row['reverted'] is None else bool(row['reverted'])} for row in totals]}


@router.get('/payment-history')
def history(shop: str | None = None, first: date | None = None, last: date | None = None,
            status: str | None = Query(None, max_length=30), q: str = Query('', max_length=100),
            page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
            user=Depends(get_current_active_user), db=Depends(get_db)):
    rows, ready, finance, identity_linked = _scope(db, user, shop, first, last, status, q.strip())
    metadata_ready = ready and inspect(db.connection()).has_table('feishu_payment_import_runs')
    return page_result(db, rows, page, size) | {
            'history_ready': ready, 'scope': 'authorized' if finance else 'own_or_managed_history',
            'own_archive_linked': identity_linked if ready and not finance else None,
            'coverage': coverage(db, APPROVAL_CODES, metadata_ready),
            'sync_state': sync_state(db, APPROVAL_CODES, metadata_ready),
            'coverage_note': '展示能精确归属到所选店铺站点的历史与门户申请。资料不全的行标为待核且不计汇总；店号缺少站点或归属不明的原单仍待核对。'}


@router.get('/payment-history/{instance_code}')
def detail(instance_code: str, shop: str | None = None,
           user=Depends(get_current_active_user), db=Depends(get_db)):
    rows, *_ = _rows(db, user, shop)
    details = db.execute(select(rows).where(rows.c.instance_code == instance_code).order_by(rows.c.row_number)).mappings().all()
    if not details:
        raise HTTPException(404, '该付款记录不存在或不在当前可查看范围')
    return {'instance_code': instance_code, 'rows': [_view(row) for row in details]}
