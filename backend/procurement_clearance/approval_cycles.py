"""Frozen monthly application baselines and quantity correction lifetimes.

No ERP writes, approval creation, DDL, or synthetic historical observations.
"""
import copy
from decimal import Decimal
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import load_only

from procurement_clearance import records, retention, service
from procurement_clearance.models import (
    ClearanceConversion as Conversion, ClearanceReview as Review,
    ClearanceLiveItem as Item, ClearancePlanRevision as Revision,
)

TERMINAL = {'APPROVED', 'REJECTED', 'CANCELED', 'DELETED', 'REVERTED'}


def timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp
    except (TypeError, ValueError):
        return None


def approval_kind(row):
    from procurement_clearance.plan_options import is_exception
    if is_exception(row.get('运营方案')):
        return None
    return 'disposal' if service.is_disposal_plan(row.get('运营方案')) else 'extension'


def freeze(db, run, kind, values):
    """Called under the conversion lock before any external approval request."""
    from procurement_clearance.daily_products import QUANTITIES
    reviews = db.query(Review).filter_by(conversion_id=run.id).all()
    all_rows = [r for review in reviews for rows in review.payload.get('sheets', {}).values() for r in rows]
    required = sorted({k for row in all_rows if (k := approval_kind(row))})
    live_installed = retention.installed(db)
    grouped = {}
    for row in all_rows:
        if approval_kind(row) != kind:
            continue
        identity = retention.key(row.get('仓库', ''), row['SKU'])
        if identity not in grouped:
            grouped[identity] = dict(id=identity, sku=row['SKU'], warehouse=row.get('仓库', ''),
                name=row.get('品名', ''), group=row.get('组别', ''), stock=0, totalStock=0,
                aged120=0, amount=Decimal(0), amountComplete=True, monthly=Decimal(0), plans=[],
                quantityToken=None)
            item = db.get(Item, identity) if live_installed else None
            correction = item.plan.get('correction', {}) if item else {}
            
            row_version = row.get('correctionVersion')
            if (any(q in correction.get('fields', {}) for q in QUANTITIES)
                    and row_version == correction.get('version')):
                grouped[identity]['quantityToken'] = correction.get('quantityToken') or str(correction.get('version'))
        target = grouped[identity]
        for field, cn in [('stock', '在仓库存'), ('totalStock', '总库存'), ('aged120', '120天以上库存')]:
            target[field] += float(service.number(row.get(cn, 0), cn))
        if row.get('总金额') is None:
            target['amountComplete'] = False
        else:
            target['amount'] += Decimal(str(row['总金额']))
        target['monthly'] += Decimal(str(row.get('120天以上库存', 0))) * Decimal('0.10' if row.get('isChild') else '0.30')
        plan = str(row.get('运营方案') or '')
        if plan not in target['plans']:
            target['plans'].append(plan)
    for row in grouped.values():
        row['amount'] = str(service.money(row['amount'])) if row.pop('amountComplete') else None
        row['monthly'] = str(service.money(row['monthly']))
    return {'schema': 1, 'month': values['date'][:7], 'date': values['date'],
            'requiredKinds': required, 'capturedAt': records.now().isoformat(), 'items': list(grouped.values())}


def _complete(run):
    states = run.summary.get('approvals', {})
    required = set()
    for state in states.values():
        required.update(state.get('comparison', {}).get('requiredKinds', []))
    return bool(required) and all(states.get(k, {}).get('instanceCode')
        and states[k].get('remoteStatus') in TERMINAL for k in required)


def on_status(db, run, kind, state):
    """Bind successful submissions; expire only exact quantities after the whole cycle ends.

    Multiple concurrent batches holding the same quantity edit must all finish.
    Later edits have a different token, so an older approval cannot clear them.
    """
    from procurement_clearance.daily_products import QUANTITIES
    if not state.get('instanceCode') and state.get('status') != 'unknown':
        return
    baselines = [row for s in run.summary.get('approvals', {}).values()
                 for row in s.get('comparison', {}).get('items', []) if row.get('quantityToken')]
    closed = _complete(run)
    for baseline in sorted(baselines, key=lambda r: r['id']):
        item = db.execute(select(Item).where(Item.id == baseline['id']).with_for_update()).scalar_one_or_none()
        if not item:
            continue
        plan = copy.deepcopy(item.plan)
        correction = plan.get('correction', {})
        token = correction.get('quantityToken') or str(correction.get('version'))
        if token != baseline['quantityToken'] or not any(q in correction.get('fields', {}) for q in QUANTITIES):
            continue
        refs = copy.deepcopy(correction.get('quantityApprovals', {}))
        refs[run.id] = {'complete': closed, 'at': records.now().isoformat()}
        correction['quantityApprovals'] = refs
        if closed and all(ref['complete'] for ref in refs.values()):
            expired = {q: correction['fields'][q] for q in QUANTITIES if q in correction['fields']}
            correction['fields'] = {k: v for k, v in correction['fields'].items() if k not in QUANTITIES}
            correction['quantityReleased'] = {'at': records.now().isoformat(), 'runId': run.id, 'fields': expired}
            item.version += 1
            correction['version'] = item.version
            plan['correction'] = correction
            item.plan = plan
            item.updated_at = records.now()
            item.fee = retention.forecast(item.inventory.get('aged120', 0), item.inventory.get('isChild', False), plan)
            db.add(Revision(item_id=item.id, version=item.version,
                payload={'plan': copy.deepcopy(plan), 'origin': '审批完整结束，数量修正到期',
                         'conversionId': run.id, 'releasedQuantities': expired}, created_at=records.now()))
        else:
            plan['correction'] = correction
            item.plan = plan


def report(month='', q='', page=1, *, export=False, user=None):
    """Procurement-only comparison: frozen applications vs current raw successful stock.

    Repeated warehouse/SKU applications in a month use the last submitted baseline;
    previous applications remain in sources and are not double-counted in totals.
    """
    from procurement_clearance.models import ClearanceLiveSync as Sync
    with records.SessionLocal() as db:
        retention.require_schema(db)
        query = db.query(Conversion).options(load_only(Conversion.id, Conversion.summary, Conversion.created_at)).filter(
            Conversion.status == 'succeeded', Conversion.summary['approvals'].as_string().is_not(None)
        )
        if user is not None:
            from procurement_clearance.visibility import can_view_all
            if not can_view_all(user): query = query.filter(Conversion.user_id == user.id)
        runs = query.order_by(Conversion.created_at, Conversion.id).all()
        months, grouped, legacy = set(), {}, 0
        for run in runs:
            for kind, state in run.summary.get('approvals', {}).items():
                if not state.get('instanceCode'):
                    continue
                comparison = state.get('comparison')
                if not comparison:
                    legacy += 1
                    continue
                period = comparison['month']
                months.add(period)
                if month and month != period:
                    continue
                for baseline in comparison['items']:
                    if q and q.casefold() not in (baseline['sku'] + ' ' + baseline['name']).casefold():
                        continue
                    key = (period, baseline['id'])
                    source = {'runId': run.id, 'kind': kind, 'code': state['instanceCode'],
                              'status': state.get('remoteStatus', 'UNKNOWN'), 'date': comparison['date'],
                              'submittedAt': state.get('createdAt', comparison['capturedAt'])}
                    previous = grouped.get(key)
                    sources = (previous['sources'] if previous else []) + [source]
                    row = {**copy.deepcopy(baseline), 'month': period, 'sources': sources,
                           'application': source, 'cycleComplete': _complete(run),
                           'snapshotAt': comparison['capturedAt'], 'rowKey': period + ':' + baseline['id']}
                    row.pop('quantityToken', None)
                    if not previous or source['submittedAt'] >= previous['application']['submittedAt']:
                        grouped[key] = row
                    else:
                        previous['sources'] = sources
        selected = month or (max(months) if months else '')
        rows = [r for (period, _), r in grouped.items() if period == selected]
        sync = db.get(Sync, 1)
        meta = sync.payload if sync else {}
        queried = meta.get('queriedAt', '')
        identities = [r['id'] for r in rows]
        current = {r.id: r for r in db.query(Item).filter(Item.id.in_(identities)).all()} if identities else {}
        for row in rows:
            item = current.get(row['id'])
            
            source_time, baseline_time = timestamp(queried), timestamp(row['snapshotAt'])
            complete_source = meta.get('databaseSnapshot', {}).get('schema') == 1 or bool(meta.get('fullInventorySnapshot', {}).get('sha256'))
            observed = bool(item and source_time and baseline_time and source_time >= baseline_time and
                ((not item.active and complete_source) or (item.active and item.inventory.get('queriedAt') == queried)))
            raw = item.inventory if observed and item.active else {}
            row['actualAt'] = queried or None
            row['currentStock'] = raw.get('stock', 0) if observed else None
            row['currentTotal'] = raw.get('totalStock', 0) if observed else None
            row['currentAged120'] = raw.get('aged120', 0) if observed else None
            row['stockChange'] = row['currentStock'] - row['stock'] if observed else None
            row['agedChange'] = row['currentAged120'] - row['aged120'] if observed else None
            row['currentMonthly'] = str(service.money(Decimal(str(row['currentAged120'])) *
                Decimal('0.10' if raw.get('isChild') else '0.30'))) if observed else None
        rows.sort(key=lambda r: (r['warehouse'], r['sku']))
        known = [r for r in rows if r['currentStock'] is not None]
        return {'month': selected, 'months': sorted(months, reverse=True), 'total': len(rows),
                'items': rows if export else rows[(page-1)*20:page*20], 'sync': meta,
                'legacyApprovals': legacy, 'summary': {'products': len(rows),
                'approved': sum(r['application']['status'] == 'APPROVED' for r in rows),
                'baselineStock': sum(r['stock'] for r in rows),
                'baselineAged120': sum(r['aged120'] for r in rows),
                'observed': len(known), 'currentStock': sum(r['currentStock'] for r in known),
                'currentAged120': sum(r['currentAged120'] for r in known)}}


def export_report(month='', q='', *, user=None):
    import io
    import openpyxl
    data = report(month, q, export=True, user=user)
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = '月度审批与实际库存'
    keys = ['month', 'warehouse', 'sku', 'name', 'stock', 'currentStock', 'stockChange',
            'aged120', 'currentAged120', 'agedChange', 'monthly', 'currentMonthly', 'snapshotAt', 'actualAt']
    sheet.append(['审批月份', '仓库', 'SKU', '品名', '申请在仓', '实际在仓', '在仓变化',
                  '申请超120天', '实际超120天', '超120天变化', '申请月费估算', '实际库存月费估算', '申请快照时间', '实际同步时间', '审批状态', '审批编号'])
    for row in data['items']:
        sheet.append([row.get(k) for k in keys] + [row['application']['status'], row['application']['code']])
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str): cell.data_type = 's'
    note = book.create_sheet('口径')
    note.append(['按审批表单日期归月；同月同仓SKU取最后一次提交，避免重复累计。'])
    note.append(['实际为领星最新成功快照的原始库存，不含人工数量覆盖；减少不等于已弃置或已发走。'])
    note.append(['月费为库存量×费率的估算，非实际结算或已实现节省；无新快照留空。'])
    note.append([f"未采集月度基线的历史审批：{data['legacyApprovals']}；不倒造历史。"])
    stream = io.BytesIO()
    book.save(stream)
    book.close()
    return stream.getvalue()
