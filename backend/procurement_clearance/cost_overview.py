"""Read-only three-role cost overview. Confirmed accounting never mixes with forecasts."""
import calendar
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import inspect
from sqlalchemy.orm import load_only
from auth.models import User, Department
from procurement_clearance import daily_plans, owner_risks, retention, records, ledger
from procurement_clearance.models import ClearanceLiveItem as Item
from procurement_clearance.read_metrics import measured_read


def money(value):
    return str(retention.service.money(value)) if value is not None else None


def month_offset(month, offset):
    year, number = map(int, month.split('-'))
    absolute = year * 12 + number - 1 + offset
    return f'{absolute // 12:04d}-{absolute % 12 + 1:02d}'


def within_month(row, plan, month, reference):
    """A planned deadline is required. No implicit future stock depletion is invented."""
    from procurement_clearance.plan_options import parse
    choice = parse(plan.get('text', ''), plan.get('deadline', ''))
    if choice['kind'] == 'exception':
        return None
    if retention.service.is_disposal_plan(plan.get('text', '')):
        return Decimal(0)
    try:
        end = date.fromisoformat(choice['deadline'])
    except (TypeError, ValueError):
        return None
    year, number = map(int, month.split('-'))
    start = max(reference, date(year, number, 1))
    last = date(year, number, calendar.monthrange(year, number)[1])
    if end < start:
        return Decimal(0)
    value = retention.forecast(row['aged120'], row['isChild'], {'deadline': min(end, last).isoformat()}, start)
    return Decimal(value['amount'])


def forecast_rows(rows, plans, reference, warehouse=''):
    result = []
    for raw in rows:
        if warehouse and raw['warehouse'] != warehouse:
            continue
        if not raw['aged120'] and not raw['near120']:
            continue
        row = dict(raw)
        plan = plans.get(retention.key(row['warehouse'], row['sku']), {})
        forecast = retention.forecast(row['aged120'], row['isChild'], plan, reference)
        disposal = retention.service.is_disposal_plan(plan.get('text', ''))
        pending = row['aged120'] > 0 and forecast['status'] in {'needs_deadline', 'exception'}
        row.update(plan=plan.get('text', ''), deadline=plan.get('deadline', ''),
                   predicted=forecast['amount'] if row['aged120'] else '0.00',
                   budgetPending=pending, forecastStatus=forecast['status'],
                   approvalStatus=plan.get('status', 'draft'),
                   advice='异常待采购处理，暂不预测延长总费用' if forecast['status'] == 'exception' else
                   '核对弃置审批和实际出库；保存方案不代表库存已减少' if disposal else
                   '补充计划截止日期后再计算完整预算' if pending else
                   '留仓期限已过，核对审批及实物处理进度' if forecast['status'] == 'expired' and row['aged120'] else
                   '核对销售、发货计划，关注临界库存跨线后的新增费用')
        row['months'] = {month_offset(reference.strftime('%Y-%m'), i): money(within_month(row, plan, month_offset(reference.strftime('%Y-%m'), i), reference))
                         if row['aged120'] else '0.00' for i in range(3)}
        result.append(row)
    result.sort(key=lambda r: (-Decimal(r['agedMonthly']), -r['near120'], r['warehouse'], r['sku']))
    return result


def accounting(user, month, owner_id, warehouse, wide):
    from warehouse_fees.models import FeePeriod as Period, FeeBatch as Batch, FeeLine as Line
    from warehouse_fees.analysis import attach_owners
    result = []
    selected_owner = owner_id if owner_id is not None else None if wide else user.id
    with records.SessionLocal() as db:
        if not inspect(db.get_bind()).has_table(Period.__tablename__):
            return {'months': [], 'periods': [], 'warning': '月度费用数据尚不可用'}
        periods = db.query(Period, Batch).options(load_only(Period.month, Period.project), load_only(Batch.filename)).join(Batch, Batch.id == Period.active_batch).filter(Batch.status == 'confirmed').all()
        names = {r.id: r.full_name or r.username for r in db.query(User.id, User.full_name, User.username).filter(User.is_active.is_(True))}
        heads = {d.name: [names[i] for i in d.head_user_ids or [] if i in names] for d in db.query(Department.name, Department.head_user_ids)}
        wanted_name = names.get(selected_owner, '') if selected_owner is not None else None
        wanted_batches = [b.id for p, b in periods if p.month in {month_offset(month, -1), month}]
        columns = (Line.batch_id, Line.grain, Line.group_name, Line.owner_name, Line.amount,
                   Line.warehouse, Line.sku, Line.quantity, Line.sheet, Line.source_row)
        batch_lines = defaultdict(list)
        if wanted_batches:
            for value in db.query(*columns).filter(Line.batch_id.in_(wanted_batches), Line.fee_type == 'storage'):
                batch_lines[value.batch_id].append(value)
    for target_month in [month_offset(month, -1), month]:
        batches = [(p, b) for p, b in periods if p.month == target_month]
        rows, unavailable = [], []
        for period, batch in batches:
            values = batch_lines[batch.id]
            
            grouped = [v for v in values if v.grain == 'group']
            values = grouped or [v for v in values if v.grain == 'sku']
            if not values:
                unavailable.append('原表未登记延长费用')
                continue
            mapped = [dict(group=v.group_name, owner=v.owner_name) for v in values]
            warning = attach_owners(mapped)
            if warning and selected_owner is not None:
                unavailable.append(warning)
            for value, person in zip(values, mapped):
                people = person.get('ownerCandidates') or ([person['owner']] if person['owner'] else heads.get(value.group_name, []))
                if selected_owner is not None:
                    if not wide and selected_owner != user.id:
                        continue
                    if not people:
                        
                        
                        if value.amount is None or value.amount != 0:
                            unavailable.append('部分原表费用缺少可关联的负责人，未自动分摊')
                        continue
                    if wanted_name not in people:
                        continue
                if warehouse:
                    if not value.warehouse:
                        unavailable.append('原表未登记仓库，无法统计该仓实际费用；未进行分摊')
                        continue
                    if value.warehouse != warehouse:
                        continue
                if value.amount is None:
                    unavailable.append('存在未确认金额')
                rows.append(dict(sku=value.sku or '组别汇总', group=value.group_name,
                                 owner=person['owner'] or '、'.join(people) or '待核对', warehouse=value.warehouse or '原表未登记',
                                 amount=money(value.amount), quantity=str(value.quantity) if value.quantity is not None else None,
                                 source=f'{batch.filename} · {value.sheet} · 第{value.source_row}行',
                                 batchId=batch.id, month=target_month, project=period.project))
        valid = bool(batches) and not unavailable
        amount = sum((Decimal(r['amount']) for r in rows if r['amount'] is not None), Decimal(0)) if valid else None
        quantity = sum((Decimal(r['quantity']) for r in rows), Decimal(0)) if valid and rows and all(r['quantity'] is not None for r in rows) else None
        result.append(dict(month=target_month, amount=money(amount), quantity=money(quantity), rows=rows,
                           projects=sorted({p.project for p, _ in batches}),
                           available=valid, reason='；'.join(sorted(set(unavailable))) if batches else f'{target_month}暂无已确认延长费用数据'))
    return dict(periods=result, months=sorted({p.month for p, _ in periods}, reverse=True), warning='')


@measured_read
def overview(user, role='owner', owner_id=None, warehouse='', month='', q=''):
    if role not in {'owner', 'purchase', 'warehouse'}:
        raise HTTPException(422, '角色不支持')
    wide = daily_plans.procurement_access(user) if role == 'purchase' else False
    if role == 'purchase' and not wide:
        raise HTTPException(403, '无采购清仓查看权限')
    if role == 'warehouse':
        with records.SessionLocal() as db:
            if not ledger.warehouse_access(user, db):
                raise HTTPException(403, '无仓库清仓查看权限')
        wide = True
    from auth.utils import is_admin
    wide = wide or is_admin(user)
    if warehouse and warehouse not in retention.service.WAREHOUSES:
        raise HTTPException(422, '仓库不支持')
    reference = retention.today()
    month = month or reference.strftime('%Y-%m')
    if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])', month):
        raise HTTPException(422, '月份格式应为YYYY-MM')
    warning, meta, scoped = '', {}, {'items': [], 'owners': []}
    ready = True
    try:
        groups, meta = daily_plans.groups()
        scoped = owner_risks.calculate(groups, meta, user, owner_id, q=q, wide=wide, page_size=retention.service.MAX_ROWS)
        warning = scoped.get('warning', '')
    except (HTTPException, OSError, retention.service.ConversionError) as exc:
        ready = False
        warning = str(getattr(exc, 'detail', exc))
    with records.SessionLocal() as db:
        retention.require_schema(db)
        identities = [retention.key(r['warehouse'], r['sku']) for r in scoped['items']]
        plans = {r.id: r.plan for r in db.query(Item.id, Item.plan).filter(Item.id.in_(identities))} if identities else {}
    rows = forecast_rows(scoped['items'], plans, reference, warehouse)
    aged = [r for r in rows if r['aged120'] > 0]
    known = [r for r in aged if r['predicted'] is not None]
    predicted = sum((Decimal(r['predicted']) for r in known), Decimal(0)) if known or not aged else None
    future = []
    for offset in range(3):
        target = month_offset(reference.strftime('%Y-%m'), offset)
        known_rows = [r for r in aged if r['months'][target] is not None]
        future.append(dict(month=target, amount=money(sum((Decimal(r['months'][target]) for r in known_rows), Decimal(0))) if known_rows or not aged else None,
                           missing=len(aged)-len(known_rows)))
    grouped = defaultdict(lambda: {'amount': Decimal(0), 'quantity': 0, 'products': 0})
    for row in aged:
        value = grouped[row['warehouse']]
        value['amount'] += Decimal(row['agedMonthly'])
        value['quantity'] += row['aged120']
        value['products'] += 1
    actual = accounting(user, month, owner_id, warehouse, wide)
    previous, current = (actual['periods'] + [dict(amount=None, rows=[], reason='月度费用数据尚不可用')]*2)[:2]
    same_projects = current.get('projects') == previous.get('projects')
    comparable = current.get('available') and previous.get('available') and same_projects and not q
    delta = Decimal(current['amount'])-Decimal(previous['amount']) if comparable else None
    
    if q:
        for period in actual['periods']:
            period.update(amount=None, quantity=None, rows=[], available=False, reason='商品搜索无法与原表组别汇总同口径比较；请清空搜索查看实际费用')
    if not ready:
        for period in future:
            period['amount'] = None
    comparison_note = ('同口径已确认费用相比上月' if comparable else
                       '商品搜索无法与原表组别汇总同口径比较；请清空搜索' if q else
                       f'{month}暂无完整已确认费用，不能比较。{current.get("reason", "")}' if not current.get('available') else
                       f'暂无{month_offset(month, -1)}上月完整数据，不能计算环比。{previous.get("reason", "")}' if not previous.get('available') else
                       '两个月已确认项目范围不同，不能计算同条件环比')
    if not current.get('available') and not previous.get('available') and not q:
        comparison_note += f'；暂无{month_offset(month, -1)}上月完整数据，不能计算环比。'
    summary = dict(agedMonthly=money(sum((Decimal(r['agedMonthly']) for r in aged), Decimal(0))) if ready else None,
                   predicted=money(predicted) if ready else None, budgetPending=sum(r['budgetPending'] for r in aged),
                   knownProducts=len(known), budgetComplete=len(known) == len(aged),
                   agedQuantity=sum(r['aged120'] for r in aged), products=len(aged),
                   nearMonthly=money(sum((Decimal(r['nearMonthly']) for r in rows), Decimal(0))),
                   actual=current.get('amount'), actualMonth=month,
                   delta=money(delta), previousMonth=month_offset(month, -1),
                   comparisonNote=comparison_note)
    return dict(ready=ready, warning='；'.join(w for w in [warning, actual['warning']] if w),
                queriedAt=meta.get('queriedAt', ''), sourceNote=meta.get('sourceNote', '每日完整库存快照'),
                asOf=reference.isoformat(), summary=summary, forecast=rows, future=future,
                byWarehouse=[dict(warehouse=k, amount=money(v['amount']), quantity=v['quantity'], products=v['products']) for k, v in grouped.items()],
                actual=actual, owners=scoped['owners'], warehouses=list(retention.service.WAREHOUSES),
                basis='实际费用仅来自已确认月度原表，非付款状态；预测按当前超120天在仓数量、成品0.30元/个/月、子体0.10元/个/月及计划截止日折算。假设库存不变，不等同已批准留仓或实际账单；缺期限不计入已知预算，临界跨线费用另列。共同负责人视图金额不可相加。')
