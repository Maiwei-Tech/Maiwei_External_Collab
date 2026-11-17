"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from config import config

import logging

logger = logging.getLogger(__name__)


def build_return_card(res, exc, *, location: Optional[str], base_url: str,
                      notice: Optional[str] = None) -> Dict[str, Any]:
    """退货卡正文。纯函数,不碰网络。

    notice 非空 = **说明形态**:表头转红、正文顶上一行说明、**去掉「已交接」回调按钮**,
    但保留「去处理」url 按钮和全部正文信息。
    🔴 回调返回一张卡 = 把对方那张卡**就地换掉**(见 feishu/card_actions.py 的
       type=raw)。所以说明卡必须自带出路,否则「认不出你是谁」会连人家原本能走的
       「去处理」一起换没,反而更糟。
    """
    lines = []
    if notice:
        lines.append(notice)
        lines.append("")
    lines += [
        f"- 异常 #{exc.id}",
        f"- SKU {exc.sku or '-'}（{exc.product_name or '-'}） · "
        + (f"{getattr(res, '_warehouse_scope_quantity', res.quantity)} 件"
           if getattr(res, '_warehouse_scope_quantity', res.quantity) is not None else "本条剩余数量未确认"),
    ]
    if location:
        lines.append(f"- 在哪：{location}")

    is_pickup = res.return_method == "上门取件"
    if is_pickup:
        lines.append(f"- 方式：上门取件 · 退货码 {res.pickup_code or '（待补）'}")
        if res.pickup_date:
            today = date.today()
            
            
            
            label = ("今天来取" if res.pickup_date == today
                     else f"{res.pickup_date.isoformat()} 来取")
            lines.append(f"- 取件日：{label}")
    else:
        lines.append("- 方式：自寄")
        if res.return_ship_to:
            lines.append(f"- 寄件信息：{res.return_ship_to}")

    base = (base_url or "").rstrip("/")
    url = f"{base}/#/warehouse-exception/return-task?resolution={res.id}" if base else ""

    actions: List[Dict[str, Any]] = []
    if is_pickup and not notice:
        
        handoff_value = {"act": "return_handoff", "rid": res.id}
        decision_revision = getattr(res, "_warehouse_decision_revision", None)
        if decision_revision is not None:
            handoff_value["decision_revision"] = decision_revision
        actions.append({
            "tag": "button",
            "text": {"tag": "plain_text", "content": "✅ 已交接"},
            "type": "primary",
            "value": handoff_value,
        })
    if url:
        actions.append({
            "tag": "button",
            "text": {"tag": "plain_text", "content": "去处理"},
            "type": "default",
            "url": url,
        })

    elements: List[Dict[str, Any]] = [
        {"tag": "div", "text": {"tag": "lark_md", "content": "\n".join(lines)}},
    ]
    if actions:
        elements.append({"tag": "hr"})
        elements.append({"tag": "action", "actions": actions})

    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "template": "red" if notice else "orange",
            "title": {"tag": "plain_text",
                      "content": (f"退货 · 处理不了：{exc.sku or ''}".strip() if notice
                                  else f"退货待处理：{exc.sku or ''}".strip())},
        },
        "elements": elements,
    }


def _superseded_card(res) -> Dict[str, Any]:
    """See the collaboration README for environment and data scope."""
    return {
        "config": {"wide_screen_mode": True},
        "header": {"template": "grey",
                   "title": {"tag": "plain_text", "content": "这张退货卡已作废"}},
        "elements": [
            
            
            {"tag": "div", "text": {"tag": "lark_md",
                                    "content": "**这张卡作废了** —— "
                                               "请按**新收到的那张卡**办理。"}},
        ],
    }


def _void_previous_cards(res) -> int:
    """把上一批已发出的卡就地换成作废卡。fail-soft:改不动不拦发新卡。"""
    from feishu.service import update_card

    prev = ((res.return_card_json or {}).get("sent") or [])
    if not prev:
        return 0
    card = _superseded_card(res)
    n = 0
    for s in prev:
        mid = s.get("message_id")
        if not mid:
            continue
        try:
            r = update_card(mid, card)
            if r.get("ok"):
                n += 1
            else:
                logger.warning("event=return-card.void.person_failed mid=%s err=%r",
                               mid, r.get("error"))
        except Exception as e:                              # noqa: BLE001
            logger.warning("event=return-card.void.person_failed mid=%s: %s", mid, e)
    return n


def _done_card(res) -> Dict[str, Any]:
    """交接完成后要换上的卡 —— 不留按钮,免得退货员再点一次。"""
    manual = (getattr(res, "warehouse_manual_json", None) or {}).get("return")
    if manual:
        return {"config": {"wide_screen_mode": True},
            "header": {"template": "green", "title": {"tag": "plain_text", "content": "退货已人工补记处理"}},
            "elements": [{"tag": "div", "text": {"tag": "lark_md", "content":
                f"人工确认已在领星处理；网站本条退货待办已收尾。\n记录人 {manual.get('recorded_by') or '未记录'} · {manual.get('recorded_at') or '未记录'}\n"
                f"实际办理人 {manual.get('actual_handler') or '未确认'} · 办理时间 {manual.get('actual_at') or '未确认'}"}}]}
    when = res.return_handled_at.strftime("%m-%d %H:%M") if res.return_handled_at else "办理时间未记录"
    who = res.return_handled_by_name or "-"
    return {
        "config": {"wide_screen_mode": True},
        "header": {"template": "green",
                   "title": {"tag": "plain_text", "content": "退货已交接"}},
        "elements": [
            {"tag": "div", "text": {"tag": "lark_md",
                                    "content": f"**✓ 已办** · {who} · {when}"}},
        ],
    }


def push_return_cards(db: Session, res, exc) -> Optional[int]:
    """按退货员名录逐人发卡。名录空回 None;有名录时返回**成功发出的张数**(可能是 0)。

    内部自调 locate_goods 填「在哪」;整体 fail-soft —— 单人发失败跳过,
    不影响其它人,也不影响调用方(router)已经落库的决策。
    """
    from . import service
    from .handoffs import manual_done, current_return_scope

    if res.return_done or manual_done(res, "return"):
        return 0
    res._warehouse_scope_quantity, res._warehouse_decision_revision = current_return_scope(db, res)

    handlers = service.list_return_handlers(db)
    if not handlers:
        return None

    location = service.locate_goods(db, exc)
    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    
    
    _void_previous_cards(res)
    card = build_return_card(res, exc, location=location, base_url=base)

    from auth.models import User as PortalUser
    from feishu.service import get_open_id_by_user_id, send_card
    from feishu.user_map import get_feishu_uid

    sent: List[Dict[str, Any]] = []
    for h in handlers:
        try:
            
            
            
            
            row = (db.query(PortalUser.username, PortalUser.full_name)
                   .filter(PortalUser.id == h.user_id).one_or_none())
            username = (row[0] or "").strip() if row else ""
            if not username:
                continue
            fs_uid = get_feishu_uid(username)
            if not fs_uid:
                continue
            open_id = get_open_id_by_user_id(fs_uid)
            result = send_card(fs_uid, card, receive_id_type="user_id")
            if not (result.get("ok") and result.get("message_id")):
                
                logger.warning("event=return-card.send.person_failed uid=%s err=%r",
                               fs_uid, result.get("error"))
                continue
            
            
            sent.append({"portal_uid": h.user_id, "open_id": open_id,
                        "message_id": result["message_id"], "feishu_uid": fs_uid,
                        "name": (row[1] or username or "").strip()})
        except Exception as e:                                  # noqa: BLE001
            logger.warning("return-card.push.person_failed handler=%s: %s", h.user_id, e)
            continue

    if sent:
        
        
        res.return_card_json = {
            "sent": sent,
            "pushed_at": datetime.now().isoformat(timespec="seconds"),
        }
        db.flush()
    return len(sent)


def refresh_return_cards(db: Session, res) -> None:
    """把已发出的退货卡改成「已办」。fail-soft —— 改不动不影响业务状态(早就落库了)。"""
    from feishu.service import update_card

    sent = ((res.return_card_json or {}).get("sent") or [])
    if not sent:
        return

    from .handoffs import manual_done, current_return_scope
    if res.return_done or manual_done(res, "return"):
        card = _done_card(res)
    else:
        from .models import WarehouseException
        exc = db.get(WarehouseException, res.exception_id)
        if exc is None:
            return
        res._warehouse_scope_quantity, res._warehouse_decision_revision = current_return_scope(db, res)
        base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
        card = build_return_card(res, exc, location=None, base_url=base,
                                 notice=None if res.return_decision else "处理意见已经变更，请打开原记录核对。")
    for s in sent:
        mid = s.get("message_id")
        if not mid:
            continue
        try:
            res_update = update_card(mid, card)
            if not res_update.get("ok"):
                logger.warning("event=return-card.refresh.person_failed mid=%s err=%r",
                                mid, res_update.get("error"))
        except Exception as e:                                  # noqa: BLE001
            logger.warning("return-card.refresh.person_failed mid=%s: %s", mid, e)


def refresh_return_cards_async(res_id: int) -> None:
    """Refresh existing cards after a committed manual completion/withdrawal; never resend."""
    import database
    from .models import WarehouseExceptionResolution
    if database.SessionLocal is None:
        return
    db = database.SessionLocal()
    try:
        res = db.get(WarehouseExceptionResolution, res_id)
        if res is not None:
            refresh_return_cards(db, res)
    except Exception:
        logger.warning("return-card.manual_refresh_failed rid=%s", res_id)
    finally:
        db.close()


def push_return_cards_async(res_id: int) -> None:
    """后台任务:独立 Session,给一条处理明细发退货卡(不在请求里,不能用 get_db)。

    结构照 qc/router.py 的 `_push_review_notice`:import database → SessionLocal()
    → try/commit/rollback/finally close。由 router 的 add_resolution / update_resolution
    在满足条件时 background_tasks.add_task 触发。
    """
    import database

    from .models import WarehouseException, WarehouseExceptionResolution

    SessionLocal = database.SessionLocal
    if SessionLocal is None:
        return
    db = SessionLocal()
    try:
        res = db.get(WarehouseExceptionResolution, res_id)
        if res is None:
            return
        exc = db.get(WarehouseException, res.exception_id)
        if exc is None:
            return
        push_return_cards(db, res, exc)
        db.commit()
    except Exception as e:                                      # noqa: BLE001
        db.rollback()
        logger.warning("return-card.push_async.failed res_id=%s: %s", res_id, e)
    finally:
        db.close()
