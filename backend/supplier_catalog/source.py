"""显式构建供应商分类快照的只读来源。禁止银行、联系人等非分类字段入库。"""
from sqlalchemy import text
from erp_purchase_orders.db import get_engine

MASTER_FIELDS = ('supplier_id','supplier_name','supplier_code','employees_text','url','is_delete',
 'status','status_text','level_text','address_full','payment_method_text','settlement_method_text',
 'period_config_text','purchaser_id_text','credit_code')


def master(progress=lambda *_: None):
    from supply_chain.registration_gateway import Gateway
    g = Gateway(); records = []; total = None
    
    for offset in range(0, 100000, 1000):
        response = g.request('/erp/sc/data/local_inventory/supplier', {'offset': offset, 'length': 1000})
        rows, count = response.get('data'), response.get('total')
        if not isinstance(rows, list) or type(count) is not int or not rows and offset < count:
            raise ValueError('领星供应商主档分页不完整，保留上次快照')
        if total is not None and count != total:
            raise ValueError('主档数量在分页期间变化，请重试构建')
        total = count
        records.extend({k: r.get(k) for k in MASTER_FIELDS} for r in rows)
        progress(f'读取领星主档 {len(records)}/{total}')
        if len(records) >= total: break
    if len(records) != total or len({str(r['supplier_id']) for r in records}) != total:
        raise ValueError('供应商主档缺页或ID重复，未替换快照')
    return records


def business():
    with get_engine().connect().execution_options(isolation_level='REPEATABLE READ') as c:
        with c.begin():
            c.execute(text('SET TRANSACTION READ ONLY'))
            rows = [dict(r) for r in c.execute(text('''SELECT /*+ MAX_EXECUTION_TIME(20000) */
                i.order_sn,i.item_id,i.sku,i.product_name,i.quantity_real,i.price,i.amount,i.tax_rate,
                i.wid,i.ware_house_name,i.quantity_entry,i.quantity_receive,i.quantity_return,i.quantity_exchange,
                i.quantity_qc,i.expect_arrive_time,o.supplier_id,o.supplier_name,o.purchase_currency,
                o.is_tax,o.order_time,o.create_time,o.status_text,o.opt_uid,o.opt_realname
                FROM erp_purchase_orders o JOIN erp_purchase_order_items i ON i.order_sn=o.order_sn
                WHERE COALESCE(TRIM(o.status_text),'')<>'已作废' AND i.is_deleted=0
                ORDER BY o.create_time,o.order_sn,i.item_id LIMIT 200001''')).mappings()]
            if len(rows)>200000: raise ValueError('采购来源超过20万行，未静默截断；请调整读取策略')
            products = [dict(r) for r in c.execute(text('''SELECT /*+ MAX_EXECUTION_TIME(20000) */
                sku,product_name,category_name,product_developer,global_tags,supplier_quote,updated_at
                FROM productList ORDER BY updated_at DESC LIMIT 200001''')).mappings()]
            if len(products)>200000: raise ValueError('产品来源超过20万行，未截断')
            mappings = dict(c.execute(text('SELECT original_category,unified_chinese FROM category_mapping')).all())
            watermark = c.execute(text("SELECT last_success_end_time FROM erp_purchase_order_sync_state WHERE sync_key='purchase_orders_incremental'")).scalar()
    return rows, products, mappings, watermark


def exceptions():
    import database
    from config import config
    from db_url import build_main_db_url
    from sqlalchemy import create_engine
    owned = database.engine is None
    engine = create_engine(build_main_db_url(config['database'], charset=False)) if owned else database.engine
    try:
        with engine.connect().execution_options(isolation_level='REPEATABLE READ') as c:
            with c.begin():
                c.execute(text('SET TRANSACTION READ ONLY'))
                c.execute(text("SET LOCAL statement_timeout='5s'"))
                states = [dict(r) for r in c.execute(text('SELECT id,status,last_success_at FROM stock_check_exception_sync_state WHERE id IN (1,2)')).mappings()]
                rows = [dict(r) for r in c.execute(text('''SELECT source_id,source_row,sku,purchase_order,
                    bad_quantity,quantity_scope,quantity_status,detail,handling_result,replenishment,
                    source_url,source_snapshot_time FROM stock_check_exception_records WHERE source_id IN (1,2)''')).mappings()]
        usable = {r['id'] for r in states if r['last_success_at']}
        return [r for r in rows if r['source_id'] in usable], states
    except Exception:
        return [], [{'id':n,'status':'unavailable','last_success_at':None} for n in (1,2)]
    finally:
        if owned: engine.dispose()


def warehouse_quality():
    """现场记录仅作逐条证据，不把质检完成解释为检验合格。"""
    import database
    from config import config
    from db_url import build_main_db_url
    from sqlalchemy import create_engine
    owned=database.engine is None
    engine=create_engine(build_main_db_url(config['database'],charset=False)) if owned else database.engine
    try:
        with engine.connect().execution_options(isolation_level='REPEATABLE READ') as c:
            with c.begin():
                c.execute(text('SET TRANSACTION READ ONLY'));c.execute(text("SET LOCAL statement_timeout='5s'"))
                qc=[dict(r,kind='现场质检') for r in c.execute(text('''SELECT id,order_sn,item_id,sku,supplier_id,status,
                    quantity_expected,quantity_actual,exception_quantity,qc_at,warehouse_name,updated_at
                    FROM warehouse_qc_items ORDER BY id LIMIT 100001''')).mappings()]
                issues=[dict(r,kind='现场异常') for r in c.execute(text('''SELECT id,order_sn,item_id,sku,status,
                    quantity_exception,exception_type,exception_detail,reported_at,owner_role,updated_at
                    FROM warehouse_exceptions ORDER BY id LIMIT 100001''')).mappings()]
                if len(qc)>100000 or len(issues)>100000:raise ValueError('现场质量记录超限，不能截断')
        return qc+issues,{'status':'ready','qc_records':len(qc),'exception_records':len(issues)}
    except Exception:
        return [],{'status':'unavailable','qc_records':None,'exception_records':None}
    finally:
        if owned:engine.dispose()
