"""Read-only period boundaries for the embedded monthly assessment."""
import calendar
import json
from datetime import date, timedelta

from fastapi import HTTPException


def assessment_period(start: str | None, end: str | None, today: date):
    if start is None and end is None:
        return None
    try:
        first, last = date.fromisoformat(start or ''), date.fromisoformat(end or '')
    except ValueError:
        raise HTTPException(422, '请选择有效的考核起止日期')
    if first > last or (first.year, first.month) != (last.year, last.month):
        raise HTTPException(422, '月度考核请选择同一个自然月，不支持跨月范围')
    yesterday = today - timedelta(days=1)
    if first > yesterday:
        raise HTTPException(422, '所选月份尚无完整日数据')
    cutoff = min(last, yesterday)
    return {
        'month': first.strftime('%Y-%m'),
        'start': first.replace(day=1),
        'cutoff': cutoff,
        'historical': first.strftime('%Y-%m') < today.strftime('%Y-%m'),
        'review': cutoff < yesterday or first.month != today.month or first.year != today.year,
    }


def historical_absolute(absolute, frozen, sids, as_of, month):
    """Never substitute today's target or live operating metrics for a frozen month."""
    result = dict(absolute)
    for key in ('current_target', 'current_target_upper', 'current_target_cultivate'):
        result[key] = None
    result.update(site_assessments=[], target_shops=[], target_status='待核',
                  target_reason='缺少当月已定稿考核快照', verdict='待核')
    if not frozen or not frozen.get('finalized') or frozen.get('target_status') != 'ready':
        return result
    try:
        shops = json.loads(frozen.get('shop_targets_json') or '[]')
    except (ValueError, TypeError):
        return result
    if not isinstance(shops, list) or not shops or any(not isinstance(s, dict) for s in shops):
        return result
    if {str(s.get('sid')) for s in shops} != set(map(str, sids)):
        result['target_reason'] = '历史快照店铺与当前授权考核范围不一致，待核'
        return result
    result['target_shops'] = shops
    if len({s.get('site') for s in shops}) != 1:
        result['target_reason'] = '跨站点历史考核需分站核实，不作合并达标判断'
        return result
    result.update(current_target=frozen.get('target_low'),
                  current_target_upper=frozen.get('target_head'),
                  current_target_cultivate=frozen.get('target_cultivate'),
                  target_status='ready', target_reason=None)
    year, mon = map(int, month.split('-'))
    complete = as_of == date(year, mon, calendar.monthrange(year, mon)[1])
    if result['mtd'] is not None and result['current_target'] is not None and complete:
        result['verdict'] = '达标' if result['mtd'] >= result['current_target'] else '未达标'
    else:
        result['verdict'] = '月内累计，未结算'
    return result
