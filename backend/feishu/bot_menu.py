"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import logging
from typing import Callable, Dict

logger = logging.getLogger(__name__)





_MENUS: Dict[str, Callable] = {}


def register_menu(event_key: str, fn: Callable) -> None:
    """业务模块登记菜单处理器。重复登记以后来的为准(便于热重载/测试)。"""
    _MENUS[event_key] = fn


def registered_menus() -> Dict[str, Callable]:
    return dict(_MENUS)


def _extract_operator(data) -> dict:
    op = getattr(getattr(data, "event", None), "operator", None)
    ids = getattr(op, "operator_id", None) if op is not None else None
    return {
        "open_id": getattr(ids, "open_id", None),
        "user_id": getattr(ids, "user_id", None),
        "union_id": getattr(ids, "union_id", None),
        "name": getattr(op, "operator_name", None) if op is not None else None,
    }


def _on_bot_menu(data, *, app_id=None) -> None:
    """SDK 回调入口(`P2ApplicationBotMenuV6`)。**任何异常都不许冒到 SDK 线程上去。**

    冒上去会打断长连接的读循环:一次业务报错换来整条链路静默失联。
    """
    ev = getattr(data, "event", None)
    key = str(getattr(ev, "event_key", None) or "").strip()
    operator = _extract_operator(data)
    if app_id:
        operator["app_id"] = app_id
    logger.info("event=feishu.bot_menu.click event_key=%s open_id=%s name=%s",
                key, operator.get("open_id"), operator.get("name"))
    fn = _MENUS.get(key)
    if fn is None:
        logger.warning("event=feishu.bot_menu.unregistered event_key=%s", key)
        return None
    try:
        fn(operator, {"event_key": key})
    except Exception as e:                                  # noqa: BLE001
        logger.exception("event=feishu.bot_menu.failed event_key=%s err=%s", key, e)
    return None
