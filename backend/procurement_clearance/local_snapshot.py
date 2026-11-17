"""Explicit development-only, read-only inventory artifact. Never alters shared sync state."""
import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from procurement_clearance import storage, service


def fetch():
    """Explicit CLI operation; read five warehouses and publish only a complete local artifact."""
    from procurement_clearance import live_inventory, retention
    content, _, meta = live_inventory.fetch_snapshot(retention.today().strftime('%Y-%m'))
    rows, _, raw_count = service.read_inventory(content)
    if raw_count != meta['rows'] or set(meta['warehouseRows']) != set(service.WAREHOUSES):
        raise service.ConversionError('完整库存快照校验失败，未发布本地快照')
    folder = storage.root() / 'inventory-snapshots'
    folder.mkdir(parents=True, exist_ok=True)
    name = 'full-inventory-' + str(uuid.uuid4()) + '.xlsx'
    (folder / name).write_bytes(content)
    meta.update(schema=1, localOnly=True, parsedRows=len(rows),
                fullInventorySnapshot=dict(name=name, sha256=hashlib.sha256(content).hexdigest()))
    manifest = folder / 'local-readonly-latest.json'
    temporary = folder / ('local-readonly-' + str(uuid.uuid4()) + '.tmp')
    temporary.write_text(json.dumps(meta, ensure_ascii=False), encoding='utf-8')
    os.replace(temporary, manifest)
    return dict(rows=raw_count, positiveRows=len(rows), queriedAt=meta['queriedAt'], manifest=str(manifest))


def marker():
    if os.environ.get('CLEARANCE_LOCAL_INVENTORY') != '1':
        return ''
    path = storage.root() / 'inventory-snapshots' / 'local-readonly-latest.json'
    if not path.is_file():
        return ''
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read():
    if not marker():
        return None
    folder = storage.root() / 'inventory-snapshots'
    try:
        meta = json.loads((folder / 'local-readonly-latest.json').read_text(encoding='utf-8'))
        saved = meta['fullInventorySnapshot']
        if meta.get('schema') != 1 or meta.get('localOnly') is not True or meta.get('source') != 'lingxing_live':
            raise ValueError('source')
        if not re.fullmatch(r'full-inventory-[0-9a-f-]{36}\.xlsx', saved['name']):
            raise ValueError('path')
        content = (folder / saved['name']).read_bytes()
        if hashlib.sha256(content).hexdigest() != saved['sha256']:
            raise ValueError('sha256')
        queried = datetime.fromisoformat(meta['queriedAt'])
        if queried.tzinfo is None:
            raise ValueError('timestamp')
        rows, _, raw_count = service.read_inventory(content)
        if len(rows) != meta['parsedRows'] or set(meta['warehouseRows']) != set(service.WAREHOUSES):
            raise ValueError('incomplete')
        if sum(meta['warehouseRows'].values()) != meta['rows'] or raw_count != meta['rows']:
            raise ValueError('warehouse counts')
        meta['sourceNote'] = '本地领星完整库存快照'
        meta['snapshotWarning'] = ('本地完整快照已超过36小时，请重新获取真实库存后再作处理判断'
                                   if (datetime.now(timezone.utc)-queried).total_seconds() > 36*3600 else '')
        return rows, meta
    except (OSError, ValueError, KeyError, TypeError, service.ConversionError):
        raise HTTPException(409, '本地完整库存快照缺失或校验失败，请重新获取；未使用其他文件替代') from None


if __name__ == '__main__':
    import logging
    from config import config
    from db_url import build_main_db_url
    from model_registry import register_portal_models
    import database
    register_portal_models()
    database.init_db(build_main_db_url(config['database'], charset=False))
    logging.basicConfig(level=logging.INFO)
    print(json.dumps(fetch(), ensure_ascii=False))
