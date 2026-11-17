"""分配完成后的雅典娜对接提醒；先提交任务，再发消息，结果只追加留档。"""
import logging
from urllib.parse import urlsplit, quote

from auth.models import User
from config import config
from digital_work.models import Entry
from messages.models import Message
from feishu.client import FeishuNotConfigured, EXPECTED_ATHENA_BOT_NAME as EXPECTED_BOT_NAME, get_verified_athena_client
from feishu.service import send_card
from feishu.user_map import get_feishu_uid, reset_user_map

logger = logging.getLogger(__name__)


class IdentityVerificationError(ValueError):
    """仅承载可向用户展示的身份核验诊断，不包含凭据或原始响应。"""


def verified_client():
    try:
        return get_verified_athena_client()
    except FeishuNotConfigured as exc:
        raise IdentityVerificationError(str(exc)) from None


def display(person):
    return (person.full_name or person.username) if person else '待确认'


def prepare(row, operator, db):
    requester = db.get(User, row.requester_id) if row.requester_id else None
    developer = db.get(User, row.owner_id)
    title = f'【需求已分配】DW-{row.id} · {row.title}'
    lines = [f'需求人：{display(requester)}｜开发人：{display(developer)}',
             f'分配人：{display(operator)}｜计划完成：{row.due_date or "未排期"}',
             '请需求人尽快与开发人对接业务场景、输入输出、样例数据和验收标准。',
             '请开发人在告知参会人后开启录音，会后把沟通结论、录音链接和待确认事项回填到该需求的“沟通留档”。',
             '开发进度、时间节点和后续测试反馈均在同一需求跟踪。']
    base = str((config.get('app') or {}).get('portal_base_url') or '').rstrip('/')
    try:
        parsed = urlsplit(base)
        valid_url = parsed.scheme in {'http', 'https'} and parsed.hostname not in {None, 'localhost', '127.0.0.1', '0.0.0.0', '::1'} and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment
    except ValueError:
        valid_url = False
    recipients = [(requester, '需求人'), (developer, '开发主负责人')]
    if len(row.developers) > 1:
        lines.append('多人开发分工：')
        for member in row.developers:
            person = db.get(User, member.user_id)
            lines.append(f'{display(person)}：{member.responsibility}')
            if member.user_id != row.owner_id:
                recipients.append((person, '协作开发人'))
    unique = {}
    for person, role in recipients:
        key = person.id if person else role
        if key in unique:
            unique[key] = (person, unique[key][1] + '兼' + role)
        else:
            unique[key] = (person, role)
    recipients = list(unique.values())
    messages = []
    for person, role in recipients:
        message = {'person': person, 'role': role, 'valid_url': valid_url}
        meeting_url = 'https://applink.feishu.cn/client/calendar/event/create?summary=' + quote(
            f'需求对接 · DW-{row.id} · {row.title}', safe='')
        elements = [{'tag': 'div', 'text': {'tag': 'plain_text', 'content': '\n'.join(lines[:2])}},
                    {'tag': 'div', 'text': {'tag': 'plain_text', 'content': '\n'.join(lines[2:])}},
                    {'tag': 'div', 'text': {'tag': 'plain_text', 'content': '预约时请选择会议时间并邀请对接双方及相关参会人，确认保存后才会创建日程。'}},
                    {'tag': 'button', 'text': {'tag': 'plain_text', 'content': '预约会议'},
                     'type': 'primary', 'behaviors': [{'type': 'open_url', 'default_url': meeting_url}]}]
        if valid_url:
            elements.append({'tag': 'button', 'text': {'tag': 'plain_text', 'content': '打开需求'},
                             'type': 'default', 'behaviors': [{'type': 'open_url', 'default_url': f'{base}/#/digital-work/index?demand={row.id}'}]})
        message['card'] = {'schema': '2.0', 'config': {'width_mode': 'default'},
                           'header': {'title': {'tag': 'plain_text', 'content': title}, 'template': 'blue'},
                           'body': {'direction': 'vertical', 'vertical_spacing': 'medium', 'elements': elements}}
        
        message['portal_created'] = bool(person and person.is_active)
        if message['portal_created']:
            db.add(Message(title=title[:200],
                           content='\n'.join(lines) + f'\n需求入口：/#/digital-work/index?demand={row.id}',
                           recipient_type='user', recipient_ids=[person.id],
                           popup=False, push_feishu=False, is_active=True, sender_id=operator.id))
        messages.append(message)
    db.add(Entry(demand_id=row.id, kind='audit', author_id=operator.id, author_name=display(operator),
                 content='站内对接通知已生成：' + '、'.join(display(m['person']) for m in messages if m['portal_created'])))
    db.add(Entry(demand_id=row.id, kind='audit', author_id=operator.id, author_name=display(operator),
                 content='飞书对接通知待发送：' + '、'.join(f'{m["role"]} {display(m["person"])}' for m in messages)))
    return messages


def deliver(row, operator, messages, db):
    results = []
    client = None
    identity_error = ''
    try:
        if any(not message.get('dispatch_id') for message in messages):
            client = verified_client()
    except (FeishuNotConfigured, IdentityVerificationError) as exc:
        identity_error = str(exc)
    except Exception as exc:
        identity_error = '雅典娜身份查询连接或响应异常，未发送；请检查运行服务的网络与配置'
        logger.warning('digital_work.identity_check_failed demand_id=%s error_type=%s', row.id, type(exc).__name__)
    for message in messages:
        person = message['person']
        result = {'role': message['role'], 'name': display(person), 'ok': False}
        try:
            if message.get('dispatch_id'):
                from todo.cards import deliver as deliver_todo
                dispatch = deliver_todo(db, message['dispatch_id'])
                result['ok'] = dispatch.notification_status == 'sent'
                result['dispatch_id'] = dispatch.id
                if result['ok']:
                    result['message_id'] = dispatch.message_id
                else:
                    result['error'] = dispatch.notification_error or '待办已保存；通知未发送，请在待办详情核对'
            elif identity_error:
                result['error'] = identity_error
            elif not message['valid_url']:
                result['error'] = '门户正式访问地址未配置，未发送'
            elif not person or not person.is_active:
                result['error'] = '收件人未确认或已停用，未发送'
            else:
                uid = get_feishu_uid(person.username)
                if not uid:
                    
                    reset_user_map()
                    uid = get_feishu_uid(person.username)
                if not uid:
                    result['error'] = '未匹配飞书账号，未发送'
                else:
                    response = send_card(uid, message['card'], receive_id_type='user_id', client=client)
                    result['ok'] = bool(response.get('ok') and response.get('message_id'))
                    if result['ok']:
                        result['message_id'] = response['message_id']
                    if not result['ok']:
                        result['error'] = f'飞书发送未确认成功（代码 {response.get("code", "未知")}），请先核对收件消息'
        except Exception:
            result['error'] = '通知发送异常，结果待核对；任务分配已保存'
        results.append(result)
        notice_kind = '飞书待办通知' if message.get('dispatch_id') else '飞书对接通知'
        db.add(Entry(demand_id=row.id, kind='audit', author_id=operator.id, author_name=display(operator),
                     content=f'{notice_kind}｜{result["role"]} {result["name"]}｜' +
                     (f'已发送（{EXPECTED_BOT_NAME}）｜消息编号 {result["message_id"]}' if result['ok'] else result['error'])))
    try:
        db.commit()
    except Exception:
        db.rollback()
        logger.error('digital_work.notification_audit_failed demand_id=%s', row.id)
        return {'ok': False, 'message': '任务已保存；通知结果留档失败，请核对飞书收件情况', 'items': results}
    ok = all(r['ok'] for r in results)
    portal_ok = all(m.get('portal_created', False) for m in messages)
    prefix = ('任务已保存，统一待办已同步' if any(m.get('dispatch_id') for m in messages) else
              '分配已保存，站内通知已发送（右上角铃铛 → 消息）' if portal_ok else '分配已保存，请核对站内通知收件人')
    if portal_ok and any(not m.get('dispatch_id') for m in messages):
        prefix += '，站内通知已发送'
    return {'ok': ok, 'portal_ok': portal_ok, 'message': prefix + '；飞书对接提醒已发送' if ok else
            f'{prefix}；{next(r["error"] for r in results if not r["ok"])}。详情见需求变更记录', 'items': results}
