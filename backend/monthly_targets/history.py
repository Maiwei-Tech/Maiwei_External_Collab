"""Audited historical spreadsheet results, distinct from published targets."""
from decimal import Decimal
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, StrictBool, ValidationError

from auth.utils import is_admin
from monthly_targets.domain import month_start
from monthly_targets.models import TargetEvent
from monthly_targets.service import fail, lock_period, require_reviewer


class HistoricalSource(BaseModel):
    model_config = ConfigDict(extra='forbid')
    file: str = Field(min_length=1, max_length=500)
    sheet: str = Field(min_length=1, max_length=100)
    row: int = Field(ge=1)
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')


class HistoricalRewardParts(BaseModel):
    model_config = ConfigDict(extra='forbid')
    attainment: Decimal = Field(ge=0, le=100000000, max_digits=18, decimal_places=2, allow_inf_nan=False)
    ranking: Decimal = Field(ge=0, le=100000000, max_digits=18, decimal_places=2, allow_inf_nan=False)


class HistoricalResult(BaseModel):
    model_config = ConfigDict(extra='forbid')
    user_id: int = Field(gt=0)
    site: str = Field(pattern=r'^(UK|AU|DE|FR)$')
    target: Decimal = Field(ge=-100000000, le=100000000, max_digits=18, decimal_places=2, allow_inf_nan=False)
    reported_actual: Decimal = Field(ge=-100000000, le=100000000, max_digits=18, decimal_places=2, allow_inf_nan=False)
    reported_excess: Decimal = Field(ge=-100000000, le=100000000, max_digits=18, decimal_places=2, allow_inf_nan=False)
    reported_met: StrictBool
    reported_note: str = Field(default='', max_length=500)
    reported_reward: Decimal | None = Field(default=None, ge=0, le=100000000,
        max_digits=18, decimal_places=2, allow_inf_nan=False)
    reported_rank: int | None = Field(default=None, strict=True, gt=0)
    reported_reward_parts: HistoricalRewardParts | None = None
    source: HistoricalSource


class HistoricalBatch(BaseModel):
    items: list[HistoricalResult] = Field(min_length=1, max_length=200)
    reason: str = Field(min_length=1, max_length=1000)


def historical_results(db, month):
    """Internal payload map. Scope is checked before any value is returned."""
    result = {}
    entries = db.query(TargetEvent).filter_by(month=month, action='historical_result', target_id=None)
    for entry in entries.order_by(TargetEvent.id.desc()).all():
        payload = entry.payload
        result.setdefault((payload['user_id'], payload['site']), payload)
    return result


def receive_historical_results(db, actor, month, items, roster, reason):
    """Caller commits once; no proposal, formal goal or settlement is created."""
    try:
        month_start(month)
    except (TypeError, ValueError):
        fail(422, '请选择有效历史月份')
    if not is_admin(actor):
        require_reviewer(db, actor)
    if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 1000:
        fail(422, '请填写历史原表接收原因（最多1000字）')
    if not 1 <= len(items) <= 200:
        fail(422, '每批接收1至200条历史原表记录')
    scopes = {}
    for scope in roster:
        key = (scope['user_id'], scope['site'])
        if key in scopes:
            fail(403, '人员站点范围不唯一，请先核对归属')
        scopes[key] = scope
    prepared, seen = [], set()
    for raw in items:
        try:
            item = HistoricalResult.model_validate(raw if isinstance(raw, dict) else raw.model_dump())
        except ValidationError:
            fail(422, '历史金额及奖励构成须为有限两位小数，名次须为正整数，保留原表达成及完整来源')
        source = item.source.model_dump()
        if not source['file'].strip() or any(c in source['file'] for c in ('/', '\\', ':')):
            fail(422, '历史来源只能保存文件名，不能包含本机路径')
        key = (item.user_id, item.site)
        if key in seen:
            fail(422, '同批不能重复接收同一人员站点的历史原表')
        seen.add(key)
        scope = scopes.get(key)
        if not scope or not all(scope.get(field) for field in ('name', 'team', 'leader', 'shops')):
            fail(403, '历史原表不在完整且唯一的人员店铺授权范围内')
        payload = dict(user_id=item.user_id, site=item.site, shops=scope['shops'],
                       target=str(item.target), reported_actual=str(item.reported_actual),
                       reported_excess=str(item.reported_excess), reported_met=item.reported_met,
                       reported_note=item.reported_note,
                       source=source)
        if item.reported_reward is not None:
            payload['reported_reward'] = str(item.reported_reward)
        if item.reported_rank is not None:
            payload['reported_rank'] = item.reported_rank
        if item.reported_reward_parts is not None:
            payload['reported_reward_parts'] = {key: str(value) for key, value in item.reported_reward_parts.model_dump().items()}
        prepared.append((key, payload))
    period = lock_period(db, month)
    existing = historical_results(db, month)
    additions = []
    optional_fields = ('reported_reward', 'reported_rank', 'reported_reward_parts')
    for key, payload in prepared:
        old = existing.get(key)
        if old is not None:
            old = {k: v for k, v in old.items() if k != 'reason'}
            old_core = {k: v for k, v in old.items() if k not in optional_fields}
            
            for field in ('target', 'reported_actual', 'reported_excess'):
                old_core[field] = str(Decimal(old_core[field]).normalize())
            comparable = {**{key: value for key, value in payload.items() if key not in optional_fields},
                          **{field: str(Decimal(payload[field]).normalize())
                                      for field in ('target', 'reported_actual', 'reported_excess')}}
            if old_core != comparable:
                fail(409, '已有不同的历史原表或店铺范围，整批未接收')
            changed = False
            for field in optional_fields:
                previous, value = old.get(field), payload.get(field)
                if value is None:
                    if previous is not None:
                        payload[field] = previous
                elif previous is None:
                    changed = True
                else:
                    if field == 'reported_reward_parts':
                        equal = all(Decimal(previous[part]) == Decimal(value[part]) for part in ('attainment', 'ranking'))
                    elif field == 'reported_reward':
                        equal = Decimal(previous) == Decimal(value)
                    else:
                        equal = previous == value
                    if not equal:
                        fail(409, '历史奖励金额、名次或构成已有不同记录，整批未接收，不覆盖原记录')
            if not changed:
                continue
        parts = payload.get('reported_reward_parts')
        if parts is not None:
            total = payload.get('reported_reward')
            if total is None or sum(Decimal(parts[part]) for part in ('attainment', 'ranking')) != Decimal(total):
                fail(422, '历史达成奖与排名奖合计须等于已确认历史奖励')
            if Decimal(parts['ranking']) > 0 and payload.get('reported_rank') is None:
                fail(422, '历史排名奖为正数时须提供原表站点名次')
        
        additions.append(payload)
    for payload in additions:
        db.add(TargetEvent(month=month, actor_id=actor.id, target_id=None,
            action='historical_result', payload={**payload, 'reason': reason.strip()}, created_at=datetime.now()))
    if additions:
        period.version += 1
    return dict(imported=len(additions), unchanged=len(prepared)-len(additions))


def _signature(shops):
    return sorted((str(shop['sid']), str(shop.get('name') or '')) for shop in shops)


def historical_comparison(shops, actual, historical):
    """Expose original-file facts only for the exact authorized profit scope."""
    if not historical:
        return None
    if _signature(historical['shops']) != _signature(shops):
        return dict(scope_matches=False,
            reason='历史原表留存店铺与本次利润范围不同，未展示原表金额或计算达成，请核对范围。')
    original = {key: float(Decimal(historical[key])) for key in ('target', 'reported_actual', 'reported_excess')}
    value = actual['actual']
    ready = value is not None and actual['complete']
    return dict(**original, reported_met=historical['reported_met'],
        reported_note=historical.get('reported_note', ''),
        reported_reward=float(Decimal(historical['reported_reward'])) if historical.get('reported_reward') is not None else None,
        reported_rank=historical.get('reported_rank'),
        reported_reward_parts={key: float(Decimal(value)) for key, value in historical['reported_reward_parts'].items()}
            if historical.get('reported_reward_parts') is not None else None,
        source=historical['source'], scope_matches=True,
        bi_difference=round(value-original['reported_actual'], 2) if ready else None,
        bi_rate=value/original['target'] if ready and original['target'] > 0 else None,
        bi_excess=round(value-original['target'], 2) if ready else None,
        bi_met=value >= original['target'] if ready else None)


def last_month_view(month, shops, formal, actual, historical=None):
    """Formal comparison and original-file evidence remain separate values."""
    target = formal['formal'] if formal else None
    value = actual['actual']
    comparable = target is not None and value is not None and actual['complete']
    result = dict(month=month, target_kind='正式下发' if target is not None else '无可核对的正式下发目标',
        target=target, actual=value, as_of=actual['as_of'], complete=actual['complete'],
        rate=value / target if comparable and target > 0 else None,
        excess=round(value-target, 2) if comparable else None,
        result=('达成' if value >= target else '未达成') if comparable else '待核对',
        historical_comparison=historical_comparison(shops, actual, historical))
    return result
