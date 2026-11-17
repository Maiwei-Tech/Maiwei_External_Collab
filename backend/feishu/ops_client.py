"""See the collaboration README for environment and data scope."""
from threading import Lock

from config import config
from feishu.client import FeishuNotConfigured


_client = None
_lock = Lock()
EXPECTED_BOT_NAME = "演示人员049的智能助手"


def _build_ops_client(timeout=None):
    cfg = config.get("feishu_ops") or {}
    if not cfg.get("enabled"):
        raise FeishuNotConfigured("feishu_ops.enabled 未开启")
    if (cfg.get("bot_name") or "").strip() != EXPECTED_BOT_NAME:
        raise FeishuNotConfigured("feishu_ops.bot_name 与演示人员049的智能助手不一致")

    app_id = (cfg.get("app_id") or "").strip()
    app_secret = (cfg.get("app_secret") or "").strip()
    if not app_id or app_id.startswith("REPLACE_ME"):
        raise FeishuNotConfigured("feishu_ops.app_id 未配置")
    if not app_secret or app_secret.startswith("REPLACE_ME"):
        raise FeishuNotConfigured("feishu_ops.app_secret 未配置")

    import lark_oapi as lark

    builder = lark.Client.builder().app_id(app_id).app_secret(app_secret)
    if timeout is not None:
        builder = builder.timeout(timeout)
    if (cfg.get("domain") or "feishu").lower() == "lark":
        try:
            builder = builder.domain(lark.LARK)
        except Exception:
            builder = builder.domain("https://open.larksuite.com")
    return builder.build()


def get_ops_client():
    global _client
    if _client is not None:
        return _client
    with _lock:
        if _client is None:
            _client = _build_ops_client()
    return _client


def get_verified_ops_client():
    """发送前核验实际机器人名称；禁止静默改用默认飞书应用。"""
    import json
    import lark_oapi as lark
    client = _build_ops_client(timeout=8)
    request = (lark.BaseRequest.builder().http_method(lark.HttpMethod.GET)
               .uri('/open-apis/bot/v3/info').token_types({lark.AccessTokenType.TENANT}).build())
    response = client.request(request)
    info = json.loads(response.raw.content)
    if info.get('code') != 0 or (info.get('bot') or {}).get('app_name') != EXPECTED_BOT_NAME:
        raise FeishuNotConfigured('OPS机器人实时身份核验未通过，未发送通知')
    return client
