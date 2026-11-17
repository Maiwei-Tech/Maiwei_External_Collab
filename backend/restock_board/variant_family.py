"""Read same-store variation relationships; never infer attributes from SKU/title."""
import math
import json
from sqlalchemy import text
from .queries import _fetch_fba_current, normalize_offer_key


def quantity(value):
    try:
        number = float(value)
        return number if math.isfinite(number) and number >= 0 else None
    except (ValueError, TypeError):
        return None


def attributes(value):
    try:
        values = json.loads(value) if isinstance(value, str) else value
    except (ValueError, TypeError):
        return []
    if not isinstance(values, list):
        return []
    return [{'name': str(v['attr_name']), 'value': str(v['attr_value'])} for v in values
            if isinstance(v, dict) and v.get('attr_name') and v.get('attr_value') is not None]


def fetch_family(conn, sid, asin, seller_sku):
    anchor = conn.execute(text('''SELECT parent_asin FROM listing
        WHERE sid=:sid AND asin=:asin AND seller_sku=:sku AND is_delete='0' '''),
        dict(sid=sid, asin=asin, sku=seller_sku)).mappings().first()
    if not anchor:
        return None
    parent = str(anchor['parent_asin'] or '').strip()
    if not parent or parent == asin:
        return {'parentAsin': None, 'parentMskus': [], 'items': []}
    rows = conn.execute(text('''SELECT asin,seller_sku,local_sku,item_name,
        fourteen_volume,thirty_volume,listing_price,currency_code,synced_at,status,
        variant_attrs,variant_size,variant_color,variant_theme,parent_msku
        FROM listing WHERE sid=:sid AND parent_asin=:parent AND asin<>:parent
        AND is_delete='0' ORDER BY seller_sku'''), dict(sid=sid,parent=parent)).mappings().all()
    parents = conn.execute(text('''SELECT seller_sku FROM listing
        WHERE sid=:sid AND asin=:parent AND is_delete='0' ORDER BY seller_sku'''),
        dict(sid=sid,parent=parent)).scalars().all()
    parents = sorted({str(v).strip() for v in [*parents, *(r['parent_msku'] for r in rows)] if v and str(v).strip()})
    inventory = _fetch_fba_current(conn, [(sid, r['asin'], r['seller_sku']) for r in rows])

    def stock(row):
        snapshot = inventory.get(normalize_offer_key(sid, row['asin'], row['seller_sku']), {})
        shipped = quantity(snapshot.get('Inbound_Shipped'))
        receiving = quantity(snapshot.get('Inbound_Receiving'))
        return dict(fbaSellable=quantity(snapshot.get('FBA_Sellable')),
                    fbaInTransit=shipped + receiving if shipped is not None and receiving is not None else None,
                    inventorySyncedAt=str(snapshot['Sync_Time']) if snapshot.get('Sync_Time') else None,
                    inventorySource='fba_history' if snapshot.get('History_Fallback') else 'fba_v2' if snapshot else None)

    return {'parentAsin': parent, 'parentMskus': parents, 'items': [
        dict(asin=r['asin'], sellerSku=r['seller_sku'], localSku=r['local_sku'],
             title=r['item_name'], size=r['variant_size'] or None, color=r['variant_color'] or None,
             theme=r['variant_theme'] or None, attributes=attributes(r['variant_attrs']), sales14=quantity(r['fourteen_volume']),
             sales30=quantity(r['thirty_volume']), price=quantity(r['listing_price']),
             currency=r['currency_code'], syncedAt=str(r['synced_at']) if r['synced_at'] else None,
             listingStatus=r['status'], **stock(r)) for r in rows]}
