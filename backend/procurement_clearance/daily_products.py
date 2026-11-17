"""Shared purchasing corrections and exception queue, on the versioned live item.

ERP inventory is immutable here. Corrections live in plan JSON and every write
is archived in clearance_plan_revisions in the same transaction.
"""
import copy
import uuid
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from auth.models import User
from procurement_clearance import records, retention, service
from procurement_clearance.models import ClearanceLiveItem as Item, ClearancePlanRevision as Revision

QUANTITIES = ["可用量", "可用锁定量", "待到货量", "期望待到货量", *service.AGES]
FIELDS = {"品名", "组别", "单价", "ownerIds", "isChild", *QUANTITIES}
TOTALS = {"available": "可用量", "locked": "可用锁定量", "stock": "在仓库存",
          "pendingArrival": "待到货量", "expectedArrival": "期望待到货量",
          "transit": "在途库存", "totalStock": "总库存", "aged120": "120天以上库存"}


def bind_review(uid, run_id, file_key, version, row_id):
    """Link an uploaded row to shared edits without adding it to ERP stock totals."""
    from procurement_clearance import workflow, plan_sync
    from procurement_clearance.models import ClearanceConversion as Conversion
    with records.SessionLocal() as db:
        run = db.execute(select(Conversion).where(Conversion.id == run_id).with_for_update()).scalar_one_or_none()
        if not run or run.user_id != uid:
            raise HTTPException(404, "批次不存在或无编辑权限")
        if plan_sync.approval_locked(run):
            raise HTTPException(409, "已发起审批的版本不能修改")
        review = workflow.lock(db, uid, run_id, file_key, version)
        payload = copy.deepcopy(review.payload)
        rows = [r for values in payload['sheets'].values() for r in values]
        target = next((r for r in rows if r['rowId'] == row_id), None)
        if not target:
            raise HTTPException(404, "明细不存在")
        identity = retention.key(target.get('仓库', ''), target['SKU'])
        matches = [r for r in rows if retention.key(r.get('仓库', ''), r['SKU']) == identity]
        item = db.execute(select(Item).where(Item.id == identity).with_for_update()).scalar_one_or_none()
        if item is None:
            inv = {en: float(sum(service.number(r.get(cn, 0), cn) for r in matches)) for en, cn in TOTALS.items()}
            inv.update(name=target.get('品名', ''), group=target.get('组别', ''), isChild=bool(target.get('isChild')),
                       ages={k: float(sum(service.number(r.get(k, 0), k) for r in matches)) for k in service.AGES},
                       sourceRows=copy.deepcopy(matches), sourceBatch=run_id)
            item = Item(id=identity, warehouse=target.get('仓库', ''), sku=target['SKU'], inventory=inv,
                        active=0, plan={}, fee={}, version=0, updated_at=records.now())
            db.add(item)
            db.flush()
            
            if str(target.get('运营方案') or '').strip():
                retention.revise(db, item, uid, target['运营方案'], target.get('extensionDeadline', ''), '批次商品关联')
        for entry in matches:
            entry.update(ledgerId=identity, ledgerVersion=item.version)
        workflow.audit(payload, uid, '关联共享商品编辑：' + target['SKU'])
        review.payload = payload
        review.version += 1
        review.updated_at = records.now()
        db.commit()
        return {'id': identity}


def derive(row):
    row["在仓库存"] = row.get("可用量", 0) + row.get("可用锁定量", 0)
    row["在途库存"] = row.get("待到货量", 0) + row.get("期望待到货量", 0)
    row["总库存"] = row["在仓库存"] + row["在途库存"]
    row["120天以上库存"] = sum(row.get(k, 0) for k in service.AGES[-3:])
    
    for amount, qty in [("在仓金额", "在仓库存"), ("在途金额", "在途库存"), ("总金额", "总库存"), ("120天以上库存金额总", "120天以上库存")]:
        row[amount] = service.money(Decimal(str(row[qty])) * Decimal(str(row["单价"]))) if row.get("单价") is not None else None


def patches(db):
    if not retention.installed(db):
        return {}
    return plan_patches({r.id: {'plan': r.plan} for r in db.query(Item.id, Item.plan)})


def plan_patches(saved):
    return {identity: {**value['plan'].get('correction', {}), 'deleted': bool(value['plan'].get('deleted'))}
            for identity, value in saved.items() if value.get('plan', {}).get('correction', {}).get('fields') or value.get('plan', {}).get('deleted')}


def remove(uid, identity, version):
    """Remove the daily management row, retaining source inventory and frozen workflows."""
    with records.SessionLocal() as db:
        item = db.execute(select(Item).where(Item.id == identity).with_for_update()).scalar_one_or_none()
        if not item or item.plan.get('deleted'): raise HTTPException(404, '记录已删除或不存在')
        if item.version != version: raise HTTPException(409, '记录已被更新，请刷新后再删除')
        item.version += 1
        item.plan = {**copy.deepcopy(item.plan), 'deleted': {'by': uid, 'at': records.now().isoformat()}}
        item.updated_at = records.now()
        db.add(Revision(item_id=identity, version=item.version, payload={'plan': copy.deepcopy(item.plan),
            'origin': '删除日常商品记录', 'userId': uid}, created_at=records.now()))
        db.commit()
    return {'deleted': True, 'id': identity}


def current_patches():
    with records.SessionLocal() as db:
        return patches(db)


def apply_sheets(sheets, saved, *, current_stock=False):
    """Return request-owned effective rows; never mutate the shared read cache.

An edited SKU is a clearly marked warehouse/SKU aggregate. It does not pretend
to retain an ERP shop/FNSKU allocation after manual aggregate quantities change.
"""
    source_aged = {}
    if current_stock:
        for rows in sheets.values():
            for row in rows:
                identity = retention.key(row.get('仓库', ''), row['SKU'])
                source_aged[identity] = source_aged.get(identity, 0) + service.number(row.get('120天以上库存', 0), '120天以上库存')
    result = {}
    for sheet, rows in sheets.items():
        output, grouped = [], {}
        for original in rows:
            identity = retention.key(original.get("仓库", ""), original["SKU"])
            correction = saved.get(identity)
            if correction and correction.get('deleted'): continue
            if not correction:
                output.append(original)
                continue
            if identity not in grouped:
                row = copy.deepcopy(original)
                grouped[identity] = row
                for field in QUANTITIES + ["在仓库存", "在途库存", "总库存", "120天以上库存"]:
                    row[field] = 0
                output.append(row)
            for field in QUANTITIES + ["在仓库存", "在途库存", "总库存", "120天以上库存"]:
                grouped[identity][field] += service.number(original.get(field, 0), field)
        for identity, row in grouped.items():
            correction = saved[identity]
            fields = correction["fields"]
            for key, value in list(row.items()):
                if isinstance(value, Decimal):
                    row[key] = int(value) if value == value.to_integral_value() else float(value)
            if 'beforeProductCorrection' not in row:
                row['beforeProductCorrection'] = copy.deepcopy(row)
                row['beforeProductCorrectionSheet'] = sheet
            row.update({k: v for k, v in fields.items() if k != "ownerIds"})
            if "ownerIds" in fields:
                row.update(resolvedOwners=correction["ownerNames"], assignedOwnerIds=fields["ownerIds"],
                           ownerRoutingVersion="manual_correction_v1", ownerRoutingError="",
                           ownerRoutingBasis="运营确认转交" if correction.get('origin') == 'operator_owner_transfer' else "采购人工修正")
            row.update(manualCorrection=True, correctionVersion=correction["version"],
                       correctionNote=correction["note"], sellerId="", fnsku="")
            if "单价" in fields or any(k in fields for k in QUANTITIES):
                derive(row)
            service.round_row_money(row, json_values=True)
        result[sheet] = output
    for sheet in list(result):
        for row in list(result[sheet]):
            correction = saved.get(retention.key(row.get('仓库', ''), row['SKU']), {})
            if 'isChild' not in correction.get('fields', {}):
                continue
            prefix = '希音' if sheet.startswith('希音') else '多多' if sheet.startswith('多多') else ''
            target = prefix + ('子体' if row['isChild'] else '库存分析')
            if target != sheet and target in result:
                result[sheet].remove(row)
                result[target].append(row)
    if current_stock:
        
        
        for rows in result.values():
            for row in rows:
                identity = retention.key(row.get('仓库', ''), row['SKU'])
                if source_aged.get(identity, 0) <= 0 and row.get('120天以上库存', 0) > 0:
                    for age in service.AGES[-3:]:
                        row[age] = 0
                    derive(row)
                    service.round_row_money(row, json_values=True)
    return result


def effective_inventory(item):
    inv = copy.deepcopy(item.inventory)
    prices = {r.get("单价") for r in inv.get("sourceRows", [])}
    inv.setdefault("price", next(iter(prices)) if len(prices) == 1 else None)
    correction = (item.plan or {}).get("correction")
    if not correction or not correction.get('fields'):
        return inv
    fields = correction["fields"]
    
    original = inv.get("sourceRows") or [{"SKU": item.sku, "仓库": item.warehouse,
        "品名": inv.get("name", ""), **{cn: inv.get(en, 0) for en, cn in TOTALS.items()}, **inv.get("ages", {})}]
    rows = apply_sheets({"rows": original}, {item.id: correction})["rows"]
    for en, cn in TOTALS.items():
        inv[en] = float(sum(service.number(r.get(cn, 0), cn) for r in rows))
    inv.update(ages={k: float(sum(service.number(r.get(k, 0), k) for r in rows)) for k in service.AGES},
               sourceRows=rows, manualCorrection=True, correction=correction)
    if "单价" in fields: inv["price"] = fields["单价"]
    if "品名" in fields: inv["name"] = fields["品名"]
    if "组别" in fields: inv["group"] = fields["组别"]
    if "isChild" in fields: inv["isChild"] = fields["isChild"]
    if "ownerIds" in fields:
        inv.update(resolvedOwners=correction["ownerNames"], assignedOwnerIds=fields["ownerIds"],
                   displayCreator="、".join(correction["ownerNames"]), ownerRoutingVersion="manual_correction_v1")
    if any(k in fields for k in QUANTITIES):
        inv["batchCosts"] = {"status": "needs_review", "amount": None, "notes": ["人工库存修正后，领星批次累计费用不能直接对应修正数量；请核对原始依据"]}
    return inv


def validate_fields(db, fields):
    if set(fields) - FIELDS:
        raise HTTPException(422, "包含不可编辑字段；SKU与仓库标识不能改写")
    clean = copy.deepcopy(fields)
    for key in QUANTITIES:
        if key in clean:
            value = clean[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not Decimal(str(value)).is_finite() or not 0 <= value <= 10**12:
                raise HTTPException(422, f"{key}必须是非负有限数量")
    for key in ("品名", "组别"):
        if key in clean:
            if not isinstance(clean[key], str) or not clean[key].strip() or len(clean[key]) > 255:
                raise HTTPException(422, f"请填写有效的{key}")
            clean[key] = clean[key].strip()
    if "isChild" in clean and not isinstance(clean["isChild"], bool):
        raise HTTPException(422, "商品类型无效")
    if "单价" in clean and clean["单价"] is not None:
        value = clean["单价"]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not Decimal(str(value)).is_finite() or not 0 <= value <= 10**12:
            raise HTTPException(422, "单价必须是0至一万亿元之间的有限金额，或留空待核对")
        clean["单价"] = float(service.money(value))
    names = []
    if "ownerIds" in clean:
        ids = clean["ownerIds"]
        if not isinstance(ids, list) or not ids or len(ids) > 30 or any(type(i) is not int for i in ids) or len(set(ids)) != len(ids):
            raise HTTPException(422, "请选择有效的负责人")
        for uid in ids:
            user = db.get(User, uid)
            if not user or not user.is_active:
                raise HTTPException(422, "负责人账号不存在或已停用")
            names.append(user.full_name or user.username)
    return clean, names


def edit(uid, identity, version, fields, note, *, clear=False, complete_exception=False):
    if not note.strip():
        raise HTTPException(422, "请填写修改原因")
    with records.SessionLocal() as db:
        item = db.execute(select(Item).where(Item.id == identity).with_for_update()).scalar_one_or_none()
        if not item or item.plan.get('deleted'): raise HTTPException(404, "商品不存在或已删除")
        if item.version != version: raise HTTPException(409, "商品已被其他人更新，请刷新后再修改")
        clean, names = validate_fields(db, fields)
        plan = copy.deepcopy(item.plan)
        previous_plan = copy.deepcopy(plan)
        if complete_exception:
            from procurement_clearance.plan_options import is_exception
            if clear or not is_exception(plan.get('text')):
                raise HTTPException(409, '当前不是异常方案，请刷新后重试')
        old = plan.get("correction", {})
        merged = {**old.get("fields", {}), **clean}
        item.version += 1
        if clear:
            plan.pop("correction", None)
        else:
            plan["correction"] = {**old, "fields": merged, "ownerNames": names if "ownerIds" in clean else old.get("ownerNames", []),
                "version": item.version, "userId": uid, "note": note.strip(), "updatedAt": records.now().isoformat()}
            if any(q in old.get('fields', {}) for q in QUANTITIES) and not old.get('quantityToken'):
                plan['correction']['quantityToken'] = str(old.get('version'))
            if any(q in clean for q in QUANTITIES):
                plan['correction'].update(quantityToken=str(uuid.uuid4()), quantityApprovals={})
                plan['correction'].pop('quantityReleased', None)
        plan['reviewedInventory'] = inventory_basis(item.inventory)
        if complete_exception:
            
            
            plan['exception'] = {**plan.get('exception', {}),
                'reason': plan.get('exception', {}).get('reason') or plan.get('reason', ''),
                'status': 'resolved', 'resolvedBy': uid, 'resolvedAt': records.now().isoformat(),
                'resolution': note.strip()}
            for key in ('reason', 'shopName', 'shipMonth', 'suggestedOwner'):
                plan.pop(key, None)
            plan.update(text='', kind='', deadline='', userId=uid, status='draft',
                        origin='编辑商品信息并完成异常处理', updatedAt=records.now().isoformat())
        item.plan = plan
        item.updated_at = records.now()
        inv = effective_inventory(item)
        item.fee = retention.forecast(inv["aged120"], inv["isChild"], item.plan)
        db.add(Revision(item_id=identity, version=item.version, payload={"plan": copy.deepcopy(plan), "fee": item.fee,
            "action": "clear_correction" if clear else "correct_product", "userId": uid, "note": note.strip(),
            "exceptionCompleted": complete_exception, "previousPlan": previous_plan,
            "rawInventory": copy.deepcopy(item.inventory)}, created_at=records.now()))
        db.commit()
        result = retention.output(item)
        result['exceptionCompleted'] = complete_exception
    
    from procurement_clearance import plan_sync
    result["batchSync"] = plan_sync.sync(identity, uid)
    return result


def inventory_basis(inventory):
    return {k: inventory.get(k) for k in ('stock', 'totalStock', 'aged120', 'queriedAt')}


def work_context(item):
    raw, plan = item.inventory, item.plan
    basis = plan.get('reviewedInventory')
    change = raw.get('sourceChange', {})
    changed = bool(basis and any(raw.get(k) != basis.get(k) for k in ('stock', 'totalStock', 'aged120')))
    correction = plan.get('correction', {})
    has_quantity = any(q in correction.get('fields', {}) for q in QUANTITIES)
    return {'workState': 'changed' if changed else 'new' if change.get('newAged') and not basis else '',
            'sourceChange': change, 'reviewedInventory': basis,
            'quantityCorrectionActive': has_quantity,
            'quantityReleased': {'at': correction['quantityReleased']['at']} if correction.get('quantityReleased') else None,
            'rawQuantities': inventory_basis(raw)}


def excluded(page=1):
    with records.SessionLocal() as db:
        retention.require_schema(db)
        query = db.query(Item).filter(Item.plan['deleted'].as_string().is_not(None)).order_by(Item.warehouse, Item.sku)
        return {'total': query.count(), 'items': [retention.output(r) for r in query.offset((page-1)*20).limit(20)]}


def restore(uid, identity, version):
    with records.SessionLocal() as db:
        item = db.execute(select(Item).where(Item.id == identity).with_for_update()).scalar_one_or_none()
        if not item or not item.plan.get('deleted'):
            raise HTTPException(404, '记录未删除或不存在')
        if item.version != version:
            raise HTTPException(409, '记录已变化，请刷新后再恢复')
        plan = copy.deepcopy(item.plan)
        previous = plan.pop('deleted')
        item.plan = plan
        item.version += 1
        item.updated_at = records.now()
        db.add(Revision(item_id=identity, version=item.version, payload={'plan': copy.deepcopy(plan),
            'origin': '恢复已删除日常商品', 'userId': uid, 'previousDeletion': previous}, created_at=records.now()))
        db.commit()
    return {'restored': True}


def acknowledge(uid, identity, version, source_at):
    with records.SessionLocal() as db:
        item = db.execute(select(Item).where(Item.id == identity).with_for_update()).scalar_one_or_none()
        if not item or not item.active or item.plan.get('deleted'):
            raise HTTPException(404, '商品已不在当前日常库存')
        if item.version != version:
            raise HTTPException(409, '商品已变化，请刷新后核对')
        if item.inventory.get('queriedAt') != source_at:
            raise HTTPException(409, '领星库存已更新，请查看新数量后再确认')
        item.plan = {**copy.deepcopy(item.plan), 'reviewedInventory':inventory_basis(item.inventory)}
        item.version += 1
        item.updated_at = records.now()
        db.add(Revision(item_id=identity,version=item.version,payload={'plan':copy.deepcopy(item.plan),
            'origin':'核对最新数量，保留原方案','userId':uid},created_at=records.now()))
        db.commit()
    return {'acknowledged':True}


def exceptions(status="open", page=1):
    with records.SessionLocal() as db:
        retention.require_schema(db)
        query = db.query(Item).filter(Item.plan['deleted'].as_string().is_(None), Item.plan['exception']['status'].as_string().in_([status] if status else ['open', 'resolved']))
        total = query.count()
        found = query.order_by(Item.updated_at.desc(), Item.id).offset((page-1)*20).limit(20).all()
        rows = [{**retention.output(i), "exception": i.plan["exception"]} for i in found]
        return {"total": total, "items": retention.display_rows(rows)}


def resolve(uid, identity, version, note=""):
    with records.SessionLocal() as db:
        item = db.execute(select(Item).where(Item.id == identity).with_for_update()).scalar_one_or_none()
        if not item or not item.plan.get("exception"): raise HTTPException(404, "异常不存在")
        if item.version != version: raise HTTPException(409, "异常已被其他人处理，请刷新")
        if item.plan["exception"]["status"] != "open": raise HTTPException(409, "异常已经处理")
        item.version += 1
        item.plan = {**item.plan, "exception": {**item.plan["exception"], "status": "resolved", "resolvedBy": uid,
            "resolvedAt": records.now().isoformat(), "resolution": note.strip()}}
        item.updated_at = records.now()
        db.add(Revision(item_id=identity, version=item.version, payload={"plan": copy.deepcopy(item.plan),
            "action": "resolve_exception", "userId": uid}, created_at=records.now()))
        db.commit()
        result = retention.output(item)
    from procurement_clearance import plan_sync
    result["batchSync"] = plan_sync.sync(identity, uid)
    return result
