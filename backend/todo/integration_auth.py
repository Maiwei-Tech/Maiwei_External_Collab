"""按服务单独配置密钥和可接收人员；不接受门户 JWT 作为服务凭据。"""
from dataclasses import dataclass
import hmac
import json
import os
import re

from fastapi import Depends, HTTPException
from fastapi.security import APIKeyHeader

key_header = APIKeyHeader(name='X-Todo-Service-Key', auto_error=False)


@dataclass(frozen=True)
class ServiceClient:
    id: str
    name: str
    user_ids: tuple

    @property
    def source_key(self):
        return 'service:' + self.id

    def check_recipient(self, user_id):
        if '*' not in self.user_ids and user_id not in self.user_ids:
            raise HTTPException(403, '该服务未获准向此用户推送待办')


def authenticate(key=Depends(key_header)):
    if not key or len(key) > 512:
        raise HTTPException(401, '需要有效的 X-Todo-Service-Key')
    try:
        entries = json.loads(os.environ.get('TODO_INTEGRATION_CLIENTS') or '[]')
        if not isinstance(entries, list):
            raise ValueError()
        seen, secrets = set(), set()
        clients = []
        for entry in entries:
            cid, name, env, users = (entry.get(k) for k in ('id', 'name', 'key_env', 'user_ids'))
            if (not isinstance(cid, str) or not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', cid)
                    or cid in seen or not isinstance(name, str) or not 1 <= len(name.strip()) <= 100
                    or not isinstance(env, str) or not re.fullmatch(r'[A-Z][A-Z0-9_]*', env)
                    or not isinstance(users, list) or not users
                    or not all(v == '*' or (type(v) is int and v > 0) for v in users)):
                raise ValueError()
            seen.add(cid)
            secret = os.environ.get(env, '')
            if secret:
                if len(secret) < 32 or len(secret) > 512 or secret in secrets:
                    raise ValueError()
                secrets.add(secret)
                clients.append((secret, ServiceClient(cid, name.strip(), tuple(users))))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(503, '待办服务调用方配置无效，请联系管理员') from None
    for secret, client in clients:
        if hmac.compare_digest(key.encode(), secret.encode()):
            return client
    raise HTTPException(401, '待办服务凭据无效')
