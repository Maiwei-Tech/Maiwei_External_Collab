"""lark-oapi Client 单例 + 凭据加载。

凭据来源:
- config.yaml 的 `feishu` 段(`enabled` / `app_id` / `domain`)
- 环境变量 `FEISHU_APP_SECRET` 覆盖 yaml 占位(由 config.py 统一处理)

首次访问 `get_client()` 时构造一次,后续复用 —
SDK 自身管理 tenant_access_token 缓存(2 小时一刷),外层无需感知。

**身份说明 — 应用身份(tenant_access_token)**:

本 Client 走**应用身份**调用飞书 OpenAPI,而非用户身份:
- SDK 用 `app_id` + `app_secret` 自动换 `tenant_access_token`,并缓存 2 小时
- 所有 service 层调用(如 `send_text`)默认不传 RequestOption,SDK 按 API 的
  `token_types` 自动挑 — 当前用到的 `im.v1.message.create` 排序为
  `{TENANT(1), USER(3)}`,TENANT 优先,所以走应用身份
- 因此飞书侧的权限检查针对的是**应用 scope**(在飞书开放平台后台「权限管理」
  里申请),不是某个用户的 OAuth 授权 scope
"""
from threading import Lock

from config import config

_client = None
_lock = Lock()
EXPECTED_ATHENA_BOT_NAME = "雅典娜"


class FeishuNotConfigured(RuntimeError):
    """飞书集成未启用,或 app_id / app_secret 仍为占位串。"""


def _build_client(*, timeout=None):
    cfg = config.get('feishu') or {}
    if not cfg.get('enabled'):
        raise FeishuNotConfigured(
            "feishu.enabled 未开启 — 在 backend/config.yaml 设 feishu.enabled: true"
        )
    app_id = (cfg.get('app_id') or '').strip()
    app_secret = (cfg.get('app_secret') or '').strip()
    if not app_id or app_id.startswith('REPLACE_ME'):
        raise FeishuNotConfigured("feishu.app_id 未配置或仍为占位串")
    if not app_secret or app_secret.startswith('REPLACE_ME'):
        raise FeishuNotConfigured(
            "feishu.app_secret 未配置 — 请在 backend/.env 设 FEISHU_APP_SECRET=<真值>"
        )

    
    import lark_oapi as lark

    builder = lark.Client.builder().app_id(app_id).app_secret(app_secret)
    if timeout is not None:
        builder = builder.timeout(timeout)

    domain = (cfg.get('domain') or 'feishu').lower()
    if domain == 'lark':
        
        try:
            builder = builder.domain(lark.LARK)  # type: ignore[attr-defined]
        except Exception:
            try:
                builder = builder.domain("https://open.larksuite.com")
            except Exception:
                
                pass
    

    return builder.build()


def get_client():
    """返回 lark.Client 单例。线程安全。"""
    global _client
    if _client is not None:
        return _client
    with _lock:
        if _client is None:
            _client = _build_client()
    return _client


def get_verified_athena_client():
    """待办卡片和每日汇总指定雅典娜；实时核验名称，不回退到其他应用。"""
    import json
    import lark_oapi as lark
    client = _build_client(timeout=8)
    request = (lark.BaseRequest.builder().http_method(lark.HttpMethod.GET)
               .uri('/open-apis/bot/v3/info').token_types({lark.AccessTokenType.TENANT}).build())
    response = client.request(request)
    info = json.loads(response.raw.content)
    if info.get('code') != 0:
        code = info.get('code')
        raise FeishuNotConfigured(f'雅典娜身份查询失败（飞书代码 {code if isinstance(code, int) else "未知"}），未发送')
    if (info.get('bot') or {}).get('app_name') != EXPECTED_ATHENA_BOT_NAME:
        raise FeishuNotConfigured('雅典娜机器人实际名称不匹配，未发送')
    return client


def reset_client() -> None:
    """重置单例 — 配置热更后调用,下次 get_client() 重新构造。"""
    global _client
    with _lock:
        _client = None
