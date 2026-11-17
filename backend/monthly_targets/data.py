"""Read-only BI source, using full target scopes rather than dashboard selections."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.orm import Session

from auth.models import User, UserAlias
from auth.utils import is_admin
from mwkj2_api.reporting_groups import reporting_kind
from monthly_targets.domain import money, month_start, shift_month


def load_context(db, user, month, frozen=(), include_metrics=True, lookback=3, scope_keys=None,
                 include_assessment=False, include_overview=False, performance_only=False):
    
    from mwkj2_api.inventory_router import _get_engine, _resolve_unselected_sid_filter, connect_with_retry

    with connect_with_retry(_get_engine()) as conn:
        with Session(db.get_bind()) as lookup:
            allowed = _resolve_unselected_sid_filter(user, lookup, conn)
            users = lookup.query(User.id, User.full_name).filter(User.is_active.is_(True)).all()
            aliases = lookup.query(UserAlias.user_id, UserAlias.alias).all()
        names = {uid: name for uid, name in users}
        ids = defaultdict(set)
        for uid, name in [*users, *aliases]:
            if uid in names:
                ids[str(name).strip()].add(uid)
        raw = conn.execute(text("""
            SELECT sid, Shop_Name, Merchandising, Marketing_Team, person_in_charge, Store_status
            FROM amz_shop_list WHERE sid IS NOT NULL
              AND (Store_status IS NULL OR Store_status <> '授权异常')
        """)).mappings().all()
        ph_shops = [shop for shop in raw if reporting_kind(shop['Marketing_Team'], shop['sid']) == 'ph']
        eligible = [(shop, str(shop['Shop_Name'] or '').split('-')[-1].upper()) for shop in ph_shops
            if str(shop['Shop_Name'] or '').split('-')[-1].upper() in {'UK', 'AU', 'DE', 'FR'}
            and (not performance_only or shop['Store_status'] == '正常')]
        leader_ids = set()
        for shop in ph_shops:
            leader = str(shop['person_in_charge'] or '').replace('\r', '').replace('\n', '').strip()
            matches = ids.get(leader, set())
            if len(matches) == 1:
                leader_ids.update(matches)
        groups = defaultdict(list)
        issues = []
        unmapped = False
        for shop, site in eligible:
            name = str(shop["Merchandising"] or "").strip()
            matches = ids.get(name, set())
            if len(matches) != 1:
                unmapped = True
                
                if is_admin(user):
                    issues.append(f"{name or '未填运营'}：未匹配唯一在职员工账号")
                continue
            uid = next(iter(matches))
            if uid in leader_ids:
                continue  
            groups[(uid, site)].append(dict(sid=str(shop["sid"]), name=shop["Shop_Name"],
                                            team=str(shop["Marketing_Team"] or ""),
                                            leader=str(shop["person_in_charge"] or "").strip()))
        roster = []
        for (uid, site), shops in groups.items():
            shops.sort(key=lambda shop: shop['sid'])
            sids = {s["sid"] for s in shops}
            if allowed is not None and not sids.issubset(set(map(str, allowed))):
                continue  
            teams = {s["team"] for s in shops}
            leaders = {s["leader"] for s in shops}
            roster.append(dict(user_id=uid, name=names[uid], site=site, shops=shops,
                               team=next(iter(teams)) if len(teams) == 1 else "",
                               leader=next(iter(leaders)) if len(leaders) == 1 else ""))
        
        if scope_keys is not None:
            roster = [r for r in roster if (r['user_id'], r['site']) in scope_keys]
        scopes = [r["shops"] for r in roster]
        visible_frozen = []
        for row in frozen:
            if row['user_id'] in leader_ids:
                continue  
            if scope_keys is not None and (row['user_id'], row['site']) not in scope_keys:
                continue
            if allowed is None or {s["sid"] for s in row["shops"]}.issubset(set(map(str, allowed))):
                visible_frozen.append(row)
                scopes.append(row["shops"])
        sids = sorted({s["sid"] for shops in scopes for s in shops})
        assessments = {}
        if include_assessment:
            from monthly_targets.assessment import load_assessments
            selected = {(row['user_id'], row['site']): row for row in roster}
            selected.update({(row['user_id'], row['site']): row for row in visible_frozen if row.get('month', month) == month})
            names_by_user = defaultdict(list)
            for name, matches in ids.items():
                if len(matches) == 1:
                    names_by_user[next(iter(matches))].append(name)
            assessments = load_assessments(db, conn, list(selected.values()), month, names_by_user)
        if not sids or not include_metrics:
            return dict(roster=roster, visible_frozen=visible_frozen, metrics={}, assessments=assessments, issues=issues, complete_scope=len(roster) == len(groups) and not unmapped,
                        excluded_leader_user_ids=sorted(leader_ids),
                        **({'overview_source': {}, 'overview_allowed_sids': None if allowed is None else set(map(str, allowed))} if include_overview else {}))
        params = {f"s{i}": int(sid) for i, sid in enumerate(sids)}
        placeholders = ','.join(f':s{i}' for i in range(len(sids)))
        params.update(start=shift_month(month, -lookback) + '-01', end=shift_month(month, 1) + '-01')
        today = date.today()
        params['end'] = min(date.fromisoformat(params['end']), today).isoformat()
        daily = conn.execute(text(f"""
            SELECT sid, DATE(datetime) AS day, Currency AS currency,
                   SUM(Gross_profit) AS profit, COUNT(*) AS records,
                   SUM(CASE WHEN Gross_profit IS NULL THEN 1 ELSE 0 END) AS missing
            FROM margin WHERE sid IN ({placeholders}) AND datetime >= :start AND datetime < :end
            GROUP BY sid, DATE(datetime), Currency
        """), params).mappings().all()
        rates = conn.execute(text("""
            SELECT year, month, currency_code, rate_to_cny FROM monthly_exchange_rate
            WHERE year BETWEEN :first AND :last
        """), dict(first=month_start(shift_month(month, -lookback)).year, last=month_start(month).year)).mappings().all()
    
    rate_values = defaultdict(set)
    for r in rates:
        try:
            value = Decimal(str(r['rate_to_cny']))
            if not value.is_finite() or value <= 0:
                value = None
        except Exception:
            value = None
        rate_values[(f"{r['year']:04d}-{r['month']:02d}", str(r['currency_code']).upper())].add(value)
    by = defaultdict(list)
    for row in daily:
        by[(str(row['sid']), str(row['day'])[:7])].append(dict(row))
    metrics = {}
    for shops in scopes:
        signature = tuple(sorted(s['sid'] for s in shops))
        for offset in range(-lookback, 1):
            period = shift_month(month, offset)
            source_groups = [by.get((sid, period), []) for sid in signature]
            empty_shops = sum(not group for group in source_groups)
            if performance_only:
                source_groups = [group for group in source_groups if group]
            if not source_groups or any(not group for group in source_groups):
                metrics[(signature, period)] = dict(actual=None, as_of=None, complete=False, reason='部分店铺无本月利润源记录',
                    **({'empty': True, 'empty_shops': empty_shops} if performance_only else {}))
                continue
            cutoff = min(max(str(r['day'])[:10] for r in group) for group in source_groups)
            total = Decimal(0)
            valid = True
            for group in source_groups:
                for r in group:
                    if str(r['day'])[:10] > cutoff:
                        continue
                    currency = str(r['currency'] or '').upper()
                    candidates = rate_values.get((period, currency), set())
                    rate = Decimal(1) if currency in {'CNY', 'RMB'} else next(iter(candidates)) if len(candidates) == 1 else None
                    value = Decimal(str(r['profit'])) if r['profit'] is not None else None
                    if rate is None or value is None or not value.is_finite() or r['missing']:
                        valid = False
                        continue
                    total += value * rate
            last = (month_start(shift_month(period, 1)) - timedelta(days=1)).isoformat()
            metrics[(signature, period)] = dict(actual=float(money(total)) if valid else None,
                                                as_of=cutoff, complete=valid and cutoff == last,
                                                **({'empty_shops': empty_shops} if performance_only else {}),
                                                reason='' if valid else '利润或月汇率缺失/冲突；不使用默认汇率结算')
    return dict(roster=roster, visible_frozen=visible_frozen, metrics=metrics, assessments=assessments, issues=issues, complete_scope=len(roster) == len(groups) and not unmapped,
                excluded_leader_user_ids=sorted(leader_ids),
                **({'overview_source': dict(daily=by, rates=rate_values),
                    'overview_allowed_sids': None if allowed is None else set(map(str, allowed))} if include_overview else {}))


def metric(context, shops, month):
    return context['metrics'].get((tuple(sorted(s['sid'] for s in shops)), month),
                                  dict(actual=None, as_of=None, complete=False, reason='尚无利润源记录'))
