"""Use the same precision evidence in product detail and the operating queue."""
from sqlalchemy import text
from .jingpu_queue import fetch_jingpu_candidates
from .jingpu_observation import attach_jingpu_observations
from .jingpu_inventory import fetch_jingpu_inventory
from .jingpu_purchase import fetch_jingpu_purchase, fetch_jingpu_local


def fetch_precision_row(conn, *, sid, asin, sku, owners):
    rows = fetch_jingpu_candidates(conn, sid_filter=[sid],
                                   allowed_operator_names=owners, search=sku)
    rows = [r for r in rows if r['asin'] == asin and r['sku'] == sku]
    if len(rows) != 1:
        return None
    row = rows[0]
    listing = conn.execute(text("""
        SELECT listing_price, currency_code FROM listing
        WHERE sid=:sid AND asin=:asin AND seller_sku=:sku
          AND status='1' AND is_delete='0'
        LIMIT 1
    """), dict(sid=sid, asin=asin, sku=sku)).mappings().first()
    if listing:
        from decimal import Decimal, InvalidOperation
        try:
            price = Decimal(str(listing['listing_price']))
            row['price'] = float(price) if price.is_finite() and price > 0 else None
        except InvalidOperation:
            row['price'] = None
        row['currency'] = listing['currency_code'] or ''
    sales = conn.execute(text("""
        SELECT COUNT(*) AS records, SUM(CAST(Sales AS SIGNED)) AS units,
               MIN(order_time) AS first_day, MAX(order_time) AS last_day
        FROM sale_all WHERE sid=:sid AND ASIN=:asin AND MSKU=:sku
          AND order_time >= DATE_SUB(CURDATE(), INTERVAL 90 DAY)
          AND order_time < CURDATE()
    """), dict(sid=sid, asin=asin, sku=sku)).mappings().one()
    row['s90'] = int(sales['units']) if sales['records'] and sales['units'] is not None else None
    row['sales90Note'] = (f"逐日销量记录：{sales['first_day']} 至 {sales['last_day']}（截至昨日）"
                          if sales['records'] else '近90天逐日销量记录未取得')
    attach_jingpu_observations(conn, [row])
    row.update(fetch_jingpu_inventory(sid, asin, sku, row['shop']))
    row.update(fetch_jingpu_purchase(conn, operator=row['operator'], sid=sid,
                                     local_sku=row['localSku']))
    row.update(fetch_jingpu_local(conn, operator=row['operator'], sid=sid,
                                  local_sku=row['localSku']))
    return row


def apply_precision_detail(main, row):
    if row is None:
        return
    profit = main.get('profit_evidence') or {}
    row.update(profitEvidence=profit, monthProfit=profit.get('profitCny'),
               profitCny=profit.get('unitProfitCny'))
    main['precision_product'] = row
    for days in (7, 14, 30, 90):
        main[f'sales_{days}d'] = row.get(f's{days}')
    for days in (7, 14, 30):
        sales = row.get(f's{days}')
        main[f'avg_{days}d'] = sales / days if sales is not None else None
        
        main[f'covered_{days}d'] = None
    available = row.get('inventoryEvidence', {}).get('available', False)
    fba, reserved = row.get('fba'), row.get('reserved')
    current = fba + reserved if fba is not None and reserved is not None else None
    inbound = [row.get('fbaInboundShipped'), row.get('fbaInboundReceiving')]
    main.update(fba_total_available=available, fba_source='lingxing_api',
                fba_total=current, fba_current=current,
                fba_inbound=sum(inbound) if all(v is not None for v in inbound) else None,
                fba_planned=row.get('fbaInboundWorking'), fba_scope=None,
                fba_breakdown_complete=False, local_qty=row.get('local'),
                local_qty_available=row.get('local') is not None,
                local_qty_scope='purchaser_shop', local_qty_store_attribution=True,
                purchase_pending=row.get('buying'))
    main['fba_breakdown'] = dict.fromkeys(main.get('fba_breakdown') or {})
    main['fba_breakdown'].update(sellable=fba, reserved=reserved)
    main['stock_risk_label'] = (row.get('formalRestock', {}).get('到货衔接结果')
                                or row.get('observationReason') or '精铺正式备货建议待核验')
    main['advice'] = dict(stock=row.get('observationReason') or '正式备货建议待核验',
                          price='暂无精铺调价依据', ad='请结合广告证据判断')
