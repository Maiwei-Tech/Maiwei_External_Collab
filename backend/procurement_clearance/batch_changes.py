"""Read-only comparison of an existing batch against current daily information."""
from fastapi import HTTPException
from procurement_clearance import records, retention, daily_products, plan_sync
from procurement_clearance.models import ClearanceConversion as Conversion, ClearanceReview as Review, ClearanceLiveItem as Item


def compare(uid, rid, page=1):
    
    records.reader_owner(uid, rid)
    with records.SessionLocal() as db:
        run = db.get(Conversion, rid)
        if not run: raise HTTPException(404, '批次不存在')
        retention.require_schema(db)
        grouped = {}
        for review in db.query(Review).filter_by(conversion_id=rid):
            for rows in review.payload.get('sheets', {}).values():
                for row in rows:
                    identity=retention.key(row.get('仓库',''), row['SKU'])
                    target=grouped.setdefault(identity, {'id':identity,'sku':row['SKU'],'name':row.get('品名',''),
                        'warehouse':row.get('仓库',''),'stock':0,'aged120':0,'plans':[]})
                    target['stock'] += float(retention.service.number(row.get('在仓库存',0),'在仓库存'))
                    target['aged120'] += float(retention.service.number(row.get('120天以上库存',0),'120天以上库存'))
                    plan=str(row.get('运营方案') or '')
                    if plan not in target['plans']: target['plans'].append(plan)
        items = {r.id:r for r in db.query(Item).filter(Item.id.in_(list(grouped))).all()} if grouped else {}
        changed=[]
        unavailable=0
        for identity,row in grouped.items():
            item=items.get(identity)
            if not item:
                unavailable += 1
                continue
            current=daily_products.effective_inventory(item)
            stock=current.get('stock',0) if item.active else 0
            aged=current.get('aged120',0) if item.active else 0
            text=item.plan.get('text','')
            if stock != row['stock'] or aged != row['aged120'] or row['plans'] != [text] or item.plan.get('deleted'):
                changed.append({**row,'currentStock':stock,'currentAged120':aged,'currentPlan':text,
                    'sourceAt':item.inventory.get('queriedAt'),'excluded':bool(item.plan.get('deleted')),
                    'quantityCorrectionActive':daily_products.work_context(item)['quantityCorrectionActive']})
        changed.sort(key=lambda r:(r['warehouse'],r['sku']))
        return {'total':len(changed),'unavailable':unavailable,'items':changed[(page-1)*20:page*20],
            'locked':plan_sync.approval_locked(run), 'snapshotAt':run.summary.get('liveInventory',{}).get('queriedAt'),
            'priceSources':run.summary.get('priceFiles',{})}
