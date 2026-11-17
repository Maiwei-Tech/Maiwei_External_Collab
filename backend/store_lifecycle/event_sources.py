"""Read-only, bounded event sources; source observations are never creation facts.

Only whitelisted columns are copied. No response bodies, tokens, addresses or raw
approval forms enter the lifecycle event payload. All identity checks fail closed.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re
from zoneinfo import ZoneInfo

from sqlalchemy import inspect, text
from . import acl
from .sources import resolve_shop


def _read(conn, sql, params):
    return [dict(row) for row in conn.execute(text(sql), params).mappings()]


def _zone(domain):
    configured = acl.settings().get('event_source_timezones', {})
    if not isinstance(configured, dict):
        raise ValueError('SOURCE_TIMEZONE_INVALID')
    value = configured.get(domain)
    if value:
        try:
            ZoneInfo(value)
        except (ValueError, TypeError, KeyError):
            raise ValueError('SOURCE_TIMEZONE_INVALID') from None
    return value


def _date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    match = re.fullmatch(r'(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[ T].*)?', str(value or '').strip())
    if not match:
        return None
    try:
        return date(*map(int, match.groups()))
    except ValueError:
        return None


def _instant(value, zone):
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            if not zone:
                return None
            local = parsed.replace(tzinfo=ZoneInfo(zone))
            
            if local.utcoffset() != local.replace(fold=1).utcoffset():
                return None
            parsed = local
        return parsed.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def _when(value, zone, *, day=False):
    instant = None if day else _instant(value, zone)
    return {'occurred_at': instant, 'occurred_date': _date(value),
            'date_precision': 'TIME' if instant else ('DAY' if _date(value) else 'UNKNOWN'),
            'source_timezone': zone}


def _number(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() and result >= 0 else None
    except (InvalidOperation, TypeError):
        return None


def _page(rows, size, key, convert):
    selected = rows[:size]
    items = []
    for row in selected:
        result = convert(row)
        items.extend(result if isinstance(result, list) else [result] if result else [])
    return {'items': items, 'cursor': key(selected[-1]) if selected else {}, 'remaining': len(rows) > size}


def _business(conn, profile):
    shop = resolve_shop(conn, profile)
    rows = _read(conn, 'SELECT id FROM amz_shop_list WHERE sid=:sid LIMIT 2', {'sid': int(profile.sid)})
    if len(rows) != 1 or (profile.business_row_id and int(profile.business_row_id) != rows[0]['id']):
        raise ValueError('BUSINESS_ID_MISMATCH')
    return {**shop, 'id': rows[0]['id']}


def _listing(conn, profile, first, last, cursor, size):
    
    rows = _read(conn, '''SELECT /*+ MAX_EXECUTION_TIME(5000) */ sid,seller_sku,asin,parent_asin,
        parent_msku,is_delete,listing_date,synced_at FROM listing
        WHERE sid=:sid AND seller_sku>:after ORDER BY seller_sku LIMIT :limit''',
        {'sid': str(profile.sid), 'after': cursor.get('sku', ''), 'limit': size + 1})
    zone = _zone('listing')
    def convert(row):
        return {'key': [str(profile.sid), row['seller_sku']], 'type': 'LISTING_OBSERVED',
                'observed_at': _instant(row['synced_at'], zone), 'evidence_status': 'PENDING',
                'payload': {'seller_sku': row['seller_sku'], 'asin': row['asin'],
                    'source_listing_date': str(row['listing_date']) if row['listing_date'] else None,
                    'is_deleted': str(row['is_delete']) == '1', 'parent_asin': row['parent_asin'],
                    'parent_sku': row['parent_msku'], 'first_creation': None,
                    'observation_only': True, 'reason': 'CATALOG_DATE_NOT_CREATION_PROOF'}}
    return _page(rows, size, lambda row: {'sku': row['seller_sku']}, convert)


def _submissions(conn, profile, first, last, cursor, size):
    shop = _business(conn, profile)
    rows = _read(conn, '''SELECT /*+ MAX_EXECUTION_TIME(5000) */ id,shop_id,sid,marketplace_id,
        seller_id,sku,asin,status,submission_id,operation,ok,created_at
        FROM amazon_listing_submission_events WHERE shop_id=:shop AND created_at>=:first
        AND created_at<:end AND id>:after ORDER BY id LIMIT :limit''',
        {'shop': shop['id'], 'first': first.isoformat(), 'end': (last+timedelta(days=1)).isoformat(),
         'after': cursor.get('id', 0), 'limit': size+1})
    zone = _zone('listing_submissions')
    def convert(row):
        if (str(row['sid'] or '') != str(profile.sid) or not profile.marketplace_id
            or row['marketplace_id'] != profile.marketplace_id
            or not profile.seller_id or row['seller_id'] != profile.seller_id):
            return None
        operation = str(row['operation'] or '').upper()
        if operation != 'SUBMIT' or row['ok'] != 1 or not row['sku']:
            return None
        
        return {'key': row['id'], 'type': 'LISTING_CREATED', 'evidence_status': 'PENDING',
                **_when(row['created_at'], zone), 'payload': {'seller_sku': row['sku'],
                    'asin': row['asin'], 'submission_id': row['submission_id'], 'source_status': row['status'],
                    'operation': operation, 'first_creation': None, 'is_parent': None,
                    'reason': 'ACCEPTED_SUBMISSION_REQUIRES_CREATION_VERIFICATION'}}
    return _page(rows, size, lambda row: {'id': row['id']}, convert)


def _ticket(conn, shop_name, *, code=None, approval=None):
    if code:
        rows = _read(conn, '''SELECT /*+ MAX_EXECUTION_TIME(5000) */ a.store_name,a.instance_code,a.fba_code,
            p.serial_number,p.delivery_store FROM amz_fba_info a JOIN shipping_process p
            ON p.instance_code=a.instance_code WHERE a.fba_code=:code LIMIT 3''', {'code': code})
    elif approval:
        rows = _read(conn, '''SELECT serial_number,delivery_store FROM shipping_process
            WHERE serial_number=:code OR instance_code=:code LIMIT 3''', {'code': approval})
    else:
        return None
    if len(rows) != 1 or rows[0]['delivery_store'] != shop_name:
        return None
    if code and (rows[0]['store_name'] != shop_name or rows[0]['fba_code'] != code):
        return None
    return rows[0]['serial_number']


def _warehouse(conn, profile, first, last, cursor, size):
    
    if acl.settings().get('warehouse_access_path_confirmed') is not True:
        raise ValueError('WAREHOUSE_ACCESS_PATH_UNVERIFIED')
    indexes = inspect(conn).get_indexes('仓库出货数据')
    if not any(index.get('column_names', [])[:2] == ['店铺', '数据日期'] for index in indexes):
        raise ValueError('WAREHOUSE_INDEX_REQUIRED')
    shop = resolve_shop(conn, profile)
    
    
    rows = _read(conn, '''SELECT /*+ MAX_EXECUTION_TIME(5000) */ 审批编号 AS approval,sku,msku,
        数据日期 AS source_day,MAX(发货日期) AS ship_date,MAX(`出货`) AS source_status,
        MAX(实际发货数量) AS units,COUNT(*) AS row_count FROM 仓库出货数据
        WHERE 店铺=:shop AND 数据日期>=:first AND 数据日期<=:last
        GROUP BY 审批编号,sku,msku,数据日期
        ORDER BY 数据日期,审批编号,sku,msku LIMIT :limit OFFSET :offset''',
        {'shop': shop['Shop_Name'], 'first': first.isoformat(), 'last': last.isoformat(),
         'limit': size+1, 'offset': cursor.get('offset', 0)})
    zone = _zone('warehouse')
    def convert(row):
        ticket = _ticket(conn, shop['Shop_Name'], approval=row['approval'])
        if not ticket:
            return None
        units = _number(row['units']) if row['row_count'] == 1 else None
        
        verified = (acl.settings().get('warehouse_dispatch_contract_confirmed') is True
                    and zone and _date(row['ship_date']) and row['source_status'] == '出货'
                    and row['row_count'] == 1 and units is not None and units > 0)
        return {'key': [ticket, row['sku'], row['msku'], str(row['source_day'])],
                'type': 'SHIPMENT_DISPATCHED', 'evidence_status': 'VERIFIED' if verified else 'PENDING',
                **_when(row['ship_date'], zone, day=True), 'quantity': units, 'unit': '件',
                'payload': {'source_ticket': ticket, 'seller_sku': row['msku'], 'local_sku': row['sku'],
                    'dispatch_batch_id': None, 'source_day': str(row['source_day']),
                    'source_date_raw': row['ship_date'], 'source_status': row['source_status'],
                    'source_row_count': row['row_count'], 'batch_identity_verified': False}}
    result = _page(rows, size, lambda row: {'offset': cursor.get('offset', 0)+min(len(rows), size)}, convert)
    result['coverage_note'] = 'LEGACY_SOURCE_NO_PRIMARY_KEY;REPLAY_DEDUP_REQUIRED'
    return result


def _logistics(conn, profile, first, last, cursor, size):
    shop = resolve_shop(conn, profile)
    rows = _read(conn, '''SELECT /*+ MAX_EXECUTION_TIME(5000) */ id,shop,shipment_no,ship_date,
        sign_date,total_qty,created_at FROM logistics_plan WHERE shop=:shop AND id>:after
        ORDER BY id LIMIT :limit''', {'shop': shop['Shop_Name'], 'after': cursor.get('id', 0), 'limit': size+1})
    zone = _zone('logistics')
    def convert(row):
        ticket = _ticket(conn, shop['Shop_Name'], code=row['shipment_no'])
        if not ticket or not row['sign_date']:
            return None
        
        
        return {'key': [row['id'], 'signed'], 'type': 'LOGISTICS_SIGNED',
                'evidence_status': 'VERIFIED' if _date(row['sign_date']) and zone else 'PENDING',
                **_when(row['sign_date'], zone, day=True), 'payload': {'source_ticket': ticket,
                    'shipment_id': row['shipment_no'], 'source_date_raw': row['sign_date'],
                    'reason': 'CARRIER_SIGNED_NOT_AMAZON_RECEIVED'}}
    return _page(rows, size, lambda row: {'id': row['id']}, convert)


def _amazon_receiving(conn, profile, first, last, cursor, size):
    shop = resolve_shop(conn, profile)
    if not profile.seller_id:
        raise ValueError('SELLER_ID_UNBOUND')
    rows = _read(conn, '''SELECT /*+ MAX_EXECUTION_TIME(5000) */ id,seller_id,shipment_id,
        shipment_status,total_units_received,updated_at FROM fba_shipments
        WHERE seller_id=:seller AND id>:after ORDER BY id LIMIT :limit''',
        {'seller': profile.seller_id, 'after': cursor.get('id', 0), 'limit': size+1})
    def convert(row):
        if row['seller_id'] != profile.seller_id:
            return None
        ticket = _ticket(conn, shop['Shop_Name'], code=row['shipment_id'])
        if not ticket:
            return None
        return {'key': row['id'], 'type': 'AMAZON_RECEIVED', 'evidence_status': 'PENDING',
            'observed_at': _instant(row['updated_at'], _zone('amazon_receiving')),
            'payload': {'source_ticket': ticket, 'shipment_id': row['shipment_id'],
                'source_status': row['shipment_status'], 'received_quantity_observed': row['total_units_received'],
                'observation_only': True, 'reason': 'CURRENT_STATUS_HAS_NO_RECEIPT_TIMESTAMP'}}
    return _page(rows, size, lambda row: {'id': row['id']}, convert)


def _inventory(conn, profile, first, last, cursor, size):
    rows = _read(conn, '''SELECT /*+ MAX_EXECUTION_TIME(5000) */ sid,asin,msku,sku,first_available_at
        FROM fba_first_available_archive WHERE sid=:sid AND
        (asin>:asin OR (asin=:asin AND msku>:msku) OR (asin=:asin AND msku=:msku AND sku>:sku))
        ORDER BY asin,msku,sku LIMIT :limit''', {'sid': str(profile.sid), 'asin': cursor.get('asin',''),
        'msku': cursor.get('msku',''), 'sku': cursor.get('sku',''), 'limit': size+1})
    def convert(row):
        if not row['first_available_at']:
            return None
        return {'key': [row['asin'], row['msku'], row['sku']], 'type': 'INVENTORY_AVAILABLE',
            'observed_at': _instant(row['first_available_at'], _zone('inventory')), 'evidence_status': 'PENDING',
            'payload': {'asin': row['asin'], 'seller_sku': row['msku'], 'local_sku': row['sku'],
                'first_observed_available_at': str(row['first_available_at']),
                'observation_only': True, 'reason': 'FIRST_OBSERVATION_NOT_ACTUAL_AVAILABILITY'}}
    return _page(rows, size, lambda row: {key: row[key] for key in ('asin','msku','sku')}, convert)


def _ads(conn, profile, first, last, cursor, size):
    shop = resolve_shop(conn, profile)
    rows = _read(conn, '''SELECT /*+ MAX_EXECUTION_TIME(5000) */ id,change_date,entity_level,
        campaign_id,ad_group_id,target_id,action,before_value,after_value FROM ad_adjustment_log
        WHERE shop_name=:shop AND change_date>=:first AND change_date<=:last AND id>:after
        ORDER BY id LIMIT :limit''', {'shop': shop['Shop_Name'], 'first': first.isoformat(),
        'last': last.isoformat(), 'after': cursor.get('id',0), 'limit': size+1})
    def convert(row):
        action = str(row['action'] or '')
        if action.startswith(('hold_', 'suggest', 'manual_hold', 'struct_')) or action in {
            'create_wait_listing','create_inbound_wait','low_stock_void','owner_zero_void'}:
            return None
        return {'key': row['id'], 'type': 'AD_CHANGED', 'evidence_status': 'PENDING',
            **_when(row['change_date'], _zone('ads'), day=True), 'payload': {
                'ad_type': 'SP', 'campaign_id': row['campaign_id'], 'ad_group_id': row['ad_group_id'],
                'target_id': row['target_id'], 'entity_level': row['entity_level'], 'action': action,
                'before_value': row['before_value'], 'after_value': row['after_value'],
                'execution_confirmed': False, 'execution_failed': action.endswith('_failed'),
                'reason': 'LOCAL_LOG_NOT_EXECUTION_PROOF'}}
    return _page(rows, size, lambda row: {'id': row['id']}, convert)


def read_page(conn, profile, domain, first, last, cursor, size):
    if not profile.sid:
        raise ValueError('IDENTITY_UNBOUND')
    readers = {'listing': _listing, 'listing_submissions': _submissions, 'warehouse': _warehouse,
        'logistics': _logistics, 'amazon_receiving': _amazon_receiving, 'inventory': _inventory, 'ads': _ads}
    if domain in ('ads_amazon','ads_erp'):
        from .event_ad_history import read_history_page
        return read_history_page(conn, profile, domain, first, last, cursor, size)
    if domain not in readers:
        raise ValueError('EVENT_DOMAIN_INVALID')
    return readers[domain](conn, profile, first, last, cursor, size)
