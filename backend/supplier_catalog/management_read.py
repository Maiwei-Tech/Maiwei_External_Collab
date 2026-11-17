"""管理准备查询与完整证据导出，复用供应商库独立权限。"""
import json
from fastapi import HTTPException
from .store import read_db
from .service import metadata
from .management import ACTIONS
from purchase_negotiation.export import workbook


def ensure(meta):
    if 'management' not in meta:raise HTTPException(503,'当前快照尚未生成管理关联，请管理员重建供应商数据库')


def conditions(code,keyword,category):
    terms=[];params=[]
    if code:
        if code not in ACTIONS:raise HTTPException(422,'无效的管理线索类型')
        terms.append('code=?');params.append(code)
    if keyword.strip():
        word=keyword.strip().casefold().replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
        terms.append("search_text LIKE ? ESCAPE '\\'");params.append('%'+word+'%')
    if category:terms.append('category=?');params.append(category)
    return (' WHERE '+' AND '.join(terms) if terms else ''),params


def report(code='',keyword='',category='',page=1,page_size=20,path=None):
    clause,params=conditions(code,keyword,category)
    with read_db(path) as c:
        meta=metadata(c);ensure(meta)
        total=c.execute('SELECT count(*) FROM management_cases'+clause,params).fetchone()[0]
        rows=c.execute('''SELECT payload FROM management_cases'''+clause+'''
             ORDER BY CASE priority WHEN '优先核查' THEN 0 ELSE 1 END,
             CASE WHEN currency='CNY' THEN amount ELSE NULL END DESC,currency,sku,code LIMIT ? OFFSET ?''',params+[page_size,(page-1)*page_size]).fetchall()
        categories=[r[0] for r in c.execute('SELECT DISTINCT category FROM management_cases ORDER BY category')]
        return {'metadata':meta,'summary':meta['management'],'total':total,'page':page,'page_size':page_size,
                'items':[json.loads(r[0]) for r in rows],'actions':ACTIONS,'categories':categories}


def network(sku,currency='',path=None):
    with read_db(path) as c:
        meta=metadata(c);ensure(meta)
        sql='SELECT payload FROM product_networks WHERE sku=?';args=[sku]
        if currency:sql+=' AND currency=?';args.append(currency)
        rows=c.execute(sql+' ORDER BY currency',args).fetchall()
        if not rows:raise HTTPException(404,'当前分类快照未找到该精确SKU的采购或档案报价关联；请核对大小写和前导零，并在“数据与更新”查看快照范围。这不代表从未采购或没有供应商')
        return {'metadata':meta,'networks':[json.loads(r[0]) for r in rows]}


def export(code='',keyword='',category='',path=None):
    clause,args=conditions(code,keyword,category)
    with read_db(path) as c:
        meta=metadata(c);ensure(meta)
        cases=[json.loads(r[0]) for r in c.execute('SELECT payload FROM management_cases'+clause+' ORDER BY code,currency,sku',args)]
        keys=sorted({(r['sku'],r['currency']) for r in cases})
        networks=[json.loads(c.execute('SELECT payload FROM product_networks WHERE sku=? AND currency=?',key).fetchone()[0]) for key in keys]
    tasks=[['核查类型','SKU','商品名','币种','品类','近期采购供应商数','历史采购供应商数','采购参照供应商','参照选择口径','参照金额占比','近期完整采购金额','历史备选线索数','报价备选线索数','核查优先级']]
    for r in cases:tasks.append([r['title'],r['sku'],r['product_name'],r['currency'],r['category'],r['recent_sources'],r['history_sources'],r['anchor_supplier'],r['anchor_basis'],r['anchor_share'],r['recent_amount'],r['history_backup_count'],r['quote_backup_count'],r['priority']])
    nodes=[['SKU','币种','供应商ID','供应商','领星主档状态','关联角色','独立性线索','历史采购单数','最近下单','阶梯报价数','历史采购经办']]
    trades=[['SKU','供应商ID','采购单号','明细ID','下单时间','数量','单价','金额','币种','含税标识','税率','到货入库量','待到货量','历史采购经办']]
    quotes=[['SKU','供应商ID','币种','档案报价','阶梯MOQ','含税标识','税率','档案交期','产品档案更新时间']]
    exceptions=[['SKU','供应商ID','采购单','来源ID','原行号','不良数','数量口径','数量状态','异常原文','处理结果原文','来源链接']]
    warehouse=[['SKU','供应商ID','采购单','明细ID','来源类型','源记录ID','源状态','实点数量','异常数量','事件时间','关联方式']]
    for n in networks:
        for s in n['nodes']:nodes.append([n['sku'],n['currency'],s['id'],s['name'],s['erp_state'],'；'.join(s['roles']),s['independence'],s['historical_orders'],s['last_order'],s['quote_count'],'；'.join(s['operators'])])
        for r in n['trades']:trades.append([n['sku'],r['supplier_key'],r['order_sn'],str(r['item_id']),r['order_time'],r.get('quantity_real'),r.get('price'),r.get('amount'),n['currency'],r.get('is_tax'),str(r.get('tax_rate')),r.get('quantity_entry'),r.get('quantity_receive'),r.get('opt_realname')])
        for q in n['quotes']:quotes.append([q['sku'],q['supplier_id'],q['currency'],q.get('price'),q.get('moq'),q.get('is_tax'),str(q.get('tax_rate')),q.get('lead_days'),q.get('source_date')])
        for e in n['exceptions']:exceptions.append([n['sku'],e['supplier_id'],e['purchase_order'],e['source_id'],e['source_row'],e.get('bad_quantity'),e.get('quantity_scope'),e.get('quantity_status'),e.get('detail'),e.get('handling_result'),e.get('source_url')])
        for q in n.get('warehouse_quality',[]):warehouse.append([n['sku'],q['supplier_id'],q['order_sn'],str(q['item_id']),q['kind'],q['id'],q['status'],q.get('quantity_actual'),q.get('exception_quantity',q.get('quantity_exception')),q.get('qc_at',q.get('reported_at')),q['link_method']])
    readiness=[['管理能力','有证据数量','统计分母','当前可用程度','判定边界']]+[[r['title'],r['present'],r['total'],r['state'],r['meaning']] for r in meta['management']['coverage']]
    notes=[['项目','内容'],['快照时间',meta['generated_at']],['近期窗口',meta['management']['window_start']+' 至 '+meta['management']['window_end']],['关联版本',meta['management']['version']],['字段合同',meta.get('field_contract_source')]]
    notes.extend(['口径',n] for n in meta['management']['notes'])
    return workbook([('管理核查清单',tasks),('供应关系依据',nodes),('采购单据依据',trades),('档案报价依据',quotes),('异常原始依据',exceptions),('现场质量依据',warehouse),('能力与数据缺口',readiness),('管理关联口径',notes)])
