"""Portal messages created in the same transaction as a claimed reminder."""
from messages.models import Message


def create(db, sender_id, recipient_id, count, *, task=False, previous_id=None, previous_at=None):
    from procurement_clearance import notifications, records
    sent = notifications.timestamp(previous_at)
    if previous_id and sent and records.now() - sent < notifications.COOLDOWN:
        existing = db.get(Message, previous_id)
        if existing and existing.recipient_type == 'user' and existing.recipient_ids == [recipient_id]:
            return existing.id, previous_at
    view = 'todo' if task else 'ledger'
    message = Message(title='【清仓方案提醒】请填写运营方案',
        content=f'您有 {count} 个超120天商品尚待填写或提交运营方案，请进入清仓运营方案核对处理。\n'
                + ('范围：采购流程待办。\n' if task else '范围：每日库存与方案。\n')
                + f'清仓方案入口：/#/clearance-plans/index?view={view}' + ('' if task else '&plan_state=unfilled'),
        recipient_type='user', recipient_ids=[recipient_id], sender_id=sender_id,
        is_active=True, popup=False, push_feishu=False)
    db.add(message)
    db.flush()
    return message.id, records.now().isoformat()
