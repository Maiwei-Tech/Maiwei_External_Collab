"""Read current daily sales mirror for one exact procurement SKU. Never sync ERP on GET.

Sales are platform units, not converted to kit/component procurement quantities.
Only daily aggregates are exposed; no operator, order, revenue or profit records.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import logging
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import bindparam, text

from listing.db import get_db_engine
from .service import GROUPS

logger = logging.getLogger(__name__)
MAX_LINKS = 500


def verify_source():
    """Column/permission probe for the independent data preparation service."""
    try:
        with get_db_engine().connect() as c:
            c.execute(text('''SELECT /*+ MAX_EXECUTION_TIME(5000) */
                sid,asin,seller_sku,local_sku,synced_at,is_delete FROM listing WHERE 1=0'''))
            c.execute(text('''SELECT /*+ MAX_EXECUTION_TIME(5000) */
                sid,ASIN,MSKU,order_time,Sales,time FROM sale_all WHERE 1=0'''))
    except Exception:
        raise RuntimeError('销量源读取校验失败，请核对服务器Listing连接、源表字段及读取权限；未采集或修改销量') from None
    return {'platform': 'amazon', 'source_readable': True, 'sync_mode': 'existing_daily_mirror'}


def today():
    return datetime.now(ZoneInfo('Asia/Shanghai')).date()


def period(days, now=None):
    if type(days) is not int or days not in (15, 30, 90):
        raise HTTPException(422, '销量范围仅支持近15、30或90天')
    end = (now or today()) - timedelta(days=1)
    return end - timedelta(days=days-1), end


def offers(rows, sku):
    values = set()
    synced = []
    for row in rows:
        
        if row.get('local_sku') != sku:
            continue
        sid, asin, msku = (str(row.get(key) or '').strip() for key in ('sid', 'asin', 'seller_sku'))
        if not sid.isdecimal() or not asin or not msku:
            continue
        values.add((sid, asin, msku))
        if row.get('synced_at'):
            synced.append(str(row['synced_at']))
    if len(values) > MAX_LINKS:
        raise ValueError('sales link bound exceeded')
    return sorted(values), max(synced, default=None)


def read(sku, start, end):
    with get_db_engine().connect().execution_options(isolation_level='REPEATABLE READ') as c:
        with c.begin():
            c.execute(text('SET TRANSACTION READ ONLY'))
            listing = c.execute(text('''SELECT /*+ MAX_EXECUTION_TIME(5000) */
                sid,asin,seller_sku,local_sku,synced_at FROM listing
                WHERE local_sku=:sku AND is_delete='0' LIMIT :limit'''),
                dict(sku=sku, limit=MAX_LINKS+1)).mappings().all()
            if len(listing) > MAX_LINKS:
                raise ValueError('sales link bound exceeded')
            linked, listing_synced = offers(listing, sku)
            daily = []
            dates = dict(start=start, end=end+timedelta(days=1))
            for offset in range(0, len(linked), 25):
                clauses, params = [], dict(dates)
                for i, (sid, asin, msku) in enumerate(linked[offset:offset+25]):
                    clauses.append(f'''(sid=:sid{i} AND ASIN=:asin{i} AND MSKU=:msku{i}
                        AND BINARY ASIN=BINARY :asin{i} AND BINARY MSKU=BINARY :msku{i})''')
                    params.update({f'sid{i}': sid, f'asin{i}': asin, f'msku{i}': msku})
                daily += [dict(r) for r in c.execute(text('''SELECT /*+ MAX_EXECUTION_TIME(5000) */
                    order_time AS day,SUM(Sales) AS quantity,
                    SUM(CASE WHEN Sales IS NULL OR Sales<0 THEN 1 ELSE 0 END) AS invalid,
                    MAX(time) AS synced FROM sale_all WHERE (''' + ' OR '.join(clauses) + ''')
                    AND order_time>=:start AND order_time<:end GROUP BY order_time'''), params).mappings()]
            coverage = []
            if linked:
                query = text('''SELECT /*+ MAX_EXECUTION_TIME(5000) */ sid,order_time AS day,
                    MAX(time) AS synced FROM sale_all WHERE sid IN :sids
                    AND order_time>=:start AND order_time<:end GROUP BY sid,order_time'''
                    ).bindparams(bindparam('sids', expanding=True))
                
                
                cursor = start
                while cursor <= end:
                    stop = min(cursor+timedelta(days=30), end+timedelta(days=1))
                    coverage += [dict(r) for r in c.execute(query, dict(
                        start=cursor, end=stop, sids=sorted({r[0] for r in linked})
                    )).mappings()]
                    cursor = stop
    return linked, daily, coverage, listing_synced


def as_day(value):
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def number(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() and result >= 0 else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def build(sku, group, start, end, linked, daily, coverage, listing_synced):
    stores = {row[0] for row in linked}
    seen, values, invalid, stamps = {}, {}, set(), []
    for row in coverage:
        day, sid = as_day(row['day']), str(row['sid'])
        if sid in stores and start <= day <= end:
            seen.setdefault(day, set()).add(sid)
            if row.get('synced'):
                stamps.append(str(row['synced']))
    for row in daily:
        day = as_day(row['day'])
        if not start <= day <= end:
            continue
        value = number(row.get('quantity'))
        if value is None or row.get('invalid'):
            invalid.add(day)
        else:
            values[day] = values.get(day, Decimal(0)) + value
        if row.get('synced'):
            stamps.append(str(row['synced']))
    points = []
    for offset in range((end-start).days+1):
        day = start+timedelta(days=offset)
        covered = len(seen.get(day, set()))
        
        value = None if day in invalid or (not covered and day not in values) else values.get(day, Decimal(0))
        points.append(dict(date=day.isoformat(), quantity=float(value) if value is not None else None,
            covered_stores=covered, missing_stores=len(stores)-covered, invalid=day in invalid))
    known = [p for p in points if p['quantity'] is not None]
    partial = sum(p['missing_stores'] > 0 for p in points if p['quantity'] is not None)
    status = 'unmatched' if not linked else 'ready' if known else 'no_coverage'
    return dict(sku=sku, group=group, platform='amazon', unit='件', start=str(start), end=str(end),
        status=status, points=points if linked else [], link_count=len(linked), store_count=len(stores),
        known_total=float(sum((Decimal(str(p['quantity'])) for p in known), Decimal(0))) if known else None,
        unknown_days=len(points)-len(known) if linked else 0, partial_days=partial,
        reporting_stores=len(set().union(*seen.values())) if seen else 0,
        complete=bool(linked) and not partial and len(known)==len(points),
        synced_at=max(stamps, default=None), listing_synced_at=listing_synced,
        scope='当前精确本地SKU已配对的亚马逊链接合计；跨店铺，不按采购仓拆分，不包含其他平台，不换算套装或配件采购量。',
        reason='未找到该SKU完整的亚马逊配对链接；请核对商品配对。当前未接入其他平台销量，不代表商品没有销售。' if not linked else
            '已查询关联店铺在所选期间的日销量源，尚无可核对记录；请核对同步范围，不能认定销量为0。' if not known else '')


def report(sku, group, days=30):
    if not isinstance(sku, str) or not 0 < len(sku.strip()) <= 255 or any(ord(c)<32 for c in sku):
        raise HTTPException(422, '请指定有效的采购SKU')
    if group not in {r['key'] for r in GROUPS}:
        raise HTTPException(422, '请选择有效仓库')
    start, end = period(days)
    try:
        return build(sku, group, start, end, *read(sku, start, end))
    except Exception as exc:
        logger.warning('event=negotiation.sales_read_failed error_type=%s', type(exc).__name__)
        raise HTTPException(503, '销量暂未读取成功，请重试；采购计划仍可正常查看，失败不当作零销量') from None
