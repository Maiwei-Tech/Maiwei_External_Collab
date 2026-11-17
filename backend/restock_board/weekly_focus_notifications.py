"""Monday owner digest using the workbench's current pending-state projection."""
import logging
from collections import Counter
from datetime import datetime, timedelta
from urllib.parse import urlencode, urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import text

from auth.models import User
from config import config
from digital_work.notifications import verified_client
from feishu.service import send_card
from feishu.user_map import get_feishu_uid
from messages.models import Message
from restock_board.weekly_focus import week_start

log = logging.getLogger(__name__)


def pending_for_owner(db, user):
    from mwkj2_api.inventory_router import _get_engine, restock_suggestions_queue
    from restock_board.weekly_focus_api import canonical_owners

    with _get_engine().connect() as conn:
        names = conn.execute(text("SELECT DISTINCT Merchandising FROM amz_shop_list "
                                  "WHERE Store_status IS NULL OR Store_status <> '授权异常'" )).scalars().all()
    owned = [name for name, uid in canonical_owners(db, names).items() if uid == user.id]
    rows = {}
    for name in owned:
        page = 1
        while True:
            result = restock_suggestions_queue(operator=name, state='pending', page=page,
                size=100, diagnosis_action='all', current_user=user, db=db)
            for row in result['items']:
                if row.get('operator') != name or row.get('queueState') != 'pending':
                    continue
                rows[(row['sid'], row['asin'], row['sku'])] = row
            if not result['pagination']['hasNext']:
                break
            page += 1
    return list(rows.values())


def build_digest(user, rows, today):
    week = week_start(today)
    current = sum((r.get('weeklyPriority') or {}).get('weekStart') == week.isoformat() for r in rows)
    earlier = sum(bool((r.get('weeklyPriority') or {}).get('weekStart')) and
                  (r['weeklyPriority']['weekStart'] < week.isoformat()) for r in rows)
    other = len(rows) - current - earlier
    kinds = Counter((r.get('weeklyPriority') or {}).get('kind', 'other') for r in rows)
    title = f'【本周待判断】{week:%Y-%m-%d} · {user.full_name}'
    lines = [f'{user.full_name}，你当前有 {len(rows)} 个产品待判断。',
             f'本周入选仍待处理 {current} 个；往周仍待处理 {earlier} 个；其他待判断 {other} 个。',
             f'推广 {kinds["promotion"]} 个；止损/整改 {kinds["ads"]} 个；补货/发货 {kinds["supply"]} 个；'
             f'其他 {len(rows) - kinds["promotion"] - kinds["ads"] - kinds["supply"]} 个。',
             f'请在本周日（{week + timedelta(days=6):%Y-%m-%d}）前完成判断，并填写处理意见和依据。',
             '请打开产品经营工作台的“周重点待判断”查看明细；数量会随处理进度更新。',
             '本周要求完成运营判断；采购、发货、广告执行和后续复盘按各自安排跟进。']
    query = dict(state='pending', workspace='business')
    operators = {r.get('operator') for r in rows if r.get('operator')}
    if len(operators) == 1:
        query['operator'] = next(iter(operators))
    path = '/#/amz/restock-workbench?' + urlencode(query)
    return title, '\n'.join(lines), path


def notify_owner(db, user, *, today=None, catch_up=False):
    from portal.menu_access import require_any_menu
    today = today or datetime.now(ZoneInfo('Asia/Shanghai')).date()
    if (today.weekday() != 0 and not catch_up) or not user.is_active:
        return 'skipped'
    require_any_menu('amz_restock_workbench', 'amz')(current_user=user, db=db)
    rows = pending_for_owner(db, user)
    if not rows:
        return 'empty'
    title, content, path = build_digest(user, rows, today)
    
    
    db.query(User).filter_by(id=user.id).with_for_update().one()
    previous = db.query(Message).filter(Message.title.startswith(
        f'【本周待判断】{week_start(today):%Y-%m-%d} · '), Message.recipient_type == 'user').all()
    existing = next((m for m in previous if m.recipient_ids == [user.id]), None)
    if existing is not None:
        db.rollback()
        return 'reused' if existing.feishu_pushed_at else 'unconfirmed'
    message = Message(title=title, content=content + '\n处理入口：' + path,
                      recipient_type='user', recipient_ids=[user.id], sender_id=None,
                      popup=False, push_feishu=False, is_active=True)
    db.add(message)
    db.commit()
    try:
        base = str((config.get('app') or {}).get('portal_base_url') or '').rstrip('/')
        parsed = urlsplit(base)
        if (parsed.scheme not in {'https', 'http'} or not parsed.hostname or
                parsed.hostname in {'localhost', '127.0.0.1', '0.0.0.0', '::1'} or
                parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError('Formal portal URL required')
        client = verified_client()  
        uid = get_feishu_uid(user.username)
        if not uid:
            raise ValueError('Recipient mapping missing')
        card = {'schema': '2.0', 'header': {'title': {'tag': 'plain_text', 'content': title},
                'template': 'blue'}, 'body': {'elements': [
            {'tag': 'div', 'text': {'tag': 'plain_text', 'content': content}},
            {'tag': 'button', 'text': {'tag': 'plain_text', 'content': '处理本周待判断'},
             'type': 'primary', 'behaviors': [{'type': 'open_url', 'default_url': base + path}]}]}}
        response = send_card(uid, card, receive_id_type='user_id', client=client)
        if not response.get('ok') or not response.get('message_id'):
            raise RuntimeError('Delivery not confirmed')
        message.feishu_pushed_at = datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)
        db.commit()
        return 'sent'
    except Exception:
        db.rollback()
        log.error('weekly_focus.notification_unconfirmed owner=%s message=%s; verify before retry',
                  user.id, message.id)
        
        return 'unconfirmed'
