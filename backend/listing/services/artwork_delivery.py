"""Operator delivery deadlines reuse due_at; never alter demand, assignment or credit."""
import datetime as dt
import json
import re
import uuid
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, inspect, text

from listing.constants import LISTING_ARTWORK_TASKS_TABLE


def parse_due(value):
    raw = str(value or '').strip()
    if not raw:
        return None
    if not re.match(r'^\d{4}-\d{2}-\d{2}(?:$|[ T]\d{2}:\d{2})', raw):
        raise ValueError('最晚交付时间格式应为 YYYY-MM-DD HH:MM')
    try:
        value = dt.datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ValueError('最晚交付时间格式应为 YYYY-MM-DD HH:MM') from exc
    if value.tzinfo:
        value = value.astimezone(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
    return value


def _targets(conn, skus, group_id, *, lock=False):
    suffix = ' FOR UPDATE' if lock and conn.dialect.name != 'sqlite' else ''
    if group_id:
        group = conn.execute(text("SELECT id FROM listing_artwork_groups WHERE id=:gid AND status='active'" + suffix), {'gid': group_id}).first()
        if not group:
            raise LookupError('作图关联不存在或已取消')
        skus = conn.execute(text('SELECT sku FROM listing_artwork_group_members WHERE group_id=:gid ORDER BY sku'), {'gid': group_id}).scalars().all()
    values = sorted({str(s).strip().casefold(): str(s).strip() for s in skus if str(s or '').strip()}.values())
    if not values or len(values) > 100 or any(len(s) > 100 for s in values):
        raise ValueError('请选择1至100个有效SKU')
    return values


def _dates(conn, skus, *, lock=False):
    suffix = ' FOR UPDATE' if lock and conn.dialect.name != 'sqlite' else ''
    rows = conn.execute(text(f'SELECT sku,due_at FROM {LISTING_ARTWORK_TASKS_TABLE} WHERE sku IN :skus ORDER BY sku' + suffix)
                        .bindparams(bindparam('skus', expanding=True)), {'skus': skus}).mappings().all()
    found = {str(r['sku']).casefold(): r['due_at'] for r in rows}
    return {s: found[s.casefold()] for s in skus if s.casefold() in found}


def read_group(engine, group_id, authorize):
    with engine.connect() as conn:
        skus = _targets(conn, [], group_id)
        authorize(conn, skus)
        values = _dates(conn, skus)
    dates = {str(values[s]) if values.get(s) else None for s in skus}
    return {'items': [{'sku': s, 'dueAt': str(values[s]) if values.get(s) else None} for s in skus],
            'dueAt': next(iter(dates)) if len(dates) == 1 else None, 'mixed': len(dates) > 1}


def set_deadline(engine, *, skus, group_id, due_at, actor, actor_uid, authorize, owner_scope):
    deadline = parse_due(due_at)  
    from listing.services.artwork_deadline import lock_transfer_scope
    with engine.begin() as conn:
        targets = _targets(conn, skus, group_id, lock=True)
        for sku in targets:
            lock_transfer_scope(conn, sku, owner_scope)
        before = _dates(conn, targets, lock=True)
        authorize(conn, targets)
        missing = [sku for sku in targets if sku not in before]
        if missing:
            raise ValueError('请先提交这些商品的作图需求：' + '、'.join(missing[:5]))
        conn.execute(text(f'UPDATE {LISTING_ARTWORK_TASKS_TABLE} SET due_at=:due WHERE sku IN :skus')
                     .bindparams(bindparam('skus', expanding=True)), {'due': deadline, 'skus': targets})
        for sku in targets:
            conn.execute(text('''INSERT INTO listing_product_events
                (sku,group_id,event_type,source_key,actor,actor_uid,event_title,event_detail,occurred_at)
                VALUES (:sku,:gid,:kind,:key,:actor,:uid,:title,:detail,:now)'''), {
                'sku': sku, 'gid': group_id, 'kind': 'OPS_ARTWORK_DELIVERY_DUE',
                'key': 'artwork-delivery:' + uuid.uuid4().hex, 'actor': actor, 'uid': str(actor_uid),
                'title': '设置最晚交付时间' if deadline else '清除最晚交付时间',
                'detail': json.dumps({'before': str(before[sku]) if before[sku] else None,
                                      'dueAt': str(deadline) if deadline else None}, ensure_ascii=False),
                'now': dt.datetime.now(),
            })
    return {'ok': True, 'skus': targets, 'groupId': group_id, 'dueAt': str(deadline) if deadline else None}


def attach_to_tasks(engine, tasks):
    """Read only the current page; no full catalogue scan or schema creation."""
    skus = sorted({m['sku'] for task in tasks for m in (task.get('members') or task.get('familyMembers') or [task]) if m.get('sku')})
    if not skus:
        return
    with engine.connect() as conn:
        if 'due_at' not in {c['name'] for c in inspect(conn).get_columns(LISTING_ARTWORK_TASKS_TABLE)}:
            return  
        dates = {}
        for start in range(0, len(skus), 500):
            dates.update(_dates(conn, skus[start:start + 500]))
    for task in tasks:
        members = task.get('members') or task.get('familyMembers') or [task]
        for member in members:
            value = dates.get(member.get('sku'))
            member['dueAt'] = str(value) if value else None
        filled = [m['dueAt'] for m in members if m.get('dueAt')]
        task['dueAt'] = min(filled) if filled else None
