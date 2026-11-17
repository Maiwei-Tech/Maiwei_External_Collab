"""快照查询、分类分布、证据与导出；SQL筛选全部数据后分页。"""
import json
import logging
import os
from contextlib import contextmanager
from time import perf_counter
from uuid import uuid4
from .store import read_db
from .reporting import aggregate, global_options
from purchase_negotiation.export import workbook

logger=logging.getLogger(__name__)


@contextmanager
def _read_metrics(operation):
    rid=uuid4().hex;started=perf_counter();metrics={}
    logger.info('catalog_read_start rid=%s pid=%s operation=%s',rid,os.getpid(),operation)
    try:
        yield metrics
    except Exception:
        logger.exception('catalog_read_error rid=%s pid=%s operation=%s elapsed_ms=%.1f',
                         rid,os.getpid(),operation,(perf_counter()-started)*1000)
        raise
    else:
        logger.info('catalog_read_done rid=%s pid=%s operation=%s elapsed_ms=%.1f metrics=%s',
                    rid,os.getpid(),operation,(perf_counter()-started)*1000,metrics)


def metadata(c):return {r['key']:json.loads(r['value']) for r in c.execute('SELECT * FROM metadata')}


def where(filters):
    terms=[];args=[]
    for key in ('purchase_state','activity','focus','confidence'):
        if filters.get(key):terms.append('s.'+key+'=?');args.append(filters[key])
    if filters.get('keyword'):
        word=filters['keyword'].strip().casefold().replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
        terms.append("s.search_text LIKE ? ESCAPE '\\'");args.append('%'+word+'%')
    if filters.get('category'):
        if filters['category']=='未关联产品':
            terms.append('s.main_category=?');args.append(filters['category'])
        else:
            terms.append('''EXISTS(SELECT 1 FROM supplier_products sp JOIN products p ON p.sku=sp.sku
                             WHERE sp.supplier_id=s.id AND p.category=?)''');args.append(filters['category'])
    if filters.get('abc'):
        terms.append("EXISTS(SELECT 1 FROM json_each(s.payload,'$.abc') j WHERE j.value=?)");args.append(filters['abc'])
    if filters.get('erp_state'):
        terms.append("json_extract(s.payload,'$.erp_state')=?");args.append(filters['erp_state'])
    if filters.get('flag'):
        terms.append("EXISTS(SELECT 1 FROM json_each(s.payload,'$.flags') j WHERE j.value=?)");args.append(filters['flag'])
    return (' WHERE '+' AND '.join(terms) if terms else ''),args


def report(filters,page=1,page_size=50,path=None):
    clause,args=where(filters)
    with _read_metrics('report') as metrics,read_db(path) as c:
        meta=metadata(c)
        started=perf_counter()
        total,summary=aggregate(c,meta,clause,args)
        metrics['aggregate_ms']=round((perf_counter()-started)*1000,1)
        started=perf_counter()
        
        raw=c.execute('SELECT s.payload FROM (SELECT s.id FROM suppliers s'+clause+
                      ' ORDER BY s.amount_cny DESC,s.id LIMIT ? OFFSET ?) page_ids'+
                      ' JOIN suppliers s ON s.id=page_ids.id ORDER BY s.amount_cny DESC,s.id',
                      [*args,page_size,(page-1)*page_size]).fetchall()
        profiles=[json.loads(r['payload']) for r in raw]
        metrics['page_ms']=round((perf_counter()-started)*1000,1)
        started=perf_counter()
        options=global_options(c,meta)
        metrics.update(options_ms=round((perf_counter()-started)*1000,1),total=total,decoded_profiles=len(profiles))
    return {'metadata':meta,'total':total,'page':page,'page_size':page_size,
            'items':profiles,'options':options,'summary':summary}


def summary(filters,path=None):
    """采购议价摘要只读聚合，不读取供应商明细或筛选选项。"""
    clause,args=where(filters)
    with _read_metrics('summary') as metrics,read_db(path) as c:
        meta=metadata(c)
        total,result=aggregate(c,meta,clause,args)
        metrics.update(total=total,decoded_profiles=0)
    return {'metadata':meta,'total':total,'summary':result}


def detail(identity,page=1,page_size=20,path=None,view='all',keyword=''):
    from fastapi import HTTPException
    if view not in ('all','products','purchases','quotes','exceptions'):
        raise HTTPException(422,'无效的供应商依据类型')
    if not 1 <= page_size <= 100 or page < 1:
        raise HTTPException(422,'无效的分页范围')
    with read_db(path) as c:
        row=c.execute('SELECT payload FROM suppliers WHERE id=?',(identity,)).fetchone()
        if row is None:raise HTTPException(404,'供应商不在当前快照中')
        profile=json.loads(row[0])
        counts={key:c.execute('SELECT COUNT(*) FROM '+table+' WHERE supplier_id=?',(identity,)).fetchone()[0]
                for key,table in (('products','supplier_products'),('purchases','purchase_records'),('quotes','quotes'),('exceptions','exceptions'))}
        count=counts['purchases'];products=[];purchases=[];quotes=[];exceptions=[]
        total=counts.get(view,0)
        if view in ('all','products'):
            clause=' WHERE sp.supplier_id=?';args=[identity]
            if keyword.strip():
                word=keyword.strip().casefold().replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
                clause+=" AND (LOWER(p.sku) LIKE ? ESCAPE '\\' OR LOWER(json_extract(p.payload,'$.name')) LIKE ? ESCAPE '\\')"
                args += ['%'+word+'%']*2
            total=c.execute('SELECT COUNT(*) FROM supplier_products sp JOIN products p ON p.sku=sp.sku'+clause,args).fetchone()[0] if view=='products' else total
            order='sp.kind,p.sku' if view=='all' else "CASE WHEN sp.kind='采购' THEN 0 ELSE 1 END,p.sku,sp.kind"
            sql='SELECT p.payload,sp.kind FROM supplier_products sp JOIN products p ON p.sku=sp.sku'+clause+' ORDER BY '+order
            if view!='all':sql+=' LIMIT ? OFFSET ?';args += [page_size,(page-1)*page_size]
            products=[dict(json.loads(r['payload']),kind=r['kind']) for r in c.execute(sql,args)]
        if view in ('all','purchases'):
            purchases=[json.loads(r[0]) for r in c.execute('''SELECT payload FROM purchase_records WHERE supplier_id=?
                ORDER BY json_extract(payload,'$.order_time') DESC,order_sn DESC,item_id DESC LIMIT ? OFFSET ?''',(identity,page_size,(page-1)*page_size))]
        for key,order in (('quotes','sku,rowid'),('exceptions','source_id,source_row')):
            if view not in ('all',key):continue
            sql='SELECT payload FROM '+key+' WHERE supplier_id=? ORDER BY '+order
            args=[identity]
            if view!='all':sql+=' LIMIT ? OFFSET ?';args += [page_size,(page-1)*page_size]
            rows=[json.loads(r[0]) for r in c.execute(sql,args)]
            if key=='quotes':quotes=rows
            else:exceptions=rows
        return {'profile':profile,'products':products,'purchase_total':count,'purchases':purchases,'quotes':quotes,
                'exceptions':exceptions,'page':page,'page_size':page_size,'metadata':metadata(c),'counts':counts,'total':total,'view':view}


def export(filters,path=None):
    clause,args=where(filters)
    with read_db(path) as c:
        meta=metadata(c)
        profiles=[json.loads(r[0]) for r in c.execute('SELECT s.payload FROM suppliers s'+clause+' ORDER BY s.amount_cny DESC,s.id',args)]
        relations=[(r['supplier_id'],r['kind'],json.loads(r['payload'])) for r in c.execute('''SELECT sp.supplier_id,sp.kind,p.payload
            FROM supplier_products sp JOIN suppliers s ON s.id=sp.supplier_id JOIN products p ON p.sku=sp.sku'''+clause+' ORDER BY s.id,p.sku',args)]
    summary=[['供应商ID','供应商名称','主供应品类','分类置信度','主类SKU占比','品类集中度','采购关联阶段','合作活跃度','采购单数','已下单单数','采购SKU数','报价SKU数','最近下单时间','分币种已知金额','分币种ABC','管理标签','内部原等级','分类快照时间']]
    for p in profiles:
        summary.append([p['id'],p['name'],p['main_category'],p['confidence'],p['main_share'],p['focus'],p['purchase_state'],p['activity'],p['order_count'],p['ordered_count'],p['sku_count'],p['quoted_sku_count'],p['last_order'],json.dumps(p['amounts'],ensure_ascii=False),json.dumps(p['abc'],ensure_ascii=False),'；'.join(p['flags']),(p['master'] or {}).get('level_text'),meta['generated_at']])
    evidence=[['供应商ID','关系类型','SKU','商品名称','原产品档案类目','统一品类','置信度','分类方法','命中依据','其他候选','开发人']]
    for identity,kind,p in relations:evidence.append([identity,kind,p['sku'],p['name'],p['erp_category'],p['category'],p['confidence'],p['method'],p['evidence'],'；'.join(p['candidates']),p['developer']])
    notes=[['项目','内容'],['规则版本',meta['rule_version']],['数据范围',meta['scope']],['快照时间',meta['generated_at']],['采购同步水位',meta['source_watermark']],['采购起始',meta['purchase_start']],['采购截止',meta['purchase_end']]]
    notes.extend(['口径',n] for n in meta['notes'])
    return workbook([('供应商分类',summary),('产品分类与关联依据',evidence),('分类口径',notes)])
