"""单聊精确文本指令分发；应用身份来自长连接，不从消息正文读取。"""
from collections import OrderedDict
import json
import logging
from threading import Lock
import time
from typing import Callable

logger = logging.getLogger(__name__)
_COMMANDS: dict[str, Callable] = {}
_SEEN: OrderedDict[tuple[str, str], float] = OrderedDict()
_LOCK = Lock()
DEDUP_SECONDS = 600
DEDUP_LIMIT = 1024


def register_command(text: str, fn: Callable) -> None:
    _COMMANDS[text] = fn


def _on_message(data, *, app_id=None) -> None:
    """仅接收真人单聊文本；相同应用的同一 message_id 在窗口内只处理一次。"""
    event = getattr(data, "event", None)
    message = getattr(event, "message", None)
    sender = getattr(event, "sender", None)
    if (not app_id or getattr(sender, "sender_type", None) != "user"
            or getattr(message, "chat_type", None) != "p2p"
            or getattr(message, "message_type", None) != "text"):
        return
    try:
        content = json.loads(getattr(message, "content", None) or "")
    except (ValueError, TypeError):
        return
    text = content.get("text") if isinstance(content, dict) else None
    fn = _COMMANDS.get(text.strip()) if isinstance(text, str) else None
    if fn is None:
        return
    identity = getattr(sender, "sender_id", None)
    open_id = getattr(identity, "open_id", None)
    tenant_key = getattr(sender, "tenant_key", None)
    message_id = getattr(message, "message_id", None)
    if not open_id or not tenant_key or not message_id:
        return
    now = time.monotonic()
    key = (app_id, message_id)
    with _LOCK:
        while _SEEN and next(iter(_SEEN.values())) <= now:
            _SEEN.popitem(last=False)
        if key in _SEEN:
            return
        while len(_SEEN) >= DEDUP_LIMIT:
            _SEEN.popitem(last=False)
        _SEEN[key] = now + DEDUP_SECONDS
    operator = {
        "app_id": app_id, "open_id": open_id, "tenant_key": tenant_key,
        "user_id": getattr(identity, "user_id", None),
        "app_tenant_key": getattr(getattr(data, "header", None), "tenant_key", None),
    }
    try:
        fn(operator, {"message_id": message_id, "chat_id": getattr(message, "chat_id", None)})
    except Exception as exc:
        
        logger.error("event=feishu.command.failed message_id=%s error_type=%s", message_id, type(exc).__name__)
