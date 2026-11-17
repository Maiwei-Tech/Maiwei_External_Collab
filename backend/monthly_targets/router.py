import calendar
import hashlib
import json
from datetime import date, datetime

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from auth.models import User, UserAlias
from auth.dept_head import get_head_dept_ids
from auth.utils import is_admin
from database import get_db
from portal.menu_access import require_any_menu
from monthly_targets.availability import MonthlyTargetsRoute
from monthly_targets.confirmation import confirmation_views, is_target_locked, submit_confirmation
from monthly_targets.data import load_context, metric
from monthly_targets.domain import DEFAULT_RULES, month_start, reference, rewards, shift_month
from monthly_targets.evidence import load_evidence
from monthly_targets.history import HistoricalBatch, historical_comparison, historical_results, last_month_view, receive_historical_results
from monthly_targets.models import MonthlyTarget, TargetEvent, TargetPeriod, TargetSettings
from monthly_targets.overview import management_overview, management_target_overview
from monthly_targets.rankings import current_rankings
from monthly_targets.schemas import ImportBatch, PerformanceAwardDecision, PerformanceRules, PerformanceSuspension, PerformanceSync, Proposal, Review, ReviewImport, RewardRules, SettingsUpdate, Settlement, TargetConfirmation, TargetProfitSync
from monthly_targets.service import event, fail, import_proposals, import_review_values, lock_period, require_reviewer, review_targets, save_proposal

router = APIRouter(prefix='/api/monthly-targets', tags=['月度个人目标'], route_class=MonthlyTargetsRoute)
access = require_any_menu('amz', 'amz_merchandising', 'amz_person')


def valid_month(month):
    try:
        month_start(month)
    except (ValueError, TypeError):
        fail(422, '请选择有效月份，格式YYYY-MM')
    return month


def record(row):
    return dict(id=row.id, month=row.month, user_id=row.user_id, name=row.name, site=row.site,
                team=row.team, leader=row.leader, shops=row.shops, proposed=float(row.proposed),
                reviewed=float(row.reviewed) if row.reviewed is not None else None,
                formal=float(row.formal) if row.formal is not None else None,
                state=row.state, version=row.version, measures=row.measures,
                published_at=row.published_at.isoformat() if row.published_at else None,
                published_by=row.published_by)


def operator_rows(db, rows, name):
    matched = [r for r in rows if r['name'] == name]
    if matched:
        return matched
    ids = {uid for (uid,) in db.query(UserAlias.user_id).filter(UserAlias.alias == name).all()}
    return [r for r in rows if r['user_id'] in ids] if len(ids) == 1 else []


def can_inspect(db, user, reviewer_ids):
    return is_admin(user) or user.id in reviewer_ids or bool(get_head_dept_ids(user, db))


def build_view(db, user, month, include_overview=False, overview_leader=None):
    valid_month(month)
    previous = shift_month(month, -1)
    stored = [record(r) for r in db.query(MonthlyTarget).filter_by(month=month).all()]
    confirmations = confirmation_views(db, month, stored, user.id)
    for row in stored:
        row['confirmation'] = confirmations.get(row['id'])
    previous_stored = [record(r) for r in db.query(MonthlyTarget).filter(
        MonthlyTarget.month == previous, MonthlyTarget.formal.isnot(None)).all()]
    historical = historical_results(db, previous)
    current_historical = historical_results(db, month)
    sources = {}
    if stored:
        for entry in db.query(TargetEvent).filter(TargetEvent.month == month,
                TargetEvent.action == 'import_proposal',
                TargetEvent.target_id.in_([r['id'] for r in stored])).order_by(TargetEvent.id.desc()).all():
            sources.setdefault(entry.target_id, entry.payload.get('source'))
    period = db.get(TargetPeriod, month)
    settings = db.get(TargetSettings, 1)
    reviewer_ids = list(settings.reviewer_ids) if settings else []
    policy = dict(version=settings.version if settings else 0, reviewer_ids=reviewer_ids)
    reviewers = db.query(User.id, User.full_name).filter(User.id.in_(reviewer_ids)).all() if reviewer_ids else []
    admin = is_admin(user)
    actor_id = user.id
    review = actor_id in reviewer_ids
    result = dict(month=month, period_version=period.version if period else 0,
                  period_status=period.status if period else 'open', rules=period.rules if period else DEFAULT_RULES.copy(),
                  settlement=period.settlement if period else None, can_review=admin or review,
                  can_edit_review=admin or review, can_publish=admin or review, can_return=review, can_configure=admin,
                  can_inspect=can_inspect(db, user, reviewer_ids),
                  actor_id=actor_id, settings=policy, reviewers=[dict(id=u, name=n) for u, n in reviewers])
    if admin:
        result['users'] = [dict(id=u, name=n) for u, n in db.query(User.id, User.full_name).filter(User.is_active.is_(True)).order_by(User.full_name).all()]
    
    db.rollback()
    want_overview = include_overview and result['can_inspect']
    context = load_context(db, user, month, [*stored, *previous_stored], include_assessment=True,
                           **({'include_overview': True} if want_overview else {}))
    saved = {(r['user_id'], r['site']): r for r in context['visible_frozen'] if r['month'] == month}
    prior = {(r['user_id'], r['site']): r for r in context['visible_frozen'] if r['month'] == previous}
    hidden_prior = {(r['user_id'], r['site']) for r in previous_stored} - prior.keys()
    scopes = {(r['user_id'], r['site']): r for r in context['roster']}
    merged = {**scopes, **saved}
    rows = []
    for key, scope in merged.items():
        row = saved.get(key, {**scope, 'id': None, 'month': month, 'proposed': None, 'reviewed': None,
                              'formal': None, 'state': 'missing', 'version': 0, 'measures': '',
                              'published_at': None, 'published_by': None})
        live_scope = scopes.get(key)
        changed = bool(live_scope is None or live_scope['shops'] != row['shops'])
        actual = metric(context, row['shops'], month)
        history = {shift_month(month, d): metric(context, row['shops'], shift_month(month, d)) for d in range(-3, 0)}
        ref = reference({key: value['actual'] for key, value in history.items() if value['complete']}, month)
        target = row['formal']
        days = calendar.monthrange(month_start(month).year, month_start(month).month)[1]
        elapsed = int(actual['as_of'][-2:]) if actual['as_of'] else 0
        remaining = max(0, days - elapsed)
        value = actual['actual']
        forecast = round(value / elapsed * days, 2) if value is not None and elapsed else None
        old = prior.get(key)
        previous_shops = old['shops'] if old else row['shops']
        previous_actual = metric(context, previous_shops, previous) if key not in hidden_prior else dict(
            actual=None, as_of=None, complete=False, reason='上月目标店铺范围未获完整授权')
        edit_reason = ''
        if is_target_locked(row):
            edit_reason = '目标已下发且已确认，申报、措施及审核目标已锁定，不能修改或重新下发'
        elif actor_id != row['user_id'] and not admin:
            edit_reason = '仅本人可填写申报'
        elif result['period_status'] != 'open':
            edit_reason = '该月已锁定，不能修改申报'
        elif not admin and (row['formal'] is not None or row['state'] == 'published'):
            edit_reason = '正式目标已下发，修改申报请联系管理员'
        elif not admin and (row['reviewed'] is not None or row['state'] == 'reviewed'):
            edit_reason = '目标已审核待下发，修改申报请联系管理员'
        elif not live_scope or not all(live_scope.get(field) for field in ('team', 'leader', 'shops')):
            edit_reason = '运营店铺、团队或负责人归属不完整，请核对' if admin else '本人店铺、团队或负责人归属不完整，请联系管理员核对'
        elif admin and (row['formal'] is not None or row['reviewed'] is not None or row['state'] in ('reviewed', 'published')) and any(
                row[field] != live_scope[field] for field in ('team', 'leader', 'shops')):
            edit_reason = '店铺、团队或负责人归属已变化，请先核对归属再修正申报'
        rows.append({**row, 'import_source': sources.get(row['id']),
                     'historical_result': historical_comparison(row['shops'], actual, current_historical.get(key)),
                     'last_month': last_month_view(previous, previous_shops, old, previous_actual,
                         historical.get(key) if key not in hidden_prior else None),
                     'assessment': context.get('assessments', {}).get(key),
                     'actual': value, 'as_of': actual['as_of'], 'source_complete': actual['complete'],
                     'source_reason': actual['reason'], 'scope_changed': changed, 'history': history, 'reference': ref,
                     'rate': value / target if value is not None and target is not None and target > 0 else None,
                     'met': value >= target if value is not None and target is not None else None,
                     'gap': round(target - value, 2) if target is not None and value is not None else None,
                     'forecast': forecast,
                     'required_daily': round(max(0, target - value) / remaining, 2) if remaining and target is not None and value is not None else None,
                     'can_edit': not edit_reason, 'edit_reason': edit_reason, 'target_locked': is_target_locked(row)})
    rows.sort(key=lambda r: (r['team'], r['name'], r['site']))
    from monthly_targets.profit_sync import attach_profits
    attach_profits(db,month,rows)
    reward = rewards(rows, result['rules'])
    complete = context['complete_scope'] and not context['issues']
    rankings = current_rankings(rows, result['rules'], month, complete, result['can_inspect'])
    for row in rows:
        row['current_ranking'] = rankings[(row['user_id'], row['site'])]
    if not complete:
        
        reward['teams'] = []
        for p in reward['people']:
            p.update(extra=None, total=None, sites=[], ranking_pending=True)
        reward['budget'] = None
    token_payload = dict(rows=[{k:v for k,v in row.items() if k not in ('confirmation','target_locked','can_edit','edit_reason','lingxing_profit')} for row in rows],
                         rules=result['rules'], period_version=result['period_version'])
    token = hashlib.sha256(json.dumps(token_payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    result.update(rows=rows, reward=reward, complete_scope=complete, issues=context['issues'], preview_token=token)
    
    
    if not complete and result['settlement']:
        allowed_keys = {(r['user_id'], r['site']) for r in rows}
        result['settlement'] = {**result['settlement'], 'people': [p for p in result['settlement']['people'] if p['user_id'] in {r['user_id'] for r in rows}],
                                'rows': [{key: value for key, value in r.items() if key != 'current_ranking'} for r in result['settlement']['rows']
                                         if (r['user_id'], r['site']) in allowed_keys], 'teams': [], 'budget': None}
    if want_overview:
        previous_targets = {(r['user_id'], r['site']): {**r, 'target_kind': 'formal',
                            'target_actual': metric(context, r['shops'], previous)['actual']
                                if metric(context, r['shops'], previous)['complete'] else None}
                            for r in context['visible_frozen'] if r['month'] == previous and r.get('formal') is not None}
        allowed_sids = context.get('overview_allowed_sids', set())
        for key, item in historical.items():
            shops = item['shops']
            if key in previous_targets or key[0] in context.get('excluded_leader_user_ids', []):
                continue
            if not shops or (allowed_sids is not None and not {str(s['sid']) for s in shops}.issubset(allowed_sids)):
                continue
            teams, leaders = {s.get('team') for s in shops}, {s.get('leader') for s in shops}
            if len(teams) == len(leaders) == 1 and all(teams) and all(leaders):
                previous_targets[key] = dict(user_id=key[0], site=key[1], team=next(iter(teams)),
                    leader=next(iter(leaders)), formal=item['target'], target_kind='historical',
                    target_actual=item.get('reported_actual'))
        result['management_overview'] = management_overview(context['roster'], month,
            context.get('overview_source', {}), overview_leader)
        result['management_target_overview'] = management_target_overview(rows, month,
            context.get('overview_source', {}), overview_leader, list(previous_targets.values()))
    return result, context


@router.get('')
def view(month: str = Query(..., pattern=r'^\d{4}-\d{2}$'), operator: str | None = None,
         overview: bool = False, overview_leader: str | None = None,
         user: User = Depends(access), db: Session = Depends(get_db)):
    result, _ = build_view(db, user, month, include_overview=overview and operator is None,
                           overview_leader=overview_leader)
    if operator:
        result['rows'] = operator_rows(db, result['rows'], operator)
        visible_ids = {r['user_id'] for r in result['rows']}
        result['reward']['people'] = [p for p in result['reward']['people'] if p['user_id'] in visible_ids]
    return result


@router.get('/confirmations')
def confirmations(month: str, leader: str | None = None, user: User = Depends(access), db: Session = Depends(get_db)):
    valid_month(month)
    settings = db.get(TargetSettings, 1)
    if not can_inspect(db, user, settings.reviewer_ids if settings else []):
        fail(403, '仅负责人及审核人可查看运营确认反馈')
    frozen = [record(r) for r in db.query(MonthlyTarget).filter(
        MonthlyTarget.month == month, MonthlyTarget.formal.isnot(None)).all()]
    db.rollback()
    context = load_context(db, user, month, frozen, include_metrics=False)
    rows = [r for r in context['visible_frozen'] if not leader or leader == 'all' or r['leader'] == leader]
    views = confirmation_views(db, month, rows, user.id)
    return dict(month=month, rows=[dict(id=r['id'], user_id=r['user_id'], name=r['name'], site=r['site'],
        team=r['team'], leader=r['leader'], formal=r['formal'], confirmation=views[r['id']])
        for r in rows if r['id'] in views])


@router.post('/{month}/confirmation')
def confirm(month: str, body: TargetConfirmation, user: User = Depends(access), db: Session = Depends(get_db)):
    valid_month(month)
    frozen = [record(r) for r in db.query(MonthlyTarget).filter_by(month=month, user_id=user.id).all()]
    db.rollback()
    context = load_context(db, user, month, frozen, include_metrics=False)
    result = submit_confirmation(db, user, month, body, {r['id'] for r in context['visible_frozen']})
    db.commit()
    return result


@router.get('/summary')
def summary(month: str, operator: str | None = None, leader: str | None = None,
            user: User = Depends(access), db: Session = Depends(get_db)):
    """BI compact entry: only this month's profit; no references or reward ranking."""
    valid_month(month)
    stored = [record(r) for r in db.query(MonthlyTarget).filter_by(month=month).all()]
    db.rollback()
    context = load_context(db, user, month, stored, include_metrics=bool(operator), lookback=0)
    saved = {(r['user_id'], r['site']): r for r in context['visible_frozen']}
    scopes = {(r['user_id'], r['site']): r for r in context['roster']}
    rows = list({**scopes, **saved}.values())
    if operator:
        rows = operator_rows(db, rows, operator)
        formal = sum(r['formal'] for r in rows) if rows and all(r.get('formal') is not None for r in rows) else None
        metrics = [metric(context, r['shops'], month) for r in rows]
        aligned = bool(metrics) and len({m['as_of'] for m in metrics}) == 1
        actual = round(sum(m['actual'] for m in metrics), 2) if aligned and all(m['actual'] is not None for m in metrics) else None
        sites = [dict(site=r['site'], formal=r.get('formal'), actual=m['actual'], as_of=m['as_of'],
                      rate=m['actual']/r['formal'] if m['actual'] is not None and r.get('formal') is not None and r['formal']>0 else None,
                      met=m['actual']>=r['formal'] if m['actual'] is not None and r.get('formal') is not None else None,
                      state='已下发' if r.get('formal') is not None else '待下发')
                 for r, m in sorted(zip(rows, metrics), key=lambda pair: pair[0]['site'])]
        return dict(month=month, eligible=bool(rows), formal=formal, actual=actual,
                    rate=actual/formal if actual is not None and formal is not None and formal>0 else None,
                    met=actual>=formal if actual is not None and formal is not None else None,
                    as_of=min(m['as_of'] for m in metrics) if metrics and all(m['as_of'] for m in metrics) else None,
                    state='已下发' if formal is not None else '待下发', sites=sites)
    if leader and leader != 'all':
        rows = [r for r in rows if r['leader'] == leader]
    return dict(month=month, count=len(rows), missing=sum(r.get('state') in (None,'draft','returned') for r in rows),
                pending=sum(r.get('state') in ('submitted','reviewed') for r in rows))


@router.get('/performance')
def performance(month: str, user_id: int | None = Query(default=None, gt=0), leader: str | None = None,
                user: User = Depends(access), db: Session = Depends(get_db)):
    from monthly_targets.performance import performance_view
    valid_month(month)
    settings = db.get(TargetSettings,1)
    inspect = can_inspect(db,user,settings.reviewer_ids if settings else [])
    if user_id is not None and user_id != user.id and not inspect:
        fail(403,'只能查看本人的绩效奖励资料')
    return performance_view(db,user,month,inspect,user_id,leader)


@router.post('/performance/{month}/sync')
def sync_performance(month: str, body: PerformanceSync, user: User = Depends(access), db: Session = Depends(get_db)):
    from monthly_targets.performance_sync import synchronize
    valid_month(month)
    if month >= date.today().strftime('%Y-%m'):
        fail(422,'请选择已结束的考核月份，默认上月')
    settings = db.get(TargetSettings,1)
    inspect = can_inspect(db,user,settings.reviewer_ids if settings else [])
    if (body.user_id is None or body.user_id != user.id) and not inspect:
        fail(403,'只能同步本人的领星利润')
    return synchronize(db,user,month,inspect,body.user_id,body.leader)


@router.post('/{month}/profit-sync')
def sync_target_profit(month: str, body: TargetProfitSync, user: User = Depends(access), db: Session = Depends(get_db)):
    from monthly_targets.profit_sync import synchronize_targets
    valid_month(month)
    if month > date.today().strftime('%Y-%m'):
        fail(422,'未来月份尚无领星订单利润，请选择本月或历史月份')
    settings = db.get(TargetSettings,1)
    inspect = can_inspect(db,user,settings.reviewer_ids if settings else [])
    if body.user_id != user.id and not inspect:
        fail(403,'只能同步本人的领星利润')
    return synchronize_targets(db,user,month,inspect,body.user_id)


@router.put('/performance/rules')
def configure_performance(body: PerformanceRules, user: User = Depends(access), db: Session = Depends(get_db)):
    from monthly_targets.performance import rules_view
    from monthly_targets.performance_sync import guard, log_event
    if not is_admin(user):
        fail(403,'仅管理员可维护绩效奖励规则')
    guard(db)
    current=rules_view(db)
    if current['version'] != body.version:
        fail(409,'绩效规则已更新，请刷新核对')
    rules={key:float(getattr(body,key)) for key in ('min_profit','turnover_days','tolerance_percent','reward')}
    approver_id = body.suspension_approver_id if 'suspension_approver_id' in body.model_fields_set else current.get('suspension_approver_id')
    if approver_id:
        settings=db.get(TargetSettings,1)
        if not settings or approver_id not in settings.reviewer_ids or not db.query(User.id).filter(User.id==approver_id,User.is_active.is_(True)).first():
            fail(422,'请选择已配置且在职的目标审核人作为停用奖励确认人')
    rules['suspension_approver_id']=approver_id
    entry=log_event(db,user,date.today().strftime('%Y-%m'),'performance_rules',dict(rules=rules,before=current))
    db.flush()
    result=dict(version=entry.id,**rules)
    db.commit()
    return result


@router.get('/performance/{month}/daily')
def performance_daily(month: str, user_id: int = Query(...,gt=0), user: User = Depends(access), db: Session = Depends(get_db)):
    from monthly_targets.performance_suspension import daily_view
    valid_month(month)
    settings=db.get(TargetSettings,1)
    inspect=can_inspect(db,user,settings.reviewer_ids if settings else [])
    if user_id!=user.id and not inspect:
        fail(403,'只能查看本人的日销量')
    return daily_view(db,user,month,inspect,user_id)


@router.put('/performance/{month}/suspension')
def performance_suspension(month: str, body: PerformanceSuspension, user: User = Depends(access), db: Session = Depends(get_db)):
    from monthly_targets.performance_suspension import save_suspension
    valid_month(month)
    if month>=date.today().strftime('%Y-%m'):
        fail(422,'请选择已结束的考核月份')
    settings=db.get(TargetSettings,1)
    result=save_suspension(db,user,month,can_inspect(db,user,settings.reviewer_ids if settings else []),body)
    db.commit()
    return result


@router.post('/performance/{month}/award-decision')
def performance_award_decision(month: str, body: PerformanceAwardDecision, user: User = Depends(access), db: Session = Depends(get_db)):
    from monthly_targets.performance_suspension import decide_award
    valid_month(month)
    if month>=date.today().strftime('%Y-%m'):
        fail(422,'请选择已结束的考核月份')
    settings=db.get(TargetSettings,1)
    result=decide_award(db,user,month,can_inspect(db,user,settings.reviewer_ids if settings else []),body)
    db.commit()
    return result


@router.get('/{month}/review-evidence')
def review_evidence(month: str, user_id: int = Query(..., gt=0),
                    site: str = Query(..., pattern=r'^(UK|AU|DE|FR)$'),
                    user: User = Depends(access), db: Session = Depends(get_db)):
    """On-demand supervisor evidence; full current and historical store ACLs apply."""
    valid_month(month)
    settings = db.get(TargetSettings, 1)
    if not can_inspect(db, user, settings.reviewer_ids if settings else []):
        fail(403, '仅主管、管理员或指定审核人可查看审核依据')
    previous = shift_month(month, -1)
    historical = historical_results(db, previous).get((user_id, site))
    stored = [record(r) for r in db.query(MonthlyTarget).filter(
        MonthlyTarget.month.in_([previous, month]), MonthlyTarget.user_id == user_id,
        MonthlyTarget.site == site).all() if r.month == month or r.formal is not None]
    db.rollback()
    context = load_context(db, user, month, stored, lookback=1, scope_keys={(user_id, site)})
    visible = {r['month']: r for r in context['visible_frozen']}
    live = next((r for r in context['roster'] if r['user_id'] == user_id and r['site'] == site), None)
    current = visible.get(month) or live
    if not current:
        fail(403, '目标不在完整授权范围')
    old = visible.get(previous)
    hidden_history = any(r['month'] == previous for r in stored) and old is None
    previous_shops = old['shops'] if old else current['shops']
    actual = metric(context, previous_shops, previous) if not hidden_history else dict(
        actual=None, as_of=None, complete=False, reason='上月目标店铺范围未获完整授权')
    row = last_month_view(previous, previous_shops, old, actual, historical if not hidden_history else None)
    target = row['target']
    comparison = row['historical_comparison']
    display_row = row.copy()
    if comparison and comparison.get('scope_matches'):
        display_row.update(reported_actual=comparison['reported_actual'],
                           reported_result='达成' if comparison['reported_met'] else '未达成',
                           bi_difference=comparison['bi_difference'])
        if target is None:
            display_row.update(target_kind='原表历史目标（未录为正式下发）', target=comparison['target'],
                rate=comparison['bi_rate'], excess=comparison['bi_excess'],
                result=('达成' if comparison['bi_met'] else '未达成') if comparison['bi_met'] is not None else '待核对')
    notes = ['实际利润沿用BI Gross_profit人民币口径；月末覆盖不等于成本、退款、物流费与打包费已复核。']
    notes.append('产品分析采用近28天非父体记录及当前在售货盘，时间和范围与上月总利润不同，不是上月全部利润的拆分。')
    if target is None:
        notes.append('历史原表与本模块正式下发记录分开保存；原表核实利润和当前BI回算利润分列，差异不自动覆盖或结算。')
    if comparison and not comparison.get('scope_matches'):
        notes.append(comparison['reason'])
    if not actual['complete']:
        notes.append(actual['reason'] or '上月利润尚未覆盖月末，暂不判定最终达成情况。')
    if old is None and not hidden_history:
        notes.append('没有上月正式下发范围快照，BI利润按本次审核店铺范围展示；历史原表仅在留存店铺范围一致时比较。')
    if old and old['shops'] != current['shops']:
        notes.append('上月按原下发店铺范围核对；产品分析按本次目标店铺范围，人员或店铺变更需单独考虑。')
    if target is not None and target <= 0:
        notes.append('零或负目标使用实际与目标的差额判断，不展示百分比。')
    panel = dict(key='last_month', title='上月实际与目标达成',
                 summary=f'{previous}：{display_row["result"]}',
                 basis='正式目标按下发店铺快照核对；缺正式目标时，原表仅作历史核对依据，原表核实利润与当前BI回算分列。',
                 columns=[dict(key='month', label='月份'), dict(key='target_kind', label='目标来源'),
                          dict(key='target', label='核对目标', format='cny'),
                          dict(key='reported_actual', label='原表核实利润', format='cny'),
                          dict(key='reported_result', label='原表达成'),
                          dict(key='actual', label='BI实际利润', format='cny'),
                          dict(key='bi_difference', label='BI−原表利润', format='cny'),
                          dict(key='rate', label='BI达成率', format='percent'),
                          dict(key='excess', label='BI实际−目标', format='cny'),
                          dict(key='result', label='BI核对结果'), dict(key='as_of', label='数据截至')],
                 rows=[display_row], notes=notes)
    
    db.rollback()
    products = load_evidence(current['shops'], month)
    return {**products, 'month': month, 'user_id': user_id, 'site': site,
            'last_month': {**row, 'complete': actual['complete']},
            'panels': [panel, *products['panels']]}


@router.post('/{month}/historical-results')
def receive_history(month: str, body: HistoricalBatch, user: User = Depends(access), db: Session = Depends(get_db)):
    valid_month(month)
    if not is_admin(user):
        require_reviewer(db, user)
    db.rollback()
    context = load_context(db, user, month, include_metrics=False)
    result = receive_historical_results(db, user, month, body.items, context['roster'], body.reason)
    db.commit()
    return result


@router.put('/settings')
def settings(body: SettingsUpdate, user: User = Depends(access), db: Session = Depends(get_db)):
    if not is_admin(user):
        fail(403, '仅管理员可维护目标审核人')
    ids = sorted(set(body.reviewer_ids))
    if db.query(User).filter(User.id.in_(ids), User.is_active.is_(True)).count() != len(ids):
        fail(422, '请选择有效在职员工')
    row = db.query(TargetSettings).filter_by(id=1).with_for_update().one_or_none()
    if (row.version if row else 0) != body.version:
        fail(409, '审核人配置已更新，请刷新')
    if not row:
        row = TargetSettings(id=1, reviewer_ids=[], version=0)
        db.add(row)
    row.reviewer_ids, row.version = ids, row.version + 1
    event(db, '', user, 'settings', reviewer_ids=ids, version=row.version)
    db.commit()
    return {'ok': True}


@router.post('/{month}/proposal')
def propose(month: str, body: Proposal, user: User = Depends(access), db: Session = Depends(get_db)):
    valid_month(month)
    context = load_context(db, user, month, include_metrics=False)
    row = save_proposal(db, user, month, body, context['roster'])
    result = record(row)
    db.commit()
    return result


@router.post('/{month}/import')
def receive_import(month: str, body: ImportBatch, user: User = Depends(access), db: Session = Depends(get_db)):
    valid_month(month)
    if not is_admin(user):
        require_reviewer(db, user)
    db.rollback()
    context = load_context(db, user, month, include_metrics=False)
    received = import_proposals(db, user, month, body.items, context['roster'], body.reason)
    result = dict(imported=sum(entry['imported'] for entry in received),
                  unchanged=sum(not entry['imported'] for entry in received),
                  rows=[record(entry['row']) for entry in received])
    db.commit()
    return result


@router.post('/{month}/review')
def review(month: str, body: Review, user: User = Depends(access), db: Session = Depends(get_db)):
    valid_month(month)
    
    frozen = [record(r) for r in db.query(MonthlyTarget).filter_by(month=month).all()]
    context = load_context(db, user, month, frozen, include_metrics=False)
    review_targets(db, user, month, body, {r['id'] for r in context['visible_frozen']}, context['roster'])
    db.commit()
    return {'ok': True}


@router.post('/{month}/review-import')
def receive_review_import(month: str, body: ReviewImport, user: User = Depends(access), db: Session = Depends(get_db)):
    valid_month(month)
    if not is_admin(user):
        require_reviewer(db, user)
    frozen = [record(row) for row in db.query(MonthlyTarget).filter_by(month=month).all()]
    db.rollback()
    context = load_context(db, user, month, frozen, include_metrics=False)
    received = import_review_values(db, user, month, body,
        {row['id'] for row in context['visible_frozen']}, context['roster'])
    result = dict(imported=sum(entry['imported'] for entry in received),
                  unchanged=sum(not entry['imported'] for entry in received),
                  rows=[record(entry['row']) for entry in received])
    db.commit()
    return result


@router.put('/{month}/rules')
def rules(month: str, body: RewardRules, user: User = Depends(access), db: Session = Depends(get_db)):
    valid_month(month)
    require_reviewer(db, user)
    period = lock_period(db, month)
    if period.version != body.version and not (body.version == 0 and period.version == 1):
        fail(409, '该月已更新，请刷新')
    if db.query(MonthlyTarget).filter(MonthlyTarget.month == month, MonthlyTarget.formal.isnot(None)).first():
        fail(409, '已有正式目标，奖励规则已锁定')
    if len(set(body.sites)) != len(body.sites) or not body.first >= body.second >= body.third:
        fail(422, '站点不可重复，排名追加奖应按名次递减')
    period.rules = body.model_dump(exclude={'version'})
    period.version += 1
    event(db, month, user, 'rules', rules=period.rules)
    db.commit()
    return {'ok': True}


@router.get('/{month}/history')
def history(month: str, target_id: int, user: User = Depends(access), db: Session = Depends(get_db)):
    valid_month(month)
    row = db.get(MonthlyTarget, target_id)
    context = load_context(db, user, month, [record(row)] if row and row.month == month else [], include_metrics=False)
    if not context['visible_frozen']:
        fail(403, '目标不在完整授权范围')
    events = db.query(TargetEvent).filter_by(month=month, target_id=target_id).order_by(TargetEvent.id).all()
    return [dict(action=e.action, actor_id=e.actor_id, at=e.created_at.isoformat(), payload=e.payload) for e in events]


@router.post('/{month}/settle')
def settle(month: str, body: Settlement, user: User = Depends(access), db: Session = Depends(get_db)):
    valid_month(month)
    require_reviewer(db, user)
    if not all([body.costs_checked, body.refunds_checked, body.logistics_checked, body.packing_checked]):
        fail(422, '请确认成本、退款、物流费与打包费均已复核')
    if month_start(shift_month(month, 1)) > date.today():
        fail(409, '自然月尚未结束')
    result, _ = build_view(db, user, month)
    
    require_reviewer(db, user)
    period = lock_period(db, month)
    if period.version != body.version or result['preview_token'] != body.preview_token:
        fail(409, '目标、利润或规则已变化，请刷新结算预览')
    participating = [r for r in result['rows'] if r['site'] in period.rules['sites']]
    if not result['complete_scope'] or not participating or any(r['formal'] is None or r['state'] != 'published' or not r['source_complete'] or not r['leader'] for r in participating):
        fail(409, '需具备全员完整范围、全员正式目标及覆盖月末的有效利润数据')
    if result['reward']['ties']:
        fail(409, '前三名存在并列，奖励规则尚未确认，暂不能结算')
    period.status = 'settled'
    period.version += 1
    snapshot_rows = [{key: value for key, value in row.items() if key not in ('current_ranking','lingxing_profit')} for row in participating]
    period.settlement = dict(**result['reward'], rows=snapshot_rows, note=body.note, confirmed_by=user.id,
                             confirmed_at=datetime.now().isoformat())
    period.settled_by, period.settled_at = user.id, datetime.now()
    event(db, month, user, 'settled', snapshot=period.settlement)
    db.commit()
    return {'ok': True}


@router.get('/{month}/export')
def export(month: str, user: User = Depends(access), db: Session = Depends(get_db)):
    import csv
    import io
    result, _ = build_view(db, user, valid_month(month))
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(['月份', '运营', '团队', '站点', '考核月', '最低考核线', '考核资料状态', '申报利润', '审核利润', '正式目标', 'BI实际利润', '数据截至', '状态', '版本'])
    def safe(value):
        return "'" + value if isinstance(value, str) and value.startswith(('=', '+', '-', '@', '\t', '\r')) else value
    for r in result['rows']:
        assessment = r.get('assessment') or {}
        writer.writerow([safe(v) for v in [month, r['name'], r['team'], r['site'],
            f"M{assessment['month']}" if assessment.get('month') is not None else None,
            assessment.get('minimum'), assessment.get('reason') or assessment.get('status'),
            r['proposed'], r['reviewed'], r['formal'], r['actual'], r['as_of'], r['state'], r['version']]])
    reward = result['settlement'] or result['reward']
    writer.writerow([])
    writer.writerow(['已确认奖励' if result['settlement'] else '预计奖励（待月结复核）'])
    writer.writerow(['运营', '个人整体达成', '跨站达成奖合计', '排名追加奖（取最高）', '个人奖励合计', '排名待核'])
    for p in reward['people']:
        writer.writerow([safe(v) for v in [p['name'], p['overall_met'], p['attainment'], p['extra'], p['total'], p['ranking_pending']]])
    writer.writerow([])
    writer.writerow(['团队', '组长', '团队目标', '团队实际', '组长奖励'])
    for team in reward['teams']:
        writer.writerow([safe(v) for v in [team['team'], team['leader'], team['target'], team['actual'], team['reward']]])
    return Response(('\ufeff' + stream.getvalue()).encode('utf-8'), media_type='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename="monthly-targets-{month}.csv"'})
