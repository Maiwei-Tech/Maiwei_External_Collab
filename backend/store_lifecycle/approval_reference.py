"""Resolve a pasted approval share link within the signed-in operator's own tasks."""
import re
from urllib.parse import parse_qs, urlsplit

import requests
from fastapi import HTTPException
from feishu.user_map import get_feishu_uid
from .expense_feishu import transport

NATIVE_CODE = re.compile(r'[A-Za-z0-9_-]{1,100}')
SHARE_URL = re.compile(r'https://go\.feishu\.cn/approval/s/[A-Za-z0-9_-]{1,64}/?')


def resolve(value, user, access):
    if NATIVE_CODE.fullmatch(value) and not value.isdigit():
        return value
    if not SHARE_URL.fullmatch(value):
        raise HTTPException(422, '请粘贴飞书审批分享短链或原生实例编码。展示流水号不能用于关联。')
    user_id = get_feishu_uid(user.username)
    if not user_id:
        raise HTTPException(409, '当前员工未绑定飞书账号，请使用原生实例编码。')
    try:
        
        
        with requests.get(value, allow_redirects=False, timeout=5, stream=True) as response:
            location = urlsplit(response.headers.get('location', ''))
            ids = parse_qs(location.query).get('InstanceID', [])
            valid = response.is_redirect and location.scheme == 'https' and location.netloc == 'oa.feishu.cn' and location.path == '/approval/web/api/ShortToLong'
    except (requests.RequestException, ValueError):
        raise HTTPException(503, '暂时无法读取飞书分享链接，请重试或填写原生实例编码。') from None
    if not valid or len(ids) != 1 or not re.fullmatch(r'\d{1,25}', ids[0]):
        raise HTTPException(422, '该分享链接未返回可核验的飞书审批实例。')

    for topic, max_pages in ((2, 3), (1, 1)):
        params = {'user_id': user_id, 'user_id_type': 'user_id', 'topic': topic, 'page_size': 20}
        for _ in range(max_pages):
            data = transport.call('GET', '/approval/v4/tasks/query', access, params=params,
                                  allow_redirects=False).get('data') or {}
            for task in data.get('tasks') or []:
                code = task.get('process_code')
                if str(task.get('process_id')) == ids[0] and isinstance(code, str) and NATIVE_CODE.fullmatch(code):
                    return code
            if not data.get('has_more') or not data.get('page_token'):
                break
            params['page_token'] = data['page_token']
    raise HTTPException(404, '在当前员工最近的已办和待办中没有匹配到这张单，请提供原生审批实例编码。')
