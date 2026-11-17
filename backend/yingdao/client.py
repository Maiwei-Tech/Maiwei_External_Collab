
"""影刀 RPA 开放接口客户端:鉴权 + 启动应用。**业务无关**,任何影刀应用都用它。

照 运维共享交接资料《影刀RPA触发-源码与复用指南》 §1 搬,改了五处(spec §6):
密钥走 env、只在鉴权失败时重签一次、executeScope 是模块常量、不走本机代理、robot_uuid 传参。

═══════════════════════════════════════════════════════════════════
🔴 调用结果分三类,调用方(shipping_order.trigger)据此决定去重 claim 的去留
═══════════════════════════════════════════════════════════════════

    成功            拿到 jobUuid                                   → 返回 data
    rejected        影刀**明确**没建 job:token 阶段失败 / 配置缺失 / JSON success=false
                                                                    → 抛 YingdaoError
    unknown         job/start 的 requests.post **已经调用之后**抛的任何异常
                    (读超时 / 连接断 / 非 JSON 响应)—— 任务可能已经起来了
                                                                    → 抛 YingdaoUnknownResult

unknown 绝不重发:重发就是复用指南 §4.2 说的「同一业务跑两次」。
"""
from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

import requests

from config import config

logger = logging.getLogger(__name__)




EXECUTE_SCOPE = "any"






AUTH_FAILURE_CODES = (401, 403)
AUTH_FAILURE_HINTS = ("未认证", "token", "鉴权", "auth", "expired", "过期", "unauthorized")

TOKEN_TIMEOUT = 10
JOB_TIMEOUT = 30


class YingdaoError(RuntimeError):
    """影刀明确没建 job(rejected)。"""


class YingdaoUnknownResult(YingdaoError):
    """job/start 请求已发出,结果未知(unknown)。"""


def _cfg() -> dict:
    return config.get("yingdao") or {}


def _real(v) -> bool:
    s = v.strip() if isinstance(v, str) else ""
    return bool(s) and not s.startswith("REPLACE_ME")


def is_configured() -> bool:
    """enabled 且两个密钥都不是占位符。群 webhook 不算(通知通道不该卡死触发)。"""
    c = _cfg()
    return bool(c.get("enabled")) and _real(c.get("access_key_id")) and _real(c.get("access_key_secret"))


_session: Optional[requests.Session] = None


def _http() -> requests.Session:
    """不走本机代理(trust_env=False):国内服务经 Clash 之类的代理易 Read timeout,
    174 出站本来就是直连。测试用 monkeypatch 替换这个函数。"""
    global _session
    if _session is None:
        s = requests.Session()
        s.trust_env = False
        _session = s
    return _session



_token_lock = threading.Lock()
_cached_token: Optional[str] = None
_token_expire_at: float = 0.0


def reset_token_cache() -> None:
    global _cached_token, _token_expire_at
    with _token_lock:
        _cached_token, _token_expire_at = None, 0.0


def get_access_token(force_refresh: bool = False) -> str:
    """进程内缓存,过期前 60 秒失效。失败一律 YingdaoError(rejected:还没发 job)。"""
    global _cached_token, _token_expire_at
    with _token_lock:
        now = time.time()
        if not force_refresh and _cached_token and now < _token_expire_at:
            return _cached_token
        c = _cfg()
        key_id, secret = c.get("access_key_id"), c.get("access_key_secret")
        if not (_real(key_id) and _real(secret)):
            raise YingdaoError("影刀 access_key_id / access_key_secret 未配置")
        base = (c.get("base_url") or "https://api.yingdao.com").rstrip("/")
        try:
            r = _http().get(f"{base}/oapi/token/v2/token/create",
                            params={"accessKeyId": key_id.strip(), "accessKeySecret": secret.strip()},
                            timeout=TOKEN_TIMEOUT)
            d = r.json()
        except Exception as e:                              # noqa: BLE001
            
            
            
            raise YingdaoError("影刀鉴权请求失败: %s" % type(e).__name__) from e
        if not isinstance(d, dict) or not d.get("success"):
            raise YingdaoError(f"影刀鉴权失败: {d}")        
        data = d.get("data") or {}
        token = data.get("accessToken")
        if not token:
            raise YingdaoError(f"影刀鉴权响应缺 accessToken: {d}")
        expires_in = int(data.get("expiresIn") or 7199)
        _cached_token = token
        _token_expire_at = now + max(60, expires_in - 60)
        return token


def build_job_body(robot_uuid: str, params: Optional[List[Dict[str, Any]]],
                   *, idempotent_uuid: Optional[str] = None) -> Dict[str, Any]:
    """构造「启动应用运行」请求体。抽出来是为了能在不真的调接口的前提下钉字段。"""
    c = _cfg()
    if not (robot_uuid or "").strip():
        raise YingdaoError("影刀 robot_uuid 未配置")
    group = (c.get("robot_client_group_uuid") or "").strip()
    if not group:
        raise YingdaoError("影刀 robot_client_group_uuid 未配置")
    return {
        
        "robotClientGroupUuid": group,
        "robotUuid": robot_uuid.strip(),
        "executeScope": EXECUTE_SCOPE,
        
        "idempotentUuid": idempotent_uuid or str(uuid.uuid4()),
        "waitTimeoutSeconds": int(c.get("wait_timeout_seconds") or 1800),
        "priority": c.get("priority") or "middle",
        "params": list(params or []),
    }


def _looks_like_auth_failure(status_code: int, data: Dict[str, Any]) -> bool:
    if status_code in AUTH_FAILURE_CODES:                   
        return True
    try:                                                    
        if int(data.get("code")) in AUTH_FAILURE_CODES:
            return True
    except (TypeError, ValueError):
        pass
    blob = " ".join(str(data.get(k, "")) for k in ("code", "msg", "message")).lower()
    return any(h in blob for h in AUTH_FAILURE_HINTS)


def _post_job(body: Dict[str, Any], token: str) -> Tuple[int, Dict[str, Any]]:
    """发一次 job/start。🔴 从 requests.post 被调用起,任何异常都算 unknown。"""
    base = (_cfg().get("base_url") or "https://api.yingdao.com").rstrip("/")
    try:
        r = _http().post(f"{base}/oapi/dispatch/v2/job/start", json=body,
                         headers={"Authorization": f"Bearer {token}",
                                  "Content-Type": "application/json"},
                         timeout=JOB_TIMEOUT)
    except Exception as e:                                  # noqa: BLE001
        raise YingdaoUnknownResult(f"影刀 job/start 请求发出后异常,结果未知: {e}") from e
    try:
        data = r.json()
    except Exception as e:                                  # noqa: BLE001
        if r.status_code in (401, 403):
            return r.status_code, {}                        
        raise YingdaoUnknownResult(
            f"影刀 job/start 返回非 JSON(HTTP {r.status_code}),结果未知") from e
    return r.status_code, (data if isinstance(data, dict) else {})


def start_job(robot_uuid: str, params: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    """启动一个影刀应用。返回影刀的 data(含 jobUuid)。异常语义见模块 docstring。"""
    body = build_job_body(robot_uuid, params)               
    token = get_access_token()                              
    status, data = _post_job(body, token)
    if data.get("success"):
        return data.get("data") or {}
    if _looks_like_auth_failure(status, data):
        
        
        logger.warning("event=yingdao.auth.retry status=%s resp=%s", status, str(data)[:200])
        reset_token_cache()
        token = get_access_token(force_refresh=True)
        status, data = _post_job(body, token)
        if data.get("success"):
            return data.get("data") or {}
    raise YingdaoError(f"影刀启动应用失败: {data or ('HTTP %s' % status)}")
