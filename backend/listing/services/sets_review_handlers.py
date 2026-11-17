
"""See the collaboration README for environment and data scope."""
from __future__ import annotations

from math import isfinite
from typing import Any, Dict, Optional

from listing.services import sets_review as svc
from listing.services import sets_review_cards as cards
from listing.services.artwork_manager_access import feishu_reviewer


def _session():
    """长连接线程里自己开 Session。"""
    import database
    return database.SessionLocal()


def _reason_from(payload: Dict[str, Any]) -> str:
    """从回调里取输入框的值。

    ★ 两条路都要认:form 提交走 `form_value[name]`,
      个别客户端/旧版本可能只给 `input_value`。只认一条的话,
      在某些客户端上「运营填了理由但服务端收到空」—— 而且表面正常。
    """
    fv = payload.get("form_value") or {}
    if isinstance(fv, dict):
        v = fv.get(cards.INPUT_REASON)
        if isinstance(v, str) and v.strip():
            return v.strip()
    v = payload.get("input_value")
    return v.strip() if isinstance(v, str) else ""


def _product_detail_url(sku: str) -> str:
    from config import config
    from listing.services.artwork_assign import _build_product_detail_url
    base = str((config.get("app") or {}).get("portal_base_url") or "").strip()
    return _build_product_detail_url(base, sku) if base else ""


def _withdrawn_notice(row) -> Optional[Dict[str, Any]]:
    messages = {
        "completed": "图片上传成功即完成，无须逐张确认；需要退回修改时请到美工工作台处理。",
        "cancelled": "这条确认已取消，请到工作台查看当前记录。",
        "superseded": "这条确认已被替代，请在最新卡片或工作台核对更正后的套数。",
    }
    message = messages.get(row.status)
    if message is None:
        return None
    return cards.notice_card("套数确认 - %s" % row.sku, [message], template="orange",
                             detail_url=_product_detail_url(row.sku))


def handle(payload: Dict[str, Any], operator: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """卡片按钮回调入口。返回新卡(就地替换那张)或 None。

    payload 里除 act 外的内容:{review_id, sku, decision},
    加上 card_actions 透传进来的 form_value / input_value。
    operator:{"open_id":..., "user_id":...} —— 点击人的飞书身份。
    """
    try:
        review_id = int(payload.get("review_id") or 0)
    except (TypeError, ValueError):
        review_id = 0
    decision = str(payload.get("decision") or "").strip()
    sku = str(payload.get("sku") or "")

    if not review_id or decision not in ("approve", "reject"):
        return cards.notice_card("套数确认", ["这张卡片的数据不完整,请到工作台处理。"])

    db = _session()
    try:
        from listing.sets_review_models import ArtworkSetsReview
        row = db.get(ArtworkSetsReview, review_id,
                     with_for_update=True, populate_existing=True)
        if row is None:
            return cards.notice_card(
                "套数确认 - %s" % sku, ["这条确认记录已经不存在了,请到工作台查看。"])

        
        reviewer = feishu_reviewer(db, operator)
        if reviewer is None:
            return cards.notice_card(
                "套数确认 - %s" % (row.sku or sku),
                ["只有通讯录中在职的美工部主管可以审核图片。",
                 "运营无需确认；旧卡片收件人不代表当前审核人，请联系当前美工主管。",
                 "可登录运营工作台查看权限范围内的产品图片；本条确认记录保持不变。"],
                template="orange", detail_url=_product_detail_url(row.sku))

        notice = _withdrawn_notice(row)
        if notice is not None:
            return notice

        
        
        card_claimed = payload.get("claimed")
        if row.accounting_sets is None and card_claimed is not None:
            try:
                card_count = float(card_claimed)
                if not isfinite(card_count):
                    raise ValueError("invalid claimed count")
            except (TypeError, ValueError):
                return cards.notice_card(
                    "套数确认 - %s" % (row.sku or sku),
                    ["这张卡片的套数无效,请在最新卡片或工作台处理。"])
            if abs(card_count - float(row.claimed_sets)) > 1e-9:
                return cards.notice_card(
                    "套数确认 - %s" % (row.sku or sku),
                    ["这张卡片写的是 **%s 套**,但美工之后又提交过,"
                     "现在最新的是 **%s 套**,这张已经过期了。"
                     % (cards._n(card_count), cards._n(row.claimed_sets)),
                     "请在最新那张卡上确认,或由主管到美工工作台的「图片确认」里处理。"],
                    template="orange")

        name = reviewer.full_name or reviewer.username
        uid = reviewer.id

        if decision == "approve":
            res = svc.approve(db, review_id, uid=uid, name=name)
        else:
            reason = _reason_from(payload)
            res = svc.reject(db, review_id, uid=uid, name=name, reason=reason)
            if not res.get("ok") and not res.get("already") and not reason:
                
                
                
                
                return {"toast": {"type": "error",
                                  "content": "不同意必须填写理由 —— "
                                             "请在卡片输入框写明,再点「不同意」"}}

        if res.get("already"):
            r = res["row"]
            notice = _withdrawn_notice(r)
            db.commit()
            if notice is not None:
                return notice
            return cards.decided_card(
                sku=r.sku, product_name=r.product_name or "",
                designer=r.designer_name or "",
                claimed_sets=r.claimed_sets, required_sets=r.required_sets,
                accounting_sets=r.accounting_sets, accounting_at=r.accounting_at,
                workload_snapshot=r.workload_snapshot,
                final_sets=r.final_sets,
                approved=(r.status == "approved"),
                decided_by=r.decided_by_name or "",
                reason=r.reject_reason or "",
                image_count=r.image_count or 0)

        if not res.get("ok"):
            return cards.notice_card("套数确认 - %s" % (row.sku or sku),
                                     [res.get("error") or "处理失败,请到工作台操作。"])

        r = res["row"]
        db.commit()
        return cards.decided_card(
            sku=r.sku, product_name=r.product_name or "",
            designer=r.designer_name or "",
            claimed_sets=r.claimed_sets, required_sets=r.required_sets,
            accounting_sets=r.accounting_sets, accounting_at=r.accounting_at,
                workload_snapshot=r.workload_snapshot,
            final_sets=r.final_sets, approved=(decision == "approve"),
            decided_by=r.decided_by_name or "", reason=r.reject_reason or "",
            image_count=r.image_count or 0)
    except Exception as exc:                                   # noqa: BLE001
        try:
            db.rollback()
        except Exception:                                      # noqa: BLE001
            pass
        print("[sets-review-card] 处理失败: %s" % str(exc)[:200])
        return cards.notice_card("套数确认",
                                 ["系统处理时出错了,请由主管到美工工作台处理。"])
    finally:
        try:
            db.close()
        except Exception:                                      # noqa: BLE001
            pass


def register() -> None:
    """把处理器登记到长连接分发表。由 scheduler 进程在启动时调用。"""
    from feishu import card_actions
    card_actions.register_action(cards.ACT_SETS_REVIEW, handle)
