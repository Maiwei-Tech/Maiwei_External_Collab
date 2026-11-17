"""Pure calculations; facts and money never come from the language model."""
from collections import defaultdict, Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import statistics
from ..trends import monthly_trend
from ..formatting import display_number

FACTS_VERSION = '2026-11-02.facts-v7'
RULES_VERSION = '2026-11-04.strategy-v11'
WAREHOUSES = {8905:('jingpu','精铺'),15287:('puhuo','铺货'),13964:('australia','澳洲铺货'),8868:('shein','希音')}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',',':'), default=str, allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def numeric(value):
    try:
        d=Decimal(str(value));return float(d) if d.is_finite() else None
    except (ValueError,TypeError,InvalidOperation):return None


def stamp(value):
    if not value or str(value).startswith('0000'):return None
    try:return datetime.fromisoformat(str(value).replace('T',' ').replace('Z','+00:00')).replace(tzinfo=None)
    except ValueError:return None


def fmt(value):
    return display_number(value, '未知') if value is None or isinstance(value,(float,int,Decimal)) else str(value)


def context(row):
    flag=numeric(row.get('is_tax'));tax=numeric(row.get('tax_rate'))
    if flag not in (0,1) or tax is None:return None
    return (row.get('supplier_id'),int(flag),tax,str(row.get('model') or ''),str(row.get('attribute_json') or ''),row.get('quantity_per_case'))


def weighted(rows):
    qty=sum(numeric(r['quantity_real']) for r in rows)
    return sum(numeric(r['price'])*numeric(r['quantity_real']) for r in rows)/qty


def quantile(values, p):
    values=sorted(values)
    if not values:return None
    at=(len(values)-1)*p;lo=math.floor(at);hi=math.ceil(at)
    return values[lo]+(values[hi]-values[lo])*(at-lo)


def build_items(rows, scope, source, enrichments=None):
    enrichments=enrichments or {};unique={};issues=Counter()
    top_keys={(v['group'],v['sku'],v['currency']):v['rank'] for v in scope.get('top_keys',[])} if 'top_keys' in scope else None
    for row in rows:
        if str(row.get('status_text') or '').strip()=='已作废' or row.get('is_deleted'):continue
        key=(str(row['order_sn']),str(row['item_id']))
        if key in unique and canonical(unique[key])!=canonical(row):raise ValueError('采购明细唯一键冲突，不能生成方案')
        unique[key]=row
    groups=defaultdict(list);portfolios=defaultdict(list)
    for row in unique.values():
        sku=str(row.get('sku') or '').strip();q=numeric(row.get('quantity_real'))
        if row.get('wid') not in WAREHOUSES or not sku or q is None or q<=0:
            issues['unsupported_product_rows']+=1;continue
        groups[(row['wid'],sku,str(row.get('purchase_currency') or '未知币种'))].append(row)
        if stamp(row.get('order_time')):portfolios[(row.get('supplier_id'),row.get('supplier_name'),row.get('purchase_currency'))].append(row)
    out=[]
    for (wid,sku,currency),history in groups.items():
        top_key=(WAREHOUSES[wid][0],sku,currency)
        if top_keys is not None and top_key not in top_keys:continue
        history.sort(key=lambda r:(str(r['order_sn']),str(r['item_id'])))
        if scope.get('group','all') not in ('all',WAREHOUSES[wid][0]):continue
        ordered=sorted([r for r in history if stamp(r.get('order_time'))],key=lambda r:(stamp(r['order_time']),str(r['order_sn']),str(r['item_id'])))
        last=(ordered or history)[-1]
        if scope.get('sku') and sku!=scope['sku']:continue
        if scope.get('currency') and currency!=scope['currency']:continue
        needle=scope.get('keyword','').strip().casefold()
        if needle and needle not in ' '.join([sku,*[str(r.get('product_name') or '')+' '+str(r.get('supplier_name') or '') for r in history]]).casefold():continue
        metrics={};warnings=[];evidence=[]
        def metric(key,label,value,unit='',dimension='purchase'):
            metrics[key]={'label':label,'value':round(value,6) if isinstance(value,float) else value,'unit':unit,'dimension':dimension}
        metric('orders','已下单采购单数',len({r['order_sn'] for r in ordered}),'单')
        metric('quantity','已下单采购数量',sum(numeric(r['quantity_real']) for r in ordered),'采购单位')
        amounts=[numeric(r.get('amount')) for r in ordered]
        metric('spend','已下单商品金额',sum(amounts) if all(v is not None for v in amounts) else None,currency)
        metric('undated','尚无下单时间明细',len(history)-len(ordered),'条')
        if len(history)>len(ordered):warnings.append('尚无下单时间的记录保留在原始依据，未计入历史成交规模。')
        supplier_keys={(r.get('supplier_id'),r.get('supplier_name')) for r in ordered}
        metric('suppliers','本商品采购主档数',len(supplier_keys),'个','supply')
        metric('active_days','下单跨度', (stamp(ordered[-1]['order_time'])-stamp(ordered[0]['order_time'])).days if ordered else None,'天')
        valid=defaultdict(list)
        for r in ordered:
            ctx=context(r);p=numeric(r.get('price'))
            if ctx is not None and p is not None and p>0:valid[ctx].append(r)
        latest_ctx=context(ordered[-1]) if ordered else None
        comparable=valid.get(latest_ctx,[]) if latest_ctx is not None else []
        if len(valid)>1:warnings.append('存在不同供应商、税费或规格字段，价格稳定性仅按最近成交对应的同口径组计算。')
        if comparable:
            prices=[numeric(r['price']) for r in comparable];quantities=[numeric(r['quantity_real']) for r in comparable]
            mean=weighted(comparable);total=sum(quantities)
            cv=(sum(q*(p-mean)**2 for p,q in zip(prices,quantities))/total)**.5/mean*100
            metric('price_samples','同口径正价明细数',len(prices),'条','price')
            metric('latest_price','最近有效成交单价',numeric(comparable[-1]['price']),currency,'price')
            metric('price_min','同口径历史最低单价',min(prices),currency,'price')
            metric('price_max','同口径历史最高单价',max(prices),currency,'price')
            metric('price_cv','按采购数量加权的价格变异系数',cv,'%','price')
            metric('batch_min','同口径最小采购批量',min(quantities),'采购单位')
            metric('batch_max','同口径最大采购批量',max(quantities),'采购单位')
            metric('batch_median','同口径批量中位数',statistics.median(quantities),'采购单位')
            metric('batch_ratio','最大与最小批量比',max(quantities)/min(quantities),'倍')
            recent=comparable[-min(10,len(comparable)):]
            metric('reference_low','最近可比明细单价下四分位',quantile([numeric(r['price']) for r in recent],.25),currency,'price')
            metric('reference_high','最近可比明细单价中位数',statistics.median([numeric(r['price']) for r in recent]),currency,'price')
            minimum=min(prices);minimum_qty=sum(numeric(r['quantity_real']) for r in comparable if numeric(r['price'])==minimum)
            metric('min_price_volume_share','历史最低价对应数量占比',minimum_qty/total*100,'%','price')
            metric('price_span','同口径成交跨度',(stamp(comparable[-1]['order_time'])-stamp(comparable[0]['order_time'])).days,'天','price')
            metric('price_change','最近价格相对前期可比成交变化', (numeric(recent[-1]['price'])/weighted(comparable[:-1])-1)*100 if len(comparable)>1 else None,'%','price')
            metric('previous_weighted_price','最近一批之前同口径数量加权成交价',weighted(comparable[:-1]) if len(comparable)>1 else None,currency,'price')
            metric('comparable_quantity','当前价格口径历史采购数量',total,'采购单位')
            ranges={'supplier_id':comparable[-1].get('supplier_id'),'is_tax':latest_ctx[1],'tax_rate':latest_ctx[2],'model':latest_ctx[3],'attributes':latest_ctx[4],'quantity_per_case':latest_ctx[5]}
        else:
            ranges=None;warnings.append('没有可确认同税费口径的正价样本，不生成价格目标区间。')
        portfolio=portfolios.get((last.get('supplier_id'),last.get('supplier_name'),last.get('purchase_currency')),[]) if ordered else []
        pa=[numeric(r.get('amount')) for r in portfolio]
        metric('supplier_spend','该供应商在四仓同币种已下单商品金额',sum(pa) if all(a is not None for a in pa) else None,currency,'portfolio')
        metric('supplier_skus','该供应商在四仓同币种采购SKU数',len({str(r['sku']).strip() for r in portfolio}),'种','portfolio')
        metric('supplier_orders','该供应商在四仓同币种采购单数',len({r['order_sn'] for r in portfolio}),'单','portfolio')
        days=Counter(stamp(r['order_time']).date() for r in ordered)
        metric('same_day_extra_orders','同日超出首单的采购单数',sum(len({r['order_sn'] for r in ordered if stamp(r['order_time']).date()==d})-1 for d in days),'单','operations')
        po={r['order_sn']:r for r in ordered}
        metric('freight_orders','涉及非零表头运费的采购单数',sum(bool(numeric(r.get('shipping_price'))) for r in po.values()),'单','cost')
        metric('pending_lines','仍有待到货数量的采购明细',sum((numeric(r.get('quantity_receive')) or 0)>0 for r in ordered),'条','delivery')
        lead=[];tail=[]
        for r in ordered:
            a=stamp(r.get('first_receive_time'));b=stamp(r.get('last_receive_time'));o=stamp(r['order_time'])
            if a and 0<=(a-o).total_seconds()<=365*86400:lead.append((a-o).total_seconds()/86400)
            if a and b and 0<=(b-a).total_seconds()<=365*86400:tail.append((b-a).total_seconds()/86400)
        metric('arrival_samples','可用首次到货时间明细数',len(lead),'条','delivery')
        metric('arrival_median','已观察到的首次到货周期中位数',statistics.median(lead) if lead else None,'天','delivery')
        metric('arrival_p90','已观察到的首次到货周期P90（至少十条样本）',quantile(lead,.9) if len(lead)>=10 else None,'天','delivery')
        metric('due_samples','有预计到货日期明细数',sum(bool(stamp(r.get('expect_arrive_time'))) for r in ordered),'条','delivery')
        warnings.extend(['采购数量按原采购单位；规格、单位及交付条件仍需业务确认。','商品金额不等于结算支出；表头运费涉及整单，尚未分摊到本SKU。','库存、销量和已确认未来需求尚未接通，不能据此承诺加量或认定节省。','到货周期只描述有值样本；未到货订单同时列示，缺承诺交期不计算准时率。'])
        extra=enrichments.get((WAREHOUSES[wid][0],sku,currency),{})
        quotes=[]
        if ranges:
            for quote in extra.get('quotes',[]):
                p=numeric(quote.get('price'));moq=numeric(quote.get('moq'))
                if (quote.get('currency')==currency and numeric(quote.get('is_tax'))==ranges['is_tax']
                    and numeric(quote.get('tax_rate'))==ranges['tax_rate'] and p and p>0 and moq and moq>0
                    and moq<=metrics['batch_max']['value']):quotes.append(quote)
        low_quote=min(quotes,key=lambda q:numeric(q['price'])) if quotes else None
        metric('quote_price','可覆盖历史批量的档案最低正报价',numeric(low_quote['price']) if low_quote else None,currency,'quote')
        metric('quote_moq','该档案报价起订量',numeric(low_quote['moq']) if low_quote else None,'采购单位','quote')
        quality=list({(e['source_id'],e['source_row']):e for e in extra.get('exceptions',[])}.values())
        quality.sort(key=lambda e:(e['source_id'],e['source_row']))
        quotes.sort(key=lambda q:(str(q.get('supplier_id')),numeric(q['price']),numeric(q['moq'])))
        quality_ready=bool(extra.get('sources')) and all(s.get('status')=='ready' for s in extra['sources'])
        metric('quality_records','已获取的精确关联异常原行数',len({(e['source_id'],e['source_row']) for e in quality}) if quality_ready or quality else None,'条','quality')
        metric('quality_orders','已获取的关联异常采购单数',len({e['purchase_order'] for e in quality}) if quality_ready or quality else None,'单','quality')
        warnings.append('异常记录不能推算不良率；无异常也不能证明质量合格。')
        source_states=extra.get('sources',[])
        if not source_states or any(s.get('status')!='ready' for s in source_states):warnings.append('质量来源存在未接通、未同步或过期状态，异常依据可能不完整。')
        evidence=[{'id':f'P{i+1}','kind':'purchase','order_sn':r['order_sn'],'item_id':r['item_id'],'order_time':str(r.get('order_time') or ''),'supplier':r.get('supplier_name') or '未填写','quantity':numeric(r['quantity_real']),'price':numeric(r.get('price')),'amount':numeric(r.get('amount')),'currency':currency,'status':r.get('status_text') or '未知','is_tax':r.get('is_tax'),'tax_rate':str(r.get('tax_rate'))} for i,r in enumerate(history)]
        for e,r in zip(evidence,history):
            e.update(supplier_id=r.get('supplier_id'),first_receive_time=str(r.get('first_receive_time') or ''),last_receive_time=str(r.get('last_receive_time') or ''),expect_arrive_time=str(r.get('expect_arrive_time') or ''),pending_quantity=numeric(r.get('quantity_receive')),entry_quantity=numeric(r.get('quantity_entry')),model=r.get('model'),attributes=r.get('attribute_json'),quantity_per_case=r.get('quantity_per_case'))
        for e in quality:evidence.append({'id':f'Q{e["source_id"]}-{e["source_row"]}','kind':'quality',**{k:e.get(k) for k in ['source_id','source_row','purchase_order','detail','handling_result','replenishment','quantity_scope','bad_quantity','source_url']}})
        identity={'group':WAREHOUSES[wid][0],'warehouse':WAREHOUSES[wid][1],'sku':sku,'currency':currency}
        obj={'id':digest(identity)[:24],**identity,'name':last.get('product_name') or sku,'supplier':last.get('supplier_name') or '未填写供应商','supplier_id':last.get('supplier_id'),'metrics':metrics,'price_context':ranges,'warnings':warnings,'evidence':evidence,'quotes':quotes,'quality_sources':source_states,'facts_version':FACTS_VERSION,'rules_version':RULES_VERSION}
        from .commercial import enrich
        obj=enrich(obj)
        metrics=obj['metrics']
        if scope.get('start') and scope.get('end'):
            obj['monthly_trend'] = monthly_trend([e for e in evidence if e['kind']=='purchase'], scope['start'], scope['end'], scope.get('date_basis','order_time'))
            current = [e for e in obj['evidence'] if e['kind']=='purchase' and
                       (str(e.get('supplier_id'))==str(obj['supplier_id']) if e.get('supplier_id') is not None and obj.get('supplier_id') is not None
                        else e.get('supplier')==obj['supplier'] and e.get('supplier') not in ('',None,'未填写'))]
            obj['current_monthly_trend'] = monthly_trend(current, scope['start'], scope['end'], scope.get('date_basis','order_time'))
            comparison = obj['current_monthly_trend']['comparison']
            if comparison:
                for key, label, value, unit in [
                    ('volume_previous',comparison['previous_month']+'当前供方采购量',comparison['previous_quantity'],'采购单位'),
                    ('volume_latest',comparison['latest_month']+'当前供方采购量',comparison['latest_quantity'],'采购单位'),
                    ('volume_delta','最近完整月较上月当前供方采购增量',comparison['delta'],'采购单位'),
                    ('volume_growth','最近完整月较上月当前供方采购增幅',comparison['growth_percent'],'%')]:
                    metric(key,label,value,unit,'purchase')
                if comparison.get('baseline_month'):
                    metric('volume_baseline',comparison['baseline_month']+'当前供方采购量（三月对照）',comparison['baseline_quantity'],'采购单位','purchase')
                    metric('volume_baseline_delta','最近完整月较三月窗口首月当前供方采购增量',comparison['latest_quantity']-comparison['baseline_quantity'],'采购单位','purchase')
        obj['high_price'] = currency=='CNY' and (metrics.get('latest_price',{}).get('value') or 0)>15
        
        core={**obj,'quality_sources':[{'source_id':s.get('source_id'),'status':s.get('status')} for s in source_states]}
        
        
        obj['fingerprint']=digest({'item':core,'scope':{k:scope.get(k) for k in ('start','end','date_basis')},'purchase_source':source.get('contract')})
        if top_keys is not None:obj['top_rank']=top_keys[top_key]
        out.append(obj)
    out.sort(key=lambda i:(i['group'],i['sku'],i['currency']))
    return out,dict(issues)
