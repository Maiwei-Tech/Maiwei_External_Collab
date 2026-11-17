
"""主管审核作图交付，审批只记录结论，不修改主管预估。

美工上传准备中创建 pending，保存成功后由系统完成。当前在职主管可
退回已完成交付；历史 pending 仍可审核。旧卡片收件人、运营、美工、普通管理员和派单代理不因
历史身份获得审批权。历史已批准记录保留；驳回必填原因且不改任务套数。
新交付的 claimed/required/accounting 字段只是主管套数的系统快照。
"""
from __future__ import annotations

import datetime as _dt
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Optional

from sqlalchemy.exc import IntegrityError

from listing.services.artwork_manager_access import decision_manager

from listing.sets_review_models import (
    ArtworkSetsReview, STATUS_APPROVED, STATUS_COMPLETED, STATUS_PENDING, STATUS_REJECTED,
)


def _submission_sets(value, field: str) -> Decimal:
    """Do not let NUMERIC rounding change an immutable submission's identity."""
    try:
        number = Decimal(str(value))
        if (number.is_finite() and 0 <= number <= Decimal("9999.99")
                and number == number.quantize(Decimal("0.01"))):
            return number
    except (InvalidOperation, ValueError):
        pass
    raise ValueError(f"{field} must be a non-negative NUMERIC(6, 2) value")


def open_review(db, *, sku: str, product_name: str = "",
                designer_name: str = "", designer_uid: Optional[int] = None,
                claimed_sets: float, required_sets: Optional[float] = None,
                image_count: int = 0, group_id: Optional[int] = None,
                recipient_open_id: str = "", recipient_user_id: str = "",
                recipient_name: str = "",
                recipient_uid: Optional[int] = None,
                accounting_sets: Optional[float] = None,
                accounting_at: Optional[_dt.datetime] = None,
                submission_key: Optional[str] = None,
                workload_snapshot: Optional[dict] = None) -> ArtworkSetsReview:
    """建一条待确认。返回对象(还没 message_id,发完卡再回填)。

    accounting_sets 非 NULL:本次独立增量(可为 0),claimed_sets 只作累计上下文。
    accounting_at 是 naive 北京工作时间;未传时显式取北京时间,不靠数据库默认。
    submission_key 未传则每次新建;传入则只允许相同 SKU/人/数/日期/收件人重试。
    重试不改任何快照或结论;省略日期的重试沿用原日期。冲突抛 ValueError。
    只 flush,由调用方提交事务。accounting_sets=NULL 的旧调用仍复用旧 pending。
    """
    if accounting_sets is not None:
        beijing = _dt.timezone(_dt.timedelta(hours=8))
        if accounting_at is not None and accounting_at.tzinfo is not None:
            accounting_at = accounting_at.astimezone(beijing).replace(tzinfo=None)
        if submission_key is not None and (
                not isinstance(submission_key, str) or not submission_key.strip()
                or len(submission_key) > 64):
            raise ValueError("submission_key must contain 1 to 64 characters")
        snapshot = dict(
            sku=sku, designer_name=designer_name or "", designer_uid=designer_uid,
            claimed_sets=_submission_sets(claimed_sets, "claimed_sets"),
            accounting_sets=_submission_sets(accounting_sets, "accounting_sets"),
            group_id=group_id,
            recipient_open_id=recipient_open_id or "",
            recipient_user_id=recipient_user_id or "",
            recipient_name=recipient_name or "", recipient_uid=recipient_uid,
            workload_snapshot=workload_snapshot,
        )

        def existing_submission():
            row = (db.query(ArtworkSetsReview)
                     .filter(ArtworkSetsReview.submission_key == submission_key).first())
            if row is not None and (
                    any(getattr(row, field) != value for field, value in snapshot.items())
                    or (accounting_at is not None and row.accounting_at != accounting_at)):
                raise ValueError("submission_key already belongs to an incompatible submission")
            return row

        if submission_key is not None:
            existing = existing_submission()
            if existing is not None:
                return existing
        row = ArtworkSetsReview(
            **snapshot, product_name=product_name, required_sets=required_sets,
            image_count=image_count, submission_key=submission_key,
            accounting_at=accounting_at or _dt.datetime.now(beijing).replace(tzinfo=None),
            status=STATUS_PENDING,
        )
        if submission_key is None:
            db.add(row)
            db.flush()
        else:
            
            try:
                with db.begin_nested():
                    db.add(row)
                    db.flush()
            except IntegrityError:
                existing = existing_submission()
                if existing is None:
                    raise
                return existing
        return row

    row = (db.query(ArtworkSetsReview)
             .filter(ArtworkSetsReview.sku == sku,
                     ArtworkSetsReview.accounting_sets.is_(None),
                     ArtworkSetsReview.status == STATUS_PENDING)
             .order_by(ArtworkSetsReview.id.desc()).first())
    if row is None:
        row = ArtworkSetsReview(sku=sku, status=STATUS_PENDING)
        db.add(row)
    row.product_name = product_name or row.product_name
    row.designer_name = designer_name or row.designer_name
    row.designer_uid = designer_uid if designer_uid is not None else row.designer_uid
    row.claimed_sets = claimed_sets
    row.required_sets = required_sets
    row.workload_snapshot = workload_snapshot
    row.image_count = image_count
    row.group_id = group_id
    row.recipient_open_id = recipient_open_id or row.recipient_open_id
    row.recipient_user_id = recipient_user_id or row.recipient_user_id
    row.recipient_name = recipient_name or row.recipient_name
    row.recipient_uid = recipient_uid if recipient_uid is not None else row.recipient_uid
    db.flush()
    return row


def attach_message(db, review_id: int, message_id: str) -> None:
    """卡片发出去之后回填消息 id —— 处理点击时要用它就地换卡。"""
    row = db.get(ArtworkSetsReview, int(review_id))
    if row is not None:
        row.message_id = message_id
        db.flush()


def _decide(db, review_id: int, *, approved: bool, uid: Optional[int],
            name: str, reason: str = "") -> Dict[str, Any]:
    reviewer = decision_manager(db, uid)
    if reviewer is None:
        return {"ok": False, "forbidden": True, "error": "只有通讯录中在职的美工部主管可以审核图片"}
    row = db.get(ArtworkSetsReview, int(review_id),
                 with_for_update=True, populate_existing=True)
    if row is None:
        return {"ok": False, "error": "这条套数确认已经不存在了"}
    if row.status == STATUS_COMPLETED and approved:
        return {"ok": False, "already": True, "row": row,
                "error": "图片上传成功即完成，无须重复确认；需修改时可退回"}
    if row.status != STATUS_PENDING and not (row.status == STATUS_COMPLETED and not approved):
        
        return {"ok": False, "already": True, "row": row,
                "error": "这条已经由 %s 处理过了(%s)"
                         % (row.decided_by_name or "他人",
                            "同意" if row.status == STATUS_APPROVED else "不同意")}
    snapshot = row.workload_snapshot or {}
    if snapshot.get("quantityOwner") == "artwork_manager" and snapshot.get("deliveryReady") is False:
        return {"ok": False, "error": "图片还在保存中，请稍后刷新再确认"}
    if not approved and not (reason or "").strip():
        
        return {"ok": False, "error": "不同意时必须填写理由"}

    row.status = STATUS_APPROVED if approved else STATUS_REJECTED
    row.decided_by_uid = reviewer.id
    row.decided_by_name = reviewer.full_name or reviewer.username
    
    
    row.decided_at = _dt.datetime.now(
        _dt.timezone(_dt.timedelta(hours=8))).replace(tzinfo=None)
    if approved:
        row.final_sets = (row.accounting_sets if row.accounting_sets is not None
                          else row.claimed_sets)
        row.reject_reason = None
    else:
        row.final_sets = None                  
        row.reject_reason = (reason or "").strip()[:2000]
    db.flush()
    return {"ok": True, "row": row}


def approve(db, review_id: int, *, uid: Optional[int], name: str) -> Dict[str, Any]:
    return _decide(db, review_id, approved=True, uid=uid, name=name)


def reject(db, review_id: int, *, uid: Optional[int], name: str,
           reason: str) -> Dict[str, Any]:
    return _decide(db, review_id, approved=False, uid=uid, name=name,
                   reason=reason)


def pending_for(db, *, recipient_uid: Optional[int] = None, limit: int = 200):
    q = db.query(ArtworkSetsReview).filter(
        ArtworkSetsReview.status == STATUS_PENDING)
    if recipient_uid is not None:
        q = q.filter(ArtworkSetsReview.recipient_uid == int(recipient_uid))
    return q.order_by(ArtworkSetsReview.id.desc()).limit(limit).all()


def gaps(db, *, limit: int = 200):
    """套数差异清单(优化文档 §6.2 要求的那张表):
    美工报的和运营要求的对不上、或被驳回的。"""
    rows = (db.query(ArtworkSetsReview)
              .order_by(ArtworkSetsReview.id.desc()).limit(limit * 3).all())
    return [r for r in rows if r.has_gap or r.status == STATUS_REJECTED][:limit]
