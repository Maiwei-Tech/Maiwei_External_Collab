"""All-user continuous ledger. ERP reads and Portal writes are strictly separated."""
import calendar
import copy
import hashlib
import json
import logging
import re
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import inspect, select, func
from procurement_clearance import records, service, source, live_inventory
from procurement_clearance.models import ClearanceLiveItem as Item, ClearancePlanRevision as Revision, ClearanceLiveSync as Sync

log = logging.getLogger(__name__)


def today():
    return records.now().astimezone(ZoneInfo("Asia/Shanghai")).date()


def installed(db):
    return inspect(db.connection()).has_table(Item.__tablename__)


def require_schema(db):
    if not installed(db):
        raise HTTPException(503, "实时台账需要部署迁移150；尚未更新数据库，原采购流程仍可使用")


def key(warehouse, sku):
    return hashlib.sha256(json.dumps([warehouse, sku.casefold()], ensure_ascii=False).encode()).hexdigest()


def forecast(quantity, child, plan, start=None):
    start = start or today()
    rate = Decimal("0.10" if child else "0.30")
    monthly = (Decimal(str(quantity)) * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    result = {"quantity": str(quantity), "rate": str(rate), "startDate": start.isoformat(),
              "monthlyAmount": str(monthly),
              "endDate": plan.get("deadline") or "", "rule": "calendar_month_prorated_v2",
              "currency": "CNY", "calculatedAt": records.now().isoformat(),
              "basis": "超120天在仓数量；不含在途；按自然月实际天数折算，含起止日"}
    from procurement_clearance.plan_options import parse
    choice = parse(plan.get("text", ""), plan.get("deadline", ""))
    result['endDate'] = choice['deadline']
    if choice['kind'] == 'exception':
        return {**result, "status": "exception", "months": None, "amount": None}
    if service.is_disposal_plan(plan.get("text", "")):
        return {**result, "status": "disposal", "months": 0, "amount": "0.00"}
    try:
        end = date.fromisoformat(result["endDate"])
    except (ValueError, TypeError):
        return {**result, "status": "needs_deadline", "months": None, "amount": None}
    if end < start:
        return {**result, "status": "expired", "months": 0, "amount": "0.00"}
    months, segments, cursor = Decimal(0), [], start
    while cursor <= end:
        days_in_month = calendar.monthrange(cursor.year, cursor.month)[1]
        last = min(end, date(cursor.year, cursor.month, days_in_month))
        days = (last-cursor).days + 1
        months += Decimal(days) / Decimal(days_in_month)
        segments.append({"month": cursor.strftime("%Y-%m"), "days": days, "daysInMonth": days_in_month})
        if last == end: break
        cursor = last + timedelta(days=1)
    amount = (Decimal(str(quantity))*rate*months).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {**result, "status": "estimated", "months": float(round(months, 8)), "segments": segments, "amount": str(amount)}


def suggest_deadline(text, reference):
    """Only unambiguous month expressions; relative prose needs its original timestamp."""
    if not text or service.is_disposal_plan(text) or re.search(r"今天|本周|下周|本月|下月", text):
        return None
    explicit = re.search(r"(20\d{2})[-年/.](\d{1,2})[-月/.](\d{1,2})日?", text)
    if explicit:
        try: return date(*map(int, explicit.groups())).isoformat()
        except ValueError: return None
    match = re.search(r"(?:(\d{1,2})\s*[-至到]\s*)?(\d{1,2})月份?(?:底|末|前|发走|发货)", text)
    if not match: return None
    month = int(match.group(2))
    if not 1 <= month <= 12: return None
    return date(reference.year, month, calendar.monthrange(reference.year, month)[1]).isoformat()


def revise(db, item, uid, text, deadline, origin):
    from procurement_clearance.plan_options import parse
    from procurement_clearance.daily_products import effective_inventory
    choice = parse(text, deadline)
    text, deadline = choice['text'], choice['deadline']
    inventory = effective_inventory(item)
    if len(text) > 2000: raise HTTPException(422, "运营方案最多2000字")
    if deadline:
        try: date.fromisoformat(deadline)
        except ValueError: raise HTTPException(422, "截止日期格式错误") from None
    if item.plan.get("text", "") == text and item.plan.get("deadline", "") == deadline:
        item.fee = forecast(inventory["aged120"], inventory["isChild"], item.plan)
        return
    item.version += 1
    previous = item.plan
    from procurement_clearance.daily_products import inventory_basis
    item.plan = {**{k: v for k, v in previous.items() if k in {'correction', 'exception', 'deleted'}}, **choice,
                 'reviewedInventory': inventory_basis(item.inventory), "userId": uid, "origin": origin,
                 "updatedAt": records.now().isoformat(), "status": "draft"}
    if choice['kind'] == 'exception':
        item.plan['exception'] = {'status': 'open', 'reason': choice['reason'], 'reportedBy': uid,
                                  'suggestedOwner': choice.get('suggestedOwner', ''),
                                  'reportedAt': records.now().isoformat(), 'version': item.version}
    elif previous.get('exception', {}).get('status') == 'open':
        item.plan['exception'] = {**previous['exception'], 'status': 'resolved', 'resolvedBy': uid,
                                  'resolvedAt': records.now().isoformat(), 'resolution': '已更新处理方案'}
    item.fee = forecast(inventory["aged120"], inventory["isChild"], item.plan)
    item.updated_at = records.now()
    db.add(Revision(item_id=item.id, version=item.version,
                    payload={"plan": copy.deepcopy(item.plan), "fee": copy.deepcopy(item.fee)}, created_at=records.now()))


def output(item):
    
    
    from procurement_clearance.daily_products import effective_inventory
    inventory = effective_inventory(item)
    current = forecast(inventory["aged120"], inventory["isChild"], item.plan)
    from procurement_clearance.daily_products import work_context
    return {"id": item.id, "sku": item.sku, "warehouse": item.warehouse, **work_context(item),
            **inventory, "plan": item.plan, "version": item.version, "fee": current}



def display_rows(rows, identities=None):
    """Read-only display enrichment for old ledger snapshots; never revise saved plans."""
    if identities is None:
        try:
            from procurement_clearance import native_plans
            native_plans.cached()  
            identities = source.resolve_identities({r['sku'] for r in rows}, cached_only=True) if rows else {}
        except Exception:
            log.warning('event=clearance.ledger_display_identity_unavailable')
            identities = {}
    for row in rows:
        if row.get('manualCorrection'):
            row['displayCreator'] = '、'.join(row.get('resolvedOwners', [])) or service.display_creator(row)
            continue
        info = identities.get(row['sku'].casefold(), {})
        plan, _, _ = service.select_plan(info, row['warehouse'])
        if plan or info.get("ownerRouting"):
            row.update(creator_evidence(info, row['warehouse']))
        stored_groups = {str(r.get('组别') or '').strip() for r in row.get('sourceRows', []) if r.get('组别')}
        row['group'] = row.get('group') or row.get('组别') or (next(iter(stored_groups)) if len(stored_groups) == 1 else '')
        row['displayCreator'] = service.display_creator(row)
    return rows


def filtered_items(db, warehouse="", q=""):
    require_schema(db)
    query = db.query(Item).filter(Item.active.in_([1, 2]))
    if warehouse: query = query.filter(Item.warehouse == warehouse)
    skus = list(dict.fromkeys(s.casefold() for s in re.split(r"[\s,，;；]+", q.strip()) if s))
    if len(skus) > 500: raise HTTPException(422, "一次最多搜索500个SKU")
    if len(skus) > 1:
        query = query.filter(func.lower(Item.sku).in_(skus))
    elif skus:
        term = skus[0].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.filter(Item.sku.ilike("%" + term + "%", escape="\\"))
    from procurement_clearance.daily_products import effective_inventory
    return [r for r in query.order_by(Item.warehouse, Item.sku).all() if not r.plan.get('deleted')
            and r.inventory.get('aged120', 0) > 0 and effective_inventory(r).get("aged120", 0) > 0]


def listing(warehouse="", q="", unfilled=False, page=1, exceptions_only=False, filled=False, exceptions_all=False, work_state=''):
    with records.SessionLocal() as db:
        require_schema(db)
        sync = db.execute(select(Sync).where(Sync.id == 1).with_for_update(read=True)).scalar_one_or_none()
        items = filtered_items(db, warehouse, q)
        from procurement_clearance.plan_options import is_exception, is_open_exception
        exceptional = lambda r: is_exception(r.plan.get('text')) if exceptions_all else is_open_exception(r.plan.get('text'), r.plan.get('exception'))
        exceptions = sum(exceptional(r) for r in items)
        missing = sum(not r.plan.get("text", "").strip() for r in items)
        filled_count = len(items) - missing
        from procurement_clearance.daily_products import work_context
        work_counts = {state: sum(work_context(r)['workState'] == state for r in items) for state in ('new', 'changed')}
        if work_state: items = [r for r in items if work_context(r)['workState'] == work_state]
        if exceptions_only: items = [r for r in items if exceptional(r)]
        if unfilled: items = [r for r in items if not r.plan.get("text", "").strip()]
        if filled: items = [r for r in items if r.plan.get("text", "").strip()]
        from procurement_clearance.daily_products import effective_inventory
        costs = [effective_inventory(r).get("batchCosts", {}) for r in items]
        verified = [c for c in costs if c.get("status") == "calculated" and c.get("amount") is not None]
        batch_summary = {"amount": str(sum((Decimal(c["amount"]) for c in verified), Decimal("0.00"))),
                         "verified": len(verified), "pending": len(items)-len(verified),
                         "asOf": sorted({c["asOf"] for c in verified})}
        return {"items": display_rows([output(r) for r in items[(page-1)*20:page*20]]), "total": len(items),
                "batchSummary": batch_summary,
                "workCounts": work_counts, "exceptions": exceptions, "unfilled": missing, "filled": filled_count, "sync": sync.payload if sync else {"status": "never"},
                "warehouses": list(service.WAREHOUSES)}


def save(uid, identity, version, text, deadline):
    with records.SessionLocal() as db:
        require_schema(db)
        item = db.execute(select(Item).where(Item.id == identity).with_for_update()).scalar_one_or_none()
        if not item or not item.active or item.inventory.get('aged120', 0) <= 0:
            raise HTTPException(404, "商品已不在超120天库存台账中，请刷新")
        if item.version != version: raise HTTPException(409, "其他使用者已修改该方案，请刷新后核对")
        revise(db, item, uid, text, deadline or "", "实时台账")
        db.commit()
        result = output(item)
    from procurement_clearance import plan_sync
    result['batchSync'] = plan_sync.sync(identity, uid)
    return result


def save_many(uid, rows, origin):
    """Version-check and update the complete selection in one transaction."""
    with records.SessionLocal() as db:
        require_schema(db)
        if len({r.id for r in rows}) != len(rows): raise HTTPException(422, "重复商品")
        for row in sorted(rows, key=lambda r: r.id):
            item = db.execute(select(Item).where(Item.id == row.id).with_for_update()).scalar_one_or_none()
            if not item or not item.active or item.inventory.get('aged120', 0) <= 0 or item.version != row.version:
                raise HTTPException(409, "库存或方案已更新，本次未保存，请刷新后重新核对所选商品")
            revise(db, item, uid, row.text, row.deadline, origin)
        db.commit()
    from procurement_clearance import plan_sync
    for row in rows: plan_sync.sync(row.id, uid)
    return {"saved": len(rows)}


RETRY_MINUTES = (15, 60, 180)


def claim(*, retry=False, schedule_key=None):
    from procurement_clearance.sync_lock import guard
    with guard() as acquired:
        if not acquired:
            log.info('event=clearance.sync_claim_skipped reason=guard_busy retry=%s', retry)
            return None
        return _claim(retry=retry, schedule_key=schedule_key)


def _claim(*, retry=False, schedule_key=None):
    with records.SessionLocal() as db:
        require_schema(db)
        state = db.execute(select(Sync).where(Sync.id == 1).with_for_update()).scalar_one()
        old = state.payload
        if schedule_key and old.get('scheduleKey') == schedule_key:
            log.info('event=clearance.sync_claim_skipped reason=same_day')
            return None
        if old.get("status") == "running" and datetime.fromisoformat(old["startedAt"]) > records.now()-timedelta(hours=1):
            log.info('event=clearance.sync_claim_skipped reason=already_running retry=%s', retry)
            return None
        if retry:
            
            
            due = old.get('nextRetryAt')
            
            if old.get('status') == 'failed' and 'syncAttempt' not in old:
                due = (datetime.fromisoformat(old['startedAt']) + timedelta(minutes=RETRY_MINUTES[0])).isoformat() if old.get('startedAt') else records.now().isoformat()
            if old.get('status') != 'failed' or not due:
                log.info('event=clearance.sync_claim_skipped reason=%s', 'exhausted' if old.get('retryExhausted') else 'no_retry_pending')
                return None
            if datetime.fromisoformat(due) > records.now():
                log.info('event=clearance.sync_claim_skipped reason=not_due next_retry_at=%s', due)
                return None
            if old.get('syncAttempt', 1) >= len(RETRY_MINUTES) + 1:
                log.info('event=clearance.sync_claim_skipped reason=exhausted')
                return None
        attempt = old.get('syncAttempt', 1) + 1 if retry else 1
        token = str(uuid.uuid4())
        state.payload = {**old, "status": "running", "token": token, "startedAt": records.now().isoformat(), "error": "",
                         'scheduleKey': schedule_key or old.get('scheduleKey', ''),
                         'syncAttempt': attempt, 'nextRetryAt': '', 'retryExhausted': False}
        db.commit()
        log.info('event=clearance.sync_claimed retry=%s attempt=%s', retry, attempt)
        return token


def creator_evidence(info, warehouse):
    plan, plan_warehouse, plan_match = service.select_plan(info, warehouse)
    lookup = info.get("planLookup", {})
    return {"planWarehouse": plan_warehouse, "planMatch": plan_match,
            "planRemark": "；".join(str(plan.get(k) or "").strip() for k in ("plan_remark", "remark") if str(plan.get(k) or "").strip()),
            "planCreator": str(plan.get("creator_real_name") or "").strip(),
            "planSn": plan.get("plan_sn", ""), "planCreatedAt": str(plan.get("create_time") or ""),
            "planSource": plan.get("plan_source") or lookup.get("source", ""),
            "planQueriedAt": plan.get("queried_at") or lookup.get("queriedAt", ""),
            "planLookupError": lookup.get("error", ""),
            **info.get('ownerRouting', {}).get(warehouse, {}),
            "group": info.get('ownerRouting', {}).get(warehouse, {}).get('resolvedGroup') or plan.get("team", "")}


def refresh_creator_evidence():
    """Enrich existing rows without re-reading stock or changing plans/fees."""
    with records.SessionLocal() as db:
        require_schema(db)
        originals = {r.id: (r.sku, r.warehouse, copy.deepcopy(r.inventory)) for r in db.query(Item).filter(Item.active == 1)}
    if not originals: return {"updated": 0, "skipped": 0}
    identities = source.resolve_identities({sku for sku, _, _ in originals.values()})
    if any(identities.get(sku.casefold(), {}).get("planLookup", {}).get("status") != "succeeded" for sku, _, _ in originals.values()):
        raise HTTPException(503, "采购计划读取失败，保留原创建人信息")
    updated = 0
    with records.SessionLocal() as db:
        for identity, (sku, warehouse, inventory) in sorted(originals.items()):
            item = db.execute(select(Item).where(Item.id == identity).with_for_update()).scalar_one_or_none()
            if not item or not item.active or item.inventory != inventory: continue
            item.inventory = {**inventory, **creator_evidence(identities[sku.casefold()], warehouse)}
            item.updated_at = records.now()
            updated += 1
        db.commit()
    return {"updated": updated, "skipped": len(originals)-updated}


def refresh(token, *, snapshot=None, cached_identities=False):
    from procurement_clearance.sync_lock import guard
    with guard() as acquired:
        if not acquired:
            log.info('event=clearance.sync_duplicate_skipped')
            return
        with records.SessionLocal() as db:
            state = db.get(Sync, 1)
            if not state or state.payload.get('token') != token or state.payload.get('status') != 'running':
                return
        return _refresh(token, snapshot=snapshot, cached_identities=cached_identities)


def _refresh(token, *, snapshot=None, cached_identities=False):
    phase = 'inventory'
    try:
        content, _, meta = snapshot or live_inventory.fetch_snapshot(today().strftime("%Y-%m"))
        rows, _, _ = service.read_inventory(content)
        rows = [row for row in rows if row["总库存"] > 0]
        
        
        
        from procurement_clearance import storage
        snapshot_name = "full-inventory-" + str(uuid.uuid4()) + ".xlsx"
        snapshot_path = storage.root() / "inventory-snapshots" / snapshot_name
        snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        snapshot_path.write_bytes(content)
        meta["fullInventorySnapshot"] = {"name": snapshot_name, "sha256": hashlib.sha256(content).hexdigest()}
        identity_options = {"cached_only": True} if cached_identities else {}
        phase = 'owners'
        identities = source.resolve_identities({r["SKU"] for r in rows}, **identity_options) if rows else {}
        
        
        grouped = {}
        for row in rows:
            identity = key(row["仓库"], row["SKU"])
            if identity not in grouped:
                info = identities.get(row["SKU"].casefold(), {})
                grouped[identity] = {"sku": row["SKU"], "warehouse": row["仓库"], "name": row["品名"],
                    "aged120": 0, "stock": 0, "available": 0, "locked": 0,
                    "pendingArrival": 0, "expectedArrival": 0, "transit": 0, "totalStock": 0,
                    "isChild": bool(info.get("parents")),
                    "parents": info.get("parents", []), "ages": {a: 0 for a in service.AGES},
                    "queriedAt": meta["queriedAt"], "ownership": [], "sourceRows": [], **creator_evidence(info, row["仓库"])}
            target = grouped[identity]
            target["sourceRows"].append({k: str(v) if isinstance(v, Decimal) else v for k, v in row.items()})
            for name, original in [("aged120", "120天以上库存"), ("stock", "在仓库存"), ("available", "可用量"),
                                   ("locked", "可用锁定量"), ("pendingArrival", "待到货量"),
                                   ("expectedArrival", "期望待到货量"), ("transit", "在途库存"), ("totalStock", "总库存")]:
                target[name] += int(row[original])
            for age in service.AGES: target["ages"][age] += int(row[age])
            target["ownership"].append({"sellerId": row.get("sellerId"), "fnsku": row.get("fnsku"), "aged120": int(row["120天以上库存"])})
        from procurement_clearance.batch_costs import enrich
        phase = 'costs'
        costs = enrich({k: v for k, v in grouped.items() if v["aged120"] > 0}, today())
        for identity, values in grouped.items():
            values["batchCosts"] = costs.get(identity, {"status": "not_applicable"})
        meta["databaseSnapshot"] = {"schema": 1, "items": len(grouped), "rows": len(rows)}
        meta["batchQueriedAt"] = records.now().isoformat()
        phase = 'publish'
        with records.SessionLocal() as db:
            state = db.execute(select(Sync).where(Sync.id == 1).with_for_update()).scalar_one()
            if state.payload.get("token") != token: return
            existing = {r.id: r for r in db.execute(select(Item).order_by(Item.id).with_for_update()).scalars()}
            for identity, values in grouped.items():
                item = existing.get(identity)
                if item is None:
                    item = Item(id=identity, warehouse=values["warehouse"], sku=values["sku"], active=1,
                                inventory={}, plan={}, version=0, fee={}, updated_at=records.now())
                    db.add(item)
                
                previous = item.inventory
                if previous and any(previous.get(k) != values.get(k) for k in ('stock', 'totalStock', 'aged120')):
                    values['sourceChange'] = {'at': meta['queriedAt'],
                        'newAged': values['aged120'] > 0 and previous.get('aged120', 0) <= 0,
                        'before': {k: previous.get(k) for k in ('stock', 'totalStock', 'aged120')},
                        'after': {k: values.get(k) for k in ('stock', 'totalStock', 'aged120')}}
                elif previous:
                    values['sourceChange'] = previous.get('sourceChange', {})
                else:
                    values['sourceChange'] = {'at': meta['queriedAt'], 'newAged': values['aged120'] > 0}
                item.active, item.inventory = (1 if values["aged120"] > 0 else 2), values
                item.fee = forecast(values["aged120"], values["isChild"], item.plan)
                item.updated_at = records.now()
            for identity, item in existing.items():
                if identity not in grouped: item.active = 0
            state.payload = {**meta, "status": "succeeded", "token": token, "retained": len(grouped), "error": "",
                             'scheduleKey': state.payload.get('scheduleKey', ''),
                             'syncAttempt': state.payload.get('syncAttempt', 1), 'nextRetryAt': '', 'retryExhausted': False,
                             'syncHistory': [*state.payload.get('syncHistory', []),
                                 {'at': records.now().isoformat(), 'status':'succeeded', 'attempt':state.payload.get('syncAttempt', 1)}][-20:]}
            completed_attempt = state.payload.get('syncAttempt')
            db.commit()
            log.info('event=clearance.sync_finished status=succeeded attempt=%s', completed_attempt)
    except Exception as exc:
        log.exception("Continuous inventory refresh failed")
        with records.SessionLocal() as db:
            state = db.execute(select(Sync).where(Sync.id == 1).with_for_update()).scalar_one()
            if state.payload.get("token") == token:
                attempt = state.payload.get('syncAttempt', 1)
                delay = RETRY_MINUTES[attempt - 1] if 1 <= attempt <= len(RETRY_MINUTES) else None
                detail = (str(exc.detail) if isinstance(exc, HTTPException) else str(exc)
                          if isinstance(exc, service.ConversionError) else '服务异常，请管理员查看同步日志')
                label = {'inventory':'领星库存读取或校验', 'owners':'负责人资料关联', 'costs':'批次费用读取', 'publish':'完整快照保存'}[phase]
                state.payload = {**state.payload, "status": "failed", "error": f'{label}失败：{detail[:300]}；保留上次成功数据',
                                 'failedAt': records.now().isoformat(), 'failurePhase': phase,
                                 'nextRetryAt': (records.now()+timedelta(minutes=delay)).isoformat() if delay else '',
                                 'retryExhausted': delay is None,
                                 'syncHistory': [*state.payload.get('syncHistory', []),
                                     {'at':records.now().isoformat(), 'status':'failed', 'attempt':attempt,
                                      'phase':phase, 'error':detail[:300]}][-20:]}
                next_retry_at = state.payload['nextRetryAt']
                db.commit()
                log.info('event=clearance.sync_finished status=failed attempt=%s phase=%s next_retry_at=%s exhausted=%s',
                         attempt, phase, next_retry_at, delay is None)


def hydrate(db, sheets, frozen=None, *, exclude_deleted=False, current_stock=False):
    """New batches borrow current plans; editing later remains an explicit versioned action."""
    if frozen is None and not installed(db): return
    from procurement_clearance.daily_products import patches, apply_sheets, plan_patches
    corrections = plan_patches(frozen) if frozen is not None else patches(db)
    if not exclude_deleted:
        corrections = {identity: {k:v for k,v in patch.items() if k != 'deleted'} for identity,patch in corrections.items()}
    if corrections:
        sheets.update(apply_sheets(sheets, corrections, current_stock=current_stock))
    for values in sheets.values():
        for row in values:
            identity = key(row.get("仓库", ""), row["SKU"])
            if frozen is not None:
                saved = frozen.get(identity)
                if saved:
                    row.update(ledgerId=identity, ledgerVersion=saved["version"],
                               运营方案=saved["plan"].get("text", ""), extensionDeadline=saved["plan"].get("deadline", ""),
                               planException=saved['plan'].get('exception'))
                continue
            item = db.get(Item, identity)
            if item:
                row.update(ledgerId=item.id, ledgerVersion=item.version,
                           运营方案=item.plan.get("text", ""), extensionDeadline=item.plan.get("deadline", ""),
                           planException=item.plan.get('exception'))


def publish_batch_changes(db, sheets, uid):
    targets = sorted((row for values in sheets.values() for row in values if row.get("ledgerId")), key=lambda r: r["ledgerId"])
    by_id = {}
    for row in targets:
        identity = row["ledgerId"]
        if identity in by_id and (by_id[identity].get("运营方案"), by_id[identity].get("extensionDeadline")) != (row.get("运营方案"), row.get("extensionDeadline")):
            raise HTTPException(409, "同SKU仓库的不同明细方案不一致，请先统一方案")
        by_id[identity] = row
    for identity, row in by_id.items():
        item = db.execute(select(Item).where(Item.id == identity).with_for_update()).scalar_one()
        if row.get("ledgerVersion") != item.version:
            raise HTTPException(409, "实时台账方案已更新，请重新载入最新方案后保存")
        revise(db, item, uid, str(row.get("运营方案") or ""), row.get("extensionDeadline") or "", "采购批次填写")
        for target in targets:
            if target["ledgerId"] == identity: target["ledgerVersion"] = item.version


def import_preview(content, reference):
    book = service.workbook(content)
    warehouses = {"亚马逊": "演示业务组08", "演示业务组07": "演示业务组07", "多多": "Temu本地仓", "希音": "Shein本地仓", "澳洲": "演示业务组09"}
    result, seen, skipped = [], set(), 0
    with records.SessionLocal() as db:
        require_schema(db)
        try:
            for sheet in book:
                wh = warehouses.get(sheet.title)
                if not wh: raise HTTPException(422, f"无法识别工作表仓库：{sheet.title}")
                iterator = sheet.iter_rows()
                headers = [str(c.value or "").strip() for c in next(iterator, ())]
                sku_index = next((i for i, h in enumerate(headers) if h.casefold() == "sku"), None)
                plan_index = next((i for i, h in enumerate(headers) if h in {"运营方案", "处理方案"}), None)
                if sku_index is None or plan_index is None: raise HTTPException(422, f"{sheet.title}缺少SKU或运营方案/处理方案列")
                for number, cells in enumerate(iterator, 2):
                    if number > service.MAX_ROWS: raise HTTPException(422, "文件行数超过上限")
                    cell = cells[sku_index]
                    sku = service.sku_value(cell.value, cell.number_format)
                    text = str(cells[plan_index].value or "").strip()
                    if not sku or not text: skipped += 1; continue
                    identity = key(wh, sku)
                    if identity in seen: raise HTTPException(422, f"{sheet.title}的{sku}有重复方案，请先核对")
                    seen.add(identity)
                    item = db.get(Item, identity)
                    deadline = suggest_deadline(text, reference)
                    result.append({"id": identity, "sku": sku, "warehouse": wh, "text": text, "deadline": deadline or "",
                                   "version": item.version if item else None,
                                   "matched": bool(item and item.active), "location": f"{sheet.title}:{number}",
                                   "needsDate": not deadline and not service.is_disposal_plan(text)})
        finally: book.close()
    return {"items": result, "skippedEmpty": skipped, "referenceDate": reference.isoformat()}


def scheduled_refresh():
    token = claim(schedule_key=today().isoformat())
    if token: refresh(token)


def retry_failed_refresh():
    token = claim(retry=True)
    if token: refresh(token)


def register_scheduled_job():
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger
    from scheduler import get_scheduler
    scheduler = get_scheduler()
    definitions = (
        ('clearance_live_inventory', scheduled_refresh,
         CronTrigger(hour=3, minute=15, timezone='Asia/Shanghai')),
        ('clearance_live_inventory_retry', retry_failed_refresh,
         IntervalTrigger(minutes=5, timezone='Asia/Shanghai')),
    )
    for job_id, callback, trigger in definitions:
        existing = scheduler.get_job(job_id)
        
        
        unchanged = (existing is not None and existing.func == callback
                     and type(existing.trigger) is type(trigger)
                     and str(existing.trigger) == str(trigger)
                     and str(existing.trigger.timezone) == str(trigger.timezone)
                     and existing.max_instances == 1 and existing.coalesce
                     and existing.misfire_grace_time == 300)
        if unchanged:
            log.debug('event=clearance.schedule_registered job_id=%s changed=false next_run_time=%s',
                      job_id, getattr(existing, 'next_run_time', None))
            continue
        options = {}
        previous_due = getattr(existing, 'next_run_time', None)
        if previous_due is not None and previous_due <= records.now():
            options['next_run_time'] = previous_due
        scheduler.add_job(callback, trigger, id=job_id, replace_existing=True,
                          max_instances=1, coalesce=True, misfire_grace_time=300, **options)
        log.info('event=clearance.schedule_registered job_id=%s changed=true next_run_time=%s',
                 job_id, getattr(scheduler.get_job(job_id), 'next_run_time', None))


def pull_task(uid, task_id):
    from procurement_clearance import workflow as w
    from procurement_clearance.models import ClearanceAssignment as Assignment
    with records.SessionLocal() as db:
        task = db.get(Assignment, task_id)
        if not task or task.user_id != uid: raise HTTPException(404, "任务不存在")
        review = w.lock(db, task.owner_id, task.conversion_id, task.file_key)
        if review.status != "assigned": raise HTTPException(409, "当前文件已锁定或尚未分配")
        payload = copy.deepcopy(review.payload)
        own_ids = {row["rowId"] for row in w.scoped_rows(task, payload)}
        hydrate(db, {"own": [row for values in payload["sheets"].values() for row in values if row["rowId"] in own_ids]})
        w.audit(payload, uid, "从实时台账重新载入当前任务方案")
        review.payload = payload
        review.version += 1
        for peer in w.tasks(db, task.conversion_id, task.file_key):
            peer.version += 1
            if peer.group_name == task.group_name: peer.status = "draft"
        db.commit()
    return w.task_detail(uid, task_id)


def pull_batch(uid, run_id):
    from procurement_clearance import workflow as w
    from procurement_clearance.models import ClearanceConversion, ClearanceReview
    with records.SessionLocal() as db:
        require_schema(db)
        run = db.execute(select(ClearanceConversion).where(ClearanceConversion.id == run_id,
                         ClearanceConversion.user_id == uid).with_for_update()).scalar_one_or_none()
        if not run or run.summary.get("journeyStep") != 3: raise HTTPException(409, "仅采购本人在第三步可载入最新台账")
        if any(s.get("instanceCode") or s.get("status") in {"uploading", "sending", "unknown"} for s in run.summary.get("approvals", {}).values()):
            raise HTTPException(409, "审批已发起或结果待核，不能覆盖审批快照")
        for review in db.execute(select(ClearanceReview).where(ClearanceReview.conversion_id == run_id).order_by(ClearanceReview.file_key).with_for_update()).scalars():
            if review.status != "assigned": continue
            payload = copy.deepcopy(review.payload)
            hydrate(db, payload["sheets"])
            w.audit(payload, uid, "采购载入实时台账最新方案")
            review.payload = payload
            review.version += 1
            for task in w.tasks(db, run_id, review.file_key): task.version += 1; task.status = "draft"
        db.commit()
    return {"ok": True}


def approval_result(db, run, kind, state):
    """Apply status only to the exact immutable version frozen in the attachment."""
    from procurement_clearance.models import ClearanceReview
    for review in db.query(ClearanceReview).filter_by(conversion_id=run.id).all():
        for values in review.payload["sheets"].values():
            for row in values:
                identity, version = row.get("ledgerId"), row.get("ledgerVersion")
                if not identity or not version or ((service.is_disposal_plan(row.get("运营方案"))) != (kind == "disposal")): continue
                revision = db.get(Revision, (identity, version))
                if not revision: continue
                data = copy.deepcopy(revision.payload)
                data["approval"] = {"instanceCode": state.get("instanceCode"), "status": state.get("remoteStatus"), "syncedAt": state.get("lastSyncedAt")}
                revision.payload = data
                item = db.execute(select(Item).where(Item.id == identity).with_for_update()).scalar_one_or_none()
                if item and item.version == version:
                    item.plan = {**item.plan, "status": "approved" if state.get("remoteStatus") == "APPROVED" else "pending" if state.get("remoteStatus") == "PENDING" else "draft",
                                 "approval": data["approval"]}
