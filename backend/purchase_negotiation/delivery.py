"""Explicit pre-release checks, never imported by Web startup or Scheduler.

The installed non-root preparation service owns this private data operation.
Model discovery checks credentials without generating text or spending a call.
"""
from datetime import datetime
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

import httpx


def verify_ai():
    from .advice import ai, storage
    base, key, model = ai.connection()
    configuration = ai.configuration()
    if (not configuration['configured'] or configuration['provider'] != 'api.deepseek.com'
            or not storage.settings()['ai_enabled']):
        raise RuntimeError('单品DeepSeek未配置或已停用，拒绝发布不完整的议价工作台')
    try:
        with httpx.Client(timeout=15, follow_redirects=False) as client:
            response = client.get(base + '/models', headers={'Authorization': 'Bearer ' + key})
            response.raise_for_status()
            models = response.json().get('data', [])
        if not isinstance(models, list) or not any(isinstance(row, dict) and row.get('id') == model for row in models):
            raise ValueError('model unavailable')
    except Exception:
        
        raise RuntimeError('DeepSeek连接或模型校验未通过，请检查服务器私有配置；未调用付费生成') from None
    return {'provider': configuration['provider'], 'model': model, 'authenticated': True,
            'generation_tested': False, 'mode': 'on_demand'}


def initialize_readers():
    
    import database
    if database.engine is None:
        from config import config
        from db_url import build_main_db_url
        database.init_db(build_main_db_url(config['database'], charset=False))


def prepare_scripts():
    from . import collaboration_store, negotiation_scripts as scripts
    target = scripts.path()
    public = Path(__file__).resolve().parents[1] / 'static'
    if target == collaboration_store.path() or target.is_relative_to(public.resolve()):
        raise RuntimeError('话术数据库须独立保存于静态公开目录之外')
    if target.is_file():
        with sqlite3.connect(target.as_uri() + '?mode=ro', uri=True) as current:
            if current.execute('PRAGMA user_version').fetchone()[0] != 1:
                raise RuntimeError('已有话术库版本不兼容，原文件保留')
            if current.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise RuntimeError('已有话术库完整性检查失败，原文件保留')
    scripts.initialize()
    with scripts.connect() as connection:
        connection.execute('SELECT COUNT(*) FROM scripts').fetchone()
    return {'schema': 1, 'persistent': True}


def prepare(ai_status):
    from fba_inbound.datadir import disk_ready
    if os.getenv('PORTAL_PROCESS_ROLE') != 'data-preparation' or not disk_ready():
        raise RuntimeError('议价数据准备只允许在挂载就绪的独立准备服务中执行')
    initialize_readers()
    from . import collaboration_store as store, service, plans, profiles, quote_reference, images, sales
    from .schemas import ReportQuery
    from procurement_clearance import native_plans
    sales_source = sales.verify_source()
    target = store.path()
    public = Path(__file__).resolve().parents[1] / 'static'
    if target.is_relative_to(public.resolve()):
        raise RuntimeError('议价协作数据库必须位于静态公开目录之外')
    
    
    if target.is_file():
        with sqlite3.connect(target.as_uri() + '?mode=ro', uri=True) as current:
            version = current.execute('PRAGMA user_version').fetchone()[0]
            if version not in (1, 2):
                raise RuntimeError('已有议价协作库版本不受支持，原文件保留')
            if current.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise RuntimeError('已有议价协作库未通过完整性检查，原文件保留')
            if version == 1:
                directory = target.parent / 'backups'
                directory.mkdir(mode=0o700, exist_ok=True)
                backup = directory / ('tasks-v1-' + datetime.now().strftime('%Y%m%d%H%M%S') + '-' + uuid4().hex + '.sqlite')
                with sqlite3.connect(backup) as destination:
                    current.backup(destination)
                backup.chmod(0o600)
    store.initialize()
    target.chmod(0o600)
    with store.connect() as connection:
        connection.execute('SELECT COUNT(*) FROM tasks').fetchone()
        connection.execute('SELECT COUNT(*) FROM events').fetchone()
    script_store = prepare_scripts()
    data = service.report(ReportQuery(group='all', scope='top', view='products'), paginate=False)
    selected = [group for group in data['groups'] if group['items']]
    if not selected or not data.get('source_watermark'):
        raise RuntimeError('四仓采购源或同步水位不可用，拒绝发布空数据工作台')
    _, owner_meta = native_plans.latest()
    if owner_meta.get('status') != 'succeeded' or owner_meta.get('historyComplete') is not True:
        raise RuntimeError('负责人匹配所需完整计划依据未就绪')
    plan_states = {}
    for group in selected:
        item = group['items'][0]
        result = plans.report([item['sku']], group['key'], window='all')
        plan_states[group['key']] = result['synced_at']
    enriched = profiles.with_profiles(data)
    if any(item.get('product_profile', {}).get('status') != 'ready'
           for group in enriched['groups'] for item in group['items']):
        raise RuntimeError('商品档案读取未通过，拒绝发布不完整的议价工作台')
    images.product_images([group['items'][0]['sku'] for group in selected])
    quote_reference.read_products([group['items'][0]['sku'] for group in selected])
    return {'schema': 2, 'persistent': True, 'warehouse_counts': {g['key']: len(g['items']) for g in data['groups']},
            'plans': plan_states, 'owner_history_complete': True, 'ai': ai_status,
            'scripts': script_store, 'sales': sales_source}
