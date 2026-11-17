"""Current density definition, daily per SID. Web reads only persisted facts."""
import os
from datetime import datetime, timedelta
from math import isfinite
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, select, text
from mwkj2_api.density_models import DensitySnapshot

RECIPE = 'stocked_listing_v1'


def roster(conn, sid_filter=None, shop=None):
    from mwkj2_api.reporting_groups import reporting_team_condition
    from mwkj2_api.inventory_router import _sid_in_clause, PH_REPORTING_GROUPS
    params = {}
    scope = _sid_in_clause(sid_filter, params, 's.sid', 'density_scope')
    if shop:
        scope += ' AND s.Shop_Name = :shop'
        params['shop'] = shop
    teams = reporting_team_condition('ph', 's.Marketing_Team', 's.sid', params, 'density_team', PH_REPORTING_GROUPS)
    return [dict(r) for r in conn.execute(text(f"""
        SELECT s.sid, s.Shop_Name, s.Merchandising, s.Store_status
        FROM amz_shop_list s WHERE s.sid IS NOT NULL
          AND {teams}
          AND TRIM(COALESCE(s.Store_status, '')) NOT IN ('停用', '已停用', '关停', '授权异常')
          AND COALESCE(TRIM(s.Shop_Name),'') NOT LIKE 'BT%' {scope}
    """), params).mappings()]


def collect(conn, shops, as_of):
    """Two bounded business queries, no API calls or fba_history scans."""
    if not shops or len({str(s['sid']) for s in shops}) != len(shops):
        raise ValueError('empty or duplicate shop roster')
    sids = [str(s['sid']) for s in shops]  
    params = dict(sids=sids, start=as_of-timedelta(days=6), end=as_of+timedelta(days=1))
    links = conn.execute(text("""
        SELECT /*+ MAX_EXECUTION_TIME(10000) */ sid, COUNT(*) AS links
        FROM (SELECT sid, ASIN FROM listing WHERE sid IN :sids AND status='1' AND is_delete='0'
          AND CAST(COALESCE(NULLIF(afn_fulfillable_quantity,''),'0') AS UNSIGNED)>0
          GROUP BY sid, ASIN) li GROUP BY sid
    """).bindparams(bindparam('sids', expanding=True)), params).mappings().all()
    sales = conn.execute(text("""
        SELECT /*+ MAX_EXECUTION_TIME(10000) */ sid, SUM(Sales) AS units,
          COUNT(DISTINCT DATE(order_time)) AS days,
          SUM(CASE WHEN Sales IS NULL THEN 1 ELSE 0 END) AS missing
        FROM sale_all WHERE sid IN :sids AND order_time>=:start AND order_time<:end
          AND COALESCE(TRIM(shop_name),'') NOT LIKE 'BT%'
        GROUP BY sid
    """).bindparams(bindparam('sids', expanding=True)), params).mappings().all()
    counts = {str(r['sid']): int(r['links']) for r in links}
    volumes = {str(r['sid']): r for r in sales}
    result = {}
    for s in shops:
        sid = str(s['sid'])
        row = volumes.get(sid)
        value = float(row['units']) if row and row['units'] is not None else None
        
        
        valid = bool(row and not row['missing'] and value is not None and isfinite(value) and value >= 0)
        
        result[sid] = dict(sales7d=value if valid else None,
                           links=counts.get(sid, 0), salesDays=int(row['days']) if row else 0)
    return result


def _usable_fact(fact):
    return bool(fact and all(type(value) in (int, float) and isfinite(value) and value >= 0
                            for value in (fact.get('sales7d'), fact.get('links'))))


def series(rows, sids, as_of):
    """Use one disclosed, fixed sample across saved days; never manufacture gaps."""
    scope = set(str(sid) for sid in sids)
    snapshots = {r.as_of: r for r in rows if r.recipe == RECIPE
                 and as_of-timedelta(days=7) <= r.as_of <= as_of}
    samples = [{sid for sid in scope if _usable_fact((r.stores or {}).get(sid))}
               for r in snapshots.values()]
    
    available = [sample for sample in samples if sample]
    cohort = set.intersection(*available) if available else set()
    points = []
    for offset in range(7, -1, -1):
        day = as_of - timedelta(days=offset)
        snapshot = snapshots.get(day)
        facts = [(snapshot.stores or {}).get(sid) for sid in sorted(cohort)] if snapshot else []
        valid = bool(cohort and len(facts) == len(cohort) and all(_usable_fact(f) for f in facts))
        units = sum(f['sales7d'] for f in facts) if valid else None
        links = sum(f['links'] for f in facts) if valid else None
        density = units / 7 / links if valid and links > 0 else None
        points.append(dict(date=str(day), density=density, sales7d=units, listingCount=links,
                           capturedAt=snapshot.captured_at.isoformat(timespec='seconds') if snapshot else None))
    before, latest = points[0]['density'], points[-1]['density']
    return dict(asOf=str(as_of), points=points[1:],
                changePp=(latest-before)*100 if latest is not None and before is not None else None,
                coverage=dict(includedStores=len(cohort), totalStores=len(scope)),
                salesBasis='recorded_sales',
                source='daily_shop_snapshot', recipe=RECIPE)


def read_series(db, sids, as_of):
    rows = db.scalars(select(DensitySnapshot).where(
        DensitySnapshot.as_of.between(as_of-timedelta(days=7), as_of))).all()
    return series(rows, sids, as_of)


def run_density_snapshot_job():
    """08:30 CN, scheduler only; first successful capture is immutable for that day."""
    if os.environ.get('PORTAL_PROCESS_ROLE') != 'scheduler':
        return {'status': 'disabled_outside_scheduler'}
    from database import SessionLocal
    from mwkj2_api.inventory_router import _get_engine
    from sqlalchemy.exc import IntegrityError
    now = datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
    as_of = now.date()-timedelta(days=1)
    with SessionLocal() as db:
        if db.get(DensitySnapshot, as_of):
            return {'status': 'already_updated'}
        
        with _get_engine().connect() as conn:
            shops = roster(conn)
            stores = collect(conn, shops, as_of)
        if datetime.now(ZoneInfo('Asia/Shanghai')).date() != now.date():
            raise ValueError('capture crossed date boundary')
        db.add(DensitySnapshot(as_of=as_of, captured_at=now, recipe=RECIPE, stores=stores))
        try:
            db.commit()  
        except IntegrityError:
            db.rollback()
            if not db.get(DensitySnapshot, as_of):
                raise
            return {'status': 'already_updated'}
    return {'status': 'success', 'as_of': str(as_of), 'shops': len(stores)}
