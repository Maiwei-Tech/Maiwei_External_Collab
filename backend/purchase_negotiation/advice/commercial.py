"""Procurement evidence, attributed to the supplier on the original purchase row."""
from collections import defaultdict
import re
import statistics
from .facts import numeric, stamp, quantile


ISSUES = [
    ('wrong', '错货/错规格', 'fulfillment', r'来错|发错|错货|货不对|错款|错规格'),
    ('appearance', '外观/色差', 'quality', r'色差|掉色|污渍|脏|刮痕|表面|胶水|开胶'),
    ('function', '功能/配件失效', 'quality', r'失灵|不亮|不响|无法使用|不能用|卡扣|断裂|破损|坏了|损坏'),
    ('material', '材质/做工', 'quality', r'材质|异味|脱线|开线|缝|做工|毛边'),
    ('defect', '不良（原文未细分）', 'quality', r'不良|瑕疵|质量问题'),
    ('short', '少货/未随货到达', 'fulfillment', r'来货少|少货|未随物流|没有随物流|未来货|缺货|漏发|少(?:了)?\s*\d'),
    ('extra', '多货', 'fulfillment', r'来货多|多货|多发|多(?:了)?\s*\d'),
]


def describe_issue(text):
    
    found = [(code, label, kind) for code, label, kind, pattern in ISSUES if re.search(pattern, text or '')]
    if any(kind == 'quality' or code == 'wrong' for code, _, kind in found):
        found = [value for value in found if value[0] not in ('short', 'extra')]
    return found or [('unspecified', '其他异常（需核实原因）', 'unknown')]


def enrich(item):
    """Works on frozen evidence too; never re-queries or alters an old report."""
    out = {**item, 'metrics': dict(item['metrics'])}
    evidence = [dict(e) for e in item.get('evidence', [])]
    out['evidence'] = evidence
    purchases = [e for e in evidence if e['kind'] == 'purchase']
    def current(e):
        if e.get('supplier_id') is not None and item.get('supplier_id') is not None:
            return str(e['supplier_id']) == str(item['supplier_id'])
        return e.get('supplier') == item.get('supplier') and e.get('supplier') not in ('', None, '未填写')
    by_po = defaultdict(list)
    for p in purchases:by_po[p['order_sn']].append(p)
    orders = [p for p in purchases if stamp(p.get('order_time')) and (p.get('quantity') or 0) > 0]
    active = [p for p in orders if current(p)]
    events = []
    for q in (e for e in evidence if e['kind'] == 'quality'):
        matches = by_po.get(q.get('purchase_order'), [])
        parties = {(p.get('supplier_id'), p.get('supplier')) for p in matches}
        role = 'current' if len(parties) == 1 and all(current(p) for p in matches) else 'historical' if len(parties) == 1 else 'unconfirmed'
        supplier = matches[0].get('supplier') if len(parties) == 1 else '供方归属待核对'
        types = describe_issue(q.get('detail', ''))
        state = 'reported_handled' if q.get('replenishment') in ('已补货', '不需要补货') else 'reported_pending' if q.get('replenishment') == '未补货' else 'unconfirmed'
        q.update(supplier=supplier, supplier_role=role, issue_types=[label for _, label, _ in types], handling_state=state)
        events.append({'id': q['id'], 'purchase_order': q.get('purchase_order'), 'supplier': supplier,
                       'supplier_role': role, 'types': [{'code': c, 'label': l, 'kind': k} for c, l, k in types],
                       'handling_state': state, 'purchase_ids': [p['id'] for p in matches]})
    out['quality_events'] = events
    def metric(key, label, value, unit='', dimension='purchase'):
        out['metrics'][key] = {'label': label, 'value': round(value, 6) if isinstance(value, float) else value, 'unit': unit, 'dimension': dimension}
    metric('current_orders', '当前供方本SKU已下单数', len({p['order_sn'] for p in active}), '单')
    metric('current_quantity', '当前供方本SKU已下单数量', sum(p['quantity'] for p in active), '采购单位')
    amounts = [p.get('amount') for p in active]
    metric('current_spend', '当前供方本SKU商品金额', sum(amounts) if all(a is not None for a in amounts) else None, item['currency'])
    ctx=item.get('price_context')
    comparable=[p for p in active if ctx and (numeric(p.get('price')) or 0)>0
                and numeric(p.get('is_tax'))==numeric(ctx.get('is_tax'))
                and numeric(p.get('tax_rate'))==numeric(ctx.get('tax_rate'))
                and str(p.get('model') or '')==str(ctx.get('model') or '')
                and str(p.get('attributes') or '')==str(ctx.get('attributes') or '')
                and p.get('quantity_per_case')==ctx.get('quantity_per_case')]
    out['comparable_purchase_ids']=[p['id'] for p in comparable]
    metric('price_orders', '当前供方同条件正价采购单数', len({p['order_sn'] for p in comparable}), '单', 'price')
    
    
    stages=[]
    for p in sorted(comparable,key=lambda p:(stamp(p['order_time']),p['id'])):
        price=round(numeric(p['price']),6)
        if not stages or stages[-1]['price']!=price:stages.append({'price':price,'rows':[]})
        stages[-1]['rows'].append(p)
    reduction=None
    if len(stages)>=2 and stages[-1]['price']<stages[-2]['price']:
        before,after=stages[-2:]
        
        if stamp(before['rows'][-1]['order_time'])<stamp(after['rows'][0]['order_time']):
            old_orders=len({p['order_sn'] for p in before['rows']})
            new_orders=len({p['order_sn'] for p in after['rows']})
            reduction={'from':before['price'],'to':after['price'],
                       'percent':(before['price']-after['price'])/before['price']*100,
                       'previous_orders':old_orders,'current_orders':new_orders,
                       'since':after['rows'][0]['order_time'][:10],
                       'repeated':old_orders>=2 and new_orders>=2}
    out['price_reduction']=reduction
    for key,label,value,unit in [
        ('price_drop_from','最近下调前一阶段同条件单价',reduction['from'] if reduction else None,item['currency']),
        ('price_drop_percent','最近同条件价格阶段下调幅度',reduction['percent'] if reduction else None,'%'),
        ('price_drop_previous_orders','下调前一价格阶段采购单数',reduction['previous_orders'] if reduction else None,'单'),
        ('price_drop_current_orders','最近下调后价格阶段采购单数',reduction['current_orders'] if reduction else None,'单')]:
        metric(key,label,value,unit,'price')
    quality_observed=item['metrics'].get('quality_records',{}).get('value') is not None
    for role, label in [('current', '当前供方'), ('historical', '历史其他供方'), ('unconfirmed', '归属待核')]:
        rows = [e for e in events if e['supplier_role'] == role]
        metric(role + '_issue_orders', '已获取'+label + '关联异常采购单数', len({e['purchase_order'] for e in rows}) if quality_observed or rows else None, '单', 'quality')
    physical = [e for e in events if e['supplier_role'] == 'current' and any(t['kind'] == 'quality' for t in e['types'])]
    fulfillment = [e for e in events if e['supplier_role'] == 'current' and any(t['kind'] == 'fulfillment' for t in e['types'])]
    metric('current_defect_orders', '已获取当前供方有物理质量异常的采购单数', len({e['purchase_order'] for e in physical}) if quality_observed or physical else None, '单', 'quality')
    metric('current_fulfillment_orders', '已获取当前供方有错少多货异常的采购单数', len({e['purchase_order'] for e in fulfillment}) if quality_observed or fulfillment else None, '单', 'quality')
    
    
    sources=item.get('quality_sources',[])
    coverage_ready=bool(sources) and all(s.get('status')=='ready' for s in sources)
    for role,label,group in [('current','当前供方',active),('historical','历史其他供方',[p for p in orders if not current(p)])]:
        pos={p['order_sn'] for p in group}
        if role=='historical':metric('historical_orders','历史其他供方本SKU已下单数',len(pos),'单')
        for suffix,predicate in [('issue',lambda e:True),('defect',lambda e:any(t['kind']=='quality' for t in e['types'])),('fulfillment',lambda e:any(t['kind']=='fulfillment' for t in e['types']))]:
            affected={e['purchase_order'] for e in events if e['supplier_role']==role and e['purchase_order'] in pos and predicate(e)}
            metric(role+'_'+suffix+'_order_share',label+{'issue':'异常','defect':'物理质量异常','fulfillment':'错少多货异常'}[suffix]+'登记覆盖采购单占比',len(affected)/len(pos)*100 if coverage_ready and pos else None,'%','quality')
    for code,label in [('short','少货'),('wrong','错货'),('extra','多货')]:
        rows=[e for e in events if e['supplier_role']=='current' and any(t['code']==code for t in e['types'])]
        metric('current_'+code+'_orders','已获取当前供方'+label+'关联采购单数',len({e['purchase_order'] for e in rows}) if quality_observed or rows else None,'单','quality')
    repeated = defaultdict(set)
    for event in physical:
        for typ in event['types']:
            code=typ['code']
            if code=='defect':
                raw=next(e.get('detail','') for e in evidence if e['id']==event['id'])
                cleaned=re.sub(r'\d+(?:\.\d+)?\s*(?:条|个|件|套|双|只|包)?','',raw)
                match=re.search(r'([\u4e00-\u9fff]{1,8})不良',cleaned)
                if not match:continue
                code+=':'+match[1]
            repeated[code].add(event['purchase_order'])
    metric('repeat_defect_orders', '已获取当前供方同类质量问题最多涉及的采购单数', max(map(len, repeated.values()), default=0) if quality_observed or physical else None, '单', 'quality')
    metric('current_pending_orders', '当前供方仍有待到货数量的采购单数', len({p['order_sn'] for p in active if (p.get('pending_quantity') or 0) > 0}), '单', 'delivery')
    lead = [(stamp(p['first_receive_time']) - stamp(p['order_time'])).total_seconds() / 86400 for p in active
            if stamp(p.get('first_receive_time')) and 0 <= (stamp(p['first_receive_time']) - stamp(p['order_time'])).total_seconds() <= 365 * 86400]
    metric('current_arrival_samples', '当前供方首次到货有效明细数', len(lead), '条', 'delivery')
    metric('current_arrival_median', '当前供方已观察首次到货周期中位数', statistics.median(lead) if lead else None, '天', 'delivery')
    metric('current_arrival_min', '当前供方已观察首次到货最短周期', min(lead) if lead else None, '天', 'delivery')
    metric('current_arrival_max', '当前供方已观察首次到货最长周期', max(lead) if lead else None, '天', 'delivery')
    metric('current_arrival_p90', '当前供方已观察首次到货周期P90（至少十条样本）', quantile(lead, .9) if len(lead)>=10 else None, '天', 'delivery')
    metric('current_due_samples', '当前供方有预计到货日期的明细数', sum(bool(stamp(p.get('expect_arrive_time'))) for p in active), '条', 'delivery')
    return out
