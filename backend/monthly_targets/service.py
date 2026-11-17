"""Versioned target mutations. Caller commits once after the complete operation."""
from datetime import datetime, timedelta

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import IntegrityError

from auth.utils import is_admin
from auth.models import User
from monthly_targets.domain import DEFAULT_RULES, money, month_start
from monthly_targets.models import MonthlyTarget, TargetEvent, TargetPeriod, TargetSettings
from monthly_targets.schemas import Proposal, ReviewImport


def fail(status, message):
    raise HTTPException(status, message)


def lock_period(db, month):
    
    if not db.get(TargetPeriod, month):
        try:
            with db.begin_nested():
                db.add(TargetPeriod(month=month, version=1, status='open', rules=DEFAULT_RULES.copy()))
                db.flush()
        except IntegrityError:
            pass
    period = db.query(TargetPeriod).filter_by(month=month).populate_existing().with_for_update().one()
    if period.status == 'settled':
        fail(409, '该月已确认结算，不能修改目标或规则')
    return period


def event(db, month, user, action, target=None, **payload):
    db.add(TargetEvent(month=month, target_id=target.id if target else None, actor_id=user.id,
                       action=action, payload=payload, created_at=datetime.now()))


def require_reviewer(db, user):
    setting = db.query(TargetSettings).filter_by(id=1).populate_existing().with_for_update().one_or_none()
    if not setting or user.id not in setting.reviewer_ids:
        fail(403, '仅门户配置的目标审核下发人可操作')


def require_target_unlocked(db, row):
    if row is None or row.formal is None:
        return
    from monthly_targets.confirmation import confirmation_views, is_target_locked
    snapshot = dict(id=row.id, user_id=row.user_id, formal=row.formal, version=row.version,
                    published_at=row.published_at.isoformat() if row.published_at else None)
    snapshot['confirmation'] = confirmation_views(db, row.month, [snapshot], 0).get(row.id)
    if is_target_locked(snapshot):
        fail(409, '目标已下发且已确认，申报、措施及审核目标已锁定，不能修改或重新下发')


def save_proposal(db, user, month, body, roster):
    admin = is_admin(user)
    if body.user_id != user.id and not admin:
        fail(403, '只能填写本人的月度目标')
    scopes = [r for r in roster if r['user_id'] == body.user_id and r['site'] == body.site]
    if len(scopes) != 1 or not all(scopes[0].get(field) for field in ('team', 'leader', 'shops')):
        fail(403, '未找到完整且唯一的运营店铺、团队和负责人范围')
    scope = scopes[0]
    period = lock_period(db, month)
    row = db.query(MonthlyTarget).filter_by(month=month, user_id=body.user_id, site=body.site).populate_existing().with_for_update().one_or_none()
    if (row.version if row else 0) != body.version:
        fail(409, '目标已更新，请刷新后重试')
    require_target_unlocked(db, row)
    locked = bool(row and (row.formal is not None or row.reviewed is not None or row.state in ('reviewed', 'published')))
    if locked and not admin:
        fail(409, '申报已审核或下发，修改申报请联系管理员')
    if locked and any(getattr(row, field) != scope[field] for field in ('team', 'leader', 'shops')):
        fail(409, '店铺、团队或负责人归属已变化，请先核对归属再修正申报')
    if not body.measures.strip():
        fail(422, '请填写达成措施')
    before = dict(proposed=str(row.proposed) if row else None, measures=row.measures if row else '')
    if not row:
        row = MonthlyTarget(month=month, user_id=body.user_id, name=scope['name'], site=body.site, version=0)
        db.add(row)
    if not locked:
        row.team, row.leader, row.shops = scope['team'], scope['leader'], scope['shops']
        row.state = 'submitted' if body.submit else 'draft'
        row.reviewed = None
    row.proposed, row.measures = body.profit, body.measures.strip()
    row.version += 1
    row.updated_at = datetime.now()
    db.flush()
    period.version += 1
    event(db, month, user, 'correct_proposal' if locked else row.state, row, user_id=row.user_id,
          proposed=str(row.proposed), shops=row.shops, measures=row.measures, version=row.version,
          before=before, after=dict(proposed=str(row.proposed), measures=row.measures))
    return row


class _ImportSource(BaseModel):
    model_config = ConfigDict(extra='forbid')
    file: str = Field(min_length=1, max_length=500)
    sheet: str = Field(default='', max_length=100)
    row: int = Field(ge=1)
    original_shop: str = Field(default='', max_length=300)
    issues: list[str] = Field(default_factory=list, max_length=20)


def import_proposals(db, actor, month, items, roster, reason):
    """Receive audited spreadsheet proposals; never approve or replace a target."""
    if not is_admin(actor):
        require_reviewer(db, actor)
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1000:
        fail(422, '请填写本次接收申报的原因（最多1000字）')
    if not 1 <= len(items) <= 200:
        fail(422, '每批接收1至200条申报')
    scopes = {}
    for scope in roster:
        key = (scope['user_id'], scope['site'])
        if key in scopes:
            fail(403, '人员站点范围不唯一，请先核对归属')
        scopes[key] = scope
    prepared, seen = [], set()
    for item in items:
        value = item if isinstance(item, dict) else item.model_dump()
        try:
            proposal = Proposal.model_validate({**value, 'version': 0, 'submit': True})
            source = _ImportSource.model_validate(value.get('source')).model_dump()
        except ValidationError:
            fail(422, '申报金额、措施或来源格式无效，请保留有限两位小数及文件行号')
        if not source['file'].strip() or any(char in source['file'] for char in ('/', '\\', ':')):
            fail(422, '来源只记录文件名，不能包含本机路径')
        if any(not isinstance(issue, str) or len(issue) > 500 for issue in source['issues']):
            fail(422, '来源疑点每条最多500字')
        key = (proposal.user_id, proposal.site)
        if key in seen:
            fail(422, '同批不能重复接收同一人员站点')
        seen.add(key)
        scope = scopes.get(key)
        if not scope or not all(scope.get(field) for field in ('name', 'team', 'leader', 'shops')):
            fail(403, '申报不在完整且唯一的人员店铺授权范围内')
        if not proposal.measures.strip():
            fail(422, '请保留原表达成措施或注明原表未填写')
        prepared.append((proposal, source, scope))
    period = lock_period(db, month)
    existing = {(row.user_id, row.site): row for row in db.query(MonthlyTarget).filter(
        MonthlyTarget.month == month,
        MonthlyTarget.user_id.in_({key[0] for key in seen}),
        MonthlyTarget.site.in_({key[1] for key in seen})).populate_existing().all()}
    events = {}
    if existing:
        for entry in db.query(TargetEvent).filter(TargetEvent.month == month,
                TargetEvent.action == 'import_proposal',
                TargetEvent.target_id.in_([row.id for row in existing.values()])).order_by(TargetEvent.id.desc()).all():
            events.setdefault(entry.target_id, entry.payload)
    results, additions = [], []
    for proposal, source, scope in prepared:
        row = existing.get((proposal.user_id, proposal.site))
        if row:
            previous = events.get(row.id, {})
            same = (row.state == 'submitted' and row.reviewed is None and row.formal is None
                    and row.proposed == proposal.profit and row.measures == proposal.measures.strip()
                    and row.shops == scope['shops'] and row.team == scope['team'] and row.leader == scope['leader']
                    and previous.get('source') == source and previous.get('version') == row.version)
            if not same:
                fail(409, f'{scope["name"]} {proposal.site}已有不同或已审核申报，整批未接收')
            results.append(dict(row=row, imported=False))
        else:
            additions.append((proposal, source, scope))
    
    for proposal, source, scope in additions:
        row = MonthlyTarget(month=month, user_id=proposal.user_id, site=proposal.site,
            name=scope['name'], team=scope['team'], leader=scope['leader'], shops=scope['shops'],
            proposed=proposal.profit, measures=proposal.measures.strip(), state='submitted',
            version=1, updated_at=datetime.now())
        db.add(row)
        db.flush()
        event(db, month, actor, 'import_proposal', row, proposed=str(row.proposed), measures=row.measures,
              source=source, reason=reason.strip(), shops=row.shops, version=row.version)
        results.append(dict(row=row, imported=True))
    if additions:
        period.version += 1
    by_key = {(entry['row'].user_id, entry['row'].site): entry for entry in results}
    return [by_key[(proposal.user_id, proposal.site)] for proposal, _, _ in prepared]


def review_targets(db, user, month, body, visible_ids, roster):
    if body.action == 'return' or not is_admin(user):
        require_reviewer(db, user)
    period = lock_period(db, month)
    if len({item.id for item in body.items}) != len(body.items):
        fail(422, '批次中不能重复选择目标')
    current = {(r['user_id'], r['site']): r for r in roster}
    rows = []
    
    for item in sorted(body.items, key=lambda item: item.id):
        row = db.query(MonthlyTarget).filter_by(id=item.id).populate_existing().with_for_update().one_or_none()
        if not row or row.month != month or row.id not in visible_ids:
            fail(403, '目标不在完整授权范围内')
        if row.version != item.version:
            fail(409, '部分目标已更新，整批未执行，请刷新')
        require_target_unlocked(db, row)
        if body.action == 'return' and row.formal is not None:
            fail(409, '已下发目标请通过重新审核下发调整，不能退回覆盖正式版本')
        if body.action != 'return':
            expected_state = 'reviewed' if body.action == 'publish' else ('submitted', 'reviewed', 'published')
            if row.state not in ((expected_state,) if isinstance(expected_state, str) else expected_state):
                fail(409, '请先提交申报，再保存审核，最后下发')
            scope = current.get((row.user_id, row.site))
            if not scope or scope['shops'] != row.shops:
                fail(409, '店铺或人员归属已变化，请退回核对后重新提交')
            if body.action == 'publish' and money(item.profit) != money(row.reviewed):
                fail(409, '下发值须与已保存的审核值一致，请先保存审核')
        rows.append((row, item))
    positions = {item.id: index for index, item in enumerate(body.items)}
    rows.sort(key=lambda pair: positions[pair[0].id])
    for row, item in rows:
        before = dict(state=row.state, formal=str(row.formal) if row.formal is not None else None,
                      reviewed=str(row.reviewed) if row.reviewed is not None else None, shops=row.shops)
        if body.action == 'return':
            row.state, row.reviewed = 'returned', None
        elif body.action == 'review':
            row.state, row.reviewed = 'reviewed', item.profit
        else:
            row.state, row.formal = 'published', row.reviewed
            row.published_at, row.published_by = datetime.now(), user.id
        row.version += 1
        row.updated_at = datetime.now()
        event(db, month, user, body.action, row, before=before,
              after=dict(state=row.state, formal=str(row.formal) if row.formal is not None else None,
                         reviewed=str(row.reviewed) if row.reviewed is not None else None),
              reason=body.reason, version=row.version,
              **({'confirmation': dict(published_at=row.published_at.isoformat(),
                                      due_at=(row.published_at + timedelta(hours=24)).isoformat())}
                 if body.action == 'publish' else {}))
        if body.action == 'publish':
            from monthly_targets.todo_bridge import sync_confirmation_todo
            db.flush()  
            sync_confirmation_todo(db, row)
    period.version += 1
    return rows


def import_review_values(db, actor, month, body, visible_ids, roster):
    """Receive an external review sheet as the real actor, without publishing."""
    try:
        month_start(month)
        body = ReviewImport.model_validate(body)
    except (ValidationError, TypeError, ValueError):
        fail(422, '月份、审核金额或原表来源无效，请保留有限两位小数和完整来源')
    if not body.reason.strip():
        fail(422, '请填写接收外部审核值的原因')
    settings = db.query(TargetSettings).filter_by(id=1).populate_existing().with_for_update().one_or_none()
    if not is_admin(actor) and (not settings or actor.id not in settings.reviewer_ids):
        fail(403, '仅管理员或已配置审核人可接收外部审核值')
    if not settings or body.reviewer_id not in settings.reviewer_ids:
        fail(422, '原表填写人须为当前配置的审核人')
    if not db.query(User.id).filter(User.id == body.reviewer_id, User.is_active.is_(True)).first():
        fail(422, '原表填写人须为有效在职审核账号')
    if len({item.id for item in body.items}) != len(body.items):
        fail(422, '同批不能重复接收同一目标的审核值')
    current = {}
    for scope in roster:
        key = (scope['user_id'], scope['site'])
        if key in current:
            fail(403, '人员站点范围不唯一，请先核对归属')
        current[key] = scope
    period = lock_period(db, month)
    ids = {item.id for item in body.items}
    stored = {row.id: row for row in db.query(MonthlyTarget).filter(
        MonthlyTarget.month == month, MonthlyTarget.id.in_(ids)).populate_existing().all()}
    imports = {}
    for entry in db.query(TargetEvent).filter(TargetEvent.month == month,
            TargetEvent.action == 'import_review', TargetEvent.target_id.in_(ids)).order_by(TargetEvent.id.desc()).all():
        imports.setdefault(entry.target_id, []).append(entry.payload)
    results, changes = [], []
    for item in body.items:
        row = stored.get(item.id)
        if not row or item.id not in visible_ids:
            fail(403, '审核值不在完整授权目标范围内')
        scope = current.get((row.user_id, row.site))
        if not scope or not all(scope.get(field) for field in ('name', 'team', 'leader', 'shops')):
            fail(403, '审核值不在完整且唯一的当前人员店铺归属范围内')
        if any(getattr(row, field) != scope[field] for field in ('name', 'team', 'leader', 'shops')):
            fail(409, '店铺、团队或负责人已变化，整批未接收，请先核对申报范围')
        if row.formal is not None or row.published_at is not None or row.published_by is not None:
            fail(409, '目标已有下发记录，不能用外部审核表覆盖')
        if row.state not in ('submitted', 'reviewed') or row.proposed is None:
            fail(409, '请先有有效已提交申报，草稿或退回记录不能接收审核值')
        source = item.source.model_dump()
        repeated = [old for old in imports.get(row.id, []) if all(
            old.get('source', {}).get(field) == source[field] for field in ('sha256', 'sheet', 'row'))]
        if repeated:
            old = repeated[0]
            same = (old.get('source') == source and old.get('reviewer_id') == body.reviewer_id and old.get('input_version') == item.version
                and old.get('version') == row.version and row.state == 'reviewed'
                and row.reviewed == item.profit and money(old['profit']) == item.profit)
            if not same:
                fail(409, '此原表已接收后发生修改，旧表不能覆盖，请重新核对版本和来源')
            results.append(dict(row=row, imported=False))
            continue
        if row.version != item.version:
            fail(409, '部分目标版本已变化，整批未接收，请刷新后核对')
        changes.append((row, item, source))
    
    for row, item, source in changes:
        before = dict(state=row.state, reviewed=str(row.reviewed) if row.reviewed is not None else None,
                      version=row.version)
        row.reviewed, row.state = item.profit, 'reviewed'
        row.version += 1
        row.updated_at = datetime.now()
        event(db, month, actor, 'import_review', row, reviewer_id=body.reviewer_id,
            source=source, input_version=item.version, version=row.version, profit=str(item.profit),
            before=before, after=dict(state=row.state, reviewed=str(row.reviewed), version=row.version),
            reason=body.reason.strip())
        results.append(dict(row=row, imported=True))
    if changes:
        period.version += 1
    by_id = {entry['row'].id: entry for entry in results}
    return [by_id[item.id] for item in body.items]
