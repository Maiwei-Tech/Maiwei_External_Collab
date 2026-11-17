"""Replace unapproved SKU reports, including mistaken re-upload increments."""
from __future__ import annotations

from decimal import Decimal

from listing.services import artwork_correction_counts as counts
from listing.services import sets_review
from listing.services import artwork_manager_access
from listing.sets_review_models import ArtworkSetsReview as Review
from listing.services.artwork_workload import performance_sets


def history(db, sku, *, lock=False):
    query = db.query(Review).filter(Review.sku == sku).order_by(Review.id).populate_existing()
    if lock:
        
        query.with_for_update().all()
    return (query.with_for_update() if lock else query).all()


def active(rows):
    return [r for r in rows if r.status not in ("cancelled", "superseded")]


def is_original_recipient(row, identity):
    if row.recipient_uid is not None:
        return row.recipient_uid == identity["id"]
    return bool(row.recipient_user_id and identity.get("feishu")
                and row.recipient_user_id == identity["feishu"])


def permissions(rows, snap, sku, identity):
    task = next((r for r in snap["tasks"] if r["sku"] == sku), {})
    artist = bool(identity["name"] and task.get("designer") == identity["name"]
                  and rows and all(r.designer_name == identity["name"] and
                                   (r.designer_uid is None or r.designer_uid == identity["id"])
                                   for r in rows))
    edit = bool(identity.get("manager") or artist)
    if not edit and not any(is_original_recipient(r, identity) for r in rows):
        raise PermissionError("仅该 SKU 美工、负责人或原指定确认人可查看交付记录")
    return edit


def validate_rows(rows):
    if not rows or any(r.status not in ("pending", "rejected") for r in rows):
        raise ValueError("该 SKU 已有确认结论，不能覆盖；仅支持尚未确认的首次报数及误重传")
    first = rows[0]
    if any(r.accounting_sets is None or r.accounting_at is None or r.group_id is not None for r in rows):
        raise ValueError("旧快照或整组报数须由负责人逐笔核对，不能自动合并")
    fields = ("designer_name", "designer_uid", "recipient_user_id", "recipient_uid", "workload_snapshot")
    if any(any(getattr(r, k) != getattr(first, k) for k in fields) for r in rows):
        raise ValueError("报数涉及不同美工或确认人，不能合并纠错")
    if any(r.accounting_at.strftime("%Y-%m") != first.accounting_at.strftime("%Y-%m") for r in rows):
        raise ValueError("报数跨月，请负责人逐月核对，不能移动历史绩效月份")
    running = Decimal(0)
    for row in rows:
        running += row.accounting_sets
        if row.claimed_sets != running:
            raise ValueError("累计套数与逐笔报数不一致，请负责人核对")
    return running


def increment_row(rows, review_id):
    row = next((r for r in rows if r.id == review_id), None)
    if row is None or row is not rows[-1] or row.status not in ("pending", "rejected"):
        raise ValueError("仅可修改该 SKU 最新一笔待确认或已驳回报数；历史确认保持不变")
    if (row.accounting_sets is None or row.accounting_at is None or row.group_id is not None
            or row.accounting_sets < 0 or row.claimed_sets < row.accounting_sets):
        raise ValueError("旧快照或整组报数须由负责人核对，不能按单笔修改")
    return row


def public_row(row):
    return dict(id=row.id, status=row.status, claimedSets=float(row.claimed_sets),
                accountingSets=float(row.accounting_sets) if row.accounting_sets is not None else None,
                accountingAt=row.accounting_at.isoformat() if row.accounting_at else None,
                rejectReason=row.reject_reason or "", recipientName=row.recipient_name or "",
                decidedByName=row.decided_by_name or "",
                decidedAt=row.decided_at.isoformat() if row.decided_at else None,
                artworkWorkload=row.workload_snapshot,
                performanceSets=performance_sets(row.accounting_sets, row.workload_snapshot),
                performanceClaimedSets=performance_sets(row.claimed_sets, row.workload_snapshot))


def token(rows, snap):
    return counts.digest(dict(rows=[{c.name: getattr(r, c.name) for c in Review.__table__.columns}
                                    for r in rows], business=counts.digest(snap)))


def context(db, engine, *, sku, identity):
    rows = active(history(db, sku))
    with engine.connect() as conn:
        snap = counts.snapshot(conn, sku)
    reviewer = artwork_manager_access.is_reviewer(db, identity["id"])
    
    view_identity = {**identity, "manager": bool(identity.get("manager") or reviewer)}
    try:
        edit = permissions(rows[-1:], snap, sku, view_identity)
    except PermissionError:
        permissions(rows, snap, sku, view_identity)
        edit = False
    blocked = ""
    try:
        validate_rows(rows)
        counts.validate(snap, sku, rows)
        if not permissions(rows, snap, sku, view_identity):
            raise ValueError("仅该 SKU 美工或负责人可修正报数")
    except ValueError as exc:
        blocked = str(exc)
    incremental = None
    try:
        row = increment_row(rows, rows[-1].id if rows else None)
        counts.validate_increment(snap, sku, row)
        if edit:
            incremental = dict(reviewId=row.id, sets=float(row.accounting_sets),
                               retainedSets=float(row.claimed_sets - row.accounting_sets))
    except ValueError:
        pass
    from listing import queries
    from listing.services import artwork_groups
    images = queries.fetch_artwork_image_urls(engine, sku)
    group_ids = {r.group_id for r in rows if r.group_id}
    if group_ids:
        with engine.connect() as conn:
            grouped = artwork_groups._fetch_group_member_artwork_images(conn, sorted(group_ids))
        images = artwork_groups._merge_image_urls(images, *grouped.values())
    return dict(sku=sku, artworkImages=images, rows=[{**public_row(r),
                "canApprove": r.status == "pending" and reviewer and
                              (r.workload_snapshot or {}).get("deliveryReady") is not False,
                "canDecide": r.status in ("pending", "completed") and reviewer and
                              (r.workload_snapshot or {}).get("deliveryReady") is not False} for r in rows],
                canCorrect=edit and not blocked, blockedReason=blocked if edit else "",
                token=token(rows, snap), designer=rows[0].designer_name if rows else "",
                total=float(sum(r.accounting_sets or 0 for r in rows)), increment=incremental)


def correct(db, engine, *, sku, identity, expected_token, sets, reason, review_id=None):
    new_sets = sets_review._submission_sets(sets, "sets")
    if not 0 <= new_sets <= 99 or new_sets * 4 != (new_sets * 4).to_integral_value():
        raise ValueError("套数须在 0~99 且为 0.25 的倍数")
    reason = (reason or "").strip()
    if not reason or len(reason) > 500:
        raise ValueError("请填写纠错原因（1~500字）")
    change = None
    key_parts = ["report-correction", sku, identity["id"], expected_token, str(new_sets), reason]
    if review_id is not None:
        key_parts.append(review_id)
    key = counts.digest(key_parts)
    try:
        rows = active(history(db, sku, lock=True))
        with engine.connect() as conn:
            snap = counts.snapshot(conn, sku)
        if not permissions(rows[-1:] if review_id is not None else rows, snap, sku, identity):
            raise PermissionError("仅该 SKU 美工或负责人可修正报数；确认人不能代报")
        existing = db.query(Review).filter(Review.submission_key == key).first()
        if existing:
            return dict(ok=True, reviewId=existing.id, new=float(existing.accounting_sets),
                        changed=False, sku=sku)
        if token(rows, snap) != expected_token:
            raise ValueError("报数或审批记录已变化，请刷新后重新核对")
        if review_id is not None:
            rows = [increment_row(rows, review_id)]
            counts.validate_increment(snap, sku, rows[0])
        else:
            validate_rows(rows)
            counts.validate(snap, sku, rows)
        first = rows[0]
        cumulative = (first.claimed_sets - first.accounting_sets + new_sets
                      if review_id is not None else new_sets)
        replacement = Review(**{k: getattr(first, k) for k in (
            "sku", "product_name", "designer_name", "designer_uid", "required_sets", "group_id",
            "recipient_open_id", "recipient_user_id", "recipient_name", "recipient_uid", "accounting_at",
            "workload_snapshot")},
            claimed_sets=cumulative, accounting_sets=new_sets, submission_key=key,
            image_count=rows[-1].image_count, status="pending")
        db.add(replacement)
        for row in rows:
            row.status = "superseded"
        db.flush()
        change = counts.apply(engine, sku=sku, rows=rows, sets=new_sets, expected=counts.digest(snap),
                              actor=identity["name"], reason=reason, key=key, replacement_id=replacement.id,
                              increment=review_id is not None)
        result = dict(ok=True, sku=sku, reviewId=replacement.id, new=float(new_sets), changed=True)
        db.commit()
        return result
    except Exception:
        try:
            db.rollback()
        except Exception:
            db.close()
        if change is not None:
            
            try:
                persisted = db.query(Review).filter(Review.submission_key == key).first()
            except Exception as exc:
                raise RuntimeError("确认库提交结果暂不明确，已保留套数及审计记录，请核实后重试") from exc
            if persisted is not None:
                return dict(ok=True, sku=sku, reviewId=persisted.id,
                            new=float(persisted.accounting_sets), changed=True)
            counts.restore(engine, sku=sku, actor=identity["name"], change=change)
        raise


def decide(db, *, review_id, identity, decision, reason=""):
    reviewer = artwork_manager_access.decision_manager(db, identity["id"])
    if reviewer is None:
        raise PermissionError("仅通讯录中在职的美工部主管可确认或退回交付")
    row = db.get(Review, review_id, with_for_update=True, populate_existing=True)
    if row is None:
        raise ValueError("确认记录不存在")
    if decision not in ("approve", "reject"):
        raise ValueError("无效的确认操作")
    result = sets_review._decide(db, review_id, approved=decision == "approve",
                                uid=reviewer.id, name=reviewer.full_name, reason=reason)
    if not result.get("ok"):
        raise ValueError(result["error"])
    db.commit()
    return dict(ok=True, sku=row.sku, status=row.status)


def notify(db, review_id):
    """Legacy compatibility: supervisor confirmation reminders are retired."""
    return None
