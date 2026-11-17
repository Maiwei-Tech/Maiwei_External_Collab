"""Shared read-only shipment facts for queue and product detail."""
from sqlalchemy import text

from .amazon_inbound import fetch_shipment_statuses, summarize_shipments


def attach_amazon_shipping(conn, sid, rows):
    approved = [r for r in rows if str(r.get('sp_status') or '').upper() == 'APPROVED']
    codes = {code for row in approved for code in row.get('fba_codes') or []}
    statuses = {}
    if codes:
        auth = conn.execute(text('''
            SELECT a.seller_id, a.refresh_token, a.marketplace_id, a.region
            FROM amz_shop_list shop
            JOIN sp_shop_auth a ON a.name = shop.Shop_Name
              AND a.marketplace_id = shop.marketplace_id AND a.is_active = 1
            WHERE shop.sid = :sid ORDER BY a.id DESC LIMIT 1
        '''), {'sid': sid}).mappings().first()
        
        
        ordered_codes = sorted(codes)
        for offset in range(0, len(ordered_codes), 10):
            statuses.update(fetch_shipment_statuses(dict(auth or {}), ordered_codes[offset:offset + 10]))
    for row in approved:
        shipments = [statuses.get(code) or {
            'shipmentId': code, 'available': False, 'status': None,
            'stage': 'unknown', 'statusLabel': 'Amazon 货件状态未取得',
        } for code in row.get('fba_codes') or []]
        row['fba_shipments'] = shipments
        row.update(summarize_shipments(shipments, approved_at=row.get('approved_at'),
                                       delivery_date=row.get('ship_date')))
        row.pop('progress_receipt', None)
        row.pop('progress_overdue_days', None)
    return rows


def latest_pending_stages(rows):
    """Only the newest unfinished plan; retain all its unfinished FBA children."""
    stages = []
    for row in rows:
        if row.get('progress_stage') in ('received_legacy', 'received_inferred', 'amazon-closed'):
            continue
        shipments = row.get('fba_shipments') or [None]
        for shipment in shipments:
            if shipment and str(shipment.get('status') or '').upper() in ('CLOSED', 'CANCELLED', 'DELETED'):
                continue
            stages.append(dict(
                stage=(shipment or {}).get('stage') or row.get('progress_stage') or 'unknown',
                label=(shipment or {}).get('statusLabel') or row.get('progress_label') or '进度待核实',
                qty=row.get('qty') or 0, date=str(row.get('ship_date') or ''),
                serial=str(row.get('serial_number') or ''), channel=row.get('channel') or '',
                mode=row.get('transport_mode') or '', store=row.get('shop_code') or '',
                initiator='', eta='', kind='air', fbaCode=(shipment or {}).get('shipmentId'),
                amazonStatus=(shipment or {}).get('status'), checkedAt=(shipment or {}).get('checkedAt'),
            ))
    stages.sort(key=lambda s: (s['date'], s['serial']), reverse=True)
    return [s for s in stages if s['serial'] == stages[0]['serial']] if stages else []
