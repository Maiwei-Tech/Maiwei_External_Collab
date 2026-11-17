"""Scoped, read-only stocked-link activity; counts use (SID, ASIN)."""
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import bindparam, text


def number(value):
    try:
        value = Decimal(str(value))
        return value if value.is_finite() else None
    except InvalidOperation:
        return None


def summarize(links, sales, shelves, as_of):
    links = {(str(r['sid']), r['asin']) for r in links}
    sales_map, coverage = {}, {}
    for r in sales:
        sid = str(r['sid'])
        if r['asin'] is None:
            coverage[sid] = (r['days7'], r['days30'])
        else:
            sales_map[(sid, r['asin'])] = (number(r['units7']), number(r['units30']))
    shelf_map = {(str(r['sid']), r['asin']): r['shelf_date'] for r in shelves}
    active, inactive, unknown_age, valid7, valid30 = 0, 0, 0, 0, 0
    for key in links:
        units7, units30 = sales_map.get(key, (Decimal(0), Decimal(0)))
        days7, days30 = coverage.get(key[0], (0, 0))
        if days7 == 7 and units7 is not None:
            valid7 += 1
            active += units7 > 0
        shelf = shelf_map.get(key)
        if isinstance(shelf, datetime):
            shelf = shelf.date()
        if not isinstance(shelf, date) or shelf > as_of:
            unknown_age += 1
            continue
        if days30 == 30 and units30 is not None:
            valid30 += 1
            inactive += shelf <= as_of - timedelta(days=30) and units30 == 0
    return {'active7d': active if valid7 or not links else None, 'inactive30d': inactive if valid30 or not links else None,
            'excluded7d': len(links)-valid7, 'excluded30d': len(links)-valid30,
            'unknownShelfLinks': unknown_age, 'asOf': as_of.isoformat(), 'stockedLinks': len(links)}


def load_health(conn, sid_filter, shop, as_of):
    from mwkj2_api.reporting_groups import reporting_team_condition
    from mwkj2_api.inventory_router import _sid_in_clause, PH_REPORTING_GROUPS
    params = {}
    scope = _sid_in_clause(sid_filter, params, 'sid', 'scope')
    teams = reporting_team_condition('ph', 'Marketing_Team', 'sid', params, 'team', PH_REPORTING_GROUPS)
    if shop:
        scope += ' AND Shop_Name = :shop'
        params['shop'] = shop
    shops = conn.execute(text(f"""
        SELECT DISTINCT sid FROM amz_shop_list WHERE sid IS NOT NULL
        AND {teams}
        AND COALESCE(TRIM(Shop_Name),'') NOT LIKE 'BT%' {scope}
    """), params).mappings().all()
    sids = [str(r['sid']) for r in shops]
    if not sids:
        return summarize([], [], [], as_of)
    links = conn.execute(text("""
        SELECT /*+ MAX_EXECUTION_TIME(5000) */ DISTINCT sid, asin FROM listing
        WHERE sid IN :sids AND status='1' AND is_delete='0' AND afn_fulfillable_quantity > 0
          AND asin IS NOT NULL AND asin<>'' LIMIT 50001
    """).bindparams(bindparam('sids', expanding=True)), {'sids': sids}).mappings().all()
    if len(links) > 50000:
        from fastapi import HTTPException
        raise HTTPException(422, '链接范围过大，请缩小店铺范围')
    if not links:
        return summarize([], [], [], as_of)
    active_sids = sorted({str(r['sid']) for r in links})
    cutoff = as_of + timedelta(days=1)
    params = {'sids': active_sids, 'start7': cutoff-timedelta(days=7),
              'start30': cutoff-timedelta(days=30), 'end': cutoff}
    sales = conn.execute(text("""
        SELECT /*+ MAX_EXECUTION_TIME(10000) */ sid, ASIN AS asin,
            SUM(CASE WHEN order_time>=:start7 THEN Sales ELSE 0 END) AS units7,
            SUM(Sales) AS units30,
            COUNT(DISTINCT CASE WHEN order_time>=:start7 THEN DATE(order_time) END) AS days7,
            COUNT(DISTINCT DATE(order_time)) AS days30
        FROM sale_all WHERE sid IN :sids AND order_time>=:start30 AND order_time<:end
        GROUP BY sid, ASIN WITH ROLLUP LIMIT 50001
    """).bindparams(bindparam('sids', expanding=True)), params).mappings().all()
    if len(sales) > 50000:
        from fastapi import HTTPException
        raise HTTPException(422, '销量范围过大，请缩小店铺范围')
    shelves = conn.execute(text("""
        SELECT /*+ MAX_EXECUTION_TIME(5000) */ sid, asin, MIN(DATE(shelf_time)) AS shelf_date
        FROM new_arrival_monitoring_history WHERE sid IN :sids AND shelf_time IS NOT NULL
        GROUP BY sid, asin
    """).bindparams(bindparam('sids', expanding=True)), {'sids': active_sids}).mappings().all()
    return summarize(links, sales, shelves, as_of)
