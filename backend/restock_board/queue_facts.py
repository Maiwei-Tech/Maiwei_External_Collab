"""Current-page offer evidence; does not mutate snapshots or replenishment orders."""
from .profit_evidence import fetch_profit_evidence_batch
from .queries import fetch_sales_windows, fetch_shipping_for_listing_skus, normalize_offer_key
from .shipping_evidence import attach_amazon_shipping, latest_pending_stages


def attach_queue_facts(conn, rows, *, defer_external=False):
    offers = [(str(r['sid']), r['asin'], r['sku']) for r in rows
              if all(r.get(k) for k in ('sid', 'asin', 'sku'))]
    profits = fetch_profit_evidence_batch(conn, offers) if offers and not defer_external else {}
    sales = fetch_sales_windows(conn, offers) if offers else {}
    shipping_by_key = {} if defer_external else fetch_shipping_for_listing_skus(conn, [
        (str(r['sid']), r['sku'], str(r.get('localSku') or ''))
        for r in rows if all(r.get(k) for k in ('sid', 'asin', 'sku'))
    ])
    shipping_by_sid = {}
    for (sid, _), plans in shipping_by_key.items():
        shipping_by_sid.setdefault(sid, []).extend(plans)
    for sid, plans in shipping_by_sid.items():
        attach_amazon_shipping(conn, sid, plans)
    for row in rows:
        key = (str(row.get('sid') or ''), row.get('asin'), row.get('sku'))
        
        
        profit = (row.get('profitEvidence') if defer_external else profits.get(key)) or {}
        row['marginSource'] = 'snapshot_order_profit' if defer_external and profit else 'order_profit_sync'
        row['monthProfit'] = (profit.get('profitCny') if profit.get('available')
                              and (not defer_external or profit.get('periodDays') == 30) else None)
        row['profitCny'] = profit.get('unitProfitCny') if profit.get('available') else None
        row['profitEvidence'] = profit
        
        if '负毛利' in str(row.get('method') or ''):
            row['method'] = '补货建议待复核（原估算负毛利）'
            row['recommendationStale'] = True
            for field in ('suggestAir', 'suggestKahang', 'suggestSea', 'suggestTotal'):
                row[field] = None
        window = sales.get(normalize_offer_key(*key)) or {}
        for days in (7, 14, 30, 90):
            row[f's{days}'] = window.get(f'sales_{days}d', 0) if all(key) else None
        row['shipStages'] = []
        if not all(key):
            continue
        shipping = shipping_by_key.get((key[0], str(row.get('localSku') or key[2]).strip()), [])
        row['shipStages'] = latest_pending_stages(shipping)
        row['shipEvidenceScope'] = 'shop_local_sku'
        row['shipOfferAttribution'] = False
