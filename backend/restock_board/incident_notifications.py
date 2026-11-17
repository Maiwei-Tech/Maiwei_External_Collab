"""Notify the responsible operator once when a confirmed incident is created."""
from datetime import datetime
from urllib.parse import urlsplit
import logging

from auth.models import User
from config import config
from messages.models import Message
from digital_work.notifications import verified_client, IdentityVerificationError
from feishu.client import FeishuNotConfigured
from feishu.service import send_card
from feishu.user_map import get_feishu_uid
from .incidents import ProductIncident

logger = logging.getLogger(__name__)


def prepare(db, row, actor_id):
    person = db.query(User.id, User.username, User.is_active).filter(User.id == row.owner_user_id).one()
    title = f'【紧急处理 {row.priority}】{row.shop} · {row.asin}'
    content = (f'事项 #{row.id}｜责任运营：{row.operator}\n店铺：{row.shop}\n'
               f'ASIN：{row.asin}\nSeller SKU：{row.seller_sku}\n'
               f'异常：{row.fact}\n影响：{row.impact}\n依据：{row.evidence}\n'
               f'响应截止：{row.response_due_at:%Y-%m-%d %H:%M}（北京时间）\n'
               f'最晚行动：{row.due_at:%Y-%m-%d %H:%M}（北京时间）')
    path = f'/#/amz/restock-workbench?incident={row.id}'
    db.add(Message(title=title[:200], content=content + '\n紧急事项入口：' + path,
                   recipient_type='user', recipient_ids=[row.owner_user_id], sender_id=actor_id,
                   popup=False, push_feishu=False, is_active=True))
    row.events = [*row.events, dict(action='notification', actor=actor_id,
        at=datetime.now().isoformat(), note='站内通知已生成；飞书待发送')]
    return dict(id=row.id, actor=actor_id, username=person.username, active=person.is_active,
                title=title, content=content, path=path)


def deliver(db, message):
    
    result = dict(portal_ok=True, feishu_ok=False)
    try:
        client = verified_client()
        base = str((config.get('app') or {}).get('portal_base_url') or '').rstrip('/')
        url = urlsplit(base)
        if (url.scheme not in {'https', 'http'} or not url.hostname or
            url.hostname in {'localhost', '127.0.0.1', '0.0.0.0', '::1'} or
            url.username or url.password or url.query or url.fragment):
            raise IdentityVerificationError('门户正式访问地址未配置，飞书未发送')
        if not message['active']:
            raise IdentityVerificationError('责任运营已停用，飞书未发送')
        uid = get_feishu_uid(message['username'])
        if not uid:
            raise IdentityVerificationError('责任运营未匹配飞书账号，未发送')
        card = {'schema': '2.0', 'header': {'title': {'tag': 'plain_text', 'content': message['title']}, 'template': 'red'},
                'body': {'elements': [
                    {'tag': 'div', 'text': {'tag': 'plain_text', 'content': message['content']}},
                    {'tag': 'button', 'text': {'tag': 'plain_text', 'content': '打开紧急事项'},
                     'type': 'primary', 'behaviors': [{'type': 'open_url', 'default_url': base + message['path']}]}]}}
        response = send_card(uid, card, receive_id_type='user_id', client=client)
        result['feishu_ok'] = bool(response.get('ok') and response.get('message_id'))
        if result['feishu_ok']:
            result['message_id'] = response['message_id']
        else:
            result['error'] = f'飞书发送未确认成功（代码 {response.get("code", "未知")}），请核对收件情况'
    except (FeishuNotConfigured, IdentityVerificationError) as exc:
        result['error'] = str(exc)
    except Exception:
        result['error'] = '飞书发送或核验异常，结果待核对；不自动重发'
    note = ('飞书已发送（演示人员049的智能助手）｜消息编号 ' + result['message_id']
            if result['feishu_ok'] else result['error'])
    try:
        
        row = db.query(ProductIncident).populate_existing().filter_by(id=message['id']).with_for_update().one()
        row.events = [*row.events, dict(action='notification', actor=message['actor'],
                                       at=datetime.now().isoformat(), note=note)]
        db.commit()
    except Exception:
        db.rollback()
        logger.error('incident_notification.audit_failed incident_id=%s', message['id'])
        result['audit_error'] = '通知结果留档失败，请核对收件情况'
    return result
