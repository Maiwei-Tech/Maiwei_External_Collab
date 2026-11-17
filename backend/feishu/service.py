"""飞书消息服务层 — 纯函数,可被任何业务模块直接 import 调用。

例如未来 todo 模块要做"截止前 1 小时推送提醒"时,直接:

    from feishu.service import send_text
    send_text(user.email, f"你的「{todo.title}」1 小时后到期")

设计原则:
- 不抛业务异常,统一返回 `{ok, message_id?, error?, code?}` dict
- 飞书未配置 / SDK 调用失败 / API 返回 code≠0 都翻译为 ok=False + error 文案
- 调用方按 res['ok'] 分支即可,不需要 try/except

**身份:应用身份(tenant_access_token)** — 由 `feishu/client.py` 集中负责,本
文件不传 RequestOption,SDK 自动按 API `token_types` 优先级选 TENANT。详见
`client.py` docstring。
"""
import json
import time
from typing import Dict, List, Literal, Optional, Tuple

from feishu.client import get_client, FeishuNotConfigured


ReceiveIdType = Literal['email', 'user_id', 'open_id', 'union_id', 'chat_id']
UrgentKind = Literal['app', 'sms', 'phone']



_OPEN_ID_CACHE: Dict[str, str] = {}


def get_open_id_by_user_id(user_id: str) -> Optional[str]:
    """飞书 user_id → open_id(应用身份调 contact.v3.user.get,带进程内缓存)。

    用于「直接打开聊天窗」的 applink(chat/open 需 open_id,不是 user_id)。
    任何失败(未配置 / 无 contact 权限 / 查不到)都返回 None,调用方据此降级。
    """
    uid = (user_id or '').strip()
    if not uid:
        return None
    if uid in _OPEN_ID_CACHE:
        return _OPEN_ID_CACHE[uid]
    try:
        client = get_client()
    except FeishuNotConfigured:
        return None
    try:
        from lark_oapi.api.contact.v3 import GetUserRequest
        req = (
            GetUserRequest.builder()
            .user_id(uid)
            .user_id_type('user_id')
            .build()
        )
        resp = client.contact.v3.user.get(req)
    except Exception:
        return None
    if getattr(resp, 'code', -1) != 0:
        return None
    open_id = getattr(getattr(resp.data, 'user', None), 'open_id', None)
    if open_id:
        _OPEN_ID_CACHE[uid] = open_id
    return open_id



_USER_ID_CACHE: Dict[str, str] = {}


def get_user_id_by_open_id(open_id: str) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    oid = (open_id or '').strip()
    if not oid:
        return None
    if oid in _USER_ID_CACHE:
        return _USER_ID_CACHE[oid]
    try:
        client = get_client()
    except FeishuNotConfigured:
        return None
    try:
        from lark_oapi.api.contact.v3 import GetUserRequest
        req = (
            GetUserRequest.builder()
            .user_id(oid)
            .user_id_type('open_id')
            .build()
        )
        resp = client.contact.v3.user.get(req)
    except Exception:                                       # noqa: BLE001
        return None
    if getattr(resp, 'code', -1) != 0:
        return None
    uid = getattr(getattr(getattr(resp, 'data', None), 'user', None), 'user_id', None)
    if uid:
        _USER_ID_CACHE[oid] = uid
    return uid





_AVATAR_TTL_SECONDS = 24 * 60 * 60
_AVATAR_CACHE: Dict[str, Tuple[str, float]] = {}


def get_avatar_url_by_user_id(user_id: str) -> Optional[str]:
    """飞书 user_id → 头像 URL(240×240,应用身份调 contact.v3.user.get,24h 缓存)。

    给门户导航栏右上角的本人头像用。返回的是飞书 CDN 的公网直链,由浏览器自己去取
    (已确认员工机器能直连 feishucdn),后端不代理图片字节。

    任何失败(未配置 / 无 contact 权限 / 查不到 / 这个人根本没设头像)都返回 None,
    调用方回退默认头像。失败**不写缓存**,下次访问会重试。
    """
    uid = (user_id or '').strip()
    if not uid:
        return None
    hit = _AVATAR_CACHE.get(uid)
    if hit is not None and (time.monotonic() - hit[1]) < _AVATAR_TTL_SECONDS:
        return hit[0]
    try:
        client = get_client()
    except FeishuNotConfigured:
        return None
    try:
        from lark_oapi.api.contact.v3 import GetUserRequest
        req = (
            GetUserRequest.builder()
            .user_id(uid)
            .user_id_type('user_id')
            .build()
        )
        resp = client.contact.v3.user.get(req)
    except Exception:                                       # noqa: BLE001
        return None
    if getattr(resp, 'code', -1) != 0:
        return None
    avatar = getattr(getattr(getattr(resp, 'data', None), 'user', None), 'avatar', None)
    url = getattr(avatar, 'avatar_240', None)
    if url:
        _AVATAR_CACHE[uid] = (url, time.monotonic())
    return url or None


def send_text(
    receive_id: str,
    text: str,
    receive_id_type: ReceiveIdType = 'email',
    client=None,
) -> dict:
    """发送文本消息给指定用户/群。

    Args:
        receive_id: 接收方 ID,语义由 `receive_id_type` 决定。
        text: 消息正文(明文)。SDK 要求的 JSON 包装在此函数内部完成。
        receive_id_type:
          - `email` (默认): 邮箱(必须是飞书租户内员工的绑定邮箱)
          - `user_id`: 飞书租户内的 user_id
          - `open_id`: 飞书 app 维度的 open_id
          - `union_id`: 同开发主体下的 union_id
          - `chat_id`: 群聊 ID(消息发到群)

    Returns:
        dict:
        - 成功: `{"ok": True, "message_id": "om_xxx"}`
        - 失败: `{"ok": False, "error": "...", "code": <int>}`
          - code = -1: 飞书未配置 / 占位串
          - code = -2: SDK 调用本身抛异常(网络/SDK bug)
          - code >  0: 飞书 OpenAPI 业务错误码(参考 open.feishu.cn 错误码表)
    """
    if client is None:
        try:
            client = get_client()
        except FeishuNotConfigured as e:
            return {'ok': False, 'error': str(e), 'code': -1}

    
    from lark_oapi.api.im.v1 import CreateMessageRequest, CreateMessageRequestBody

    body = (
        CreateMessageRequestBody.builder()
        .receive_id(receive_id)
        .msg_type('text')
        .content(json.dumps({'text': text}, ensure_ascii=False))
        .build()
    )
    req = (
        CreateMessageRequest.builder()
        .receive_id_type(receive_id_type)
        .request_body(body)
        .build()
    )

    try:
        resp = client.im.v1.message.create(req)
    except Exception as e:
        return {'ok': False, 'error': f'飞书 SDK 调用异常: {e}', 'code': -2}

    if resp.code != 0:
        return {'ok': False, 'error': resp.msg or '飞书 OpenAPI 未知错误', 'code': resp.code}

    message_id = getattr(resp.data, 'message_id', None) if resp.data else None
    return {'ok': True, 'message_id': message_id}


def send_urgent(
    message_id: str,
    user_ids: List[str],
    kind: UrgentKind = 'app',
    user_id_type: str = 'user_id',
) -> dict:
    """对一条**已发送**的消息触发「加急」,把接收人从普通通知升级为强提醒。

    三档(飞书 im/v1/messages/{id}/urgent_*),入参完全一致,只是触达强度递增:
      - `app`  应用内加急:飞书 App 内红点 + 强弹窗,直到接收人已读。
      - `sms`  短信加急:额外发一条短信到接收人手机。
      - `phone` 电话加急:飞书自动语音外呼接收人手机。

    Args:
        message_id: 必须是先前 `send_text` / `send_post` 成功返回的 `message_id`。
        user_ids: 要加急的接收人列表(与 `user_id_type` 同类型)。
        kind: 加急档位 app/sms/phone。
        user_id_type: user_ids 的 ID 类型,默认 user_id(与 send_post 自动推送口径一致)。

    Returns:
        - 成功: `{"ok": True, "kind": kind, "invalid_user_id_list": [...]}`
          (invalid 是飞书判定不可加急的 id,例如接收人已读)
        - 失败: `{"ok": False, "error": "...", "code": <int>}`
          - code = -1: 未配置 / message_id 或 user_ids 为空 / 未知档位
          - code = -2: SDK 调用异常
          - code >  0: 飞书 OpenAPI 业务错误码(如缺「消息加急」权限)

    注意:该应用需在飞书开放平台申请「消息加急」权限,否则返回权限错误码。
    调用方应按 `ok` 分支处理,权限没开时可自行降级为「只重复推卡片」。
    """
    if not (message_id or '').strip():
        return {'ok': False, 'error': 'message_id 为空,无法加急', 'code': -1}
    ids = [str(u).strip() for u in (user_ids or []) if str(u).strip()]
    if not ids:
        return {'ok': False, 'error': 'user_ids 为空', 'code': -1}

    try:
        client = get_client()
    except FeishuNotConfigured as e:
        return {'ok': False, 'error': str(e), 'code': -1}

    
    from lark_oapi.api.im.v1.model.urgent_app_message_request import UrgentAppMessageRequest
    from lark_oapi.api.im.v1.model.urgent_phone_message_request import UrgentPhoneMessageRequest
    from lark_oapi.api.im.v1.model.urgent_receivers import UrgentReceivers
    from lark_oapi.api.im.v1.model.urgent_sms_message_request import UrgentSmsMessageRequest

    dispatch = {
        'app': (UrgentAppMessageRequest, lambda c: c.im.v1.message.urgent_app),
        'sms': (UrgentSmsMessageRequest, lambda c: c.im.v1.message.urgent_sms),
        'phone': (UrgentPhoneMessageRequest, lambda c: c.im.v1.message.urgent_phone),
    }
    if kind not in dispatch:
        return {'ok': False, 'error': f'未知加急档位: {kind}', 'code': -1}
    req_cls, method_getter = dispatch[kind]

    body = UrgentReceivers.builder().user_id_list(ids).build()
    req = (
        req_cls.builder()
        .message_id(message_id)
        .user_id_type(user_id_type)
        .request_body(body)
        .build()
    )
    try:
        resp = method_getter(client)(req)
    except Exception as e:
        return {'ok': False, 'error': f'飞书加急 SDK 调用异常: {e}', 'code': -2}

    if resp.code != 0:
        return {'ok': False, 'error': resp.msg or '飞书加急未知错误', 'code': resp.code}

    invalid = getattr(resp.data, 'invalid_user_id_list', None) if resp.data else None
    return {'ok': True, 'kind': kind, 'invalid_user_id_list': list(invalid or [])}


def send_post(
    receive_id: str,
    post_zh_cn: dict,
    receive_id_type: ReceiveIdType = 'user_id',
    client=None,
) -> dict:
    """发送富文本(post)消息给指定用户/群。

    比 `send_text` 更结构化 — 支持标题、多段落、加粗/斜体/链接、分割线、md
    嵌套。用于自动推送场景(如 todo 每日提醒)。

    Args:
        receive_id: 接收方 ID,语义由 `receive_id_type` 决定。
        post_zh_cn: 中文段落结构(不含 zh_cn 外层包装,本函数会自动包)。
            形如:
                {
                    "title": "📋 今日 TODO 待办",
                    "content": [
                        [{"tag": "md", "text": "**🔴 已过期 (3)**"}],
                        [{"tag": "hr"}],
                        ...
                    ]
                }
            详见 docs/feishu/飞书发送消息结构文档.md 「富文本 post」一节。
        receive_id_type: 默认 user_id(自动推送场景几乎都用 user_id)。

    Returns:
        跟 `send_text` 同形态: {ok, message_id?, error?, code?}
    """
    if client is None:
        try:
            client = get_client()
        except FeishuNotConfigured as e:
            return {'ok': False, 'error': str(e), 'code': -1}

    from lark_oapi.api.im.v1 import CreateMessageRequest, CreateMessageRequestBody

    content_dict = {'zh_cn': post_zh_cn}
    body = (
        CreateMessageRequestBody.builder()
        .receive_id(receive_id)
        .msg_type('post')
        .content(json.dumps(content_dict, ensure_ascii=False))
        .build()
    )
    req = (
        CreateMessageRequest.builder()
        .receive_id_type(receive_id_type)
        .request_body(body)
        .build()
    )

    try:
        resp = client.im.v1.message.create(req)
    except Exception as e:
        return {'ok': False, 'error': f'飞书 SDK 调用异常: {e}', 'code': -2}

    if resp.code != 0:
        return {'ok': False, 'error': resp.msg or '飞书 OpenAPI 未知错误', 'code': resp.code}

    message_id = getattr(resp.data, 'message_id', None) if resp.data else None
    return {'ok': True, 'message_id': message_id}


def upload_image(buf: bytes, filename: str = "image.jpg",
                 mime: str = "image/jpeg", *, client=None) -> Optional[str]:
    """See the collaboration README for environment and data scope."""
    if not buf:
        return None
    try:
        client = client if client is not None else get_client()
    except FeishuNotConfigured:
        return None

    from lark_oapi.api.im.v1 import CreateImageRequest, CreateImageRequestBody

    try:
        body = (
            CreateImageRequestBody.builder()
            .image_type('message')
            .image((filename or 'image.jpg', buf, mime or 'image/jpeg'))
            .build()
        )
        req = CreateImageRequest.builder().request_body(body).build()
        resp = client.im.v1.image.create(req)
    except Exception as e:                                  # noqa: BLE001
        print(f"[feishu] upload_image 异常(降级为纯链接): {e}")
        return None
    if getattr(resp, 'code', -1) != 0:
        print(f"[feishu] upload_image 失败 code={getattr(resp, 'code', None)} "
              f"msg={getattr(resp, 'msg', None)}")
        return None
    data = getattr(resp, 'data', None)
    return getattr(data, 'image_key', None) if data is not None else None


def send_card(
    receive_id: str,
    card: dict,
    receive_id_type: ReceiveIdType = 'user_id',
    *,
    client=None,
    message_uuid: Optional[str] = None,
) -> dict:
    """发送**交互卡片**(msg_type=interactive)。返回同 send_text 的 {ok, message_id?, ...}。

    卡片能带按钮,点了由长连接回调处理(见 feishu/card_actions.py)——
    这是它跟 `send_post` 的唯一本质区别,别的都是排版差异。

    ⚠️ **返回的 message_id 要存下来**:处理完动作后要拿它去 `update_card`
       把卡片改成「已处理」,否则运营会对着同一张卡片重复点。
    """
    try:
        client = client if client is not None else get_client()
    except FeishuNotConfigured as e:
        return {'ok': False, 'error': str(e), 'code': -1}

    from lark_oapi.api.im.v1 import CreateMessageRequest, CreateMessageRequestBody

    body_builder = (
        CreateMessageRequestBody.builder()
        .receive_id(receive_id)
        .msg_type('interactive')
        .content(json.dumps(card, ensure_ascii=False))
    )
    if message_uuid:
        body_builder = body_builder.uuid(message_uuid)
    body = body_builder.build()
    req = (
        CreateMessageRequest.builder()
        .receive_id_type(receive_id_type)
        .request_body(body)
        .build()
    )
    try:
        resp = client.im.v1.message.create(req)
    except Exception as e:                                  # noqa: BLE001
        return {'ok': False, 'error': str(e), 'code': -1, 'uncertain': True}
    if getattr(resp, 'code', -1) != 0:
        return {'ok': False, 'error': getattr(resp, 'msg', 'unknown'),
                'code': getattr(resp, 'code', -1)}
    data = getattr(resp, 'data', None)
    return {'ok': True, 'message_id': getattr(data, 'message_id', None)}


def update_card(message_id: str, card: dict, *, client=None) -> dict:
    """把已发出的卡片替换成新内容(处理完之后把按钮换成结论)。

    不更新的话,那张卡片会一直挂着可点的按钮 —— 运营明天翻聊天记录看到它,
    分不清「还没处理」和「已经处理过」,只能再点一次。
    """
    if not message_id:
        return {'ok': False, 'error': 'message_id 为空', 'code': -1}
    try:
        client = client if client is not None else get_client()
    except FeishuNotConfigured as e:
        return {'ok': False, 'error': str(e), 'code': -1}

    from lark_oapi.api.im.v1 import PatchMessageRequest, PatchMessageRequestBody

    body = PatchMessageRequestBody.builder().content(
        json.dumps(card, ensure_ascii=False)).build()
    req = (
        PatchMessageRequest.builder()
        .message_id(message_id)
        .request_body(body)
        .build()
    )
    try:
        resp = client.im.v1.message.patch(req)
    except Exception as e:                                  # noqa: BLE001
        return {'ok': False, 'error': str(e), 'code': -1}
    if getattr(resp, 'code', -1) != 0:
        return {'ok': False, 'error': getattr(resp, 'msg', 'unknown'),
                'code': getattr(resp, 'code', -1)}
    return {'ok': True}
