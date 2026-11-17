"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

from . import cards


def _fail_card(unit, msg: str) -> Dict[str, Any]:
    """处理不了时回一张说明卡。**不留按钮** —— 留着他会一直点。"""
    return cards.notice_card(
        f"新品质检资料：{getattr(unit, 'target_sku', '') or ''}".strip(),
        [msg],
        template="red",
    )


def _can_review(db, unit, portal_uid: int) -> bool:
    """See the collaboration README for environment and data scope."""
    from auth.models import User

    from . import service as qc_service

    u = db.get(User, portal_uid)
    if u is None or not u.is_active:
        return False
    try:
        return qc_service.can_review(db, unit, u)
    except Exception as e:                                  # noqa: BLE001
        
        print(f"[qc-card] 权限判断失败,按无权限处理: {e}")
        return False


def _terminal_card(db, unit, token: Optional[str]) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    from . import service as qc_service

    st = unit.status
    if st == "挂起":
        return cards.notice_card(f"质检已暂停：{unit.target_sku}",
                                 ["正在等待异常处理意见，原资料确认已失效。",
                                  "恢复后会重新提交资料确认。"], template="grey")
    if st == "已终止":
        return cards.notice_card(f"质检已结束：{unit.target_sku}",
                                 ["本次质检已转异常处理，无需继续确认。",
                                  "如有其他批次待确认，请到「我的新品确认」继续处理。"],
                                 template="grey")
    if st == "待运营确认":
        if qc_service.review_round_is_current(db, unit, token):
            return None
        return cards.void_card(unit.target_sku, stale=True)
    when = unit.review_at.strftime("%m-%d %H:%M") if unit.review_at else ""
    if st == "质检完成":
        return cards.reviewed_card(
            unit, approved=True, who=unit.review_user_name or "", when=when,
            offline_by=unit.review_offline_by_name or "",
            offline_note=unit.review_offline_note or "")
    if st == "运营驳回":
        return cards.reviewed_card(
            unit, approved=False, who=unit.review_user_name or "", when=when,
            reason=unit.review_reason or "")
    if st in ("待质检", "质检中", "挂起") and unit.qc_at is None:
        return cards.void_card(unit.target_sku)
    return cards.void_card(unit.target_sku, stale=True)


def on_review_approve(payload: Dict[str, Any],
                      operator: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """See the collaboration README for environment and data scope."""
    import database

    from . import card_push, review_notifications
    from . import service as qc_service
    from .models import WarehouseQcUnit

    unit_id = payload.get("unit_id")
    SessionLocal = database.SessionLocal
    if SessionLocal is None or not unit_id:
        return None

    db = SessionLocal()
    try:
        unit = db.get(WarehouseQcUnit, int(unit_id))
        if unit is None:
            return None

        
        hit = card_push.card_recipient(
            unit,
            open_id=operator.get("open_id") or "",
            user_id=operator.get("user_id") or "",
            open_message_id=operator.get("open_message_id") or "",
        )
        if hit is None:
            return _fail_card(
                unit,
                "**认不出你是谁**，没法在这里替运营确认。\n"
                "卡片可以被转发，所以只有收到这张卡的本人能点。\n"
                "请到「运营工作台 · 仓库确认 → 新品确认」页面处理。")

        
        if not _can_review(db, unit, hit.get("portal_uid")):
            return _fail_card(
                unit,
                "这单新品不归你确认，没法在这里点。\n"
                "请由产品开发人或采购计划发起人处理，或找管理员。")

        
        
        token = payload.get("round")
        done = _terminal_card(db, unit, token)
        if done is not None:
            return done

        from auth.models import User

        user = db.get(User, hit.get("portal_uid"))
        try:
            got = qc_service.review_unit(db, unit.id, approve=True, reason=None, user=user,
                                         via="card", round_token=token)
        except ValueError as e:
            
            db.rollback()
            print(f"[qc-card] 落定被拒,按最新状态回卡: {e}")
            unit = db.get(WarehouseQcUnit, int(unit_id))
            return (_terminal_card(db, unit, token)
                    or cards.void_card(unit.target_sku, stale=True))

        
        
        
        
        msg = None
        try:
            with db.begin_nested():
                msg = qc_service.notify_qc_approved(
                    db, unit, operator_id=hit.get("portal_uid"))
        except Exception as e:                              # noqa: BLE001
            print(f"[qc-card] 通过回程通知失败(状态已落库): {e}")
        result_notices = []
        try:
            with db.begin_nested():
                result_notices = review_notifications.create_result_notices(
                    db, unit, settled_siblings=got.get("settled_siblings", []),
                    approve=True, operator_id=hit.get("portal_uid"))
        except Exception as e:                              # noqa: BLE001
            print(f"[qc-card] 确认结果消息创建失败(确认仍然生效): {e}")
        db.commit()
        if msg is not None:
            try:
                from messages.router import _push_feishu_async

                _push_feishu_async(msg.id)
            except Exception as e:                          # noqa: BLE001
                print(f"[qc-card] 通过回程飞书推送失败: {e}")
        for notice in result_notices:
            review_notifications.push_notice(notice.id)

        
        
        lx = {}
        try:
            
            lx = qc_service._push_and_settle(
                db, unit, force=bool((got or {}).get("reconfirm"))) or {}
            db.commit()
        except Exception as e:                              # noqa: BLE001
            print(f"[qc-card] 领星回写异常(状态已落库): {e}")
            lx = {"ok": False, "msg": str(e)}

        when = (unit.review_at or datetime.now()).strftime("%m-%d %H:%M")
        blob = unit.review_card_json or {}
        card = cards.reviewed_card(
            unit,
            image_keys=list(blob.get("image_keys") or []),
            approved=True,
            who=unit.review_user_name or "",
            when=when,
            lingxing_result=lx,
        )

        
        try:
            card_push.refresh_review_cards(
                db, unit, approved=True,
                who=unit.review_user_name or "", when=when, lingxing_result=lx)
        except Exception as e:                              # noqa: BLE001
            print(f"[qc-card] 刷新其它卡片失败(不影响本次): {e}")
        return card
    except Exception as e:                                  # noqa: BLE001
        db.rollback()
        print(f"[qc-card] 处理通过动作失败: {e}")
        return None
    finally:
        db.close()


def register() -> None:
    """把本模块的处理器登记到长连接分发表。由 scheduler 启动时调一次。"""
    from feishu import card_actions

    card_actions.register_action(cards.ACT_REVIEW_APPROVE, on_review_approve)
