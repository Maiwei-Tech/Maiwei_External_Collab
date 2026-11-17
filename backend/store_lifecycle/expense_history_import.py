"""Verified operations-payment / credit-limit archives, separate from old statistics.

No HTTP, DDL or commit. All original forms stay private in the archive tables;
only explicit, safe shop allocations are derived for the portal.
"""
import json
import re
from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import delete, select, update

from approval.payment_statistics_import import _aware, raw_digest
from approval.payment_statistics_models import PaymentImportRun, PaymentInstance, PaymentLine
from approval.payment_statistics_parser import _groups, _labels, _native_amount, _result, _safe_purpose, _SENSITIVE, _text
from .expense_feishu import TOPUP_CODE
from .payment_link import OPS_APPROVAL_CODE, DETAIL_ID, OWNER_ID, PURPOSE_ID, AMOUNT_ID

FLOW_NAMES = {OPS_APPROVAL_CODE: '付款申请-运营专用', TOPUP_CODE: '亚马逊跨境店铺信用卡额度充值申请'}
TOPUP_SHOP = 'widget17657646231480001'
TOPUP_AMOUNT = 'widget17657646590180001'
SITE = re.compile(r'[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*-[A-Za-z]{2}')


def _field(fields, key, kind):
    matches = [f for f in fields if isinstance(f, dict) and f.get('id') == key]
    return matches[0] if len(matches) == 1 and matches[0].get('type') == kind else {}


def _line(number, owner, money, purpose, groups, *, topup=False):
    owner = _text(owner)
    amount, currency = _native_amount(money)
    
    direct = money.get('currency')
    if isinstance(direct, str) and re.fullmatch(r'[A-Z]{3}', direct):
        currency = direct if currency is None else currency if currency == direct else None
    parts = owner.split(maxsplit=1)
    shop, group, issue = None, None, None
    if not owner or _SENSITIVE.search(owner):
        issue = 'MISSING_OR_SENSITIVE_SHOP'
    elif owner.startswith('非店铺'):
        issue = 'NON_SHOP_PAYMENT'
    elif (parts and SITE.fullmatch(parts[0]) and
          (len(parts) == 1 or not topup and re.fullmatch(r'[\w\s·（）()]+', parts[1]))):
        shop = parts[0].upper()
        found = _groups(parts[1], groups) if len(parts) > 1 else []
        group = found[0] if len(found) == 1 else None
    else:
        
        shop = owner.upper() if re.fullmatch(r'(?:BT|AC|A|M)\d{1,4}', owner, re.I) else None
        issue = 'SHOP_SITE_NOT_EXPLICIT'
    if issue is None and (amount is None or amount <= 0 or currency is None):
        issue = 'MISSING_OR_INVALID_AMOUNT_CURRENCY'
    return {'row_number': number, 'shop_name': shop, 'group_name': group,
            'amount': amount, 'currency': currency, 'purpose': _safe_purpose(purpose) if not topup else None,
            'ownership_text': ' / '.join(v for v in (shop, group) if v) or None,
            'ownership_source': 'TOPUP' if topup else 'DETAIL', 'included': issue is None,
            'exclusion_reason': issue}


def parse_instance(data, group_labels=()):
    code = data.get('approval_code')
    if code not in FLOW_NAMES:
        raise ValueError('unsupported_expense_history_flow')
    form = data.get('form')
    if isinstance(form, str):
        try:
            form = json.loads(form)
        except (TypeError, ValueError):
            form = None
    if not isinstance(form, list) or len(form) > 500:
        return _result([_line(1, None, {}, None, [])], ['INVALID_FORM'])
    if code == TOPUP_CODE:
        return _result([_line(1, _field(form, TOPUP_SHOP, 'input').get('value'),
                             _field(form, TOPUP_AMOUNT, 'amount'), None, [], topup=True)])
    rows = _field(form, DETAIL_ID, 'fieldList').get('value')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        return _result([_line(1, None, {}, None, [])], ['INVALID_DETAIL_ROWS'])
    groups = _labels(group_labels)
    parsed = []
    for number, fields in enumerate(rows, 1):
        fields = fields if isinstance(fields, list) else []
        parsed.append(_line(number, _field(fields, OWNER_ID, 'input').get('value'),
            _field(fields, AMOUNT_ID, 'amount'), _field(fields, PURPOSE_ID, 'input').get('value'), groups))
    return _result(parsed)


def prepare_archive(manifest, records, group_labels=()):
    code = manifest.get('approval_code')
    first, cutoff = manifest.get('requested_from_ms'), manifest.get('cutoff_ms')
    if (code not in FLOW_NAMES or not isinstance(first, int) or not isinstance(cutoff, int)
            or not 1 <= first <= cutoff or manifest.get('listing_complete') is not True
            or manifest.get('error_count') != 0):
        raise ValueError('archive_scope_or_completeness_invalid')
    pages = manifest.get('pages', [])
    if (not pages or pages[-1].get('has_more') is not False
            or any(page.get('has_more') is not True for page in pages[:-1])):
        raise ValueError('archive_pagination_incomplete')
    prepared, seen = [], set()
    for record in records:
        data = record['raw_data']
        instance = data.get('instance_code')
        if (not isinstance(instance, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', instance)
                or instance in seen or record.get('code') != instance or data.get('approval_code') != code
                or data.get('approval_name') != FLOW_NAMES[code]):
            raise ValueError('archive_identity_invalid')
        if raw_digest(data) != record['sha256']:
            raise ValueError('archive_hash_invalid')
        started = int(data['start_time'])
        if (not first <= started <= cutoff or not isinstance(data.get('status'), str)
                or not re.fullmatch(r'[A-Z_]{1,30}', data['status']) or not data.get('serial_number')
                or data.get('reverted') is not None and not isinstance(data['reverted'], bool)):
            raise ValueError('archive_metadata_invalid')
        seen.add(instance)
        prepared.append({'instance_code': instance, 'approval_code': code, 'approval_name': data['approval_name'],
            'serial_number': data['serial_number'], 'status': data['status'], 'reverted': data.get('reverted'),
            'source_start_ms': started, 'source_end_ms': int(data['end_time']) if data.get('end_time') else None,
            'raw_data': data, 'raw_sha256': record['sha256'], 'fetched_at': _aware(record['fetched_at']),
            **parse_instance(data, group_labels)})
    if (len(prepared) != manifest.get('listed_count') or len(prepared) != manifest.get('fetched_count')
            or sum(page['count'] for page in pages) != len(prepared)):
        raise ValueError('archive_count_mismatch')
    return prepared


def store_instance(session, item, run_id):
    """Private prepared-row writer; caller owns serialization and transaction."""
    current = session.execute(select(PaymentInstance.approval_code, PaymentInstance.fetched_at).where(
        PaymentInstance.instance_code == item['instance_code']).with_for_update()).first()
    if current is not None and current.approval_code != item['approval_code']:
        raise ValueError('archive_existing_flow_mismatch')
    if current is not None and _aware(current.fetched_at) > item['fetched_at']:
        return False
    values = {key: value for key, value in item.items() if key != 'lines'} | {'import_run_id': run_id}
    if current is None:
        session.add(PaymentInstance(**values))
    else:
        session.execute(update(PaymentInstance).where(PaymentInstance.instance_code == item['instance_code']).values(**values))
    session.flush()
    session.execute(delete(PaymentLine).where(PaymentLine.instance_code == item['instance_code']))
    for line in item['lines']:
        session.add(PaymentLine(instance_code=item['instance_code'], **line))
    return True


def import_archive(session, manifest, prepared):
    """Caller owns one transaction. Prior complete rows survive any failed import."""
    code = manifest.get('approval_code')
    if code not in FLOW_NAMES or any(item['approval_code'] != code for item in prepared):
        raise ValueError('unsupported_expense_history_flow')
    run = PaymentImportRun(id=str(uuid4()), approval_code=code,
        requested_from_ms=manifest['requested_from_ms'], cutoff_ms=manifest['cutoff_ms'], status='IMPORTING',
        listed_count=manifest['listed_count'], fetched_count=len(prepared), eligible_row_count=0,
        excluded_row_count=0, error_count=0, manifest=dict(manifest))
    session.add(run)
    session.flush()
    skipped = 0
    for item in prepared:
        if not store_instance(session, item, run.id):
            skipped += 1
            continue
        for line in item['lines']:
            if line['included']:
                run.eligible_row_count += 1
            else:
                run.excluded_row_count += 1
    run.manifest = dict(manifest) | {'skipped_newer_count': skipped}
    run.status = 'COMPLETE_WITH_NEWER' if skipped else 'COMPLETE'
    run.finished_at = datetime.now(timezone.utc)
    session.flush()
    return run
