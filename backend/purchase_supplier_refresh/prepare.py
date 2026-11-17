"""Independent business data preparation. Never imported by Web lifespan.

python -m purchase_supplier_refresh.prepare
python -m purchase_supplier_refresh.prepare --export-seed /private/staging/seed

The optional seed is a separately transported private artifact, never Git data.
Without it, the first catalog is built from the native ERP and synced databases.
"""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

from fastapi import HTTPException
from fba_inbound.datadir import data_root, disk_ready
from supplier_catalog import store
from . import service, state
from .locking import FileLock


TABLES = ('suppliers', 'products', 'purchase_records', 'quotes', 'exceptions',
          'product_networks', 'management_cases', 'supplier_products')


def inspect(path):
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)) as connection:
        if connection.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('初始快照完整性校验失败')
        for table in TABLES:
            connection.execute('SELECT 1 FROM ' + table + ' LIMIT 1').fetchall()
        counts = {table: connection.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]
                  for table in ('suppliers', 'products', 'purchase_records')}
        metadata = {k: json.loads(v) for k, v in connection.execute('SELECT key,value FROM metadata')}
    if not all(counts.values()) or metadata.get('field_contract_version') != 'lingxing-purchase-v2':
        raise ValueError('初始快照为空或字段口径不兼容')
    return {'counts': counts, 'generated_at': metadata.get('generated_at'),
            'source_watermark': metadata.get('source_watermark')}


def copy_database(source, destination):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = destination.with_name(destination.name + '.' + uuid4().hex + '.tmp')
    try:
        with closing(sqlite3.connect(Path(source).resolve().as_uri() + '?mode=ro', uri=True)) as src:
            with closing(sqlite3.connect(temp)) as dst:
                src.backup(dst)
        os.chmod(temp, 0o600)
        inspect(temp)
        with temp.open('r+b') as handle:
            os.fsync(handle.fileno())
        os.replace(temp, destination)
    finally:
        temp.unlink(missing_ok=True)


def sha256(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for part in iter(lambda: handle.read(1024 * 1024), b''):
            result.update(part)
    return result.hexdigest()


def export_seed(directory):
    if not disk_ready():
        raise HTTPException(503, '文件数据盘未就绪')
    metadata = inspect(store.db_path())
    directory = Path(directory).resolve()
    
    directory.mkdir(parents=True, exist_ok=False, mode=0o700)
    destination = directory / 'catalog.sqlite'
    copy_database(store.db_path(), destination)
    manifest = {**metadata, 'sha256': sha256(destination), 'format': 1}
    from purchase_negotiation.advice.storage import atomic
    atomic(directory / 'manifest.json', manifest)
    return manifest


def import_seed(directory):
    directory = Path(directory)
    manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
    source = directory / 'catalog.sqlite'
    if manifest.get('format') != 1 or sha256(source) != manifest.get('sha256'):
        raise ValueError('初始快照哈希或版本不匹配，未导入')
    metadata = inspect(source)
    if metadata['counts'] != manifest.get('counts'):
        raise ValueError('初始快照数量与清单不一致，未导入')
    with FileLock(state.root() / 'supplier_catalog.kernel-lock'):
        if service.has_data('supplier_catalog'):
            return {'status': 'skipped', 'message': '已有有效分类库，不覆盖'}
        lock = store.acquire()
        try:
            copy_database(source, store.db_path())
            store.state({'status': 'ready', 'message': '已载入经校验的持久化分类快照',
                         'finished_at': metadata['generated_at']})
        finally:
            store.release_lock(lock)
    return {'status': 'success', **metadata}


def verify_display_reads():
    """Exercise the same read services used by the pages, without ERP or AI.

    File existence/integrity alone cannot prove the code can render its stored
    schema. An unreadable view fails this data task, not the website release.
    """
    from fastapi.encoders import jsonable_encoder
    from supplier_catalog.service import report as catalog_report
    from supplier_catalog.management_read import report as management_report
    from purchase_negotiation.advice import service as advice

    catalog = catalog_report({}, page=1, page_size=10)
    management = management_report(page=1, page_size=10)
    selected = advice.runs()['default_run']
    if not catalog['total'] or not catalog['items'] or not selected:
        raise RuntimeError('页面默认读取没有有效结果，本次数据准备未通过')
    
    
    json.dumps(jsonable_encoder(catalog), allow_nan=False)
    json.dumps(jsonable_encoder(management), allow_nan=False)
    counts = {}
    for group in ('jingpu', 'puhuo', 'australia', 'shein'):
        result = advice.report(selected['id'], size=10, group=group)
        if result['total'] != result['group_counts'][group] or (result['total'] and not result['items']):
            raise RuntimeError('议价页面数量与可读取明细不一致，本次数据准备未通过')
        json.dumps(jsonable_encoder(result), allow_nan=False)
        counts[group] = result['total']
    if sum(counts.values()) != selected['count']:
        raise RuntimeError('四仓可读方案与批次总量不一致，本次数据准备未通过')
    return {'supplier_count': catalog['total'], 'management_readable': True,
            'default_run_id': selected['id'], 'warehouse_counts': counts}


def ensure_ai(base_run_id=None):
    """Prepare validated model output independently, using the normal budget.

    Reuse frozen facts and successful caches; never make an unbudgeted health
    request or publish a base-only batch as proof that AI works.
    """
    from purchase_negotiation.advice import ai, storage, service as advice
    from purchase_negotiation.advice.facts import FACTS_VERSION, RULES_VERSION, digest
    settings = storage.settings()
    model = {**ai.configuration(), 'enabled': settings['ai_enabled'],
             'facts_version': FACTS_VERSION, 'rules_version': RULES_VERSION}
    if (not model['configured'] or model['provider'] != 'api.deepseek.com'
            or not settings['ai_enabled'] or settings['ai_limit'] < 1):
        raise RuntimeError('DeepSeek连接或AI生成设置未就绪，拒绝以基础策略代替完整AI验收')
    base = storage.manifest(base_run_id) if base_run_id else service.usable_advice()
    if base is None:
        raise RuntimeError('AI生成缺少有效采购事实')
    bundle = storage.bundle(base['id'])
    if bundle.get('versions') != {'facts': FACTS_VERSION, 'rules': RULES_VERSION}:
        result = service.build_advice('release-current-facts', initial=True, publish=False)
        base = storage.manifest(result['run_id'])
        bundle = storage.bundle(base['id'])
    expected = min(settings['ai_limit'], len(bundle['items']))

    def readable(run):
        if run['model'] != model or run.get('ai_done', 0) < expected:
            return False
        plans = [advice.item_view(run, item) for item in bundle['items']]
        return sum(bool(item.get('ai_plan', {}).get('negotiation'))
                   for item in plans if item.get('ai_plan')) >= expected

    if readable(base):
        return {'run_id': base['id'], 'ai_done': base['ai_done'], 'reused': True}
    identity = 'auto:release-ai:' + digest({'facts': [i['fingerprint'] for i in bundle['items']],
                                          'generated_at': bundle['generated_at'],
                                          'model': model, 'limit': settings['ai_limit']})
    request = {**base['request'], 'ai_limit': settings['ai_limit']}
    run, new = storage.create(request, {'id': None, 'name': '采购AI发布准备'}, model, identity)
    if new:
        token, _ = storage.claim(run['id'])
        storage.save_bundle(run['id'], token, bundle)
        storage.checkpoint(run['id'], token, count=len(bundle['items']),
                           source=bundle['source'], status='queued', lease_until=0)
    advice.execute(run['id'])
    completed = storage.manifest(run['id'])
    if not readable(completed):
        
        raise RuntimeError('AI结果尚未全部通过依据校验或预算受限，保留旧方案，本次数据准备未通过；可在正常预算内重试')
    with storage.mutex(run['id']):
        latest = storage.manifest(run['id'])
        latest['auto_publication'] = 'ready'
        storage.atomic(storage.run_dir(run['id']) / 'manifest.json', latest)
    return {'run_id': run['id'], 'ai_done': completed['ai_done'], 'reused': False}


def prepare(seed_directory=None, *, require_ai=False, include_collaboration=None):
    
    
    
    
    state.root()  
    if include_collaboration is None:
        include_collaboration = os.getenv('PORTAL_PROCESS_ROLE') == 'data-preparation'
    ai_status = None
    if include_collaboration:
        from purchase_negotiation import delivery
        ai_status = delivery.verify_ai()
        
        
        require_ai = False
    directory = Path(seed_directory) if seed_directory else data_root('data/purchase_supplier_seed')
    result = {'release_mode': 'on_demand' if include_collaboration else 'ai' if require_ai else 'base'}
    if not service.has_data('supplier_catalog') and directory.exists():
        result['seed'] = import_seed(directory)
    result['supplier_catalog'] = service.refresh('supplier_catalog', initial=True)
    if require_ai and service.usable_advice() is None:
        
        
        result['purchase_negotiation'] = service.build_advice('release-base', initial=True, publish=False)
    else:
        result['purchase_negotiation'] = service.refresh('purchase_negotiation', initial=True)
    
    if not service.has_data('supplier_catalog') or (not require_ai and not service.has_data('purchase_negotiation')):
        raise RuntimeError('采购或供应商初始数据未就绪，本次数据准备未通过')
    if require_ai:
        result['ai_readiness'] = ensure_ai(result['purchase_negotiation'].get('run_id'))
    else:
        result['ai_readiness'] = {'status': 'disabled', 'verified': False,
                                  'message': '仅验收基础数据，未进行AI验收'}
    result['display_readiness'] = verify_display_reads()
    if include_collaboration:
        result['collaboration_readiness'] = delivery.prepare(ai_status)
        result['ai_readiness'] = {**ai_status, 'verified': True,
                                  'message': '单品模型连接已验收，未调用批量或付费生成'}
    if require_ai and result['display_readiness']['default_run_id'] != result['ai_readiness']['run_id']:
        raise RuntimeError('首页没有选择已验证的AI方案，本次数据准备未通过')
    if require_ai:
        from purchase_negotiation.advice import storage
        from .policy import local_now, slots
        with FileLock(state.root() / 'purchase_negotiation.kernel-lock'):
            previous = state.load('purchase_negotiation')
            identity = result['ai_readiness']['run_id']
            if previous.get('result', {}).get('run_id') != identity:
                run = storage.manifest(identity)
                due, _ = slots('purchase_negotiation', local_now())
                state.save('purchase_negotiation', {**previous, 'status': 'ready',
                           'last_success_at': local_now().isoformat(),
                           'success_slot': due.isoformat(), 'retry_after': None,
                           'message': '持久化采购数据与详细AI方案已就绪',
                           'result': {'run_id': identity, 'count': run['count'], 'ai_done': run['ai_done'],
                                      'source_watermark': run.get('source', {}).get('purchase_watermark')}})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--export-seed')
    parser.add_argument('--seed-directory')
    parser.add_argument('--require-ai', action='store_true')
    args = parser.parse_args()
    result = export_seed(args.export_seed) if args.export_seed else prepare(args.seed_directory, require_ai=args.require_ai)
    print(json.dumps(result, ensure_ascii=False, default=str))


if __name__ == '__main__':
    main()
