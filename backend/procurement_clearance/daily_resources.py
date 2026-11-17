"""Shared prices: original uploads and indexes in DB, no local cache dependency."""
import copy
import hashlib
import uuid
from decimal import Decimal
from fastapi import HTTPException
from sqlalchemy import inspect, select
from procurement_clearance import records, scoped_prices, storage
from procurement_clearance.models import ClearanceDailyResource as Resource


def installed(db):
    return inspect(db.connection()).has_table(Resource.__tablename__)


def require_schema(db):
    if not installed(db): raise HTTPException(503, '日常文件更新与提醒尚未启用，请联系管理员完成服务更新；原库存与流程仍可使用')


def public(row):
    return {k: v for k, v in row.payload.items() if k != 'prices'}


def legacy_source(db, scope):
    """Read the latest existing scoped upload without changing its batch or approval."""
    from procurement_clearance.models import ClearanceConversion
    found = []
    for row in db.query(ClearanceConversion.id, ClearanceConversion.user_id, ClearanceConversion.summary):
        summary = row.summary or {}
        entries = [summary.get('priceFiles', {}).get(scope)] + [i for i in summary.get('priceSourceHistory', []) if i.get('scope') == scope]
        for info in entries:
            if info and not info.get('batchOnly') and not info.get('inheritedFromDaily'):
                found.append((info.get('uploadedAt', ''), row.id, row.user_id, info))
    if not found: return None
    _, rid, uid, info = max(found, key=lambda item: item[0])
    from pathlib import Path
    path = storage.directory(uid, rid) / Path(info.get('path', '')).name
    meta = {k: info.get(k) for k in ('name', 'uploadedAt', 'sha256', 'sheets')}
    meta.update(scope=scope, version='', sourceBatch=rid, uploadedBy=uid, legacySource=True, downloadAvailable=path.is_file())
    return meta, path


def current_source(db, scope):
    row = db.query(Resource.payload).filter_by(id='price:' + scope).first() if installed(db) else None
    if row and row.payload.get('version'): return public(row)
    legacy = legacy_source(db, scope)
    return legacy[0] if legacy else {}


def status():
    with records.SessionLocal() as db:
        if not installed(db):
            return {'sources': {scope: current_source(db, scope) for scope in scoped_prices.SCOPES}, 'reminders': [], 'setupRequired': True}
        return {'sources': {scope: current_source(db, scope) for scope in scoped_prices.SCOPES},
                'reminders': [{'id': r.id.removeprefix('reminder:'), 'at': r.payload['createdAt'], 'recipients': [{k: v for k, v in recipient.items() if k in {'name', 'rows', 'status', 'note', 'portalStatus', 'portalSentAt'}} for recipient in r.payload['recipients'].values()]}
                    for r in db.query(Resource).filter_by(kind='daily_reminder').order_by(Resource.created_at.desc()).limit(5)]}


def upload(uid, scope, name, content, expected_version=None):
    prices, stats = scoped_prices.read(content, scope)
    
    base = 'multi' if scope == 'multi' else 'amazon'
    compact = {key: {sku: str(value) for sku, value in prices[key].items()} for key in (base, base + '_child')}
    with records.SessionLocal() as db:
        require_schema(db)
        row = db.execute(select(Resource).where(Resource.id == 'price:' + scope).with_for_update()).scalar_one_or_none()
        if row is None: raise HTTPException(503, '日常均价初始化未完成，请执行迁移155')
        if expected_version is not None and row.payload.get('version', '') != expected_version:
            raise HTTPException(409, '均价文件已被其他采购更新，请刷新后再上传')
        now = records.now()
        if row.content:
            db.add(Resource(id='price-history:' + row.payload['version'], kind='price_history', payload=copy.deepcopy(row.payload),
                content=row.content, created_at=row.created_at, updated_at=row.updated_at))
        row.payload = {'scope': scope, 'version': str(uuid.uuid4()), 'name': name.replace('\\', '/').split('/')[-1][:255],
            'sha256': hashlib.sha256(content).hexdigest(), 'uploadedAt': now.isoformat(), 'uploadedBy': uid,
            'sheets': stats, 'prices': compact}
        row.kind, row.content, row.updated_at = 'price', content, now
        result = public(row)
        db.commit()
        return result


def download(scope):
    if scope not in scoped_prices.SCOPES: raise HTTPException(422, '均价来源无效')
    with records.SessionLocal() as db:
        row = db.get(Resource, 'price:' + scope) if installed(db) else None
        if not row or not row.content:
            legacy = legacy_source(db, scope)
            if not legacy: raise HTTPException(404, '尚未上传该来源均价文件')
            meta, path = legacy
            if not path.is_file(): raise HTTPException(409, '历史原文件缺失，请重新上传该来源均价文件')
            content = path.read_bytes()
            if hashlib.sha256(content).hexdigest() != meta['sha256']: raise HTTPException(409, '历史文件校验失败，请重新上传')
            return content, meta['name']
        if hashlib.sha256(row.content).hexdigest() != row.payload['sha256']: raise HTTPException(409, '文件校验失败')
        return row.content, row.payload['name']


def price_snapshot(db):
    prices, sources = {}, {}
    for scope, aliases in scoped_prices.SCOPES.items():
        row = db.query(Resource.payload).filter_by(id='price:' + scope).first() if installed(db) else None
        if not row or not row.payload.get('prices'):
            legacy = legacy_source(db, scope)
            if legacy and not legacy[1].is_file():
                sources[scope] = {**legacy[0], 'warning': '历史原文件缺失，请重新上传，未匹配价格保持空白'}
            if legacy and legacy[1].is_file():
                meta, path = legacy
                content = path.read_bytes()
                if hashlib.sha256(content).hexdigest() != meta['sha256']:
                    raise HTTPException(409, '历史均价文件校验失败，请重新上传')
                parsed, _ = scoped_prices.read(content, scope)
                prices.update(parsed)
                sources[scope] = meta
            continue
        sources[scope] = public(row)
        base = 'multi' if scope == 'multi' else 'amazon'
        for key in aliases:
            for suffix in ('', '_child'):
                prices[key + suffix] = {sku: Decimal(value) for sku, value in row.payload['prices'][base + suffix].items()}
    return prices, sources


def batch_defaults():
    """Capture daily originals and matching indexes for one new conversion only."""
    prices, sources, files = {}, {}, {}
    with records.SessionLocal() as db:
        if not installed(db): return b'', {}, {}
        heads = {r.id: r for r in db.execute(select(Resource).where(Resource.id.in_(['price:multi', 'price:amazon']))
                  .order_by(Resource.id).with_for_update(read=True)).scalars()}
        for scope in ('multi', 'amazon'):
            row = heads.get('price:' + scope)
            if row and row.payload.get('version'):
                meta, content = public(row), row.content
            else:
                legacy = legacy_source(db, scope)
                if not legacy or not legacy[1].is_file(): continue
                meta, content = legacy[0], legacy[1].read_bytes()
            if not content or hashlib.sha256(content).hexdigest() != meta['sha256']:
                raise HTTPException(409, '日常均价原件校验失败，请重新上传后再建流程')
            parsed, _ = scoped_prices.read(content, scope)
            prices.update(parsed)
            path = 'prices-' + str(uuid.uuid4()) + '.xlsx'
            sources[scope] = {**meta, 'path': path, 'inheritedFromDaily': True,
                              'sourceVersion': meta.get('version', ''), 'inheritedAt': records.now().isoformat()}
            files[path] = content
    if not prices: return b'', {}, {}
    content = scoped_prices.export(prices)
    index_path = 'prices-' + str(uuid.uuid4()) + '.xlsx'
    files[index_path] = content
    return content, {'priceScopesRequired': True, 'priceFiles': sources, 'priceFile': {
        'name': '日常分仓均价索引.xlsx', 'path': index_path, 'sha256': hashlib.sha256(content).hexdigest(),
        'uploadedAt': records.now().isoformat(), 'inheritedFromDaily': True}}, files
