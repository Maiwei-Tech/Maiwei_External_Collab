"""Explicit daily-plan reminders, shared by purchasing; durable send transitions."""
import copy
import hashlib
import json
from collections import defaultdict
from datetime import timedelta
from fastapi import HTTPException
from sqlalchemy import select
from auth.models import User, Department
from procurement_clearance import records, daily_plans, retention, owner_risks, notifications
from procurement_clearance.daily_resources import require_schema
from procurement_clearance.models import ClearanceDailyResource as Resource


def targets():
    inventory, _ = daily_plans.groups()
    inventory = copy.deepcopy(inventory)
    with records.SessionLocal() as db:
        for sheets in inventory.values(): retention.hydrate(db, sheets, exclude_deleted=True)
        users = db.query(User).filter(User.is_active.is_(True)).all()
        by_id = {p.id: p for p in users}
        by_name, departments = defaultdict(list), defaultdict(set)
        for person in users: by_name[person.full_name or person.username].append(person)
        for dept in db.query(Department).all(): departments[dept.name].update(dept.head_user_ids or [])
        found = {}
        for sheets in inventory.values():
            for values in sheets.values():
                for row in values:
                    if row.get('120天以上库存', 0) <= 0 or str(row.get('运营方案') or '').strip(): continue
                    _, ids, _ = owner_risks.row_owner(row, {}, departments, by_name, by_id)
                    for uid in ids:
                        item = found.setdefault(uid, {'id': uid, 'name': by_id[uid].full_name or by_id[uid].username, 'keys': set()})
                        item['keys'].add(retention.key(row['仓库'], row['SKU']))
        result = {}
        for uid, item in found.items():
            keys = sorted(item.pop('keys'))
            item.update(rows=len(keys), fingerprint=hashlib.sha256(json.dumps(keys).encode()).hexdigest())
            result[uid] = item
        return result


def eligible(payload):
    if payload.get('status') in {'pending', 'sending', 'unknown'}: return False, '已排队或结果待核实，请勿重复发送'
    sent = notifications.timestamp(payload.get('lastSentAt'))
    if sent and records.now() - sent < notifications.COOLDOWN: return False, '10分钟内已提醒'
    return True, ''


def preview():
    found = targets()
    with records.SessionLocal() as db:
        require_schema(db)
        for uid, item in found.items():
            last = db.get(Resource, 'reminder-user:' + str(uid))
            payload = last.payload if last else {}
            ok, note = eligible(payload)
            item.update(eligible=ok, note=note, lastSentAt=payload.get('lastSentAt', ''))
    return {'items': sorted(found.values(), key=lambda r: r['name']), 'warning': notifications.configuration_warning()}


def queue(uid, request_id, items):
    warning = notifications.configuration_warning()
    if warning: raise HTTPException(409, warning)
    expected = {item['id']: item['fingerprint'] for item in items}
    if not expected or len(expected) != len(items): raise HTTPException(422, '请选择有效的填写人，不可重复')
    current = targets()
    with records.SessionLocal() as db:
        require_schema(db)
        db.execute(select(Resource).where(Resource.id == 'daily:control').with_for_update()).scalar_one()
        previous = db.get(Resource, 'reminder:' + request_id)
        if previous:
            if previous.payload['operatorId'] != uid or previous.payload['requested'] != {str(k): v for k, v in expected.items()}:
                raise HTTPException(409, '提醒请求已存在，请重新预览')
            return {'requestId': request_id, 'repeat': True}
        recipients = {}
        now = records.now()
        for person, fingerprint in expected.items():
            if person not in current or current[person]['fingerprint'] != fingerprint:
                raise HTTPException(409, '待填写商品或负责人已变化，请重新预览')
            key = 'reminder-user:' + str(person)
            state = db.get(Resource, key)
            ok, note = eligible(state.payload if state else {})
            if not ok: raise HTTPException(409, note)
            recipients[str(person)] = {**current[person], 'status': 'pending', 'events': [{'status': 'pending', 'at': now.isoformat()}]}
            payload = {**(state.payload if state else {}), 'status': 'pending', 'requestId': request_id}
            if state: state.payload, state.updated_at = payload, now
            else: db.add(Resource(id=key, kind='reminder_target', payload=payload, created_at=now, updated_at=now))
        db.add(Resource(id='reminder:' + request_id, kind='daily_reminder', created_at=now, updated_at=now,
            payload={'operatorId': uid, 'requested': {str(k): v for k, v in expected.items()}, 'recipients': recipients,
                     'createdAt': now.isoformat(), 'channel': 'feishu', 'botName': notifications.BOT_NAME}))
        db.commit()
    return {'requestId': request_id, 'repeat': False}


def status(request_id):
    with records.SessionLocal() as db:
        require_schema(db)
        row = db.get(Resource, 'reminder:' + request_id)
        if not row: raise HTTPException(404, '提醒记录不存在')
        return copy.deepcopy(row.payload)


def transition(request_id, person, state, **details):
    with records.SessionLocal() as db:
        row = db.execute(select(Resource).where(Resource.id == 'reminder:' + request_id).with_for_update()).scalar_one()
        payload = copy.deepcopy(row.payload)
        target = payload['recipients'][str(person)]
        if state == 'sending' and target['status'] != ('sending' if details else 'pending'): return False
        now = records.now()
        target.update(details, status=state)
        target['events'].append({'status': state, 'at': now.isoformat(), **details})
        row.payload, row.updated_at = payload, now
        guard = db.get(Resource, 'reminder-user:' + str(person))
        if guard and guard.payload.get('requestId') == request_id:
            guard.payload = {**guard.payload, 'status': state, **({'lastSentAt': now.isoformat()} if state == 'sent' else {})}
            guard.updated_at = now
        db.commit()
    return True


def portal_notice(request_id, person):
    from procurement_clearance import portal_reminders
    with records.SessionLocal() as db:
        row = db.execute(select(Resource).where(Resource.id == 'reminder:' + request_id).with_for_update()).scalar_one()
        payload = copy.deepcopy(row.payload)
        target = payload['recipients'][str(person)]
        if target.get('portalMessageId'): return target['portalMessageId']
        if target['status'] != 'sending': return None
        guard = db.get(Resource, 'reminder-user:' + str(person))
        previous = guard.payload if guard else {}
        message_id, sent_at = portal_reminders.create(db, payload['operatorId'], person, target['rows'],
            previous_id=previous.get('lastPortalMessageId'), previous_at=previous.get('lastPortalSentAt'))
        target.update(portalMessageId=message_id, portalStatus='sent', portalSentAt=sent_at)
        if guard and guard.payload.get('requestId') == request_id:
            guard.payload = {**guard.payload, 'lastPortalSentAt': sent_at, 'lastPortalMessageId': message_id}
        row.payload, row.updated_at = payload, records.now()
        db.commit()
        return message_id


def deliver(request_id):
    for key, recipient in status(request_id)['recipients'].items():
        uid = int(key)
        attempted = False
        try:
            
            if not transition(request_id, uid, 'sending'): continue
            latest = targets().get(uid)
            if not latest or latest['fingerprint'] != recipient['fingerprint']:
                transition(request_id, uid, 'skipped', note='方案或分配已变化，请重新预览')
                continue
            with records.SessionLocal() as db:
                person = db.get(User, uid)
                username = person.username if person and person.is_active else None
            if not username: raise notifications.ReminderError('填写账号不可用')
            portal_notice(request_id, uid)
            from feishu.user_map import get_feishu_uid
            receiver = get_feishu_uid(username)
            if not receiver: raise notifications.ReminderError('填写人未匹配飞书账号')
            client = notifications.verified_client()
            url = notifications.portal_base() + '/#/clearance-plans/index?view=ledger&plan_state=unfilled'
            card = {'schema': '2.0', 'header': {'title': {'tag': 'plain_text', 'content': '清仓方案填写提醒'}},
                'body': {'elements': [{'tag': 'markdown', 'content': f"{recipient['name']}，您有 {recipient['rows']} 个超120天商品尚未填写方案，请进入日常库存工作台核对。"},
                    {'tag': 'button', 'text': {'tag': 'plain_text', 'content': '打开运营工作台'}, 'type': 'primary',
                     'behaviors': [{'type': 'open_url', 'default_url': url}]}]}}
            transition(request_id, uid, 'sending', card=card, receiver=receiver)
            attempted = True
            from feishu.service import send_card
            result = send_card(receiver, card, receive_id_type='user_id', client=client)
            state = 'sent' if result.get('ok') and result.get('message_id') else 'unknown' if result.get('ok') or result.get('code', -1) == -1 else 'failed'
            transition(request_id, uid, state, messageId=result.get('message_id', ''), note={'sent':'雅典娜提醒已发送','unknown':'结果待核实，请勿重复发送','failed':'飞书拒绝发送'}[state])
        except Exception as exc:
            transition(request_id, uid, 'unknown' if attempted else 'failed', note=str(exc) if isinstance(exc, notifications.ReminderError) else '发送失败或结果待核实，请检查配置')
