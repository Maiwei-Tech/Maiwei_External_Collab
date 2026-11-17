"""Read current precision recommendations by the already-authorized offer identity."""
import json
import math
from copy import deepcopy
from datetime import date
from sqlalchemy import bindparam, text
from .jingpu_queue import listing_quantity
from mwkj2_api.ops_terminal_queue import compact_execution_fields as _queue_match
from .execution_advice import jingpu_execution_fields

FIELDS = {
    '近7d': 'sales_7d', '近14d': 'sales_14d', '近30d': 'sales_30d', '近90d': 'sales_90d',
    '销速/天': 'daily_sales', 'FBA可售': 'fba_available', 'FBA预留': 'fba_reserved',
    '本地仓': 'local_stock', '采购中': 'purchasing_qty', '采购中-已签收': 'purchasing_signed_qty',
    '在途空派': 'inbound_air', '在途卡航': 'inbound_sea', '渠道待核在途': 'inbound_unknown',
    '现货库存天数': 'stock_days', '总量覆盖天数': 'total_stock_days',
}
TEXT_FIELDS = {
    '空派预计到达': 'inbound_air_eta_date', '慢通道预计到达': 'inbound_sea_eta_date',
    '现货预计售罄日': 'stockout_date_text', '最快可补入': 'earliest_supply_text',
    '到货衔接结果': 'bridge_status', '时效可信度': 'timing_confidence',
    '执行后连续可售至': 'post_continuous_sell_through_date',
}


def number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) and result >= 0 else None
    except (ValueError, TypeError):
        return None


def _normalize_snapshot(record, *, queue_only=False):
    quantities = [listing_quantity(record.get('suggested_' + channel + '_qty'))
                  for channel in ('air', 'kahang', 'sea', 'total')]
    if any(v is None for v in quantities) or sum(quantities[:3]) != quantities[3]:
        return None
    payload = record.get('payload_json') or {}
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (ValueError, TypeError):
            return None
    if not isinstance(payload, dict):
        return None
    raw = listing_quantity(record.get('raw_suggested_total_qty'))
    pending = quantities[3] == 0 and (raw or 0) > 0
    fields = dict(**jingpu_execution_fields(record, payload=payload, queue_only=queue_only,
                                           _owned=isinstance(record.get('payload_json'), str)),
                  inputSuggestAir=quantities[0], inputSuggestKahang=quantities[1],
                  inputSuggestSea=quantities[2], inputSuggestTotal=quantities[3],
                  recommendationPending=pending,
                  snapshotDate=str(record['snapshot_date']), generatedAt=str(record.get('generated_at') or ''))
    if queue_only:
        return fields
    facts = {label: number(record.get(field)) for label, field in FIELDS.items()}
    facts.update({label: record.get(field) or None for label, field in TEXT_FIELDS.items()})
    for label, key in {'近60d': 's60', '30日均': 'avg30', '60日均': 'avg60',
                       '近4日均': 'recent4Avg', '数据天数': 'dataDays',
                       '本地仓发空派': 'localAir', '本地仓发卡航': 'localKahang',
                       '本地仓发海派': 'localSea'}.items():
        facts[label] = number(payload.get(key))
    facts['采用窗口'] = payload.get('rateWindow')
    facts['销速口径'] = '欧洲共享站点销速合计' if payload.get('rateWindow') == '共享池' else payload.get('rateWindow')
    reason = record.get('recommendation_reason') or record.get('restock_method') or '原因未返回'
    reason = reason.replace('moq_pending', '起订量待确认').replace('covered_by_existing_supply', '已有供给覆盖')
    if pending:
        reason = f'原始测算 {raw} 件；{reason}'
    return dict(**fields, rawSuggestTotal=raw,
                observationCategory='有需求待核对' if pending else '有备货建议' if quantities[3] else '无需新增备货',
                observationReason=reason, formalRestock=facts)


def normalize_snapshot(record):
    return _normalize_snapshot(record)


def _identity(row, fields):
    return tuple(str(row.get(k) or '').strip() for k in fields)


def attach_jingpu_snapshots(conn, rows, *, today=None, execution_only=False, queue_only=False):
    today = today or date.today()
    if not rows:
        return
    row_fields = ('shop', 'operator', 'asin', 'sku', 'localSku')
    record_fields = ('shop', 'operator_name', 'asin', 'seller_sku', 'local_sku')
    targets = {}
    for row in rows:
        targets.setdefault(_identity(row, row_fields), []).append(row)
    
    
    
    
    bounded = not queue_only and all('_executionQueue' in row for row in rows)
    
    
    keys = sorted({tuple(key) for row in rows
                   for key in row.get('_executionQueue', {}).get('snapshotKeys', [])}) if bounded else [None]
    records = {}
    snapshot_keys, errors = {}, {}
    for start in range(0, len(keys), 200):
        identity_sql = ((' AND (' + ', '.join(f"COALESCE({field}, '')" for field in record_fields)
                         + ') IN :identities') if bounded else '')
        query = text(f'''SELECT * FROM restock_jingpu_suggestion_daily_snapshot
                        WHERE snapshot_date=:day AND shop IN :shops{identity_sql}''').bindparams(
                            bindparam('shops', expanding=True))
        params = dict(day=today, shops=sorted({r['shop'] for r in rows}))
        if bounded:
            query = query.bindparams(bindparam('identities', expanding=True))
            params['identities'] = keys[start:start + 200]
        query = query.execution_options(stream_results=True, max_row_buffer=64)
        result = conn.execute(query, params)
        try:
            for record in result.mappings():
                key = _identity(record, record_fields)
                if key not in targets:
                    continue
                snapshot_keys.setdefault(key, set()).add(tuple(str(record.get(field) or '') for field in record_fields))
                if key in records:
                    records[key] = None
                    errors.pop(key, None)
                elif queue_only:
                    try:
                        match = _normalize_snapshot(record, queue_only=True)
                        records[key] = _queue_match(targets[key][0], match) if match else None
                    except (TypeError, ValueError, KeyError, AttributeError, OverflowError) as exc:
                        
                        
                        records[key] = None
                        errors[key] = exc.with_traceback(None)
                else:
                    records[key] = record
        finally:
            result.close()
    if errors:
        raise next(iter(errors.values()))
    for row in rows:
        key = _identity(row, row_fields)
        row.pop('_executionQueue', None)
        record = records.get(key)
        match = record if queue_only or record is None else normalize_snapshot(record)
        if queue_only and match and len(targets[key]) > 1:
            match = deepcopy(match)
        if not match:
            row.update(executionAdvice=None,
                       executionAdviceStatus='invalid' if key in records else 'not_generated',
                       executionAdviceNote='当日精铺快照身份重复或数量异常，待核对' if key in records else '当日精铺快照未匹配，执行建议未生成',
                       inputSuggestAir=None, inputSuggestKahang=None, inputSuggestSea=None,
                       inputSuggestTotal=None, snapshotDate=None, generatedAt=None)
        if queue_only:
            if match:
                row.update(match)
            else:
                row.update(_queue_match(row, dict(row)))
            row['_executionQueue']['snapshotKeys'] = sorted(snapshot_keys.get(key, set()))
            continue
        if execution_only:
            if match:
                row.update({key: match[key] for key in (
                    'executionAdvice', 'executionAdviceStatus', 'executionAdviceNote',
                    'inputSuggestAir', 'inputSuggestKahang', 'inputSuggestSea', 'inputSuggestTotal',
                    'recommendationPending', 'snapshotDate', 'generatedAt')})
            continue
        row['observationEvidence'] = dict(available=match is not None, date=str(today),
            source='jingpu_db_snapshot', note='当日精铺数据库备货建议' if match else '当日精铺数据库建议未精确匹配或数据异常')
        if match:
            row.update(match)
