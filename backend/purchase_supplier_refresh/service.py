"""Idempotent scheduled refresh; previous successful versions stay readable."""
from datetime import datetime, timedelta
import json
import logging
import os
from uuid import uuid4

from . import state
from .locking import Busy, FileLock
from .policy import CN, DAILY_TIMES, KINDS, WINDOW_END, in_refresh_window, local_now, next_attempt, slots

logger = logging.getLogger(__name__)
RETRY_DELAY = timedelta(hours=1)


def catalog_metadata():
    from supplier_catalog.store import read_db
    with read_db() as connection:
        if connection.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise RuntimeError('供应商数据库完整性检查未通过')
        metadata = {k: json.loads(v) for k, v in connection.execute('SELECT key,value FROM metadata')}
        if any(not connection.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]
               for table in ('suppliers', 'products', 'purchase_records')):
            raise RuntimeError('供应商或关键关联数据为空')
        
        for table in ('products', 'purchase_records', 'quotes', 'exceptions', 'product_networks', 'management_cases'):
            connection.execute('SELECT 1 FROM ' + table + ' LIMIT 1').fetchall()
        return metadata


def usable_advice():
    from purchase_negotiation.advice import storage
    from purchase_negotiation.service import period
    from purchase_negotiation.schemas import ReportQuery
    start, end = period(ReportQuery())
    for run in storage.list_runs():
        request = run['request']
        if (run['status'] in ('ready', 'partial') and run.get('count', 0) > 0
                and run.get('auto_publication') in (None, 'ready')
                and request.get('candidate_scope') == 'top' and request.get('group') == 'all'
                and not any(request.get(k) for k in ('keyword', 'sku', 'currency'))
                and request.get('date_basis') == 'order_time'
                and request.get('start') == str(start) and request.get('end') == str(end)):
            bundle = storage.bundle(run['id'])
            if bundle and bundle.get('items') and bundle.get('source', {}).get('purchase_watermark'):
                return run
    return None


def has_data(kind):
    if kind == 'supplier_catalog':
        try:
            return bool(catalog_metadata())
        except Exception:
            return False
    return usable_advice() is not None


def build_catalog():
    from supplier_catalog import store
    metadata = store.rebuild(require_data=True)
    catalog_metadata()
    return {'count': metadata['supplier_count'], 'source_watermark': str(metadata.get('source_watermark') or ''),
            'generated_at': str(metadata['generated_at'])}


def build_advice(slot, *, initial=False, publish=True, data_only=False):
    from purchase_negotiation.advice import ai, storage, service
    from purchase_negotiation.advice.schemas import RunRequest
    from purchase_negotiation.service import period
    from purchase_negotiation.schemas import ReportQuery
    from purchase_negotiation.advice.facts import FACTS_VERSION, RULES_VERSION

    start, end = period(ReportQuery())
    settings = storage.settings()
    model = {**ai.configuration(), 'enabled': settings['ai_enabled'],
             'rules_version': RULES_VERSION, 'facts_version': FACTS_VERSION}
    if not initial and not data_only and model['enabled'] and settings['ai_limit'] > 0 and not model['configured']:
        raise RuntimeError('AI连接未配置，保留上一成功方案并等待重试')
    
    limit = 0 if initial or data_only or not model['configured'] or not model['enabled'] else settings['ai_limit']
    request = RunRequest(start=start, end=end, group='all', ai_limit=limit)
    mode = 'daily-data' if data_only else 'base' if initial else 'scheduled'
    identity = f'auto:{slot}:{start}:{end}:{mode}:{FACTS_VERSION}:{RULES_VERSION}:{ai.PROMPT_VERSION}'
    run, _ = storage.create(request.model_dump(mode='json'), {'id': None, 'name': '采购议价自动更新'}, model, identity)
    if run.get('auto_publication') == 'rejected':
        run, _ = storage.create(request.model_dump(mode='json'), {'id': None, 'name': '采购议价自动重试'}, model, identity + ':retry:' + uuid4().hex)
    service.execute(run['id'])
    run = storage.manifest(run['id'])
    bundle = storage.bundle(run['id'])
    valid = (run['status'] in ('ready', 'partial') and bundle and bundle.get('items')
             and bundle.get('source', {}).get('purchase_watermark')
             and (limit == 0 or run['ai_done'] >= min(limit, len(bundle['items']))))
    with storage.mutex(run['id']):
        latest = storage.manifest(run['id'])
        
        
        if latest['status'] in ('ready', 'partial', 'error'):
            latest['auto_publication'] = ('ready' if publish else 'pending') if valid else 'rejected'
            if not valid:
                latest.update(status='error', message='自动更新未通过数据就绪检查，保留上一成功方案')
            storage.atomic(storage.run_dir(run['id']) / 'manifest.json', latest)
    if not valid:
        raise RuntimeError('采购方案未生成有效结果，保留上次成功版本')
    return {'run_id': run['id'], 'count': run['count'], 'ai_done': run['ai_done'],
            'ai_failed': run['ai_failed'], 'ai_configured': model['configured'],
            'source_watermark': bundle['source'].get('purchase_watermark')}


def refresh_negotiation_sources(now=None):
    """Refresh catalog references and reuse clearance's daily owner evidence.

    PO/plan mirrors and productList are read by the regular query path. Their
    shared, faster upstream schedules must not be reduced to once a day here.
    """
    
    
    now = (now or local_now()).astimezone(CN)
    refresh('supplier_catalog', now=now)
    catalog_due, _ = slots('supplier_catalog', now)
    if (state.load('supplier_catalog').get('success_slot') or '') < catalog_due.isoformat():
        raise RuntimeError('供应商参考数据仍在更新或等待重试，保留上次成功数据')
    from procurement_clearance import native_plans
    _, metadata = native_plans.latest()
    if metadata.get('status') != 'succeeded' or metadata.get('historyComplete') is not True:
        raise RuntimeError('完整采购计划依据未更新，保留上次成功数据')
    return {key: metadata.get(key) for key in ('queriedAt', 'historyComplete', 'sourceRows')}


def refresh(kind, *, initial=False, now=None):
    if kind not in KINDS:
        raise ValueError('unknown refresh kind')
    now = (now or local_now()).astimezone(CN)
    due, _ = slots(kind, now)
    if not initial and not in_refresh_window(kind, now):
        hour, minute = DAILY_TIMES[kind]
        return {'status': 'skipped', 'message': f'等待夜间{hour:02}:{minute:02}至{WINDOW_END[0]:02}:{WINDOW_END[1]:02}更新窗口；已有数据继续可用'}
    try:
        lock = FileLock(state.root() / (kind + '.kernel-lock'))
    except Busy:
        return {'status': 'skipped', 'message': '另一个更新任务正在执行'}
    with lock:
        previous = state.load(kind)
        valid = has_data(kind)
        if initial and valid:
            return {'status': 'skipped', 'message': '已有持久化有效数据，无需首次初始化'}
        if valid and (previous.get('success_slot') or '') >= due.isoformat() and not initial:
            return {'status': 'skipped', 'message': '本期数据已更新'}
        retry = previous.get('retry_after')
        if not initial and retry and datetime.fromisoformat(retry) > now:
            return {'status': 'skipped', 'message': '上次更新失败，等待自动重试；旧数据继续可用'}
        running = {**previous, 'status': 'running', 'attempted_at': now.isoformat(),
                   'attempt_slot': due.isoformat(), 'retry_after': next_attempt(kind, now + RETRY_DELAY).isoformat(),
                   'message': '后台更新中，继续使用上次成功数据'}
        state.save(kind, running)
        try:
            if kind == 'supplier_catalog':
                result = build_catalog()
            else:
                sources = refresh_negotiation_sources(now=now) if not initial else {}
                result = build_advice(due.isoformat(), initial=initial, data_only=not initial)
                if sources:
                    result['owner_evidence'] = sources
            finished = local_now().isoformat()
            state.save(kind, {**running, 'status': 'ready', 'last_success_at': finished,
                             'success_slot': previous.get('success_slot') if initial and kind == 'purchase_negotiation' else due.isoformat(), 'retry_after': None,
                             'message': '首次基础数据已就绪，AI参考由使用者按需生成' if initial and kind == 'purchase_negotiation' else '后台数据更新完成',
                             'result': result})
            return {'status': 'success', 'message': '持久化数据更新完成', **result}
        except Exception:
            logger.exception('purchase supplier refresh failed: %s', kind)
            try:
                state.save(kind, {**running, 'status': 'error',
                                 'message': '更新失败，将自动重试；上次成功数据保留'})
            except Exception:
                logger.exception('refresh failure state could not be persisted: %s', kind)
            raise


def run_catalog_job():
    if os.getenv('PORTAL_PROCESS_ROLE') != 'scheduler':
        return {'status': 'skipped', 'message': '仅独立调度进程执行'}
    return refresh('supplier_catalog')


def run_advice_job():
    if os.getenv('PORTAL_PROCESS_ROLE') != 'scheduler':
        return {'status': 'skipped', 'message': '仅独立调度进程执行'}
    return refresh('purchase_negotiation')


def register_scheduled_jobs(*, startup=False, quiet=False):
    if os.getenv('PORTAL_PROCESS_ROLE') != 'scheduler':
        return
    from scheduler import get_scheduler
    from scheduler_admin.registry import get_job_definition, JOB_ID_SUPPLIER_CATALOG_REFRESH, JOB_ID_PURCHASE_NEGOTIATION_REFRESH
    from scheduler_admin.service import register_managed_job
    scheduler = get_scheduler()
    if scheduler is not None:
        for identity, function in ((JOB_ID_SUPPLIER_CATALOG_REFRESH, run_catalog_job),
                                   (JOB_ID_PURCHASE_NEGOTIATION_REFRESH, run_advice_job)):
            register_managed_job(scheduler, get_job_definition(identity), function, startup=False, quiet=quiet)
