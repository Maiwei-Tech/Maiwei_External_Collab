"""标准待办通知卡片：雅典娜身份、门户直达、附件名称；不把文件公开上传到图床。"""
from datetime import datetime, timedelta
import logging
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from config import config
from feishu.client import get_verified_athena_client
from feishu.service import send_card
from feishu.user_map import get_feishu_uid, reset_user_map
from todo.models import Todo, TodoDispatch

logger = logging.getLogger(__name__)


def portal_base():
    base = str((config.get('app') or {}).get('portal_base_url') or '').rstrip('/')
    try:
        parsed = urlsplit(base)
        valid = (parsed.scheme in {'http', 'https'} and parsed.hostname
                 and parsed.hostname not in {'localhost', '127.0.0.1', '0.0.0.0', '::1'}
                 and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment)
        parsed.port
    except ValueError:
        valid = False
    if not valid:
        raise ValueError('门户正式访问地址未正确配置，待办已保存，通知未发送')
    return base


def build_card(row):
    todo = row.todo
    url = f'{portal_base()}/#/todo-inbox/index?task={todo.id}'
    lines = [f'执行人：{row.assignee.full_name or row.assignee.username}', f'来源：{row.source_name}',
             '截止时间：' + (todo.due_at.strftime('%Y-%m-%d %H:%M（北京时间）') if todo.due_at else '未设置'),
             '优先级：' + {'low': '低', 'normal': '普通', 'high': '高'}[todo.priority]]
    elements = [{'tag': 'div', 'text': {'tag': 'plain_text', 'content': '\n'.join(lines)}}]
    if todo.description:
        elements.append({'tag': 'div', 'text': {'tag': 'plain_text', 'content': todo.description[:1500]}})
    if todo.attachments:
        elements.append({'tag': 'div', 'text': {'tag': 'plain_text', 'content':
            '附件（登录门户查看）：\n' + '\n'.join(file.filename for file in todo.attachments)}})
    elements.append({'tag': 'button', 'type': 'primary', 'text': {'tag': 'plain_text', 'content': '查看并处理待办'},
                     'behaviors': [{'type': 'open_url', 'default_url': url}]})
    if row.source_url:
        source_url = portal_base() + row.source_url if row.source_key in {'system:digital_work', 'system:supply_chain_reference'} else row.source_url
        elements.append({'tag': 'button', 'type': 'default', 'text': {'tag': 'plain_text', 'content': '打开业务来源'},
                         'behaviors': [{'type': 'open_url', 'default_url': source_url}]})
    elements.append({'tag': 'div', 'text': {'tag': 'plain_text', 'content':
        f'待办 #{todo.id} · 请在门户处理，当前状态以门户为准。'}})
    return {'schema': '2.0', 'config': {'width_mode': 'default'},
            'header': {'title': {'tag': 'plain_text', 'content': '新待办 · ' + todo.title[:70]}, 'template': 'blue'},
            'body': {'direction': 'vertical', 'vertical_spacing': 'medium', 'elements': elements}}


def deliver(db, dispatch_id):
    
    claimed = db.query(TodoDispatch).filter(TodoDispatch.id == dispatch_id,
        TodoDispatch.todo.has(Todo.status == 'pending'),
        TodoDispatch.notification_status.in_(['pending', 'failed'])).update({
            'notification_status': 'sending', 'notification_started_at': datetime.now(),
            'notification_error': None}, synchronize_session=False)
    db.commit()
    row = db.get(TodoDispatch, dispatch_id)
    db.refresh(row)
    if not claimed:
        return row
    try:
        if not row.assignee.is_active:
            raise ValueError('接收人已停用，未发送通知')
        card = build_card(row)
        username, todo_id = row.assignee.username, row.todo_id
        db.rollback()  
        client = get_verified_athena_client()
        uid = get_feishu_uid(username)
        if not uid:
            reset_user_map()
            uid = get_feishu_uid(username)
        if not uid:
            raise ValueError('接收人未匹配飞书账号，待办已保存，通知未发送')
        
        todo = db.get(Todo, todo_id)
        if not todo or todo.status != 'pending':
            row.notification_status = 'skipped'
            row.notification_error = '本轮待办已流转或完成，未发送过期通知'
            db.commit()
            return row
        db.rollback()
    except Exception as exc:
        row.notification_status = 'failed'
        row.notification_error = str(exc) if isinstance(exc, ValueError) else '雅典娜身份、网络或飞书人员映射核验失败，未发送；请联系管理员'
        logger.warning('todo.notification_prepare_failed dispatch_id=%s error_type=%s', row.id, type(exc).__name__)
    else:
        try:
            sent = send_card(uid, card, receive_id_type='user_id', client=client,
                             message_uuid=str(uuid5(NAMESPACE_URL, f'portal-todo-dispatch:{dispatch_id}')))
        except Exception:
            sent = {'ok': False, 'uncertain': True}
        if sent.get('ok') and sent.get('message_id'):
            row.notification_status = 'sent'
            row.message_id = sent['message_id']
            row.notified_at = datetime.now()
        elif sent.get('uncertain') or sent.get('ok'):
            row.notification_status = 'unknown'
            row.notification_error = '飞书发送结果未确认，请先核对收件情况，避免重复通知'
        else:
            row.notification_status = 'failed'
            row.notification_error = '飞书明确拒绝通知，请联系管理员核对应用权限及接收人'
    db.commit()
    return row


def retry(db, row, confirm_resend=False):
    if not row.todo:
        raise HTTPException(409, '待办已删除，不能重新通知')
    if row.todo.status != 'pending':
        raise HTTPException(409, '待办已完成，不再发送新待办通知')
    if row.notification_status == 'sending':
        if not row.notification_started_at or row.notification_started_at > datetime.now() - timedelta(minutes=2):
            raise HTTPException(409, '通知正在发送，请稍后查询结果')
        row.notification_status = 'unknown'
    if row.notification_status == 'unknown':
        if not confirm_resend:
            db.commit()
            raise HTTPException(409, '上次通知结果未确认；请核对飞书后携带confirm_resend=true明确重发')
        row.notification_status = 'pending'
    if row.notification_status == 'skipped':
        row.notification_status = 'pending'
    db.commit()
    return deliver(db, row.id)
