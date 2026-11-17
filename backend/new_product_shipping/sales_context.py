"""Read the restock page's offer-specific sales/stock snapshot as planning context."""
import json
import math
from collections import defaultdict
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError

from mwkj2_api.inventory_router import RESTOCK_SUGGESTION_TABLE
from restock_board.execution_advice import execution_fields, validated_dispatch_allocation


def number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) and result >= 0 else None
    except (TypeError, ValueError):
        return None


def restock_advice(record, operator):
    """Keep source recommendations separate from current dispatch capacity."""
    today = datetime.now(ZoneInfo('Asia/Shanghai')).date()
    result = dict(snapshot_date=str(record['snapshot_date']), generated_at=str(record['generated_at'] or ''),
                  current=False, shipping=None, purchase=None, execution_summary='', status='pending', note='')
    def pending(note):
        result.update(shipping=None, purchase=None, execution_summary='', status='pending', note=note)
        return result
    expected = str(operator or '').strip().casefold()
    if not expected or str(record['operator_name'] or '').strip().casefold() != expected:
        return pending('备货建议运营归属不一致，待核对')
    try:
        day = date.fromisoformat(str(record['snapshot_date'])[:10])
        generated = datetime.fromisoformat(str(record['generated_at']))
        generated = generated.replace(tzinfo=ZoneInfo('Asia/Shanghai')) if generated.tzinfo is None else generated.astimezone(ZoneInfo('Asia/Shanghai'))
        source_id = record['id']
        if (not isinstance(source_id, int) or isinstance(source_id, bool) or source_id <= 0
                or generated.date() != day or generated > datetime.now(ZoneInfo('Asia/Shanghai'))):
            return pending('备货建议行号或生成时间异常，待核对')
        result['current'] = day == today
        fields = execution_fields(record)
        advice = fields['executionAdvice']
        if not advice:
            return pending(fields['executionAdviceNote'])
        if str(advice['identity'].get('localSku') or '').strip().casefold() != str(record['local_sku']).strip().casefold():
            return pending('备货建议缺少匹配的本地SKU身份，待核对')
        advice_generated = datetime.fromisoformat(str(advice['source']['generatedAt']))
        advice_generated = advice_generated.replace(tzinfo=ZoneInfo('Asia/Shanghai')) if advice_generated.tzinfo is None else advice_generated.astimezone(ZoneInfo('Asia/Shanghai'))
        if advice_generated != generated:
            return pending('备货建议生成时间与源快照不一致，待核对')
        allocation = validated_dispatch_allocation(advice)
        if advice['shipping'].get('dispatchAllocationStatus') != 'available':
            allocation = None
        if allocation is not None:
            result['shipping'] = dict(allocation['channels'])
        purchase = advice['procurement']['formalChannels']
        values = [purchase.get(key) for key in ('air', 'kahang', 'sea', 'total')]
        valid_purchase = (all(isinstance(value, (int, float)) and not isinstance(value, bool)
                              and math.isfinite(value) and 0 <= value <= 1000000 and value == int(value)
                              for value in values) and sum(values[:3]) == values[3]
                          and advice['procurement']['status'] != 'recommendation_unknown')
        if valid_purchase:
            result['purchase'] = dict(zip(('air', 'kahang', 'sea', 'total'), map(int, values)))
        complete = allocation is not None and valid_purchase
        result['status'] = 'available' if complete else 'partial' if allocation is not None or valid_purchase else 'pending'
        
        summary = advice['shipping'].get('executionSummary')
        result['execution_summary'] = summary if complete and isinstance(summary, str) else ''
        notes = []
        if allocation is None:
            notes.append('发货分配待核，未使用未签收采购渠道意向')
        if not valid_purchase:
            notes.append('新增采购数量待核对')
        if not result['current']:
            notes.append(f'历史备货建议（{day}），请核对最新建议')
        result['note'] = '；'.join(notes)
        return result
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return pending('备货建议结构或生成时间异常，待核对')


def attach_sales_context(conn, items):
    for item in items:
        item['sales_context'] = None
        item['sales_context_note'] = '暂无匹配的备货建议快照'
        item['restock_advice'] = None
        item['restock_advice_note'] = '暂无匹配的备货建议快照'
    scopes = defaultdict(list)
    for item in items:
        if all(item.get(field) for field in ('shop', 'sid', 'sku', 'msku', 'asin')):
            scopes[item['shop']].append(item)
    query = text(f"""SELECT id, shop, operator_name, generated_at, local_sku, seller_sku, asin, snapshot_date,
                           fba_available, fba_reserved, daily_sales, stock_days, payload_json,
                           inbound_air, inbound_sea, inbound_unknown,
                           inbound_air_eta_date, inbound_sea_eta_date
                    FROM {RESTOCK_SUGGESTION_TABLE}
                    WHERE shop=:shop AND local_sku IN :skus
                      AND snapshot_date=(SELECT MAX(snapshot_date)
                          FROM {RESTOCK_SUGGESTION_TABLE} WHERE shop=:shop)""").bindparams(
                              bindparam('skus', expanding=True))
    try:
        for shop, products in scopes.items():
            indexed = defaultdict(list)
            skus = sorted({item['sku'] for item in products})
            for start in range(0, len(skus), 500):
                for row in conn.execute(query, dict(shop=shop, skus=skus[start:start+500])).mappings():
                    key = (str(row['local_sku']).strip().casefold(), str(row['seller_sku']).strip().casefold(),
                           str(row['asin']).strip().upper())
                    indexed[key].append(row)
            for item in products:
                key = (item['sku'].strip().casefold(), item['msku'].strip().casefold(), item['asin'].strip().upper())
                matches = indexed[key]
                if len(matches) != 1:
                    if matches:
                        item['sales_context_note'] = '备货记录冲突，待核对'
                        item['restock_advice_note'] = '备货记录冲突，待核对'
                    continue
                row = matches[0]
                try:
                    payload = json.loads(row['payload_json'] or '{}') if isinstance(row['payload_json'], str) else row['payload_json'] or {}
                except (ValueError, TypeError):
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {}
                item['sales_context'] = dict(fba_available=number(row['fba_available']),
                    fba_reserved=number(row['fba_reserved']), daily_sales=number(row['daily_sales']),
                    stock_days=number(row['stock_days']), snapshot_date=str(row['snapshot_date']),
                    rate_source=payload.get('rateSrc') or '', rate_window=payload.get('rateWindow') or '')
                context = item['sales_context']
                inbound = [number(row[field]) for field in ('inbound_air', 'inbound_sea', 'inbound_unknown')]
                context.update(inbound_air=inbound[0], inbound_slow=inbound[1], inbound_unknown=inbound[2],
                               in_transit=sum(inbound) if all(value is not None for value in inbound) else None,
                               inbound_air_eta=str(row['inbound_air_eta_date'] or ''),
                               inbound_slow_eta=str(row['inbound_sea_eta_date'] or ''),
                               coverage_with_transit_days=None)
                if context['in_transit'] is not None and context['fba_available'] is not None and (context['daily_sales'] or 0) > 0:
                    context['coverage_with_transit_days'] = round(
                        (context['fba_available'] + context['in_transit']) / context['daily_sales'], 1)
                item['sales_context_note'] = '备货建议快照'
                item['restock_advice'] = restock_advice(row, item.get('operator'))
                item['restock_advice_note'] = item['restock_advice']['note']
    except SQLAlchemyError:
        for item in items:
            item['sales_context'] = None
            item['sales_context_note'] = '备货数据暂不可用，待核对'
            item['restock_advice'] = None
            item['restock_advice_note'] = '备货建议数据暂不可用，待核对'
    return items
