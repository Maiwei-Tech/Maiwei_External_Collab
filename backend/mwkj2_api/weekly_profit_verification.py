"""Daily database-profit snapshot. Neither scheduler nor Web calls LingXing."""
import calendar
import logging
import os
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, text
from mwkj2_api.weekly_profit_models import WeeklyProfitSnapshot

log = logging.getLogger(__name__)
CN_TZ = ZoneInfo('Asia/Shanghai')
LOCK_KEY = 71241020
SOURCE = 'database_margin_local_monthly_fx_v1'


def month_segments(start, end):
    while start <= end:
        finish = min(end, date(start.year, start.month, calendar.monthrange(start.year, start.month)[1]))
        yield start, finish
        start = finish + timedelta(days=1)


def number(value):
    if value is None or isinstance(value, bool):
        raise ValueError('unknown amount')
    value = Decimal(str(value).replace(',', ''))
    if not value.is_finite():
        raise ValueError('invalid amount')
    return value


def load_profit_days(conn, shops, as_of):
    """One bounded, indexed database aggregation for all authorized shops / 42 days."""
    if not shops:
        raise ValueError('empty source roster')
    statement = text("""
        SELECT sid, DATE(datetime) AS day, Currency AS currency,
               SUM(Gross_profit) AS native_profit, COUNT(*) AS row_count,
               SUM(CASE WHEN Gross_profit IS NULL THEN 1 ELSE 0 END) AS null_count
        FROM margin
        WHERE sid IN :sids AND datetime >= :start AND datetime < :finish
        GROUP BY sid, DATE(datetime), Currency
    """).bindparams(bindparam('sids', expanding=True))
    return [dict(row) for row in conn.execute(statement, {
        'sids': [str(shop['sid']) for shop in shops],
        'start': as_of - timedelta(days=41), 'finish': as_of + timedelta(days=1),
    }).mappings()]


def build_snapshot(shops, rates, as_of, rows):
    """Month-specific FX; absent days are unknown, never presumed zero profit.

    margin has no sync-batch watermark. Date coverage proves observed rows only,
    not complete ASIN synchronization or settled costs.
    """
    if not shops:
        raise ValueError('empty source roster')
    roster = {str(shop['sid']): shop for shop in shops}
    if len(roster) != len(shops):
        raise ValueError('duplicate shop')
    start = as_of - timedelta(days=41)
    days = {sid: {} for sid in roster}
    for row in rows:
        sid = str(row['sid'])
        day = date.fromisoformat(str(row['day'])[:10])
        currency = str(row['currency'] or '').strip().upper()
        expected = {'UK': 'GBP', 'AU': 'AUD', 'DE': 'EUR', 'FR': 'EUR'}.get(str(roster.get(sid, {}).get('Shop_Name', '')).strip()[-2:].upper())
        if sid not in roster or not start <= day <= as_of or currency != expected:
            raise ValueError('shop, date or currency mismatch')
        if day in days[sid] or int(row['row_count']) <= 0 or int(row['null_count']) != 0:
            raise ValueError('duplicate day or unknown profit')
        rate = number(rates.get((currency, day.year, day.month)))
        if rate <= 0:
            raise ValueError('missing local monthly FX')
        days[sid][day] = (number(row['native_profit']), rate, currency)
    stores = {}
    for sid, shop in roster.items():
        weeks = []
        for index in range(5, -1, -1):
            end = as_of - timedelta(days=7 * index)
            first = end - timedelta(days=6)
            observed = {day: amount for day, amount in days[sid].items() if first <= day <= end}
            complete = len(observed) == 7
            profit = sum((amount * rate for amount, rate, _ in observed.values()), Decimal(0))
            segments = []
            for lo, hi in month_segments(first, end):
                subset = [amount for day, amount in observed.items() if lo <= day <= hi]
                segments.append(dict(start=str(lo), end=str(hi), observed_days=len(subset),
                    currency=subset[0][2] if subset else None,
                    native_profit=str(sum((v[0] for v in subset), Decimal(0))) if subset else None,
                    local_rate=str(subset[0][1]) if subset else None))
            weeks.append(dict(week_start=str(first), week_end=str(end), period=f'{first:%m-%d}~{end:%m-%d}',
                profit=float(profit.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)) if complete else None,
                sales=None, has_data=complete, observed_days=len(observed), segments=segments))
        stores[sid] = dict(shop_name=shop['Shop_Name'], weeks=weeks,
            source_as_of=str(max(days[sid])) if days[sid] else None,
            current_complete=all(w['has_data'] for w in weeks[-2:]))
    if not any(store['current_complete'] for store in stores.values()):
        raise ValueError('no shop has the latest fourteen complete observed days')
    return dict(source=SOURCE, stores=stores,
        coverage_note='数据库日期覆盖不代表商品全部同步或成本已结算；缺日不计零、不中继连降。')


def is_current_snapshot(row, as_of):
    return bool(row and row.as_of and row.as_of >= as_of
                and (row.payload or {}).get('source') == SOURCE)


def refresh_snapshot(db, shops, rates, as_of, now, load_rows):
    """Retain last-good payload on failure; one successful publication per day."""
    row = db.get(WeeklyProfitSnapshot, 1)
    if is_current_snapshot(row, as_of):
        return {'status': 'already_updated', 'as_of': str(row.as_of)}
    if row is None:
        row = WeeklyProfitSnapshot(id=1, payload={}, state='running', attempted_at=now)
        db.add(row)
    row.state, row.attempted_at, row.error = 'running', now, None
    db.commit()
    try:
        payload = build_snapshot(shops, rates, as_of, load_rows())
    except Exception:
        db.rollback()
        row = db.get(WeeklyProfitSnapshot, 1)
        row.state, row.error = 'failed', '数据库取数或日期覆盖校验失败，保留上次成功数据'
        db.commit()
        raise
    row = db.get(WeeklyProfitSnapshot, 1)
    row.payload, row.as_of = payload, as_of
    row.completed_at = datetime.now(CN_TZ).replace(tzinfo=None)
    row.state, row.error = 'success', None
    db.commit()
    return {'status': 'success', 'as_of': str(as_of), 'shops': len(shops)}


def read_governance_snapshot(db, roster, now):
    """Only authorized SID aggregates leave this function; never fetch live data."""
    from mwkj2_api.inventory_router import _weekly_governance_status
    row = db.get(WeeklyProfitSnapshot, 1)
    state = row.state if row else 'missing'
    if row and state == 'running' and now.replace(tzinfo=None) - row.attempted_at > timedelta(minutes=35):
        state = 'stalled'
    fresh = bool(is_current_snapshot(row, now.date() - timedelta(days=1))
                 and row.as_of == now.date() - timedelta(days=1))
    stores = (row.payload or {}).get('stores', {}) if row else {}
    grouped = {}
    for shop in roster:
        grouped.setdefault(shop['operator_name'], []).append(shop)
    operators = []
    for name, shops in grouped.items():
        source = [stores.get(str(shop['sid'])) for shop in shops]
        missing = not row or not row.as_of or any(not s or len(s.get('weeks', [])) != 6 or not s.get('current_complete') for s in source)
        governance = dict(code='pending', label='等待每日更新', tone='neutral', metric='利润',
                          streak=0, latest_change=None, action='待完整快照生成后判断', next_check='每天08:00更新')
        if not missing:
            trend = []
            for i in range(6):
                weeks = [s['weeks'][i] for s in source]
                if any((w['week_start'], w['week_end']) != (weeks[0]['week_start'], weeks[0]['week_end']) for w in weeks):
                    raise ValueError('inconsistent snapshot periods')
                trend.append(dict(week_start=weeks[0]['week_start'], week_end=weeks[0]['week_end'],
                                  profit=float(sum((number(w['profit']) for w in weeks), Decimal(0))) if all(w['has_data'] for w in weeks) else None,
                                  sales=None, has_data=all(w['has_data'] for w in weeks)))
            governance = _weekly_governance_status(trend, None, row.as_of, 0, 0)
            if governance['latest_change'] is None:
                governance.update(code='pending', label='待人工复核', tone='neutral',
                                  action='零/负利润基数或缺数，百分比不可比，请人工核实')
        governance['verification_status'] = 'verified' if fresh and not missing else 'unavailable'
        governance['source'] = SOURCE
        operators.append(dict(operator_name=name, team=shops[0].get('team'), governance=governance))
    return dict(as_of=str(row.as_of) if row and row.as_of else None,
                updated_at=row.completed_at.isoformat(timespec='seconds') if row and row.completed_at else None,
                state=state, fresh=fresh,
                source=SOURCE, operators=operators)


@contextmanager
def snapshot_lock(engine):
    with engine.connect() as conn:
        postgres = engine.dialect.name == 'postgresql'
        if engine.dialect.name not in {'postgresql', 'mysql'}:
            yield True
            return
        acquire = 'SELECT pg_try_advisory_lock(:key)' if postgres else 'SELECT GET_LOCK(:key, 0)'
        release = 'SELECT pg_advisory_unlock(:key)' if postgres else 'SELECT RELEASE_LOCK(:key)'
        acquired = bool(conn.execute(text(acquire), {'key': LOCK_KEY}).scalar())
        conn.commit()
        try:
            yield acquired
        finally:
            if acquired:
                conn.execute(text(release), {'key': LOCK_KEY})
                conn.commit()


def run_weekly_profit_snapshot_job():
    from mwkj2_api.reporting_groups import reporting_team_condition
    """Scheduler only, 08:00 Asia/Shanghai, no startup execution or Web trigger."""
    if os.environ.get('PORTAL_PROCESS_ROLE') != 'scheduler':
        return {'status': 'disabled_outside_scheduler'}
    from database import SessionLocal
    from mwkj2_api.inventory_router import _get_engine, PH_REPORTING_GROUPS, SCORECARD_SITE_SQL

    now = datetime.now(CN_TZ).replace(tzinfo=None)
    as_of = now.date() - timedelta(days=1)
    with SessionLocal() as db, snapshot_lock(db.get_bind()) as locked:
        if not locked:
            return {'status': 'busy'}
        previous = db.get(WeeklyProfitSnapshot, 1)
        if is_current_snapshot(previous, as_of):
            return {'status': 'already_updated'}
        db.commit()
        with _get_engine().connect() as conn:
            params = {}
            groups = reporting_team_condition('ph', 's.Marketing_Team', 's.sid', params, 'daily_profit_ph', PH_REPORTING_GROUPS)
            shops = [dict(r) for r in conn.execute(text(f"""
                SELECT s.sid, s.Shop_Name, s.Currency FROM amz_shop_list s
                WHERE {groups} AND {SCORECARD_SITE_SQL}
                  AND (s.Store_status IS NULL OR s.Store_status NOT IN ('停用','授权异常'))
                  AND TRIM(COALESCE(s.Merchandising,'')) <> ''
                ORDER BY s.sid
            """), params).mappings()]
            start = as_of - timedelta(days=41)
            rates = {(r['currency_code'], r['year'], r['month']): r['rate_to_cny'] for r in conn.execute(text("""
                SELECT currency_code, year, month, rate_to_cny FROM monthly_exchange_rate
                WHERE year * 100 + month BETWEEN :first AND :last
            """), {'first': start.year * 100 + start.month, 'last': as_of.year * 100 + as_of.month}).mappings()}
        try:
            
            def load_rows():
                with _get_engine().connect() as conn:
                    return load_profit_days(conn, shops, as_of)
            return refresh_snapshot(db, shops, rates, as_of, now, load_rows)
        except Exception:
            log.warning('event=weekly_profit_snapshot.failed; last good snapshot retained')
            raise RuntimeError('周利润数据库快照更新失败，保留上次成功数据') from None
