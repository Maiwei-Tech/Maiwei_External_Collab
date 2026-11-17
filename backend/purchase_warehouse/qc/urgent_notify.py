"""See the collaboration README for environment and data scope."""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy.orm import Session

from config import config

from .models import WarehouseQcUrgentRecipient


logger = logging.getLogger(__name__)

_NONE = "（未记录）"






def _feishu_checker() -> Callable[[Optional[str]], Optional[bool]]:
    """返回 check(username) → True 已绑飞书 / False 没绑 / None 没查成。

    🔴 按 **username** 判 —— messages._push_feishu 发的时候就是拿它查映射
       (与 exception_center.add_return_handler 同一口径)。
    ⚠️ 映射是懒加载的,第一次查会去连 174 业务库;连不上时**每调一次都重连一次**。
       所以同一次列表里第一次查失败后,其余行直接回 None,不逐行重试。
    """
    broken = False

    def check(username: Optional[str]) -> Optional[bool]:
        nonlocal broken
        if broken:
            return None
        try:
            from feishu.user_map import get_feishu_uid

            return bool(get_feishu_uid(username or ""))
        except Exception:                                   # noqa: BLE001
            broken = True
            return None            

    return check


def list_recipients(db: Session) -> List[Dict[str, Any]]:
    """名单全量(按加入顺序)。每行带 feishu_ok,查不成也不影响列表本身。"""
    from auth.models import User

    rows = (db.query(WarehouseQcUrgentRecipient)
            .order_by(WarehouseQcUrgentRecipient.id).all())
    ids = [r.user_id for r in rows]
    usernames = dict(
        db.query(User.id, User.username).filter(User.id.in_(ids)).all()
    ) if ids else {}
    check = _feishu_checker()
    return [{"id": r.id, "user_id": r.user_id, "name": r.name,
             "feishu_ok": check(usernames.get(r.user_id))} for r in rows]


def add_recipient(db: Session, user_id: int) -> Dict[str, Any]:
    """加一个人。只收在职的门户用户;同一个人只能在名单里一次。"""
    from auth.models import User

    row = (db.query(User.id, User.full_name, User.username)
           .filter(User.id == int(user_id), User.is_active.is_(True))
           .one_or_none())
    if row is None:
        raise ValueError("用户不存在或已停用")
    if (db.query(WarehouseQcUrgentRecipient.id)
            .filter(WarehouseQcUrgentRecipient.user_id == int(user_id)).first()):
        raise ValueError("该人员已在推送名单中")

    r = WarehouseQcUrgentRecipient(user_id=row[0], name=row[1] or row[2])
    db.add(r)
    db.flush()
    return {"id": r.id, "user_id": r.user_id, "name": r.name,
            "feishu_ok": _feishu_checker()(row[2])}


def remove_recipient(db: Session, rid: int) -> Dict[str, Any]:
    r = db.get(WarehouseQcUrgentRecipient, rid)
    if r is None:
        raise ValueError("推送名单中无此记录")
    got = {"id": r.id, "user_id": r.user_id, "name": r.name}
    db.delete(r)
    db.flush()
    return got


def _recipient_ids(db: Session, exclude_id=None) -> List[int]:
    """在职的名单成员,去掉按按钮的人。停用的人 messages 推送时本来也会被跳过,
    这里先剔掉,回给前端的「通知了几个人」才是真数。"""
    from auth.models import User

    rows = (db.query(WarehouseQcUrgentRecipient.user_id)
            .join(User, User.id == WarehouseQcUrgentRecipient.user_id)
            .filter(User.is_active.is_(True))
            .order_by(WarehouseQcUrgentRecipient.id).all())
    return [r[0] for r in rows if r[0] != exclude_id]










_MD_SWAP = str.maketrans({
    "*": "＊", "_": "＿", "~": "～", "`": "｀", "[": "［", "]": "］",
    "<": "＜", ">": "＞", "\\": "＼",
})


def _one_line(v) -> str:
    return " ".join(str(v or "").split())


def _plain(v) -> str:
    return _one_line(v).translate(_MD_SWAP)


def _since(t: Optional[datetime]) -> str:
    """签收到现在多久 —— 与质检台 `_hrs` 同一档位:不满 1 小时按分钟、
    不满 48 小时按小时(一位小数)、再往上按天。"""
    if not t:
        return _NONE
    mins = max(int((datetime.now() - t).total_seconds() // 60), 0)
    if mins < 60:
        return f"{mins} 分钟"
    if mins < 48 * 60:
        return f"{mins / 60:.1f} 小时"
    return f"{mins // (24 * 60)} 天"


def notify_urgent_marked(db: Session, package, flag, operator):
    """手动标记加急 → 给推送名单建一条站内信。返回 Message;没有可通知的人时返回 None。

    收件人 = 名单里在职的人,去掉按按钮的人自己。调用方负责 SAVEPOINT 和 `_schedule_feishu`。
    """
    from messages.models import Message

    op_id = getattr(operator, "id", None)
    uids = _recipient_ids(db, exclude_id=op_id)
    if not uids:
        
        logger.warning("qc.urgent.notify.no_recipient pkg=%s logistics_no=%r operator=%s",
                       getattr(package, "id", None),
                       getattr(package, "logistics_no", None), op_id)
        return None

    marker = (getattr(flag, "marked_by_name", None)
              or getattr(operator, "full_name", None)
              or getattr(operator, "username", None))
    lines = [
        f"- 快递单号：{_plain(package.logistics_no) or _NONE}",
        f"- 暂存位：{_plain(package.staging_location) or _NONE}",
        f"- 公司：{_plain(package.company) or _NONE}",
        f"- 签收时长：{_since(package.received_at)}",
    ]
    reason = _plain(getattr(flag, "reason", None))
    if reason:
        lines.append(f"- 原因：{reason}")
    lines.append(f"- 标记人：{_plain(marker) or _NONE}")

    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    if base:
        
        
        
        lines.append(f"- [👉 打开质检工作台]({base}/#/warehouse-qc/workbench)")

    msg = Message(
        title=f"加急：{_one_line(package.logistics_no)}",
        content="\n".join(lines),
        recipient_type="user", recipient_ids=uids,
        popup=False, push_feishu=True, is_active=True,
        sender_id=op_id,
    )
    db.add(msg)
    db.flush()          
    return msg
