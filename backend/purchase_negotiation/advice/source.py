"""Reads existing sources only; never syncs, alters schemas or consumes queues."""
from collections import defaultdict
from datetime import datetime, timezone, timedelta
import json
import sqlite3
from fastapi import HTTPException

from ..schemas import ReportQuery
from ..service import period,aggregate,GROUPS
from ..source import read_lines
from ..associations import links_many
from .facts import WAREHOUSES,numeric


def load(request, progress=lambda _:None):
    query=ReportQuery(start=request.start,end=request.end,date_basis=request.date_basis)
    start,end=period(query)
    progress('读取完整采购明细，按首页同口径确定各仓Top榜')
    rows,watermark=read_lines(start,end,request.date_basis,extended=True)
    scope={**request.model_dump(mode='json'),'start':str(start),'end':str(end)}
    ranked=aggregate(rows,ReportQuery(start=start,end=end,date_basis=request.date_basis,group=request.group,scope='top',keyword=request.keyword),start,end,watermark)
    selected={(g['key'],i['sku'],i['currency']):i['rank'] for g in ranked['groups'] for i in g['items']
              if (not request.sku or i['sku']==request.sku) and (not request.currency or i['currency']==request.currency)}
    scope.update(top_keys=[{'group':g,'sku':s,'currency':c,'rank':rank} for (g,s,c),rank in selected.items()],
                 top_limits={g['key']:g['top'] for g in GROUPS if request.group in ('all',g['key'])})
    source={'purchase_watermark':str(watermark) if watermark else None,'read_at':datetime.now(timezone.utc).isoformat(),'contract':'advice-purchase-v1','date_basis':request.date_basis,'catalog':{'status':'unavailable'}}
    grouped=defaultdict(list)
    for row in rows:
        if row.get('wid') not in WAREHOUSES or str(row.get('status_text') or '').strip()=='已作废' or row.get('is_deleted'):continue
        sku=str(row.get('sku') or '').strip()
        if not sku or (numeric(row.get('quantity_real')) or 0)<=0:continue
        group=WAREHOUSES[row['wid']][0];currency=str(row.get('purchase_currency') or '未知币种')
        if (group,sku,currency) not in selected:continue
        if request.group not in ('all',group) or request.sku and request.sku!=sku or request.currency and request.currency!=currency:continue
        grouped[(group,sku,currency)].append(row)
    keys=list(grouped);extra={}
    for offset in range(0,len(keys),250):
        progress(f'关联产品与质量依据 {offset}/{len(keys)} 组')
        part=keys[offset:offset+250]
        linked=links_many([{'sku':k[1],'batches':[{'order_sn':r['order_sn']} for r in grouped[k]]} for k in part])
        for k,data in zip(part,linked):
            extra[k]={**data,'exceptions':[e for e in data['exceptions'] if e['kind']=='matched']}
    
    try:
        from supplier_catalog.store import read_db
        with read_db() as c:
            meta={k:json.loads(v) for k,v in c.execute("SELECT key,value FROM metadata WHERE key='generated_at'")}
            generated=datetime.fromisoformat(meta['generated_at'])
            fresh=datetime.now(timezone.utc)-generated.astimezone(timezone.utc)<=timedelta(days=7)
            source['catalog']={'status':'ready' if fresh else 'stale','generated_at':meta['generated_at']}
            if fresh:
                enabled={r[0] for r in c.execute("SELECT id FROM suppliers WHERE json_extract(payload,'$.erp_state')='启用'")}
                by_sku=defaultdict(list)
                for supplier,sku,payload in c.execute('SELECT supplier_id,sku,payload FROM quotes'):
                    if supplier in enabled:by_sku[sku].append(json.loads(payload))
                for key in keys:extra[key]['quotes']=[q for q in by_sku[key[1]] if q['currency']==key[2]]
    except (OSError,ValueError,KeyError,RuntimeError,sqlite3.Error,HTTPException):
        source['catalog']={'status':'unavailable'}
    return rows,scope,source,extra
