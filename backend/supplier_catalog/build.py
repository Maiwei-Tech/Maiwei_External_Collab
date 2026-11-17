"""将只读业务证据组织为可追溯供应商库，落本地派生SQLite，不改领星或门户主库。"""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4
from .rules import classify_product
from .source import MASTER_FIELDS


def dumps(value):
    return json.dumps(value, ensure_ascii=False, default=lambda v: float(v) if isinstance(v,Decimal) else v.isoformat(), separators=(',',':'))


def num(v):
    try:
        x=Decimal(str(v)); return x if x.is_finite() else None
    except (InvalidOperation,ValueError,TypeError): return None


def sid(value, name=''):
    if value not in (None,'',0,'0'): return str(value)
    return 'missing:'+hashlib.sha256(str(name).encode()).hexdigest()[:16]


def parsed(v, fallback):
    if isinstance(v,str):
        try: return json.loads(v)
        except ValueError: return fallback
    return v if v is not None else fallback


def build_data(masters, rows, products, mappings, exceptions, today=None):
    today=today or date.today()
    profiles={}; product_map={}; quotes=[]; relation={}; seen=set(); ledger=[]
    def profile(identity,name):
        return profiles.setdefault(identity,{'id':identity,'name':name or '未填写供应商','master':None,
            'aliases':set(),'orders':set(),'ordered':set(),'skus':set(),'quoted_skus':set(),'amounts':defaultdict(Decimal),
            'missing_amounts':Counter(),'currencies':set(),'warehouses':set(),'developers':set(),
            'categories':Counter(),'quote_categories':Counter(),'flags':set(),'exception_keys':set(),
            'first_order':None,'last_order':None,'overdue_records':0,'return_records':0,'pending_arrival_records':0,
            'price_variation_skus':set(),'multi_supplier_skus':set()})
    for m in masters:
        clean={key:m.get(key) for key in MASTER_FIELDS}
        p=profile(sid(clean['supplier_id']),clean['supplier_name']);p['master']=clean
    for r in products:
        sku=str(r.get('sku') or '').strip()
        if not sku or sku in product_map: continue
        cat=classify_product(r.get('product_name'),r.get('category_name'),mappings)
        product_map[sku]={'sku':sku,'name':r.get('product_name') or '', 'erp_category':r.get('category_name') or '',
                         'developer':r.get('product_developer') or '', 'updated_at':r.get('updated_at'),**cat}
        for s in parsed(r.get('supplier_quote'),[]):
            if not isinstance(s,dict) or not s.get('supplier_id'): continue
            identity=sid(s['supplier_id']);p=profile(identity,s.get('supplier_name'));p['quoted_skus'].add(sku)
            if s.get('supplier_name'): p['aliases'].add(s['supplier_name'])
            relation[(identity,sku,'报价')]=True
            for q in s.get('quotes') or []:
                for step in q.get('step_prices') or []:
                    quotes.append({'supplier_id':identity,'sku':sku,'currency':q.get('currency') or '未知币种',
                      'is_tax':q.get('is_tax'),'tax_rate':q.get('tax_rate'),'moq':step.get('moq'),
                      'price':step.get('price_with_tax'),'lead_days':s.get('quote_cg_delivery'),
                      'is_primary':s.get('is_primary'),'source_date':r.get('updated_at')})
    sku_suppliers=defaultdict(set);price_groups=defaultdict(list);po_sku=defaultdict(set)
    for source in rows:
        r=dict(source);unique=(r['order_sn'],r['item_id'])
        if unique in seen or str(r.get('status_text') or '').strip()=='已作废': continue
        seen.add(unique)
        identity=sid(r.get('supplier_id'),r.get('supplier_name'));r['supplier_key']=identity;ledger.append(r)
        p=profile(identity,r.get('supplier_name'))
        if r.get('supplier_name'):p['aliases'].add(r['supplier_name'])
        p['orders'].add(r['order_sn']);p['warehouses'].add(r.get('ware_house_name') or str(r.get('wid')))
        sku=str(r.get('sku') or '').strip()
        if not sku:p['flags'].add('存在缺SKU采购行')
        else:
            p['skus'].add(sku);relation[(identity,sku,'采购')]=True
            po_sku[(r['order_sn'].strip().upper(),sku)].add(identity)
            if sku not in product_map:
                product_map[sku]={'sku':sku,'name':r.get('product_name') or '', 'erp_category':'','developer':'','updated_at':None,
                                 **classify_product(r.get('product_name'))}
        if r.get('order_time'):
            stamp=r['order_time'];p['ordered'].add(r['order_sn'])
            p['first_order']=min(p['first_order'],stamp) if p['first_order'] else stamp
            p['last_order']=max(p['last_order'],stamp) if p['last_order'] else stamp
            currency=r.get('purchase_currency') or '未知币种';amount=num(r.get('amount'));p['currencies'].add(currency)
            if amount is None:p['missing_amounts'][currency]+=1
            elif amount<0:p['flags'].add('存在负采购金额');p['missing_amounts'][currency]+=1
            else:p['amounts'][currency]+=amount
            if sku and (num(r.get('quantity_real')) or 0)>0:sku_suppliers[(sku,currency)].add(identity)
            price=num(r.get('price'))
            if sku and price and price>0:
                price_groups[(identity,sku,currency,r.get('is_tax'),str(r.get('tax_rate')))].append(price)
            pending=num(r.get('quantity_receive'))
            if pending is not None and pending>0:p['pending_arrival_records']+=1
            if pending is not None and pending>0 and r.get('expect_arrive_time') and r['expect_arrive_time'].date()<today:
                p['overdue_records']+=1
        if (num(r.get('quantity_return')) or 0)>0 or (num(r.get('quantity_exchange')) or 0)>0:p['return_records']+=1
        if num(r.get('price')) is None or num(r.get('price'))<=0:p['flags'].add('存在零价或缺价')
    for (identity,sku,*_), prices in price_groups.items():
        if len(prices)>=2 and max(prices)/min(prices)>=Decimal('1.15'):profiles[identity]['price_variation_skus'].add(sku)
    for (sku,_),ids in sku_suppliers.items():
        if len(ids)>1:
            for identity in ids:profiles[identity]['multi_supplier_skus'].add(sku)
    linked_exceptions=[]
    for e in exceptions:
        po=str(e.get('purchase_order') or '').strip().upper();sku=e.get('sku')
        if not po:continue
        for identity in po_sku.get((po,sku),()):
            profiles[identity]['exception_keys'].add((e['source_id'],e['source_row']))
            linked_exceptions.append(dict(e,supplier_id=identity))
    for p in profiles.values():
        for sku in p['skus']:
            product=product_map[sku];p['categories'][product['category']]+=1
            if product['developer']:p['developers'].add(product['developer'])
        for sku in p['quoted_skus']:p['quote_categories'][product_map[sku]['category']]+=1
        cats=p['categories'] if p['skus'] else p['quote_categories']
        total=sum(cats.values());known={k:v for k,v in cats.items() if k!='待核对'}
        primary=max(known,key=known.get) if known else '待核对' if total else '未关联产品'
        share=known.get(primary,0)/total if total else 0
        p['main_category']=primary;p['main_share']=round(share,4)
        p['erp_state']='主档未匹配' if not p['master'] else '已删除' if p['master'].get('is_delete') else p['master'].get('status_text') or '状态未提供'
        p['focus']='品类待补齐' if not known else '专类供应' if share>=.6 else '多品类供应'
        classified=sum(product_map[s]['category']!='待核对' for s in (p['skus'] or p['quoted_skus']))
        high=sum(product_map[s]['confidence']=='高' for s in (p['skus'] or p['quoted_skus']))
        p['confidence']='高' if total and high/total>=.8 else '中' if total and classified/total>=.6 else '低'
        p['purchase_state']='已有下单采购' if p['ordered'] else '仅未下单采购' if p['orders'] else '仅档案报价' if p['quoted_skus'] else '暂无采购或报价关联'
        days=(today-p['last_order'].date()).days if p['last_order'] else None;p['days_since_order']=days
        p['activity']='未实际下单' if days is None else '新近合作' if (today-p['first_order'].date()).days<=30 and len(p['ordered'])<=2 else '近期活跃' if days<=30 else '持续合作' if days<=90 else '低频合作' if days<=180 else '历史沉寂'
        if len(p['ordered'])>=3:p['flags'].add('可复核累计采购议价')
        if p['multi_supplier_skus']:p['flags'].add('存在同SKU多供应商采购')
        if p['price_variation_skus']:p['flags'].add('批次价格波动待核')
        if p['exception_keys']:p['flags'].add('存在异常原始记录（非评级）')
        if p['return_records']:p['flags'].add('存在退换货数量记录')
        if p['overdue_records']:p['flags'].add('预计到货日期已过待核')
        if p['missing_amounts']:p['flags'].add('已下单金额不完整')
        if not p['master']:p['flags'].add('未匹配领星主档')
        if p['master'] and p['master'].get('is_delete'):p['flags'].add('领星主档已删除')
        if p['confidence']=='低':p['flags'].add('供应品类需核对')
        p['abc']={}
    for currency in {c for p in profiles.values() for c in p['currencies']}:
        if currency=='未知币种':continue
        eligible=sorted((p for p in profiles.values() if currency in p['amounts'] and not p['missing_amounts'][currency] and p['amounts'][currency]>0),key=lambda p:(-p['amounts'][currency],p['id']))
        total=sum((p['amounts'][currency] for p in eligible),Decimal(0));before=Decimal(0)
        for p in eligible:
            p['abc'][currency]='A' if before/total<Decimal('.8') else 'B' if before/total<Decimal('.95') else 'C'
            before+=p['amounts'][currency]
    result=[]
    for p in profiles.values():
        p['order_count']=len(p.pop('orders'));p['ordered_count']=len(p.pop('ordered'));p['sku_count']=len(p['skus']);p['quoted_sku_count']=len(p['quoted_skus'])
        p['exception_count']=len(p.pop('exception_keys'))
        for key in ['aliases','skus','quoted_skus','warehouses','developers','flags','price_variation_skus','multi_supplier_skus']:p[key]=sorted(p[key])
        p['amounts']={c:{'known':float(p['amounts'][c]) if c!='未知币种' else None,'complete':not p['missing_amounts'][c] and c!='未知币种'} for c in p['currencies']}
        p['missing_amounts']=dict(p['missing_amounts']);p['currencies']=sorted(p['currencies'])
        p['categories']=dict(p['categories']);p['quote_categories']=dict(p['quote_categories'])
        p['amount_cny']=p['amounts'].get('CNY',{}).get('known',0)
        result.append(p)
    return result,product_map,relation,ledger,quotes,linked_exceptions


def save_snapshot(path, data, metadata, warehouse_quality=()):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.'+uuid4().hex+'.tmp')
    profiles,products,relations,ledger,quotes,exceptions=data
    from .management import analyze
    networks,cases,summary=analyze(profiles,products,ledger,quotes,metadata,exceptions,warehouse_quality)
    metadata['management']=summary
    metadata['field_contract_version']='lingxing-purchase-v2'
    metadata['field_contract_source']='https://apidoc.lingxing.com/new/api-docs/Purchase/PurchaseOrderList/'
    try:
        with closing(sqlite3.connect(temp)) as c:
            c.executescript('''
              CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
              CREATE TABLE suppliers(id TEXT PRIMARY KEY,name TEXT,main_category TEXT,purchase_state TEXT,activity TEXT,focus TEXT,confidence TEXT,amount_cny REAL,search_text TEXT,payload TEXT);
              CREATE TABLE products(sku TEXT PRIMARY KEY,category TEXT,payload TEXT);
              CREATE TABLE supplier_products(supplier_id TEXT,sku TEXT,kind TEXT,PRIMARY KEY(supplier_id,sku,kind));
              CREATE TABLE purchase_records(supplier_id TEXT,order_sn TEXT,item_id TEXT,sku TEXT,payload TEXT,PRIMARY KEY(order_sn,item_id));
              CREATE TABLE quotes(supplier_id TEXT,sku TEXT,payload TEXT);
              CREATE TABLE exceptions(supplier_id TEXT,source_id INTEGER,source_row INTEGER,payload TEXT,PRIMARY KEY(supplier_id,source_id,source_row));
              CREATE TABLE product_networks(sku TEXT,currency TEXT,payload TEXT,PRIMARY KEY(sku,currency));
              CREATE TABLE management_cases(code TEXT,sku TEXT,currency TEXT,category TEXT,priority TEXT,amount REAL,search_text TEXT,payload TEXT,PRIMARY KEY(code,sku,currency));
              CREATE INDEX ix_sp_supplier ON supplier_products(supplier_id);
              CREATE INDEX ix_sp_sku ON supplier_products(sku);
              CREATE INDEX ix_pr_supplier ON purchase_records(supplier_id);
              CREATE INDEX ix_quote_supplier ON quotes(supplier_id);
            ''')
            c.executemany('INSERT INTO metadata VALUES(?,?)',[(k,dumps(v)) for k,v in metadata.items()])
            c.executemany('INSERT INTO suppliers VALUES(?,?,?,?,?,?,?,?,?,?)',[(p['id'],p['name'],p['main_category'],p['purchase_state'],p['activity'],p['focus'],p['confidence'],p['amount_cny'],
                ' '.join([p['id'],p['name'],(p['master'] or {}).get('supplier_code') or '',*p['aliases'],*p['skus'],*p['quoted_skus'],*p['categories'],*p['quote_categories']]).casefold(),dumps(p)) for p in profiles])
            c.executemany('INSERT INTO products VALUES(?,?,?)',[(sku,p['category'],dumps(p)) for sku,p in products.items()])
            c.executemany('INSERT INTO supplier_products VALUES(?,?,?)',list(relations))
            c.executemany('INSERT INTO purchase_records VALUES(?,?,?,?,?)',[(r['supplier_key'],r['order_sn'],str(r['item_id']),r.get('sku') or '',dumps(r)) for r in ledger])
            c.executemany('INSERT INTO quotes VALUES(?,?,?)',[(r['supplier_id'],r['sku'],dumps(r)) for r in quotes])
            c.executemany('INSERT OR IGNORE INTO exceptions VALUES(?,?,?,?)',[(r['supplier_id'],r['source_id'],r['source_row'],dumps(r)) for r in exceptions])
            c.executemany('INSERT INTO product_networks VALUES(?,?,?)',[(n['sku'],n['currency'],dumps(n)) for n in networks])
            c.executemany('INSERT INTO management_cases VALUES(?,?,?,?,?,?,?,?)',[(r['code'],r['sku'],r['currency'],r['category'],r['priority'],r['known_amount'],
                ' '.join([r['sku'],r['product_name'],r['anchor_supplier'],r['category']]).casefold(),dumps(r)) for r in cases])
            c.commit()
            if c.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise RuntimeError('供应商快照完整性检查失败')
        os.replace(temp,path)
    finally:
        if temp.exists():temp.unlink()
