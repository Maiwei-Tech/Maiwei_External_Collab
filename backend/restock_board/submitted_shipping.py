"""Current-page submitted shipping facts, at shop + local SKU scope; read-only."""
from datetime import datetime
from decimal import Decimal, InvalidOperation
import logging

from sqlalchemy import text

logger = logging.getLogger(__name__)


def quantity(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        n = Decimal(str(value))
        return int(n) if n.is_finite() and 0 <= n <= 1000000 and n == int(n) else None
    except (InvalidOperation, ValueError):
        return None


def attach_submitted_shipping(conn, rows):
    """Read recent pending plans and approved differences, without declaring gaps still open."""
    keys = sorted({(str(r['sid']), str(r['localSku']).strip()) for r in rows
                   if r.get('sid') and not r.get('panEu') and str(r.get('localSku') or '').strip()})
    checked = datetime.now().isoformat(timespec='seconds')
    results = {}
    for offset in range(0, len(keys), 25):
        batch = keys[offset:offset + 25]
        clauses, params = [], {}
        for i, (sid, sku) in enumerate(batch):
            clauses.append(f'(shop.sid=:sid{i} AND sd.sku_code=:sku{i})')
            params.update({f'sid{i}': sid, f'sku{i}': sku})
        try:
            records = conn.execute(text(f'''
              SELECT /*+ MAX_EXECUTION_TIME(4000) */ shop.sid,sd.sku_code,sd.serial_number,
                sd.id,sd.plan_quantity,sd.actual_quantity,sp.status,sp.current_node,
                sp.transport_mode,sd.transport_channel,
                COALESCE(DATE(sp.end_time),sp.delivery_date,sd.delivery_date,DATE(sp.start_time)) plan_date
              FROM sku_details sd JOIN shipping_process sp ON sp.serial_number=sd.serial_number
              JOIN amz_shop_list shop ON shop.Shop_Name=sp.delivery_store
              WHERE ({' OR '.join(clauses)}) AND sp.status IN ('PENDING','APPROVED')
                AND ((sp.status='PENDING' AND GREATEST(COALESCE(sd.plan_quantity,0),COALESCE(sd.actual_quantity,0))>0)
                  OR (sp.status='APPROVED' AND COALESCE(sd.plan_quantity,0)>COALESCE(sd.actual_quantity,0)))
                AND COALESCE(DATE(sp.end_time),sp.delivery_date,sd.delivery_date,DATE(sp.start_time))
                    >= DATE_SUB(CURDATE(), INTERVAL 60 DAY)
              ORDER BY plan_date DESC,sd.serial_number DESC,sd.id
            '''), params).mappings().all()
        except Exception as exc:
            
            logger.warning('event=submitted_shipping.read_failed error_type=%s', type(exc).__name__)
            continue
        grouped = {key: [] for key in batch}
        invalid = set()
        for rec in records:
            key = (str(rec['sid']), str(rec['sku_code']).strip())
            if key not in grouped:
                continue
            planned, actual = quantity(rec['plan_quantity']), quantity(rec['actual_quantity'])
            if planned is None or (rec['actual_quantity'] is not None and actual is None):
                invalid.add(key)
                continue
            status = rec['status']
            if status not in ('PENDING', 'APPROVED'):
                continue
            remaining = max(planned, actual or 0) if status == 'PENDING' else max(0, planned - (actual or 0))
            if remaining <= 0:
                continue
            grouped[key].append(dict(id=rec['id'], serial=rec['serial_number'], quantity=remaining,
                plannedQuantity=planned, actualQuantity=actual, status=status,
                statusLabel=(f"审批中 · {rec['current_node']}" if rec['current_node'] else '审批中')
                    if status == 'PENDING' else '已批准 · 计划实数差额（不计待审批）',
                date=str(rec['plan_date'] or ''), channel=rec['transport_channel'] or rec['transport_mode'] or '未记录渠道'))
        for key, items in grouped.items():
            if key not in invalid:
                results[key] = dict(status='available', quantity=sum(r['quantity'] for r in items if r['status'] == 'PENDING'), records=items,
                    checkedAt=checked, scope='shop_local_sku', note='同店铺本地SKU共享；近60天审批中计划。已批准差额仅供核对，不认定待发或追加需求')
    for row in rows:
        key = (str(row.get('sid') or ''), str(row.get('localSku') or '').strip())
        row['submittedShippingPlans'] = (results.get(key) if not row.get('panEu') else None) or dict(status='unknown', quantity=None, records=[],
            checkedAt=checked, scope='shop_local_sku', note='未取得当前发货计划；保留原快照，不按0处理')
