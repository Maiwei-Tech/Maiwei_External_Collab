"""Freeze already-synchronized ledger inventory; never call Lingxing."""
import copy
import hashlib
import io
import json
import re
from datetime import datetime, timezone

import openpyxl
from fastapi import HTTPException
from sqlalchemy import select

from procurement_clearance import records, retention, service, storage
from procurement_clearance.models import ClearanceLiveItem as Item, ClearanceLiveSync as Sync


def snapshot():
    with records.SessionLocal() as db:
        retention.require_schema(db)
        state = db.execute(select(Sync).where(Sync.id == 1).with_for_update(read=True)).scalar_one_or_none()
        if not state or not state.payload.get('queriedAt'):
            raise HTTPException(409, '台账尚无成功同步的库存，请先同步台账')
        meta = copy.deepcopy(state.payload)
        
        
        items = [(r.warehouse, r.sku, r.inventory) for r in
                 db.query(Item.warehouse, Item.sku, Item.inventory).filter(Item.active.in_([1, 2])).order_by(Item.warehouse, Item.sku)]
    complete = meta.get('databaseSnapshot')
    if complete:
        if (complete.get('schema') != 1 or complete.get('items') != len(items)
                or complete.get('rows') != sum(len(inv.get('sourceRows', [])) for _, _, inv in items)
                or any(inv.get('queriedAt') != meta['queriedAt'] for _, _, inv in items)):
            raise HTTPException(409, '完整库存数据库快照不一致，请重新同步；未使用本地旧数据替代')
        
        for _ in validated_rows(items):
            pass
        for _, _, inv in items:
            for row in inv['sourceRows']:
                for field in [*service.REQUIRED[3:], '在仓库存', '在途库存', '总库存', '120天以上库存']:
                    row[field] = service.number(row.get(field), field)
        meta['sourceNote'] = '每日同步完整库存（共享数据库）'
        return items, meta
    full = meta.get('fullInventorySnapshot')
    if full:
        name = full.get('name', '')
        if not re.fullmatch(r'full-inventory-[0-9a-f-]{36}\.xlsx', name):
            raise HTTPException(409, '完整库存快照路径无效，请重新同步台账')
        try:
            content = (storage.root() / 'inventory-snapshots' / name).read_bytes()
        except OSError:
            raise HTTPException(409, '完整库存快照缺失，请重新同步台账') from None
        if hashlib.sha256(content).hexdigest() != full.get('sha256'):
            raise HTTPException(409, '完整库存快照校验失败，请重新同步台账')
        rows, _, _ = service.read_inventory(content)
        grouped = {}
        for row in rows:
            key = (row['仓库'], row['SKU'])
            inv = grouped.setdefault(key, {'sourceRows': [], 'stock': 0, 'available': 0, 'aged120': 0})
            inv['sourceRows'].append(row)
            for target, source in [('stock', '在仓库存'), ('available', '可用量'), ('aged120', '120天以上库存')]:
                inv[target] += row[source]
        items = [(wh, sku, inv) for (wh, sku), inv in sorted(grouped.items())]
    return items, meta


def marker():
    """Successful source identity, unchanged while a new sync is running/failed."""
    with records.SessionLocal() as db:
        retention.require_schema(db)
        state = db.get(Sync, 1)
        meta = state.payload if state else {}
        return json.dumps([meta.get('queriedAt'), meta.get('fullInventorySnapshot'),
                           meta.get('databaseSnapshot')], sort_keys=True)


def info():
    try:
        items, meta = snapshot()
    except HTTPException as exc:
        return {'ready': False, 'rows': 0, 'queriedAt': '', 'error': str(exc.detail)}
    missing = sum(not inv.get('sourceRows') for _, _, inv in items)
    if not meta.get('fullInventorySnapshot'):
        return {'ready': False, 'rows': len(items), 'queriedAt': meta['queriedAt'],
                'error': '当前台账仅保存了超120天库存，请先同步完整五仓库存快照'}
    warning = snapshot_warning(meta)
    return {'ready': not missing, 'rows': len(items), 'queriedAt': meta['queriedAt'], 'warning': warning,
            'error': f'台账有{missing}条历史记录尚未保存完整库存字段，请先补齐台账' if missing else ''}


def current_meta():
    with records.SessionLocal() as db:
        retention.require_schema(db)
        return db.execute(select(Sync.payload).where(Sync.id == 1)).scalar_one_or_none() or {}


def snapshot_warning(meta):
    warning = ''
    if meta.get('status') == 'failed':
        warning = '最近一次库存同步失败，当前显示上次成功快照；请先刷新完整库存，再创建使用最新库存的清仓批次。'
        if meta.get('nextRetryAt'):
            due = datetime.fromisoformat(meta['nextRetryAt']).astimezone(retention.ZoneInfo('Asia/Shanghai'))
            warning += f'已安排自动重试：{due:%m月%d日 %H:%M}（北京时间，预计5分钟内启动）。'
        elif meta.get('retryExhausted'):
            warning += '本轮3次自动重试已用完，请人工检查；次日仍按计划同步。'
    elif meta.get('status') in {'running', 'processing'}:
        warning = '完整库存正在同步，当前仍显示上次成功快照。'
    else:
        try:
            stamp = datetime.fromisoformat(meta['queriedAt'])
            if stamp.tzinfo is None: stamp = stamp.replace(tzinfo=timezone.utc)
            if (records.now() - stamp).total_seconds() > 36 * 3600:
                warning = '库存快照已超过36小时，请先刷新完整库存，再创建使用最新库存的清仓批次。'
        except (ValueError, TypeError):
            warning = '库存取数时间无效，请重新同步完整库存。'
    return warning


def validated_rows(items):
    """Validate without building a workbook or retaining a second row list."""
    headers = [*service.REQUIRED, '领星店铺ID', 'FNSKU', '平均库龄']
    for warehouse, sku, inv in items:
        rows = inv.get('sourceRows')
        if not rows:
            raise HTTPException(409, '台账历史记录缺少完整库存字段，请先补齐台账')
        for cached, original in [('stock', '在仓库存'), ('available', '可用量'), ('aged120', '120天以上库存')]:
            if sum(service.number(r.get(original), sku + original) for r in rows) != service.number(inv.get(cached), sku + cached):
                raise HTTPException(409, '台账汇总与保存明细不一致，请重新同步台账')
        for row in rows:
            if row['SKU'].casefold() != sku.casefold() or row['仓库'] != warehouse:
                raise HTTPException(409, '台账原始库存归属不一致，请重新同步台账')
            values = {**row, '领星店铺ID': row.get('sellerId', '0'), 'FNSKU': row.get('fnsku', ''),
                      '平均库龄': row.get('averageAge', 0)}
            for h in headers:
                
                if h in service.REQUIRED[3:]: service.number(values.get(h), sku + h)
            yield values


def workbook(items):
    
    for _ in validated_rows(items):
        pass
    headers = [*service.REQUIRED, '领星店铺ID', 'FNSKU', '平均库龄']
    book = openpyxl.Workbook(write_only=True)
    sheet = book.create_sheet('台账库存快照')
    sheet.append(headers)
    for values in validated_rows(items):
        cells = []
        for h in headers:
            cell = openpyxl.cell.WriteOnlyCell(sheet, values.get(h))
            if isinstance(cell.value, str): cell.data_type = 's'
            cells.append(cell)
        sheet.append(cells)
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()


def generate(uid, run_id, month, price_name, prices):
    if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', month):
        raise HTTPException(422, '处理月份格式应为YYYY-MM')
    if prices: service.read_prices(prices)
    items, saved = snapshot()
    if not saved.get('fullInventorySnapshot'):
        raise HTTPException(409, '当前台账仅保存了超120天库存，请先同步完整五仓库存快照')
    if not items: raise HTTPException(409, '台账暂无超120天待处理库存')
    
    with records.SessionLocal() as db:
        plans = {r.id: {"version": r.version, "plan": copy.deepcopy(r.plan)} for r in
                 db.execute(select(Item).order_by(Item.id).with_for_update(read=True)).scalars() if r.active}
    content = workbook(items)
    raw = json.dumps({'queriedAt': saved['queriedAt'], 'items': items}, ensure_ascii=False, default=str).encode('utf-8')
    meta = {'source': 'ledger_snapshot', 'processingMonth': month, 'queriedAt': saved['queriedAt'],
            'startedAt': records.now().isoformat(), 'generatedAt': records.now().isoformat(),
            'rows': sum(len(inv['sourceRows']) for _, _, inv in items),
            'warehouseRows': {wh: sum(len(inv['sourceRows']) for w, _, inv in items if w == wh) for wh in service.WAREHOUSES},
            'rawSha256': hashlib.sha256(raw).hexdigest()}
    records.begin_upload(uid, run_id, month + '台账库存快照.xlsx', price_name, content, prices, {})
    try:
        from procurement_clearance.router import build
        return build(uid, content, prices, {}, run_id, {'liveInventory': meta, 'dailyPlans': plans}, raw, cached_only=True)
    except Exception as exc:
        records.finish(uid, run_id, None, str(exc.detail) if isinstance(exc, HTTPException) else str(exc))
        raise
