"""精铺内部反馈：复用动作日志，独立于备货建议行和外部执行队列。"""
import hashlib
import json

from sqlalchemy import bindparam, text
from .restock_remark import apply_restock_remark, remark_from_log, REMARK_PREFIX


def feedback_key(row):
    identity = [str(row.get('sid') or '').strip(), str(row.get('asin') or '').strip().upper(),
                str(row.get('sku') or row.get('sellerSku') or '').strip().casefold()]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()


def save_feedback(conn, row, note, actor, evidence_text=""):
    payload = dict(product_identity=dict(sid=row['sid'], asin=row['asin'],
                   seller_sku=row['sku'], local_sku=row.get('localSku'), shop_name=row['shop']),
                   note=note, operator=row['operator'], evidenceText=evidence_text[:255])
    result = conn.execute(text("""
        INSERT INTO ops_action_log (proposal_id, action, actor, request_json, status)
        VALUES (:key, 'precision_feedback', :actor, :payload, 'recorded')
    """), dict(key=feedback_key(row), actor=actor, payload=json.dumps(payload, ensure_ascii=False)))
    return result.lastrowid


def attach_feedback(conn, rows):
    targets = [r for r in rows if r.get('source') == 'jingpu_listing'
               and all(r.get(k) for k in ('sid', 'asin', 'sku'))]
    if not targets:
        return
    by_key = {}
    for row in targets:
        by_key.setdefault(feedback_key(row), []).append(row)
        row.update(canFeedback=True, feedbackHistory=[], feedbackCount=0)
    query = text("""
        SELECT * FROM (
            SELECT id, proposal_id, actor, request_json, created_at,
                   ROW_NUMBER() OVER (PARTITION BY proposal_id ORDER BY id DESC) AS rn,
                   COUNT(*) OVER (PARTITION BY proposal_id) AS total
            FROM ops_action_log
            WHERE action='precision_feedback' AND status='recorded' AND proposal_id IN :keys
        ) logs WHERE rn <= 10 ORDER BY id DESC
    """).bindparams(bindparam('keys', expanding=True))
    for log in conn.execute(query, dict(keys=list(by_key))).mappings():
        payload = log['request_json']
        if isinstance(payload, str):
            payload = json.loads(payload)
        item = dict(id=log['id'], note=payload['note'],
                    evidenceText=payload.get('evidenceText') or '', createdBy=log['actor'],
                    createdAt=str(log['created_at']))
        for row in by_key[log['proposal_id']]:
            row['feedbackHistory'].append(item)
            row['feedbackCount'] = log['total']


def attach_restock_remarks(conn, rows):
    """Independent of the latest ten feedbacks and whether a daily suggestion exists."""
    by_key = {}
    for row in rows:
        if all(row.get(k) for k in ('sid', 'asin', 'localSku', 'shop')) and (row.get('sku') or row.get('sellerSku')):
            by_key.setdefault(feedback_key(row), []).append(row)
    keys = list(by_key)
    query = text("""
        SELECT * FROM (
            SELECT id, proposal_id, actor, request_json, created_at,
                   ROW_NUMBER() OVER (PARTITION BY proposal_id,
                       JSON_EXTRACT(request_json, '$.product_identity.local_sku')
                       ORDER BY id DESC) AS rn
            FROM ops_action_log
            WHERE action='precision_feedback' AND status='recorded'
              AND proposal_id IN :keys
              AND (JSON_EXTRACT(request_json, '$.note') LIKE :pattern
                   OR JSON_EXTRACT(request_json, '$.note') LIKE :quoted_pattern)
        ) logs WHERE rn = 1
    """).bindparams(bindparam('keys', expanding=True))
    for offset in range(0, len(keys), 600):
        for log in conn.execute(query, dict(keys=keys[offset:offset + 600],
                pattern=f'{REMARK_PREFIX}%', quoted_pattern=f'"{REMARK_PREFIX}%')).mappings():
            payload = log['request_json']
            if isinstance(payload, str):
                payload = json.loads(payload)
            identity = payload.get('product_identity') or {}
            remark = remark_from_log(dict(id=log['id'], note=payload.get('note'),
                createdBy=log['actor'], createdAt=str(log['created_at'])), 'ops_action_log')
            for row in by_key[log['proposal_id']]:
                if all(str(identity.get(key) or '').strip().casefold() == str(value or '').strip().casefold()
                       for key, value in (('sid', row['sid']), ('asin', row['asin']),
                           ('seller_sku', row.get('sku') or row.get('sellerSku')),
                           ('local_sku', row['localSku']), ('shop_name', row['shop']))):
                    apply_restock_remark(row, remark)
