"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from typing import Any, Dict, Optional

import logging

logger = logging.getLogger(__name__)


class _CardRecipient:
    """complete_return 的 operator 参数只用得到 .id / .full_name / .role
    (is_admin 走 `not user.role` 回 False,交给名录判定放行)。"""

    def __init__(self, uid: int, name: Optional[str]):
        self.id = uid
        self.full_name = name
        self.role = None


def handle_return_handoff(db, value: Dict[str, Any], portal_uid: int) -> Dict[str, Any]:
    """收件人点「已交接」。fail-closed 校验通过后薄壳调 complete_return。"""
    from . import service
    from .models import WarehouseExceptionResolution

    rid = int((value or {}).get("rid") or 0)
    res = db.get(WarehouseExceptionResolution, rid)
    if res is None:
        raise ValueError("处理明细不存在")
    sent = ((res.return_card_json or {}).get("sent") or [])
    if portal_uid not in {s.get("portal_uid") for s in sent}:
        
        raise ValueError("只有这张卡的收件人能点「已交接」")

    from auth.models import User as PortalUser

    row = (db.query(PortalUser.full_name, PortalUser.username)
           .filter(PortalUser.id == portal_uid).one_or_none())
    name = ((row[0] or row[1]) if row else None)

    result = service.complete_return(
        db, rid, tracking_no=None, receipts=None, operator=_CardRecipient(portal_uid, name),
        expected_decision_revision=(value or {}).get("decision_revision"))
    if result.get("already"):
        return {"already": True}          
    msg = result.get("message")
    return {"ok": True, "msg_id": (msg.id if msg is not None else None)}


def _match_recipient(res, operator: Dict[str, Any]) -> Optional[int]:
    """点击人是不是我们把这张卡发给的那个人?命中回 portal_uid,否则 None。

    与 qc 的 card_recipient 同一个判据:open_id / feishu user_id 任一命中即可
    (回调带不带 user_id 取决于应用权限,只有 open_id 是常态)。
    """
    open_id = (operator or {}).get("open_id") or ""
    user_id = (operator or {}).get("user_id") or ""
    for s in ((res.return_card_json or {}).get("sent") or []):
        if open_id and s.get("open_id") == open_id:
            return s.get("portal_uid")
        if user_id and s.get("feishu_uid") == user_id:
            return s.get("portal_uid")
    return None


def _notice(db, res, msg: str) -> Optional[Dict[str, Any]]:
    """处理不了时回一张说明卡,就地把对方那张卡换掉。

    🔴 **必须保留「去处理」按钮**:返回卡片是**就地替换**(card_actions 的 type=raw),
    回一张光秃秃的说明卡等于把人家原本能走的网页入口也换没了。qc 的 _fail_card
    不留按钮是因为它那张卡本来就没有别的出路,这里情况不同。
    拼不出卡就回 None(退回原来的静默行为),绝不让它把 SDK 线程掀了。
    """
    try:
        from config import config

        from . import return_cards
        from .models import WarehouseException

        exc = db.get(WarehouseException, res.exception_id)
        if exc is None:
            return None
        base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
        return return_cards.build_return_card(
            res, exc, location=None, base_url=base, notice=msg)
    except Exception as e:                                  # noqa: BLE001
        logger.warning("return-card.notice.build_failed rid=%s: %s",
                       getattr(res, "id", None), e)
        return None


def on_return_handoff(payload: Dict[str, Any],
                      operator: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """长连接回调入口。自建 Session;认人失败 / 业务失败都不让异常冒到 SDK 线程上。"""
    import database

    from .models import WarehouseExceptionResolution

    rid = int((payload or {}).get("rid") or 0)
    SessionLocal = database.SessionLocal
    if SessionLocal is None or not rid:
        return None

    db = SessionLocal()
    try:
        res = db.get(WarehouseExceptionResolution, rid)
        if res is None:
            return None

        portal_uid = _match_recipient(res, operator or {})
        if portal_uid is None:
            logger.info("return-card.handoff.recipient_mismatch rid=%s", rid)
            return _notice(db, res,
                           "**认不出你是谁**，没法在这里替退货员点交接。\n"
                           "卡片可以被转发，所以只有收到这张卡的本人能点。\n"
                           "要办这单，用下面的「去处理」打开处理页。")

        try:
            result = handle_return_handoff(db, payload, portal_uid)
        except ValueError as e:
            db.rollback()
            logger.info("return-card.handoff.rejected rid=%s: %s", rid, e)
            return _notice(db, res, "**没能办结**：%s\n用下面的「去处理」打开处理页。" % e)

        db.commit()

        
        
        if not (result or {}).get("already"):
            try:
                from . import return_cards
                return_cards.refresh_return_cards_async(rid)
            except Exception as e:                              # noqa: BLE001
                logger.warning("return-card.handoff.refresh_failed rid=%s: %s", rid, e)

        
        msg_id = (result or {}).get("msg_id")
        if msg_id:
            try:
                from messages.router import _push_feishu_async

                _push_feishu_async(msg_id)
            except Exception as e:                              # noqa: BLE001
                logger.warning("return-card.handoff.push_failed msg=%s: %s", msg_id, e)
        return None
    except Exception as e:                                       # noqa: BLE001
        db.rollback()
        logger.warning("return-card.handoff.failed rid=%s: %s", rid, e)
        return None
    finally:
        db.close()


def register() -> None:
    """把「已交接」的处理器登记到长连接分发表。由 scheduler 启动时调一次。"""
    from feishu import card_actions

    card_actions.register_action("return_handoff", on_return_handoff)
