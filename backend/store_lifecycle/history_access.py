"""Local receipt-based identity and safe metadata shared by expense histories."""
from collections import Counter
import re

from sqlalchemy import BigInteger, cast, func, select, union_all

from approval.payment_statistics_models import PaymentImportRun
from stores.models import Store
from . import acl
from .expense_feishu import TOPUP_CODE
from .expense_models import ExpenseRequest
from .form_models import FormSubmission
from .identity_reconciliation import AMAZON_PLATFORMS
from .models import StoreProfile
from .operating import timestamp
from .payment_link import OPS_APPROVAL_CODE


def archived_shop_filters(db, user, shop):
    
    names = Counter(name.strip().casefold() for (name,) in db.query(Store.name) if name)
    unique_names = [name for name, count in names.items() if count == 1
                    and re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*-[a-z]{2}', name)]
    scope = StoreProfile.id == shop if shop else Store.id.in_(acl.visible_store_ids(db, user))
    return scope, func.lower(Store.platform).in_(AMAZON_PLATFORMS), func.lower(func.trim(Store.name)).in_(unique_names)


def verified_applicant_id(db, user):
    """Only successful native receipts establish identity; ambiguous bindings deny.

    JSON scalar extraction is deliberate: neither frozen forms nor bank data are
    loaded. Current shop ownership or employee names cannot prove past authorship.
    """
    submission_uid = FormSubmission.context['user_id'].as_string()
    expense_uid = ExpenseRequest.form_snapshot['user_id'].as_string()
    identities = union_all(
        select(FormSubmission.owner_id.label('owner'), submission_uid.label('uid')).where(
            FormSubmission.flow == 'PAYMENT', FormSubmission.rejected.is_(False),
            FormSubmission.instance_code.is_not(None),
            FormSubmission.context['approval_code'].as_string() == OPS_APPROVAL_CODE),
        select(ExpenseRequest.applicant_id.label('owner'), expense_uid.label('uid')).where(
            ExpenseRequest.instance_code.is_not(None), ExpenseRequest.submit_status == 'SUBMITTED',
            ExpenseRequest.form_snapshot['approval_code'].as_string() == TOPUP_CODE),
    ).subquery()
    ids = db.scalars(select(identities.c.uid).where(
        identities.c.owner == user.id, identities.c.uid.is_not(None)).distinct().limit(2)).all()
    if (len(ids) != 1 or not isinstance(ids[0], str)
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', ids[0])
            or ids[0].startswith(('ou_', 'on_', 'od-'))):
        return None
    owners = db.scalar(select(func.count(func.distinct(identities.c.owner))).where(identities.c.uid == ids[0]))
    return ids[0] if owners == 1 else None


def coverage(db, codes, ready):
    if not ready:
        return []
    ranked = select(
        PaymentImportRun.approval_code, PaymentImportRun.requested_from_ms,
        PaymentImportRun.cutoff_ms, PaymentImportRun.listed_count,
        PaymentImportRun.fetched_count, PaymentImportRun.finished_at,
        func.row_number().over(partition_by=PaymentImportRun.approval_code,
            order_by=(PaymentImportRun.cutoff_ms.desc(), PaymentImportRun.finished_at.desc())).label('position'),
    ).where(PaymentImportRun.approval_code.in_(codes),
            PaymentImportRun.status.in_(('COMPLETE', 'COMPLETE_WITH_NEWER')),
            PaymentImportRun.requested_from_ms == 1).subquery()
    rows = db.execute(select(*[ranked.c[key] for key in ranked.c.keys() if key != 'position']).where(
        ranked.c.position == 1)).mappings()
    latest = []
    for row in rows:
        synced = timestamp(row['finished_at'])
        latest.append(dict(row) | {'finished_at': synced.isoformat() if synced else None})
    return latest


def _sync_state_query(codes, dialect):
    
    manifest = PaymentImportRun.manifest
    failures = (func.json_object_keys(manifest['instance_failures']) if dialect == 'postgresql'
                else func.json_each(manifest, '$.instance_failures')).table_valued('key')
    retry_count = select(func.count()).select_from(failures).correlate(PaymentImportRun).scalar_subquery()
    return select(PaymentImportRun.approval_code,
        *[cast(manifest[key].as_string(), BigInteger).label(key)
          for key in ('last_attempt_ms', 'last_success_ms', 'cooldown_until_ms')],
        manifest['error_code'].as_string().label('error_code'),
        func.coalesce(func.json_array_length(manifest['pending']), 0).label('pending_count'),
        retry_count.label('retry_count'),
    ).where(PaymentImportRun.approval_code.in_(codes), PaymentImportRun.status == 'POLL_CURSOR')


def sync_state(db, codes, ready):
    if not ready:
        return []
    rows = db.execute(_sync_state_query(codes, db.bind.dialect.name)).mappings()
    return [dict(row) | {'error_code': 'FEISHU_HISTORY_READ_FAILED' if row['error_code'] else None} for row in rows]
