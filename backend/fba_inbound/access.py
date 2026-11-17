"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class AccessScope:
    """当前用户能看、能操作哪些记录。两张表的归属列都叫 `owner_feishu_uid`。"""

    uid: str
    admin: bool = False

    def where(self) -> str:
        return "1 = 1" if self.admin else "owner_feishu_uid = :scope_uid"

    def params(self) -> Dict[str, Any]:
        return {} if self.admin else {"scope_uid": self.uid}


def scope_for(uid: str, *, admin: bool) -> AccessScope:
    """`admin` 由调用方传(两个 router 各有 `_as_admin`,测试打桩也打在那里),这里不再判一遍。"""
    return AccessScope(uid=uid, admin=bool(admin))


def owner_for(
    approval: Any, uid: str, username: Optional[str], *, admin: bool
) -> Tuple[str, Optional[str], Optional[str]]:
    """这条记录该归谁。返回 `(归属键, 归属人门户账号, 代建管理员账号或 None)`。

    只有管理员拿**别人发起**的审批时才换主人;普通员工的审批发起人就是他自己
    (`resolve_approval` 已经校验过),拿不到发起人时也归自己 —— 不猜。
    """
    initiator = getattr(approval, "initiator_uid", None) if approval is not None else None
    if not admin or not initiator or initiator == uid:
        return uid, username, None
    return initiator, username_of(initiator), username


def username_of(feishu_uid: str) -> Optional[str]:
    """飞书 user_id → 门户账号(手机号)。只用来填 `owner_username`(排查用,判权只看 uid);查不到就空着。"""
    try:
        from feishu.user_map import get_phone_by_feishu_uid

        return get_phone_by_feishu_uid(feishu_uid)
    except Exception:  # noqa: BLE001
        log.warning("反查飞书用户 %s 的门户账号失败(只影响排查字段)", feishu_uid, exc_info=True)
        return None
