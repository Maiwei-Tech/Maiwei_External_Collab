"""管理准备关联：保留来源边界，输出核查任务线索，不作供应商准入或质量评级。"""
from collections import Counter,defaultdict
from datetime import date,datetime,timedelta
from decimal import Decimal,InvalidOperation
import re

VERSION='2026-10-29.management-v1'
ACTIONS={
 'develop_backup':'近期单源：缺少备选线索',
 'quote_backup':'近期单源：有档案报价候选',
 'history_backup':'近期单源：有历史采购候选',
 'compare_price':'近期多源：采购价差待核',
 'quote_price':'档案报价与采购价差待核',
 'entity_overlap':'多主档同信用代码待核',
 'quality_review':'近期采购：异常处理状态可复核',
}


def day(v):
    if isinstance(v,datetime):return v.date()
    if isinstance(v,date):return v
    try:return date.fromisoformat(str(v)[:10])
    except ValueError:return None


def number(v):
    try:
        d=Decimal(str(v));return d if d.is_finite() else None
    except (ValueError,InvalidOperation,TypeError):return None


def credit(p):
    raw=''.join(str((p.get('master') or {}).get('credit_code') or '').split()).upper()
    return raw if re.fullmatch('[0-9A-Z]{18}',raw) and len(set(raw))>1 else None


def context(r,currency_key='purchase_currency'):
    currency=r.get(currency_key) or '未知币种'
    tax=number(r.get('tax_rate'));flag=number(r.get('is_tax'))
    if currency=='未知币种' or tax is None or flag not in (0,1):return None
    return (currency,int(flag),format(tax.normalize(),'f'))


def analyze(profiles,products,ledger,quotes,metadata,exceptions=(),warehouse_quality=()):
    asof=day(metadata['generated_at']);start=asof-timedelta(days=89)
    suppliers={p['id']:p for p in profiles}
    valid=[];groups=defaultdict(list);qgroups=defaultdict(list);future=0
    for r in ledger:
        stamp=day(r.get('order_time'));qty=number(r.get('quantity_real'))
        if stamp and stamp>asof:future+=1;continue
        if not stamp or not r.get('sku') or qty is None or qty<=0:continue
        valid.append(r);groups[(str(r['sku']).strip(),r.get('purchase_currency') or '未知币种')].append(r)
    for q in quotes:qgroups[(q['sku'],q['currency'])].append(q)
    for key in qgroups:groups.setdefault(key,[])
    exception_skus=defaultdict(list)
    for e in exceptions:exception_skus[e['sku']].append(e)
    purchase_lines={(r['order_sn'].strip().upper(),str(r['item_id']),str(r.get('sku') or '').strip()):r for r in ledger}
    warehouse_skus=defaultdict(list);warehouse_matched=[]
    for q in warehouse_quality:
        key=(str(q.get('order_sn') or '').strip().upper(),str(q.get('item_id')),str(q.get('sku') or '').strip())
        r=purchase_lines.get(key)
        if not r or q.get('supplier_id') not in (None,'',0,'0') and str(q['supplier_id'])!=r['supplier_key']:continue
        entry=dict(q,supplier_id=r['supplier_key'],link_method='PO＋明细ID＋精确SKU')
        warehouse_skus[(key[2],r.get('purchase_currency') or '未知币种')].append(entry);warehouse_matched.append(entry)
    networks=[];cases=[];portfolio=defaultdict(lambda:Counter());operators=defaultdict(set)
    for r in valid:
        if r.get('opt_realname'):operators[r['supplier_key']].add(r['opt_realname'])
    def enabled(identity):return suppliers.get(identity,{}).get('erp_state')=='启用'
    def distinct(a,b):
        ca=credit(suppliers[a]);cb=credit(suppliers[b])
        return not(ca and cb and ca==cb)
    def stamp(r):return str(r.get('order_time') or '').replace('T',' '),str(r['order_sn']),str(r['item_id'])
    for (sku,currency),history in sorted(groups.items()):
        recent=[r for r in history if day(r['order_time'])>=start]
        ids={r['supplier_key'] for r in recent};old_ids={r['supplier_key'] for r in history}
        qlist=qgroups[(sku,currency)];all_ids=old_ids|{q['supplier_id'] for q in qlist}
        latest=max(recent,key=stamp) if recent else max(history,key=stamp) if history else None
        complete=currency!='未知币种' and all(number(r.get('amount')) is not None and number(r['amount'])>=0 for r in recent)
        spend=defaultdict(Decimal)
        for r in recent:
            amount=number(r.get('amount'))
            if amount is not None and amount>=0:spend[r['supplier_key']]+=amount
        total=sum(spend.values(),Decimal(0))
        anchor=max(ids,key=lambda i:(spend[i],i)) if ids and complete and total>0 else latest['supplier_key'] if latest else sorted(all_ids)[0]
        share=float(spend[anchor]/total) if recent and complete and total>0 else None
        old_candidates=sorted(i for i in old_ids-ids if enabled(i) and distinct(i,anchor))
        quote_candidates=sorted({q['supplier_id'] for q in qlist if q['supplier_id'] not in ids and enabled(q['supplier_id'])
            and distinct(q['supplier_id'],anchor) and (number(q.get('price')) or 0)>0 and (number(q.get('moq')) or 0)>0})
        contexts=defaultdict(dict)
        for r in recent:
            ctx=context(r)
            if ctx and (number(r.get('price')) or 0)>0:
                i=r['supplier_key'];old=contexts[ctx].get(i)
                if old is None or stamp(r)>stamp(old):contexts[ctx][i]=r
        comparisons=[]
        for ctx,by_supplier in sorted(contexts.items()):
            values=list(by_supplier.values())
            if len(values)<2:continue
            lo=min(values,key=lambda r:number(r['price']));hi=max(values,key=lambda r:number(r['price']))
            if not distinct(lo['supplier_key'],hi['supplier_key']):continue
            gap=float((number(hi['price'])/number(lo['price'])-1)*100)
            comparisons.append({'currency':ctx[0],'is_tax':ctx[1],'tax_rate':ctx[2],'low_supplier_id':lo['supplier_key'],
                'high_supplier_id':hi['supplier_key'],'low_price':float(number(lo['price'])),'high_price':float(number(hi['price'])),
                'gap_percent':round(gap,2),'low_order':lo['order_sn'],'high_order':hi['order_sn'],
                'low_quantity':lo['quantity_real'],'high_quantity':hi['quantity_real']})
        quote_reviews=[]
        for q in qlist:
            ctx=context(q,'currency');moq=number(q.get('moq'));price=number(q.get('price'))
            if not ctx or not moq or moq<=0 or not price or price<=0 or not enabled(q['supplier_id']):continue
            for current in contexts.get(ctx,{}).values():
                if q['supplier_id']!=current['supplier_key'] and not distinct(q['supplier_id'],current['supplier_key']):continue
                if moq>number(current['quantity_real']) or price>=number(current['price']):continue
                quote_reviews.append({'supplier_id':q['supplier_id'],'currency':currency,'is_tax':ctx[1],'tax_rate':ctx[2],
                    'price':float(price),'moq':float(moq),'source_date':q.get('source_date'),
                    'reference_supplier_id':current['supplier_key'],'reference_order':current['order_sn'],
                    'reference_price':float(number(current['price'])),'reference_quantity':current['quantity_real']})
        nodes=[]
        for i in sorted(all_ids):
            p=suppliers[i];trades=[r for r in history if r['supplier_key']==i];qr=[q for q in qlist if q['supplier_id']==i]
            nodes.append({'id':i,'name':p['name'],'erp_state':p.get('erp_state','状态未提供'),
                'roles':(['近90天采购'] if i in ids else ['历史采购'] if i in old_ids else [])+(['档案报价'] if qr else []),
                'independence':'同代码登记，主体待核' if i!=anchor and not distinct(i,anchor) else '代码登记未核验' if credit(p) else '缺少有效格式信用代码，独立性待核',
                'historical_orders':len({r['order_sn'] for r in trades}),
                'last_order':max((str(r['order_time']) for r in trades),default=None),'quote_count':len(qr),
                'backup_candidate':i in quote_candidates or i in old_candidates,
                'operators':sorted(operators[i])})
        product=products.get(sku,{})
        base={'sku':sku,'currency':currency,'product_name':product.get('name',''),'category':product.get('category','待核对'),
              'recent_sources':len(ids),'history_sources':len(old_ids),'recent_order_count':len({r['order_sn'] for r in recent}),
              'recent_amount':float(total) if recent and complete else None,'known_amount':float(total),
              'anchor_supplier_id':anchor,'anchor_supplier':suppliers[anchor]['name'],
              'anchor_basis':'仅档案报价，无采购参照' if latest is None else '近90天金额最大' if complete and total>0 else '最近下单参照（金额占比不可判定）',
              'anchor_share':share,'history_backup_count':len(old_candidates),'quote_backup_count':len(quote_candidates),
              'history_backup_ids':old_candidates,'quote_backup_ids':quote_candidates,
              'priority':'优先核查' if len(ids)==1 and suppliers[anchor].get('abc',{}).get(currency)=='A' else '常规核查'}
        network=dict(base,nodes=nodes,trades=sorted(history,key=stamp,reverse=True),quotes=qlist,
                     warehouse_quality=warehouse_skus[(sku,currency)],
                     price_comparisons=comparisons,quote_reviews=quote_reviews,
                     exceptions=[e for e in exception_skus[sku] if e['supplier_id'] in old_ids and
                       any(r['order_sn'].strip().upper()==str(e['purchase_order']).strip().upper() and r['supplier_key']==e['supplier_id'] for r in history)])
        codes=[]
        if len(ids)==1:
            if old_candidates:codes.append('history_backup')
            if quote_candidates:codes.append('quote_backup')
            if not old_candidates and not quote_candidates:codes.append('develop_backup')
        if any(p['gap_percent']>=10 for p in comparisons):codes.append('compare_price')
        if quote_reviews:codes.append('quote_price')
        recent_pos={(r['order_sn'].strip().upper(),r['supplier_key']) for r in recent}
        if any((str(e['purchase_order']).strip().upper(),e['supplier_id']) in recent_pos for e in network['exceptions']):
            codes.append('quality_review')
        entity_keys={credit(suppliers[i]) or 'id:'+i for i in ids}
        if len(entity_keys)<len(ids):codes.append('entity_overlap')
        for code in codes:cases.append(dict(base,code=code,title=ACTIONS[code]))
        for i in ids:
            portfolio[i]['recent_sku_groups']+=1
            if len(ids)==1:portfolio[i]['single_source_sku_groups']+=1
            if 'quote_backup' in codes:portfolio[i]['quote_backup_groups']+=1
            if 'history_backup' in codes:portfolio[i]['history_backup_groups']+=1
            if 'compare_price' in codes or 'quote_price' in codes:portfolio[i]['price_review_groups']+=1
        networks.append(network)
    coverage=[]
    def cover(key,title,present,total,state,meaning):
        coverage.append(dict(key=key,title=title,present=present,total=total,state=state,meaning=meaning))
    n=len(ledger)
    cover('credit','供应商主体独立性',sum(bool(credit(p)) for p in profiles),len(profiles),'待补齐','信用代码仅校验格式、未作工商核验；不同主档ID不等于独立法人。')
    cover('operators','历史采购经办',sum(bool(r.get('opt_realname')) for r in ledger),n,'可追溯','只支持历史经办追溯，当前管理负责人仍需明确指派。')
    cover('due','预计到货日期',sum(bool(day(r.get('expect_arrive_time'))) for r in ledger),n,'不足以评价','实际到货事件时间未接通，不能计算准交率。')
    cover('pending','待到货量字段',sum(number(r.get('quantity_receive')) is not None for r in ledger),n,'当前状态可用','quantity_receive为待到货量，0不能当成未收货。')
    cover('entry','到货入库量字段',sum(number(r.get('quantity_entry')) is not None for r in ledger),n,'当前状态可用','quantity_entry为到货入库量，不代表到货事件时间。')
    cover('return','有正退换货数量的采购行',sum((number(r.get('quantity_return')) or 0)>0 or (number(r.get('quantity_exchange')) or 0)>0 for r in ledger),n,'不足以评价','零值只代表当前采购行字段，无完整退换货单据不能判定零退货率。')
    cover('qc','有正质检量的采购行',sum((number(r.get('quantity_qc')) or 0)>0 for r in ledger),n,'不足以评价','缺正式IQC批次、结论与检验分母，不能生成质量排名。')
    state=(metadata.get('warehouse_quality_source') or {}).get('status','unavailable')
    cover('warehouse','现场质检/异常原始记录',len(warehouse_matched),len(warehouse_quality),'可回链试点' if state=='ready' else '来源未接通',
          '仅按PO＋明细ID＋精确SKU匹配，且校验源供应商ID；质检完成不等于合格，已关闭只表示该异常系统状态。')
    stats={'historical_sku_groups':sum(r['history_sources']>0 for r in networks),'historical_single_source':sum(r['history_sources']==1 for r in networks),
           'quote_only_sku_groups':sum(r['history_sources']==0 for r in networks),
           'recent_sku_groups':sum(r['recent_sources']>0 for r in networks),'recent_single_source':sum(r['recent_sources']==1 for r in networks),
           'actions':dict(Counter(r['code'] for r in cases)),'future_order_rows':future}
    for p in profiles:p['management']=dict(portfolio[p['id']],historical_operators=sorted(operators[p['id']]))
    summary={'version':VERSION,'window_start':str(start),'window_end':str(asof),'stats':stats,'coverage':coverage,
        'notes':['单源与备选按精确SKU和币种关联；统计单位为SKU与币种组合。近期为快照日及前89天。',
        '报价候选须主档启用且价格、MOQ为正；档案报价不是确认供货能力或有效期承诺。',
        '同信用代码的主档不作为独立备选；代码缺失时保留候选但明确主体独立性待核，不凭相近公司名合并。',
        '采购比价只比较近90天同币种、含税标识、税率下各供应商最近正单价；数量、规格、单位和交付条件仍须核对。',
        '档案价核查另要求MOQ覆盖参照采购批量；产品档案更新时间不是报价有效期，不计算已实现降本。',
        '异常线索只表示近期采购单有关联资料，不认定问题未关闭；处理状态与整改验收须结构化复核。',
        '没有近期采购不等于没有未来需求；单源线索不自动触发换供应商、下单或供应商联系。']}
    return networks,cases,summary
