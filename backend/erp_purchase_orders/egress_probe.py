"""领星出口自证埋点。

改造后「能拉到数据」**完全不能**证明走对了路 —— 办公室 IP 也在领星白名单里,
所以 proxies 没生效时业务照样成功、日志一切正常,看不出任何异常,
直到某天办公室动态 IP 变更、同步静默失败一整天。

三重印证:
1. configured    —— 代码路径确实传了 proxies(证明改造生效)
2. socket_peer   —— 底层 TCP 连接的实际对端(最硬的证据)
3. lingxing_sees —— 领星视角看到的源 IP(权威,来自领星官方接口)

铁律:任何异常都不允许向外抛。埋点只负责观测,绝不能让同步任务失败。
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter

logger = logging.getLogger(__name__)

PROBE_URL = "https://toolbox.lingxing.com/api/getIp"
PROBE_TIMEOUT = 15


class _PeerRecordingAdapter(HTTPAdapter):
    """记录底层 socket 的对端地址。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.last_peer: Optional[Tuple[str, int]] = None

    def send(self, request, **kwargs):
        resp = super().send(request, **kwargs)
        try:
            sock = None
            conn = getattr(resp.raw, "_connection", None)
            if conn is not None:
                sock = getattr(conn, "sock", None)
            if sock is None:
                fp = getattr(resp.raw, "_fp", None)
                raw = getattr(getattr(fp, "fp", None), "raw", None)
                sock = getattr(raw, "_sock", None)
            if sock is not None:
                self.last_peer = sock.getpeername()
        except Exception:
            pass  
        return resp


def _parse_ip(payload: Any) -> Optional[str]:
    m = re.search(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b", str((payload or {}).get("data", "")))
    return m.group(1) if m else None


def observe_egress(proxies: Optional[Dict[str, str]]) -> Dict[str, Any]:
    """用与业务调用【完全相同】的 proxies 配置探一次出口。永不抛异常。

    刻意**不动** `session.trust_env`(保持默认 True):业务侧是裸 `requests.post(...,
    proxies=...)`,requests 在 trust_env=True 时仍会把环境变量里的代理 setdefault
    进来。埋点若关掉 trust_env,一旦有人设了 HTTPS_PROXY,埋点会报 DIRECT 而业务
    实际走了代理 —— 自证工具反而说谎,与它存在的目的相反。
    """
    result: Dict[str, Any] = {
        "configured": (proxies or {}).get("https") or None,
        "socket_peer": None,
        "lingxing_sees": None,
        "error": None,
    }
    try:
        session = requests.Session()
        if proxies:
            session.proxies = dict(proxies)
        adapter = _PeerRecordingAdapter()
        session.mount("https://", adapter)
        try:
            resp = session.get(PROBE_URL, timeout=PROBE_TIMEOUT)
            result["lingxing_sees"] = _parse_ip(resp.json())
        finally:
            if adapter.last_peer:
                host, port = adapter.last_peer[0], adapter.last_peer[1]
                result["socket_peer"] = f"{host}:{port}"
            session.close()
    except Exception as exc:
        result["error"] = type(exc).__name__
    return result


def log_egress(tag: str, proxies: Optional[Dict[str, str]],
               expected_ip: Optional[str] = None) -> Dict[str, Any]:
    """探测并打一行结构化日志。出口不符打 ERROR,但【不抛异常】。

    `expected_ip` 传 None 时只记基线读数、不做比对 —— 隧道开关没打开的观察期里,
    直连出去本来就不等于隧道出口,比对了只会每轮刷一条假 ERROR。
    """
    obs = observe_egress(proxies)
    line = (f"[{tag}] egress: configured={obs['configured'] or 'DIRECT'} "
            f"socket_peer={obs['socket_peer']} "
            f"lingxing_sees={obs['lingxing_sees']}")
    if obs["error"]:
        line += f" probe_error={obs['error']}"

    mismatch = (expected_ip and obs["lingxing_sees"]
                and obs["lingxing_sees"] != expected_ip)
    if mismatch:
        logger.error("%s  <<< 出口不符!期望 %s —— 流量没走隧道,"
                     "白名单一旦变更会静默失败", line, expected_ip)
    elif obs["error"]:
        logger.warning("%s  <<< 埋点探测失败,无法确认出口", line)
    else:
        logger.info(line)
    print(line, flush=True)   
    return obs
