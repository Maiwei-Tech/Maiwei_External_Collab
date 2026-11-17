"""新品确认结果：通知本轮尚未操作的负责人，飞书固定使用 OPS 身份。"""
from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy.orm import Session

from config import config
from messages.models import Message
from purchase_warehouse.navigation import product_confirmation_url

logger = logging.getLogger(__name__)


def create_result_notices(db: Session, unit, *, settled_siblings,
                          approve: bool, operator_id: int) -> list[Message]:
    """只建消息，调用方在确认事务的 SAVEPOINT 内调用，提交后再推送。

    同 SKU 各批次可能属于不同负责人；每人仅一条，深链指向其负责的那一单。
    重复点击由 review_unit 的状态及轮次校验挡住，不会再次进入这里。
    """
    from .models import WarehouseQcUnit
    from .service import review_recipient_ids

    expected_status = "质检完成" if approve else "运营驳回"
    if unit.status != expected_status:
        return []
    units = [unit]
    if settled_siblings:
        units.extend(db.query(WarehouseQcUnit).filter(
            WarehouseQcUnit.id.in_(settled_siblings),
            WarehouseQcUnit.target_sku == unit.target_sku,
            WarehouseQcUnit.status == expected_status,
            WarehouseQcUnit.review_at == unit.review_at,
            WarehouseQcUnit.review_user_id == unit.review_user_id,
        ).order_by(WarehouseQcUnit.id).all())

    recipient_units = {}
    for affected in units:
        for uid in review_recipient_ids(db, affected):
            if uid != operator_id:
                recipient_units.setdefault(uid, affected)

    base = ((config.get("app") or {}).get("portal_base_url") or "").rstrip("/")
    verdict = "已通过" if approve else "已驳回"
    when = unit.review_at.strftime("%Y-%m-%d %H:%M") if unit.review_at else "未记录"
    notices = []
    for uid, affected in recipient_units.items():
        lines = [
            f"- 交付 SKU **{unit.target_sku or '-'}**（{unit.target_product_name or '-'}）",
            f"- 采购计划 {affected.plan_sn or '-'}",
            f"- 资料确认：**{verdict}**",
            f"- 处理人：{unit.review_user_name or '未记录'} · {when}",
            "- 本轮已处理，无需重复确认。",
        ]
        if not approve:
            lines.append(f"- 驳回原因：**{unit.review_reason or '-'}**")
        lines.append("- 领星同步：待执行，实际结果请查看详情。" if approve
                     else "- 领星同步：本轮驳回，未执行同步。")
        if base:
            lines.append(f"- [查看本次确认结果]({product_confirmation_url(base, affected.id)})")
        else:
            lines.append("- 请到「运营工作台 · 仓库确认」的「新品确认」页签查看处理记录。")
        msg = Message(
            title=f"新品资料{verdict}：{unit.target_sku or ''}".strip(),
            content="\n".join(lines), recipient_type="user", recipient_ids=[uid],
            popup=False, push_feishu=True, is_active=True, sender_id=operator_id,
        )
        db.add(msg)
        notices.append(msg)
    db.flush()
    return notices


def push_notice(message_id: int) -> dict:
    """后台推送本条结果；8 秒超时、实时核验 OPS，成功后不重复发送。"""
    import database
    from auth.models import User
    from feishu.ops_client import get_verified_ops_client
    from feishu.service import send_post
    from feishu.user_map import get_feishu_uid
    from messages.router import _build_feishu_post

    if database.SessionLocal is None:
        return {"ok": False, "error": "消息服务未初始化"}
    with database.SessionLocal() as db:
        try:
            msg = db.query(Message).filter_by(id=message_id).with_for_update().one_or_none()
            if msg is None or not msg.is_active or not msg.push_feishu:
                return {"ok": False, "error": "消息未发布"}
            if msg.feishu_pushed_at:
                return {"ok": True, "already_sent": True}
            owner = (db.query(User).filter(User.id.in_(msg.recipient_ids or []),
                                          User.is_active.is_(True)).one_or_none())
            uid = get_feishu_uid(owner.username) if owner is not None else None
            if not uid:
                return {"ok": False, "error": "负责人未匹配飞书账号"}
            client = get_verified_ops_client()
            result = send_post(uid, _build_feishu_post(msg),
                               receive_id_type="user_id", client=client)
            if not result.get("ok"):
                logger.warning("qc.review.result_push_failed message_id=%s", message_id)
                return result
            msg.feishu_pushed_at = datetime.now()
            db.commit()
            return result
        except Exception:
            db.rollback()
            logger.exception("qc.review.result_push_failed message_id=%s", message_id)
            return {"ok": False, "error": "结果通知发送失败，请查看站内消息"}
