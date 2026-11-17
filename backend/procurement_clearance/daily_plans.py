"""Daily stock plans are independent of assignments and frozen approval batches."""
import copy

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from procurement_clearance import owner_risks, ledger_intake, records, retention
from procurement_clearance.models import ClearanceLiveItem as Item
from procurement_clearance.read_metrics import measured_read


def procurement_access(user):
    from portal.router import get_user_visible_menu_keys
    from auth.utils import is_admin
    if is_admin(user):
        return True
    with records.SessionLocal() as db:
        return 'procurement_clearance' in get_user_visible_menu_keys(user, db)


def groups():
    return owner_risks.inventory(0, ledger_intake.marker(), True)


def visible_plan(plan):
    """Quantity holds are internal batch links, not operator navigation grants."""
    result = copy.deepcopy(plan)
    correction = result.get('correction')
    if correction:
        correction.pop('quantityApprovals', None)
        correction.pop('quantityToken', None)
        if correction.get('quantityReleased'):
            correction['quantityReleased'] = {'at': correction['quantityReleased']['at']}
    return result


def export_all(scope='all', target='all'):
    """Current complete snapshot, independent of any purchasing workflow."""
    import io
    import zipfile
    from procurement_clearance import service
    if scope not in {'all', 'aged120'}:
        raise HTTPException(422, '库存下载范围无效')
    if target not in {'all', *service.LABELS}:
        raise HTTPException(422, '库存下载分类无效')
    label = '每日超120天库存' if scope == 'aged120' else '每日完整库存'
    inventory, meta = groups()
    inventory = copy.deepcopy(inventory)
    if not inventory:
        raise HTTPException(409, '尚无完整库存快照，请先完成每日库存同步')
    if target != 'all':
        if target not in inventory:
            raise HTTPException(409, '当前快照缺少该分类库存，请先完成每日库存同步')
        inventory = {target: inventory[target]}
    with records.SessionLocal() as db:
        from procurement_clearance import daily_resources, pricing
        prices, price_sources = daily_resources.price_snapshot(db)
        for key, sheets in inventory.items():
            if key in prices: pricing.apply(sheets, prices, key)
            retention.hydrate(db, sheets, exclude_deleted=True, current_stock=True)
            if scope == 'aged120':
                for sheet, rows in sheets.items():
                    sheets[sheet] = [row for row in rows if service.number(row.get('120天以上库存', 0), '120天以上库存') > 0]
    if target != 'all':
        return service.export_workbook(inventory[target])
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        for key, sheets in inventory.items():
            archive.writestr(service.LABELS[key] + '库存分析（' + label + '）.xlsx', service.export_workbook(sheets))
        archive.writestr('库存取数说明.txt', '库存取数时间：' + str(meta.get('queriedAt') or '未知')
                         + '\n来源：每日完整库存快照；包含当前已保存方案及人工修正，不创建流程或待办。'
                         + '\n下载范围：' + label + ('；仅包含超120天库存数量大于0的明细。' if scope == 'aged120' else '。')
                         + '\n均价来源：' + str({k: {x: v.get(x) for x in ('name', 'uploadedAt', 'version', 'warning')} for k, v in price_sources.items()})
                         + '\n按多平台/亚马逊及产品/子体分别匹配，未匹配仍留空；人工修正优先。\n' + str(meta.get('snapshotWarning') or ''))
    return output.getvalue()


@measured_read
def listing(user, owner_id=None, kind='', q='', page=1, plan_state=''):
    if plan_state not in {'', 'filled', 'unfilled', 'exceptions'}:
        raise HTTPException(422, '方案筛选无效')
    inventory, meta = groups()
    kind = kind or 'aged120'
    data = owner_risks.calculate(inventory, meta, user, owner_id, kind, q, 1, page_size=None)
    with records.SessionLocal() as db:
        retention.require_schema(db)
        ids = [retention.key(r['warehouse'], r['sku']) for r in data['items']]
        saved = {r.id: r for r in db.query(Item).filter(Item.id.in_(ids))} if ids else {}
        for row, identity in zip(data['items'], ids):
            item = saved.get(identity)
            row.update(id=identity, version=item.version if item else 0,
                       plan=visible_plan(item.plan) if item else {}, canEdit=kind == 'aged120' and row['aged120'] > 0)
            if item:
                from procurement_clearance.daily_products import work_context
                row.update(work_context(item))
    from procurement_clearance.plan_options import is_exception
    rows = data['items']
    filled = lambda r: bool(r['plan'].get('text', '').strip())
    exceptional = lambda r: is_exception(r['plan'].get('text'))
    data['planCounts'] = {'all': len(rows), 'filled': sum(filled(r) for r in rows),
                          'unfilled': sum(not filled(r) for r in rows), 'exceptions': sum(exceptional(r) for r in rows)}
    if plan_state:
        rows = [r for r in rows if {'filled': filled(r), 'unfilled': not filled(r), 'exceptions': exceptional(r)}[plan_state]]
    data['total'] = len(rows)
    data['items'] = rows[(page-1)*10:page*10]
    if plan_state:
        from decimal import Decimal
        data['summary'].update(agedProducts=len(rows), agedQuantity=sum(r['aged120'] for r in rows),
            agedMonthly=str(sum((Decimal(r['agedMonthly']) for r in rows), Decimal('0.00'))))
    return data


def save(user, identity, version, text, deadline):
    
    inventory, meta = groups()
    scoped = {file: {sheet: [r for r in rows if retention.key(r['仓库'], r['SKU']) == identity]
                     for sheet, rows in sheets.items()} for file, sheets in inventory.items()}
    visible = owner_risks.calculate(scoped, meta, user)
    if not visible['items']:
        raise HTTPException(404, '商品不在当前库存或无处理权限，请刷新')
    row = visible['items'][0]
    if row['aged120'] <= 0:
        raise HTTPException(409, '仅超120天库存可维护清仓方案；临期库存仅作告警，请刷新')
    try:
        with records.SessionLocal() as db:
            retention.require_schema(db)
            item = db.execute(select(Item).where(Item.id == identity).with_for_update()).scalar_one_or_none()
            if item is not None and (not item.active or item.inventory.get('aged120', 0) <= 0):
                raise HTTPException(409, '领星已更新，该商品已不在超120天库存中，请刷新')
            if item is None:
                if version != 0:
                    raise HTTPException(409, '方案已更新，请刷新')
                item = Item(id=identity, warehouse=row['warehouse'], sku=row['sku'], active=1,
                            inventory={'sku': row['sku'], 'warehouse': row['warehouse'], 'aged120': row['aged120'], 'isChild': row['isChild'],
                                       'name': row['name'], 'stock': row['stock'], 'totalStock': row['totalStock']},
                            plan={}, version=0, fee={}, updated_at=records.now())
                db.add(item)
            if item.version != version:
                raise HTTPException(409, '其他使用者已修改该方案，请刷新后核对')
            retention.revise(db, item, user.id, text, deadline, '日常库存工作台')
            db.commit()
            result = retention.output(item)
            result['plan'] = visible_plan(result['plan'])
        from procurement_clearance import plan_sync
        result['batchSync'] = plan_sync.sync(identity, user.id)
        return result
    except IntegrityError:
        raise HTTPException(409, '其他使用者已保存该商品，请刷新后核对') from None
