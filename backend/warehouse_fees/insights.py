"""Evidence-based homepage comparisons. Financial accounting remains unchanged."""

from fastapi import HTTPException

from warehouse_fees import analysis, evidence, parser, service


def drill(row):
    return dict(exact_conditions=True, group_match=True, **{key: ('' if field == 'group' and row.get(field) == '未提供组别' else row.get(field, '')) for key, field in {
        'month': 'month', 'project': 'project', 'fee_type': 'feeType', 'group': 'group', 'owner': 'owner',
        'warehouse': 'warehouse', 'source_sheet': 'sheet', 'new_product': 'newProduct',
        'grade': 'grade', 'product_type': 'productType'}.items()})


def build(data, monthly, month, fee_type, condition):
    rows = data['items']
    groups = data['groups']
    conditions = sorted({(r['sheet'], r['newProduct'], r['grade'], r['productType'], r['warehouse'], r['project']) for r in groups})
    
    options = [{'key': str(i), 'label': ' / '.join(p or '未提供' for p in key), 'fields': dict(zip(('source_sheet', 'new_product', 'grade', 'product_type', 'warehouse', 'project'), key))} for i, key in enumerate(conditions)]
    default = max(options, key=lambda o: sum(tuple(r[k] for k in ('sheet', 'newProduct', 'grade', 'productType', 'warehouse', 'project')) == conditions[int(o['key'])] for r in groups)) if options else None
    chosen = next((o for o in options if o['key'] == condition), default)
    def same(row):
        return chosen is not None and all(row.get(field) == value for field, value in zip(('sheet', 'newProduct', 'grade', 'productType', 'warehouse', 'project'), conditions[int(chosen['key'])]))
    
    bars = [dict(r, drill=drill(r), label=r['group'] + ((' / ' + r['owner']) if r['owner'] else '')) for r in groups if same(r)]
    for row in bars:
        if row.get('missingQuantities'):
            row['quantity'] = None
    units = [r for r in bars if r['unitAmount'] is not None]
    units.sort(key=lambda r: evidence.number(r['amount']) / evidence.number(r['quantity']), reverse=True)
    suggestions = []
    def add(title, basis, action, target, category):
        suggestions.append(dict(title=title, basis=basis, action=action, drill=target, category=category))
    for item in data['issues']:
        if item['status'] == '汇总与明细有差异':
            target = dict(month=item['month'], project=item['project'], fee_type=item['feeType'], q=item['sku'])
            add('核对SKU汇总与作业依据', f"{item['sku']}：费用差异{item['amountDifference'] or '未具备完整金额'}元，数量差异{item['quantityDifference'] or '未具备完整数量'}；原核算{item['amount']}元。", '核对SKU归属、原文件行和作业数量；确认前不改账。', target, '汇总差异')
            if len(suggestions) >= 3:
                break
    seen = set()
    for row in rows:
        warning = row.get('activityWarning')
        key = (row['sku'], row['sheet'])
        if warning and key not in seen:
            seen.add(key)
            target = dict(drill(row), q=row['sku'])
            target.pop('group', None); target.pop('owner', None); target['group_match'] = False
            add('核对同SKU收费依据', f"{row['sku']}，{row['sheet']}第{row['sourceRow']}行：{warning}。", '查看对应作业，核查固定单费、数量及包装要求；不自动认定重复收费或涨价。', target, '作业差异')
            if len(seen) >= 3:
                break
    incomplete = [r for r in rows if r['amount'] is None]
    if incomplete:
        row = incomplete[0]
        add('补齐费用依据', f"当前费用类型有{len(incomplete)}条作业未提供逐行费用，例如{row['sku']}，{row['sheet']}第{row['sourceRow']}行。", '核对原汇总及收费说明；暂保留空白，不按数量分摊。', dict(drill(row), q=row['sku']), '依据缺失')
    if units:
        item = units[0]
        add('优先复核单位费用较高的作业', f"当前相同条件下，{item['group']} / {item['owner'] or '未提供负责人'}：费用{item['amount']}元，数量{item['quantity']}，平均单位费用{item['unitAmount']}元。", '先核对商品结构、子体个数、固定单费和包装工序，再判断是否有优化空间；不是收费异常结论。', item['drill'], '成本复核')
    missing = next((r for r in data['issues'] if r['status'] in {'缺少业务明细', '明细不在核算表中'}), None)
    if missing:
        add('补齐汇总与作业的对应依据', f"{missing['sku']}：{missing['status']}，原核算费用{missing['amount'] or '未提供'}元。", '核对原表SKU及是否存在替代/组合关系，不自动替换SKU或重新归账。', dict(month=missing['month'], project=missing['project'], fee_type=missing['feeType'], q=missing['sku']), '关联缺口')
    previous = next((r for r in monthly.get('byType', []) if r['type'] == fee_type), None)
    if previous and previous['quantityImpact'] is not None:
        add('解释本月费用变化', f"较{monthly['previousMonth']}变化{previous['changeAmount']}元，其中数量影响{previous['quantityImpact']}元，平均单位费用及商品结构影响{previous['unitImpact']}元。", '先区分业务量变化，再复核商品结构及收费依据，不把全部费用增长归为涨价。', dict(month=month, fee_type=fee_type), '月度变化')
    return dict(month=month, feeType=fee_type, feeName=parser.TYPES[fee_type], conditions=options,
                condition=chosen['key'] if chosen else '', groups=bars, units=units,
                suggestions=suggestions, warnings=data['warnings'],
                missingAmounts=len(incomplete), activityCount=len(rows),
                note='组别对比采用业务明细，原费用总额仍按核算表。相同条件限定作业来源、仓库、新老品、评级及产品类型；未记录的包装工序/固定费用仍可能不同。建议仅用于核查，不自动改账。')


def overview(month='', project='', batch_id='', admin=False, fee_type='qc', condition='', access=None):
    if fee_type not in parser.TYPES:
        raise HTTPException(422, '费用类型不支持')
    dashboard=service.dashboard(month=month, project=project, batch_id=batch_id, admin=admin, access=access)
    restricted=access is not None and not access.unrestricted
    selected_month = month
    if not selected_month and not batch_id:
        if restricted:
            selected_month=max(dashboard['months'],default='')
        else:
            with service.session() as db:
                from warehouse_fees.models import FeePeriod as Period
                allowed=service.selected(db,project=project).with_entities(Period.month).distinct().all()
                selected_month=max((m for m, in allowed),default='')
    if batch_id:
        
        selected_month = ''
    all_data = analysis.activities(page=0, month=selected_month, project=project, batch_id=batch_id, admin=admin, access=access)
    data = dict(all_data, **{key: [r for r in all_data[key] if r['feeType'] == fee_type] for key in ('items', 'groups', 'issues')})
    current = service.dashboard(month=selected_month, project=project, batch_id=batch_id, admin=admin, access=access)
    result = build(data, current, selected_month, fee_type, condition)
    if restricted:
        result['scopeNote']=current['scopeNote']
    from warehouse_fees import attention
    result['attention'] = attention.build(all_data, access=access)
    result['ownerScope'] = {'kind': access.kind if access is not None else 'all',
                            'options': [person.name for person in access.members] if restricted else []}
    result['ownerTotals'] = service.owner_totals(month=month, project=project, batch_id=batch_id, admin=admin, access=access)
    if restricted:
        for row in result['groups']:
            row['ownerNames']=list(access.person_names(row.get('owner')))
    for suggestion in result['suggestions']:
        if suggestion['category'] == '月度变化':
            suggestion['drill']['project'] = project
    if restricted:
        from collections import defaultdict
        from decimal import Decimal
        values=defaultdict(list)
        for row in analysis.activities(page=0, project=project, fee_type=fee_type, access=access)['items']:
            values[row['month']].append(row)
        result['trend']=[dict(month=m,
            amount=evidence.money(sum((evidence.number(r['amount']) or Decimal(0) for r in rows),Decimal(0))) if any(r['amount'] is not None for r in rows) else None,
            quantity=evidence.money(sum((evidence.number(r['quantity']) or Decimal(0) for r in rows),Decimal(0))) if all(r['quantity'] is not None for r in rows) else None,
            drill=dict(month=m,project=project,fee_type=fee_type)) for m,rows in sorted(values.items())]
        return result
    with service.session() as db:
        service.ready(db)
        query = service.selected(db, project=project, fee_type=fee_type)
        from sqlalchemy import func
        from warehouse_fees.models import FeePeriod as Period
        if batch_id:
            
            result['trend'] = []
        else:
            values = query.with_entities(Period.month, func.sum(service.Line.amount), func.sum(service.Line.quantity), func.count(), func.count(service.Line.quantity)).group_by(Period.month).order_by(Period.month).all()
            result['trend'] = [dict(month=m, amount=evidence.money(a), quantity=evidence.money(q) if n == nq else None, drill=dict(month=m, project=project, fee_type=fee_type)) for m, a, q, n, nq in values]
    return result
