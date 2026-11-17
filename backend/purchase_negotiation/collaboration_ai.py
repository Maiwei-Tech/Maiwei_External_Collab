"""Explicit single-task DeepSeek request; saves input/version and checked output."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import json
import logging
from uuid import uuid4

from fastapi import HTTPException

from . import collaboration_store as store

logger = logging.getLogger(__name__)


def generate(identity, body, user, db):
    from .collaboration import task_row, public, names, audit
    from .advice import ai, storage
    from .advice.facts import build_items, FACTS_VERSION, RULES_VERSION
    from .advice.strategies import strategies
    from .advice.playbook import build
    from .source import read_lines
    from .associations import links_many

    event_key = f'{user.id}:{body.request_id}:{identity}:ai'
    with store.connect(True) as c:
        t = public(task_row(c, identity, user, db), names(db))
        model = ai.configuration()
        if not model['configured'] or not storage.settings()['ai_enabled']:
            raise HTTPException(503, 'DeepSeek尚未配置或已停用，量价、任务与跟进仍可使用')
        if model['provider'] != 'api.deepseek.com':
            raise HTTPException(503, '议价协作使用DeepSeek，请核对私有连接配置')
        existing = c.execute('SELECT payload FROM events WHERE event_key=?', [event_key]).fetchone()
        if existing:
            result = json.loads(existing['payload'])
            if result['status'] == 'ready':
                return result
            raise HTTPException(409, '该次生成已经受理或失败，请刷新记录确认后再试')
        if t['version'] != body.version:
            raise HTTPException(409, '任务已发生变化，请刷新后再生成')
        if t['status'] in ('unassigned', 'closed'):
            raise HTTPException(409, '请先由本人发起议价；已结束任务保留历史策略，不重复生成')
        recent = c.execute("SELECT created_at FROM events WHERE task_id=? AND action='ai_pending' ORDER BY id DESC LIMIT 1", [identity]).fetchone()
        if recent and datetime.fromisoformat(recent['created_at']) > datetime.fromisoformat(store.now()) - timedelta(seconds=190):
            raise HTTPException(409, '本商品已有AI生成请求，请稍后刷新查看')
        audit(c, identity, user, 'ai_pending', {'status': 'running', 'message': '单品AI生成中', 'task_version': t['version']}, event_key)
    stage = 'source'
    attempts = 0
    try:
        s = t['snapshot']
        rows, watermark = read_lines(datetime.fromisoformat(s['start']).date(), datetime.fromisoformat(s['end']).date(), 'order_time', extended=True)
        from .service import GROUPS
        wid = next(g['wid'] for g in GROUPS if g['key'] == t['group_key'])
        selected = [r for r in rows if r.get('wid') == wid and str(r.get('sku') or '').strip() == t['sku'] and str(r.get('purchase_currency') or '未知币种') == t['currency'] and str(r.get('supplier_id')) == t['supplier_key']]
        linked = links_many([{'sku': t['sku'], 'batches': [{'order_sn': r['order_sn']} for r in selected]}])[0]
        linked = {**linked, 'exceptions': [e for e in linked['exceptions'] if e['kind'] == 'matched']}
        scope = {'group': t['group_key'], 'start': s['start'], 'end': s['end'], 'date_basis': 'order_time'}
        items, _ = build_items(selected, scope, {'purchase_watermark': str(watermark)}, {(t['group_key'], t['sku'], t['currency']): linked})
        if not items:
            raise ai.GenerationError('no_evidence','原选品窗口已无有效采购依据，未调用AI；请检查该商品的历史数据')
        stage = 'facts'
        item = items[0]
        item['base'] = strategies(item)
        item['feedback_at_generation'] = {}
        memo = build(item)
        
        for attempt in range(2):
            stage = 'budget'
            with storage.mutex('budget'):
                day = datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
                budget_path = storage.root() / 'budgets' / f'{day}.json'
                budget = storage.read(budget_path, {'calls': 0})
                if budget['calls'] >= storage.settings()['daily_call_cap']:
                    raise ai.GenerationError('daily_budget','已达到当日模型调用上限，本次不再调用模型；请次日重试或联系管理员调整额度')
                budget['calls'] += 1
                storage.atomic(budget_path, budget)
            stage = 'generation'
            attempts += 1
            try:
                
                
                plan = ai.generate(memo, model, time_limit=65)
                break
            except ai.GenerationError as exc:
                if exc.code != 'validation_failed' or attempt:
                    raise
                memo = {**memo, 'validation_feedback': exc.validation_reason or '模型输出结构或内容校验未通过'}
        result = {'status': 'ready', 'plan': plan, 'model': model['model'], 'generated_at': store.now(), 'attempts': attempts,
                  'basis': {'task_version': t['version'], 'start': s['start'], 'end': s['end'], 'source_watermark': str(watermark), 'facts_version': FACTS_VERSION, 'rules_version': RULES_VERSION, 'prompt_version': model['prompt_version']},
                  'note': '基于选品窗口与当前供方的单品参考；人工目标和沟通记录保留在任务中，未作为模型事实发送。拟议价格不代表报价或成交。'}
        action = 'ai_ready'
    except Exception as exc:
        code = exc.code if isinstance(exc, ai.GenerationError) else 'source_unavailable' if stage == 'source' else 'internal_error'
        message = str(exc) if isinstance(exc, ai.GenerationError) else '采购依据暂时读取失败，未生成建议，请稍后重试' if stage == 'source' else 'AI生成处理异常，请联系管理员检查；量价与跟进记录保留'
        reason = getattr(exc, 'validation_reason', None)
        
        
        logger.warning('negotiation_ai_failed task=%s stage=%s code=%s type=%s reason=%s', identity, stage, code, type(exc).__name__, reason or '-')
        result = {'status': 'failed', 'code': code, 'stage': stage, 'message': message, 'generated_at': store.now(), 'attempts': attempts}
        if reason:
            result['validation_reason'] = reason
        action = 'ai_failed'
    with store.connect(True) as c:
        c.execute('UPDATE events SET action=?,payload=? WHERE event_key=?', [action, json.dumps(result, ensure_ascii=False), event_key])
    
    with store.connect() as c:
        task_row(c, identity, user, db)
    return result
