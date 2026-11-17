"""Cached credit-card limit applications; never actual spend or available balance."""
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, exists, extract, func, inspect, literal, select, union_all

from auth.dependencies import get_current_active_user
from database import get_db
from stores.models import Store
from approval.payment_statistics_models import PaymentInstance, PaymentLine
from . import acl
from .expense_feishu import TOPUP_CODE
from .expense_models import ExpenseRequest
from .history_access import archived_shop_filters, coverage, sync_state, verified_applicant_id
from .models import StoreProfile
from .payment_history import _view, filter_rows, page_result

router = APIRouter()


def _rows(db, user, shop):
    profiles = acl.visible_profiles_query(db, user)
    if shop:
        profiles = profiles.filter(StoreProfile.id == acl.get_profile(db, user, shop).id)
    visible = profiles.with_entities(StoreProfile.id).subquery()
    finance = acl.has_capability(user, 'finance')
    ready = {'feishu_payment_instances', 'feishu_payment_lines'} <= set(inspect(db.connection()).get_table_names())
    identity = verified_applicant_id(db, user) if ready and not finance else None
    portal_conditions = (
        ExpenseRequest.deleted.is_(False), ExpenseRequest.instance_code.is_not(None),
        ExpenseRequest.submit_status == 'SUBMITTED',
        ExpenseRequest.form_snapshot['approval_code'].as_string() == TOPUP_CODE,
    )
    newer = (PaymentInstance.fetched_at >= ExpenseRequest.synced_at) | ExpenseRequest.synced_at.is_(None)
    archived_status = case((PaymentInstance.instance_code.is_not(None) & newer, PaymentInstance.status),
                           else_=ExpenseRequest.approval_status) if ready else ExpenseRequest.approval_status
    synced = case((PaymentInstance.instance_code.is_not(None) & newer, PaymentInstance.fetched_at),
                  else_=ExpenseRequest.synced_at) if ready else ExpenseRequest.synced_at
    portal = select(
        ExpenseRequest.instance_code.label('instance_code'), literal(1).label('row_number'),
        ExpenseRequest.id.label('expense_id'), literal(None).label('link_id'),
        literal(False).label('can_refresh'), ExpenseRequest.sync_error_message.label('sync_warning'),
        ExpenseRequest.profile_id.label('shop_id'), StoreProfile.name.label('shop_name'),
        literal(None).label('group_name'), literal(True).label('included'), literal(None).label('exclusion_reason'),
        literal('信用卡额度申请').label('purpose'), ExpenseRequest.amount.label('amount'), ExpenseRequest.currency.label('currency'),
        archived_status.label('status'), (PaymentInstance.reverted if ready else literal(None)).label('reverted'),
        (func.coalesce(PaymentInstance.serial_number, '') if ready else literal('')).label('serial'),
        literal('门户信用卡额度申请').label('source'),
        (extract('epoch', func.coalesce(ExpenseRequest.source_started_at, ExpenseRequest.created_at)) * 1000).label('started_ms'),
        synced.label('synced_at'), literal(2).label('priority'),
    ).select_from(ExpenseRequest).join(StoreProfile, StoreProfile.id == ExpenseRequest.profile_id).where(
        *portal_conditions, ExpenseRequest.profile_id.in_(select(visible.c.id)))
    if ready:
        portal = portal.outerjoin(PaymentInstance, (PaymentInstance.instance_code == ExpenseRequest.instance_code)
                                  & (PaymentInstance.approval_code == TOPUP_CODE))
    if not finance:
        portal = portal.where(ExpenseRequest.applicant_id == user.id)
    candidates = [portal]
    if ready:
        archived = select(
            PaymentInstance.instance_code.label('instance_code'), PaymentLine.row_number.label('row_number'),
            literal(None).label('expense_id'), literal(None).label('link_id'), literal(False).label('can_refresh'),
            literal(None).label('sync_warning'), StoreProfile.id.label('shop_id'), Store.name.label('shop_name'),
            literal(None).label('group_name'), PaymentLine.included.label('included'), PaymentLine.exclusion_reason.label('exclusion_reason'),
            literal('信用卡额度申请').label('purpose'), PaymentLine.amount.label('amount'), PaymentLine.currency.label('currency'),
            PaymentInstance.status.label('status'), PaymentInstance.reverted.label('reverted'), PaymentInstance.serial_number.label('serial'),
            literal('飞书历史信用卡额度申请').label('source'), PaymentInstance.source_start_ms.label('started_ms'),
            PaymentInstance.fetched_at.label('synced_at'), literal(1).label('priority'),
        ).join(PaymentLine, PaymentLine.instance_code == PaymentInstance.instance_code).join(
            Store, func.lower(func.trim(Store.name)) == func.lower(func.trim(PaymentLine.shop_name))).outerjoin(
            StoreProfile, StoreProfile.portal_store_id == Store.id).where(
            PaymentInstance.approval_code == TOPUP_CODE,
            *archived_shop_filters(db, user, shop),
            ~exists(select(ExpenseRequest.id).where(*portal_conditions,
                ExpenseRequest.instance_code == PaymentInstance.instance_code, ExpenseRequest.profile_id == StoreProfile.id)))
        if not finance:
            archived = archived.where(PaymentInstance.raw_data['user_id'].as_string() == identity if identity else literal(False))
        candidates.append(archived)
    return union_all(*candidates).subquery(), ready, finance, bool(identity)


@router.get('/topup-history')
def history(shop: str | None = None, first: date | None = None, last: date | None = None,
            status: str | None = Query(None, max_length=30), q: str = Query('', max_length=100),
            page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
            user=Depends(get_current_active_user), db=Depends(get_db)):
    rows, ready, finance, identity_linked = _rows(db, user, shop)
    rows = filter_rows(rows, first, last, status, q.strip())
    metadata_ready = ready and inspect(db.connection()).has_table('feishu_payment_import_runs')
    return page_result(db, rows, page, size) | {
        'history_ready': ready, 'scope': 'authorized' if finance else 'own_verified',
        'own_archive_linked': identity_linked if ready and not finance else None,
        'coverage': coverage(db, (TOPUP_CODE,), metadata_ready),
        'sync_state': sync_state(db, (TOPUP_CODE,), metadata_ready),
        'coverage_note': '仅展示能精确归属店铺站点的信用卡额度申请。金额为申请额度累计，不代表实际广告花费、付款或当前可用余额。草稿和提交结果待核的申请请在充值办理列表查看。',
    }


@router.get('/topup-history/{instance_code}')
def detail(instance_code: str, shop: str | None = None,
           user=Depends(get_current_active_user), db=Depends(get_db)):
    rows, *_ = _rows(db, user, shop)
    details = db.execute(select(rows).where(rows.c.instance_code == instance_code).order_by(rows.c.row_number)).mappings().all()
    if not details:
        raise HTTPException(404, '该额度申请不存在或不在当前可查看范围')
    return {'instance_code': instance_code, 'rows': [_view(row) for row in details]}
